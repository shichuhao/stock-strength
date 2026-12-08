"""C-A 解析原型 v3：公告列表缓存 + AkShare 参考并行 + 正文并行。

验收标准不变（C_PROTO_A_ACCEPTANCE.md）。只优化执行：
- 列表抓取串行但缓存（已抓过的直接复用）
- AkShare 参考值并行（每只一次）
- 正文并行 8 线程；优先"年度报告摘要"
"""
from __future__ import annotations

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
CACHE.mkdir(parents=True, exist_ok=True)
SAMPLE = OUT / "sample_20.csv"
YEARS = list(range(2010, 2026))

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.4,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=20))
S.headers.update({"User-Agent": "Mozilla/5.0"})
NUM = r"(-?[\d,]+\.\d{2})"


def anns(code: str, page: int, size: int = 50):
    try:
        r = S.get("https://np-anotice-stock.eastmoney.com/api/security/ann",
                  params={"sr": -1, "page_size": size, "page_index": page,
                          "ann_type": "A", "client_source": "web", "stock_list": code},
                  timeout=25)
        return (r.json().get("data") or {}).get("list") or []
    except Exception:
        return []


def collect(code: str):
    f = CACHE / f"ann_{code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    out = []
    for p in range(1, 41):
        l = anns(code, p)
        if not l:
            break
        out += l
        if l[-1]["notice_date"][:4] <= "2010":
            break
        time.sleep(0.05)
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def content(art: str, maxpage: int = 4) -> str:
    buf = []
    for pg in range(1, maxpage + 1):
        try:
            r = S.get("https://np-cnotice-stock.eastmoney.com/api/content/ann",
                      params={"art_code": art, "client_source": "web", "page_index": pg},
                      timeout=25)
            t = ((r.json().get("data") or {}).get("notice_content") or "")
        except Exception:
            break
        if not t:
            break
        buf.append(t)
        if "归属于上市公司股东的净利润" in t or "归属于母公司所有者的净利润" in t:
            break
    return "\n".join(buf)


def parse_np(txt: str):
    for kw in ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归母净利润"):
        i = txt.find(kw)
        if i < 0:
            continue
        m = re.search(NUM, txt[i:i + 200])
        if m:
            return float(m.group(1).replace(",", ""))
    return None


def ak_reference(code: str):
    f = CACHE / f"ak_{code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    import akshare as ak
    try:
        d = ak.stock_financial_abstract(symbol=code)
        row = d[d["指标"].astype(str).str.contains("归母净利润", na=False)]
        out = {}
        if not row.empty:
            for k, v in row.iloc[0].items():
                ks = str(k)
                if re.fullmatch(r"20\d{6}", ks):
                    try:
                        out[ks[:4]] = float(v)
                    except Exception:
                        pass
    except Exception:
        out = {}
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def work_one(args):
    code, cat, year, cand, has_rev, ref_val = args
    rec = {"symbol": code, "category": cat, "year": year,
           "notice_date": cand["notice_date"][:10], "has_revision": has_rev}
    txt = content(cand["art_code"])
    if not txt:
        rec["status"] = "no_content"
        return rec
    val = parse_np(txt)
    if val is None:
        rec["status"] = "parse_fail"
        return rec
    rec.update(status="parsed", value=val)
    if ref_val is not None:
        rec["reference"] = ref_val
        rec["rel_diff"] = abs(val - ref_val) / max(abs(ref_val), 1.0)
        rec["correct"] = bool(rec["rel_diff"] < 0.01)
    else:
        rec["correct"] = None
    return rec


def main() -> int:
    sample = pd.read_csv(SAMPLE, dtype={"symbol": str})
    per_stock, statics = [], []
    for i, r in enumerate(sample.itertuples(index=False), 1):
        code, cat = r.symbol, r.category
        lst = collect(code)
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
        per_stock.append((code, cat, by_year, revs))
        print(f"[列表 {i}/{len(sample)}] {code} 公告{len(lst)} 年报年数{len(by_year)}", flush=True)

    codes = [p[0] for p in per_stock]
    refs = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = {ex.submit(ak_reference, c): c for c in codes}
        for fu in as_completed(futs):
            refs[futs[fu]] = fu.result()
    print("参考值完成", flush=True)

    tasks = []
    for code, cat, by_year, revs in per_stock:
        ref = refs.get(code, {})
        for y in YEARS:
            cands = sorted(by_year.get(y, []), key=lambda z: z["notice_date"])
            if not cands:
                statics.append({"symbol": code, "category": cat, "year": y,
                                "status": "no_announcement"})
                continue
            summ = [z for z in cands if "摘要" in (z.get("title") or "")]
            pick = summ[0] if summ else cands[0]
            has_rev = bool([z for z in revs if str(y) in (z.get("title") or "")])
            tasks.append((code, cat, y, pick, has_rev, ref.get(str(y))))
    print(f"待抓取 {len(tasks)} 条，无公告 {len(statics)} 条", flush=True)

    results = list(statics)
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(work_one, t) for t in tasks]
        for i, fu in enumerate(as_completed(futs), 1):
            results.append(fu.result())
            if i % 50 == 0:
                print(f"  正文 {i}/{len(tasks)}", flush=True)
    df = pd.DataFrame(results)
    df.to_csv(OUT / "proto_a_detail.csv", index=False, encoding="utf-8-sig")

    by_cat = {}
    for cat in ("delisted", "high_send", "ST", "normal"):
        d = df[df.category == cat]
        p = d[d.status == "parsed"]
        c = p[p.correct == True]  # noqa: E712
        by_cat[cat] = {
            "years_expected": int(len(d)),
            "no_announcement": int((d.status == "no_announcement").sum()),
            "no_content": int((d.status == "no_content").sum()),
            "parse_fail": int((d.status == "parse_fail").sum()),
            "parsed": int(len(p)), "correct": int(len(c)),
            "accuracy": float(len(c) / len(p)) if len(p) else None,
            "parsed_rate": float(len(p) / len(d)) if len(d) else None,
        }
    tot = df[df.status == "parsed"]
    tot_c = tot[tot.correct == True]  # noqa: E712
    summary = {
        "sample_n": int(len(sample)),
        "years_expected_total": int(len(df)),
        "counts": {"no_announcement": int((df.status == "no_announcement").sum()),
                   "no_content": int((df.status == "no_content").sum()),
                   "parse_fail": int((df.status == "parse_fail").sum()),
                   "parsed": int(len(tot))},
        "accuracy_overall": float(len(tot_c) / len(tot)) if len(tot) else None,
        "by_category": by_cat,
        "revision_observed": int(df.has_revision.fillna(False).sum())
        if "has_revision" in df else 0,
        "note": "准确率为与 AkShare 按报告期比对（相对误差<1%），非人工逐条核对",
    }
    (OUT / "proto_a_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
