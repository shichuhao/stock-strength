import hashlib
import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
U = pd.read_csv(OUT / "q1_frame_universe_3347_company_years.csv", dtype={"code": str})
s = pd.read_csv(OUT / "q1_download/sample_500.csv", dtype={"stock_code": str})
sbp = Path("O:/data/qlib_cn/ext/cn_data/stock_basic.csv")
sb = pd.read_csv(sbp, dtype=str)
sb["code"] = sb["symbol"].str.zfill(6)
sb = sb.drop_duplicates("code").set_index("code")

def dates(code):
    if code not in sb.index:
        return None, None
    ld = sb.at[code, "list_date"]
    dd = sb.at[code, "delist_date"]
    ld = ld if isinstance(ld, str) and ld else None
    dd = dd if isinstance(dd, str) and dd else None
    return ld, dd

def app(code, y, strict=False):
    ld, dd = dates(code)
    if not ld or pd.isna(ld):
        return None
    ly = int(ld[:4]); dy = int(dd[:4]) if isinstance(dd, str) and dd else None
    if strict:
        return ly <= y and (dy is None or dd > f"{y}-12-31")
    return ly <= y and (dy is None or dy >= y)

s["app_inclusive"] = [app(c, y) for c, y in zip(s.stock_code, s.fiscal_year)]
s["app_strict"] = [app(c, y, True) for c, y in zip(s.stock_code, s.fiscal_year)]
print("sample inclusive", s.app_inclusive.value_counts(dropna=False).to_dict())
print("sample strict", s.app_strict.value_counts(dropna=False).to_dict())
print(s.groupby(["band", "frame_domain"]).app_inclusive.agg(["sum", "count"]).to_string())
for col in ["in_year_inclusive", "in_strict"]:
    c = U.groupby("band")[col].sum()
    w = c / c.sum()
    print("\n", col, "\ncounts", c.to_dict(), "\nW", w.round(4).to_dict())
print("stock_basic sha256", hashlib.sha256(sbp.read_bytes()).hexdigest())
