"""C-A 解析原型 v4：改为下载公告 PDF 并解析（内容接口已被限流）。

验收标准不变。流程：
- 复用 c_pit/cache/ann_*.json 的公告列表（不再重抓）
- 优先"年度报告摘要"PDF（小、含主要会计数据）
- 下载 PDF → 提取前 12 页文本 → 解析归母净利润
- 与 AkShare 按报告期比对（相对误差 <1%）
- 四类计数分开 + 分类统计
"""
from __future__ import annotations

import io
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
CACHE = OUT / "cache"
PDFDIR = OUT / "pdf"
PDFDIR.mkdir(parents=True, exist_ok=True)
SAMPLE = OUT / "sample_20.csv"
YEARS = list(range(2010, 2026))

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.6,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=12))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 Chrome/120 Safari/537.36"})
NUM = r"(-?[\d,]+\.\d{2})"


def pdf_text(art: str) -> str:
    f = PDFDIR / f"{art}.pdf"
    if not f.exists():
        url = f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf"
        try:
            r = S.get(url, timeout=40)
            if r.status_code != 200 or not r.content.startswith(b"%PDF"):
                return ""
            f.write_bytes(r.content)
        except Exception:
            return ""
        time.sleep(0.3)
    try:
        import fitz
        doc = fitz.open(stream=f.read_bytes(), filetype="pdf")
        n = min(12, doc.page_count)
        txt = "\n".join(doc.load_page(i).get_text("text") for i in range(n))
        doc.close()
        return txt
    except Exception:
        return ""


def parse_np(txt: str):
    flat = re.sub(r"\s+", " ", txt)
    for kw in ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归母净利润"):
        i = flat.find(kw)
        if i < 0:
            continue
        m = re.search(NUM, flat[i:i + 220])
        if m:
            return float(m.group(1).replace(",", ""))
    return None


def work(args):
    code, cat, year, art, notice_date, has_rev, ref = args
    txt = pdf_text(art)
    if not txt:
        return {"symbol": code, "category": cat, "year": year,
                "notice_date": notice_date, "has_revision": has_rev,
                "status": "no_content"}
    val = parse_np(txt)
    if val is None:
        return {"symbol": code, "category": cat, "year": year,
                "notice_date": notice_date, "has_revision": has_rev,
                "status": "parse_fail"}
    rec = {"symbol": code, "category": cat, "year": year, "notice_date": notice_date,
           "has_revision": has_rev, "status": "parsed", "value": val}
    if ref is not None:
        rec["reference"] = ref
        rec["rel_diff"] = abs(val - ref) / max(abs(ref), 1.0)
        rec["correct"] = bool(rec["rel_diff"] < 0.01)
    else:
        rec["correct"] = None
    return rec


def main() -> int:
    sample = pd.read_csv(SAMPLE, dtype={"symbol": str})
    tasks, statics = [], []
    for r in sample.itertuples(index=False):
        code, cat = r.symbol, r.category
        f = CACHE / f"ann_{code}.json"
        lst = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        ar = [x for x in lst if "年度报告" in (x.get("title") or "")
              and "半年度" not in (x.get("title") or "")
              and "英文" not in (x.get("title") or "")]
        revs = [x for x in lst if ("更正" in (x.get("title") or "")
                                   or "修订" in (x.get("title") or ""))
                and "年度报告" in (x.get("title") or "")]
        by_year = {}
        for x in ar:
            m = re.search(r"(20\d{2})\s*年年度报告", x.get("title") or "")
            if m:
                by_year.setdefault(int(m.group(1)), []).append(x)
        rf = CACHE / f"ak_{code}.json"
        ref = json.loads(rf.read_text(encoding="utf-8")) if rf.exists() else {}
        earliest = min((x["notice_date"][:4] for x in lst), default="9999")
        for y in YEARS:
            cands = sorted(by_year.get(y, []), key=lambda z: z["notice_date"])
            if not cands:
                statics.append({"symbol": code, "category": cat, "year": y,
                                "status": "no_announcement",
                                "coverage_gap": bool(y < int(earliest))})
                continue
            summ = [z for z in cands if "摘要" in (z.get("title") or "")]
            pick = summ[0] if summ else cands[0]
            has_rev = bool([z for z in revs if str(y) in (z.get("title") or "")])
            tasks.append((code, cat, y, pick["art_code"], pick["notice_date"][:10],
                          has_rev, ref.get(str(y))))
    print(f"任务 {len(tasks)}，无公告 {len(statics)}", flush=True)

    results = list(statics)
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = [ex.submit(work, t) for t in tasks]
        for i, fu in enumerate(as_completed(futs), 1):
            results.append(fu.result())
            if i % 30 == 0:
                print(f"  PDF {i}/{len(tasks)}", flush=True)
    df = pd.DataFrame(results)
    df.to_csv(OUT / "proto_a_detail.csv", index=False, encoding="utf-8-sig")

    rows = []
    for cat in ("delisted", "high_send", "ST", "normal"):
        d = df[df.category == cat]
        p = d[d.status == "parsed"]
        ok = p[p.get("correct").eq(True)] if "correct" in p else p.iloc[0:0]
        gap = int(d.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum())
        rows.append({"category": cat, "years_expected": len(d),
                     "no_announcement_true": int(((d.status == "no_announcement")
                                                 & ~d.get("coverage_gap",
                                                          pd.Series(False, index=d.index))
                                                 .fillna(False)).sum()),
                     "coverage_gap": gap,
                     "no_content": int((d.status == "no_content").sum()),
                     "parse_fail": int((d.status == "parse_fail").sum()),
                     "parsed": len(p), "correct": len(ok),
                     "accuracy": float(len(ok) / len(p)) if len(p) else None,
                     "parsed_rate": float(len(p) / (len(d) - gap)) if (len(d) - gap) else None})
    summ = pd.DataFrame(rows)
    summ.to_csv(OUT / "proto_a_by_category.csv", index=False, encoding="utf-8-sig")
    p_all = df[df.status == "parsed"]
    ok_all = p_all[p_all.get("correct").eq(True)] if "correct" in p_all else p_all.iloc[0:0]
    summary = {
        "years_expected_total": int(len(df)),
        "counts": {"no_announcement_true": int((df.status == "no_announcement").sum())
                   - int(df.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum()),
                   "coverage_gap": int(df.get("coverage_gap", pd.Series(dtype=bool))
                                       .fillna(False).sum()),
                   "no_content": int((df.status == "no_content").sum()),
                   "parse_fail": int((df.status == "parse_fail").sum()),
                   "parsed": int(len(p_all))},
        "accuracy_overall": float(len(ok_all) / len(p_all)) if len(p_all) else None,
        "by_category": summ.to_dict("records"),
        "revision_observed": int(df.get("has_revision", pd.Series(dtype=bool))
                                  .fillna(False).sum()),
        "note": "准确率=与 AkShare 比对（相对误差<1%），非人工逐条核对；PDF 为年报摘要优先",
    }
    (OUT / "proto_a_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    print(summ.to_string(index=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
