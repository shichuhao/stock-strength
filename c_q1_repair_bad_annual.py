"""修复 Q1 误匹配 PDF：18 份非年报文档用巨潮寻找真实年报并下载。"""
import hashlib
import re
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))
import c_q1_repair_cninfo as cn

Q1 = Path("output/c_pit/q1_download")
PDF = Path("output/c_pit/pdf")
OK_RE = re.compile(r"\d{4}\s*年年度报告(?:全文|（更新后）|\(更新后\))?\s*$")
s = pd.read_csv(Q1 / "sample_500.csv", dtype={"stock_code": str})
d = pd.read_csv(Q1 / "sample_500_download.csv", dtype={"stock_code": str})
r = pd.read_csv(Q1 / "repair_cninfo.csv", dtype={"stock_code": str})


def avail(row):
    if row.pdf_status in ("downloaded", "cached"):
        return True
    if isinstance(row.repair_status, str) and row.repair_status in ("cached_cninfo", "downloaded_cninfo"):
        return True
    return False


d = d.merge(r[["stock_code", "fiscal_year", "pdf_status"]].rename(columns={"pdf_status": "repair_status"}),
            on=["stock_code", "fiscal_year"], how="left")
bad = d[d.pdf_status.isin(["downloaded", "cached"])]
bad = bad[~bad.title.fillna("").str.strip().apply(lambda t: bool(OK_RE.search(t)))]
print("bad docs", len(bad), flush=True)
rows = []
for rec in bad.to_dict("records"):
    art, status = cn.find_annual(rec["stock_code"], int(rec["fiscal_year"]))
    if not art:
        rows.append(dict(stock_code=rec["stock_code"], fiscal_year=rec["fiscal_year"], find_status=status,
                         art_code="", title="", adjunct_url="", pdf_status="still_bad"))
        continue
    out = cn.download(art)
    rows.append(dict(stock_code=rec["stock_code"], fiscal_year=rec["fiscal_year"], find_status=status,
                     art_code=art.get("art_code", ""), title=art.get("title", ""),
                     adjunct_url=art.get("adjunct_url", ""), pdf_status=out.get("pdf_status", ""),
                     notice_date=art.get("notice_date", ""), bytes=out.get("bytes"),
                     sha256=out.get("sha256", "")))
    print(rec["stock_code"], rec["fiscal_year"], status, out.get("pdf_status"), flush=True)
pd.DataFrame(rows).to_csv(Q1 / "repair_bad_annual.csv", index=False, encoding="utf-8-sig")
print(pd.DataFrame(rows).pdf_status.value_counts().to_dict())
