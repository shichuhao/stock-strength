import hashlib
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
U = pd.read_csv(OUT / "q1_frame_universe_3347_company_years.csv", dtype={"code": str})
s = pd.read_csv(OUT / "q1_download/sample_500.csv", dtype={"stock_code": str})
sbp = Path("O:/data/qlib_cn/ext/cn_data/stock_basic.csv")
sb = pd.read_csv(sbp, dtype=str)
sb["code"] = sb["symbol"].str.zfill(6)
sb = sb.drop_duplicates("code").set_index("code")
meta = {}
for code in U["code"].unique():
    if code in sb.index:
        meta[code] = (sb.at[code, "list_date"], sb.at[code, "delist_date"])


def status(code, y, strict=False):
    if code not in meta:
        return None
    ld, dd = meta[code]
    ld = ld if isinstance(ld, str) and ld else None
    dd = dd if isinstance(dd, str) and dd else None
    if not ld:
        return None
    if strict:
        return int(ld[:4]) <= y and (dd is None or dd > f"{y}-12-31")
    return int(ld[:4]) <= y and (dd is None or int(dd[:4]) >= y)


s["app_inc"] = [status(c, y) for c, y in zip(s.stock_code, s.fiscal_year)]
s["app_strict"] = [status(c, y, True) for c, y in zip(s.stock_code, s.fiscal_year)]
print("SAMPLE STRICT by band/domain")
print(s.groupby(["band", "frame_domain"]).app_strict.agg(["sum", "count"]).to_string())
print("STRICT per band", s.groupby("band").app_strict.sum().to_dict())
print("INCLUSIVE per band", s.groupby("band").app_inc.sum().to_dict())
print("STRICT outside by domain", s[~s.app_strict].frame_domain.value_counts().to_dict())
print("INCLUSIVE outside by domain", s[~s.app_inc].frame_domain.value_counts().to_dict())
# U domain x band counts strict
U["app_strict"] = [status(c, y, True) for c, y in zip(U.code, U.fiscal_year)]
U["app_inc"] = [status(c, y) for c, y in zip(U.code, U.fiscal_year)]
print("\nU strict band", U.groupby("band").app_strict.sum().to_dict())
print("U strict total", int(U.app_strict.sum()), "incl total", int(U.app_inc.sum()))
# sample effective per band under strict; effective n
# compare sample band counts
print(s.groupby("band").app_strict.sum().to_string())
