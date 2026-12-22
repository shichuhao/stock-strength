import hashlib
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
Q1 = OUT / "q1_download"
s = pd.read_csv(Q1 / "sample_500.csv", dtype={"stock_code": str})
m = pd.read_csv(Q1 / "sample_500_download.csv", dtype={"stock_code": str})
r = pd.read_csv(Q1 / "repair_cninfo.csv", dtype={"stock_code": str})
sb = pd.read_csv("O:/data/qlib_cn/ext/cn_data/stock_basic.csv", dtype=str)
sb["code"] = sb["symbol"].str.zfill(6)
sb = sb.drop_duplicates("code").set_index("code")


def in_frame(code, y):
    if code not in sb.index:
        return None
    ld, dd = sb.at[code, "list_date"], sb.at[code, "delist_date"]
    if not isinstance(ld, str) or not ld:
        return None
    ly = int(ld[:4])
    dy = int(dd[:4]) if isinstance(dd, str) and dd else None
    return ly <= y and (dy is None or y <= dy)


s["d3_in_frame"] = [in_frame(c, y) for c, y in zip(s.stock_code, s.fiscal_year)]
# main pdf status
m2 = m[["stock_code", "fiscal_year", "pdf_status"]].rename(columns={"pdf_status": "main_status"})
r2 = r[["stock_code", "fiscal_year", "pdf_status"]].rename(columns={"pdf_status": "repair_status"})
x = s.merge(m2, on=["stock_code", "fiscal_year"], how="left").merge(r2, on=["stock_code", "fiscal_year"], how="left")
x["pdf_available"] = x.main_status.isin(["downloaded", "cached"]) | x.repair_status.isin(["cached_cninfo", "downloaded_cninfo"])
x["frame"] = x.d3_in_frame.map({True: "in_frame", False: "out_of_frame"})
print("total", len(x), "unique rows", x[["stock_code", "fiscal_year"]].drop_duplicates().shape[0])
print("frame counts", x.frame.value_counts(dropna=False).to_dict())
print("pdf available", int(x.pdf_available.sum()))
print(pd.crosstab(x.frame, x.pdf_available).to_string())
print("\nby band")
print(pd.crosstab([x.band], [x.frame, x.pdf_available]).to_string())
print("\nby domain")
print(pd.crosstab([x.frame_domain], [x.frame, x.pdf_available]).to_string())
print("\nstatus details")
print(pd.crosstab([x.frame], [x.main_status.fillna("none"), x.repair_status.fillna("none")]).to_string())
print("\navailable but out-of-frame sample:")
print(x[(x.frame == "out_of_frame") & x.pdf_available][["stock_code", "fiscal_year", "frame_domain", "main_status", "repair_status"]].to_string(index=False))
print("\nin_frame status counts", x[x.frame == "in_frame"].pdf_available.value_counts().to_dict())
x.to_csv(Q1 / "q1_frame_pdf_crosstab.csv", index=False, encoding="utf-8-sig")
print("saved", Q1 / "q1_frame_pdf_crosstab.csv")
