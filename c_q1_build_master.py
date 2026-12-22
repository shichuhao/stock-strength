"""构建 Q1 D3 423 行 master（含修复后的真实年报来源），只读/写索引，不改资格字段。"""
import re
from pathlib import Path

import pandas as pd

Q1 = Path("output/c_pit/q1_download")
PDF = Path("output/c_pit/pdf")
s = pd.read_csv(Q1 / "sample_500.csv", dtype={"stock_code": str})
m = pd.read_csv(Q1 / "sample_500_download.csv", dtype={"stock_code": str})
rc = pd.read_csv(Q1 / "repair_cninfo.csv", dtype={"stock_code": str})
rbad = pd.read_csv(Q1 / "repair_bad_annual.csv", dtype={"stock_code": str})
rem = pd.read_csv(Q1 / "repair_bad_em.csv", dtype={"stock_code": str})
ct = pd.read_csv(Q1 / "q1_frame_pdf_crosstab.csv", dtype={"stock_code": str})
# map row -> available/art/title/notice/source
m = m.set_index(["stock_code", "fiscal_year"])
rc = rc.set_index(["stock_code", "fiscal_year"])
rbad = rbad.set_index(["stock_code", "fiscal_year"])
rem = rem.set_index(["stock_code", "fiscal_year"])
ct = ct.set_index(["stock_code", "fiscal_year"])
ok_re = re.compile(r"\d{4}\s*年年度报告(?:全文|（更新后）|\(更新后\))?\s*$")


def build_row(code, y):
    ckey = (code, y)
    inframe = bool(ct.at[ckey, "d3_in_frame"])
    row = dict(stock_code=code, fiscal_year=y, band=ct.at[ckey, "band"],
               frame_domain=ct.at[ckey, "frame_domain"], d3_in_frame=inframe,
               pdf_available=False, art_code="", title="", notice_date="", source="",
               pdf_path="", repair_note="")
    if ckey in rbad.index and str(rbad.at[ckey, "pdf_status"]) in ("downloaded_cninfo", "cached_cninfo"):
        rr = rbad.loc[ckey]
        art = rr["art_code"]
        row.update(pdf_available=(PDF / f"{art}.pdf").exists(), art_code=art, title=rr["title"],
                   notice_date=rr.get("notice_date", ""), source="cninfo_repaired",
                   pdf_path=str(PDF / f"{art}.pdf"), repair_note="replaced_non_annual")
    elif ckey in rem.index and str(rem.at[ckey, "em_status"]) in ("downloaded_em", "cached_em"):
        rr = rem.loc[ckey]
        art = rr["em_art"]
        row.update(pdf_available=(PDF / f"{art}.pdf").exists(), art_code=art, title=rr["em_title"],
                   notice_date=rr.get("em_notice_date", ""), source="eastmoney_repaired",
                   pdf_path=str(PDF / f"{art}.pdf"), repair_note="replaced_non_annual")
    elif ckey in m.index and str(m.at[ckey, "pdf_status"]) in ("downloaded", "cached") and ok_re.search(str(m.at[ckey, "title"] or "")):
        rr = m.loc[ckey]
        art = str(rr["art_code"])
        row.update(pdf_available=(PDF / f"{art}.pdf").exists(), art_code=art, title=rr["title"],
                   notice_date=rr.get("notice_date", ""), source="eastmoney", pdf_path=str(PDF / f"{art}.pdf"))
    elif ckey in rc.index and str(rc.at[ckey, "pdf_status"]) in ("cached_cninfo", "downloaded_cninfo"):
        rr = rc.loc[ckey]
        art = str(rr["art_code"])
        row.update(pdf_available=(PDF / f"{art}.pdf").exists(), art_code=art, title=rr["title"],
                   notice_date=rr.get("notice_date", ""), source="cninfo", pdf_path=str(PDF / f"{art}.pdf"))
    return row


rows = [build_row(c, y) for c, y in zip(s.stock_code, s.fiscal_year)]
df = pd.DataFrame(rows)
df.to_csv(Q1 / "q1_master_all500.csv", index=False, encoding="utf-8-sig")
q = df[df.d3_in_frame].copy()
q.to_csv(Q1 / "q1_master_423.csv", index=False, encoding="utf-8-sig")
print("all", len(df), "in_frame", len(q), "available", int(q.pdf_available.sum()),
      "missing", int((~q.pdf_available).sum()))
print(q.groupby(["band", "pdf_available"]).size().unstack(fill_value=0).to_string())
print(q.pdf_available.value_counts().to_dict())
print("out available", int(df[~df.d3_in_frame].pdf_available.sum()))
print("sources", q[q.pdf_available].source.value_counts().to_dict())
