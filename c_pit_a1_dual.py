"""A1：39 条不匹配的双文档互校（摘要 vs 正文）+ 修订公告记录。

产出：
- 每条记录：摘要值、正文值、两者是否一致、各自公告日
- 该年度全部年报类公告（含更正/修订）及其日期
- 结论分类：一致（=> 当前库为重述值）/ 不一致（=> 解析或版本问题）
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
NUM = re.compile(r"-?[\d,]+\.\d{2}")

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.6,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=8))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "Chrome/120 Safari/537.36"})


def ensure_pdf(art: str) -> Path | None:
    f = PDFDIR / f"{art}.pdf"
    if f.exists() and f.stat().st_size > 10000:
        return f
    try:
        r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=90)
        if r.status_code == 200 and r.content.startswith(b"%PDF"):
            f.write_bytes(r.content)
            return f
    except Exception:
        return None
    return None


def num(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def grab(pdf: Path):
    """返回 (value, page, row_label)。"""
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:25]):
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if "归属于上市公司股东的净利润" in c and "扣除" not in c:
                                for c2 in cells[i + 1:]:
                                    v = num(c2)
                                    if v is not None:
                                        return v, pi + 1, c
        return None, None, None
    except Exception:
        return None, None, None


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v8.csv", dtype={"symbol": str})
    bad = d[(d.status == "parsed") & (d.correct_annual == False)].copy()  # noqa: E712
    print("待互校:", len(bad), flush=True)
    rows = []
    for k, (_, r) in enumerate(bad.iterrows(), 1):
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        yearly = [x for x in lst
                  if "年度报告" in (x.get("title") or "")
                  and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                  and "半年度" not in (x.get("title") or "")
                  and "英文" not in (x.get("title") or "")]
        summ = [x for x in yearly if "摘要" in (x.get("title") or "")]
        full = [x for x in yearly if "摘要" not in (x.get("title") or "")]
        revs = [x for x in lst
                if f"{int(r.year)}" in (x.get("title") or "")
                and any(kw in (x.get("title") or "") for kw in ("更正", "修订", "补充", "重述"))]
        rec = {"symbol": r.symbol, "year": int(r.year), "category": r.category,
               "current_db": r.reference_annual, "parsed_abstract": r.value,
               "n_revision_ann": len(revs),
               "revision_dates": ";".join(sorted(x["notice_date"][:10] for x in revs))}
        if summ:
            rec["abstract_date"] = summ[0]["notice_date"][:10]
            rec["abstract_value"] = grab(PDFDIR / f"{summ[0]['art_code']}.pdf")[0] \
                if (PDFDIR / f"{summ[0]['art_code']}.pdf").exists() else None
        if full:
            p = ensure_pdf(full[0]["art_code"])
            rec["full_date"] = full[0]["notice_date"][:10]
            v, pg, lab = grab(p) if p else (None, None, None)
            rec["full_value"] = v
            rec["full_page"] = pg
        a, f = rec.get("abstract_value"), rec.get("full_value")
        if a is not None and f is not None:
            same = abs(a - f) / max(abs(a), 1) < 1e-6
            rec["docs_agree"] = bool(same)
            rec["verdict"] = "consistent_parse_restated_ref" if same else "docs_differ"
        else:
            rec["docs_agree"] = None
            rec["verdict"] = "cannot_compare"
        rows.append(rec)
        if k % 10 == 0:
            print(f"  {k}/{len(bad)}", flush=True)
        time.sleep(0.2)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "a1_dual_doc.csv", index=False, encoding="utf-8-sig")
    vc = out.verdict.value_counts().to_dict()
    res = {"n": len(out), "verdict_counts": vc,
           "docs_agree_rate": float(out.docs_agree.eq(True).mean()) if len(out) else None,
           "with_revision_ann": int((out.n_revision_ann > 0).sum())}
    (OUT / "a1_dual_doc.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    print(out[["symbol", "year", "parsed_abstract", "full_value", "current_db",
               "docs_agree", "verdict"]].head(12).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
