"""只读：Q1 U=3,347 的上市日期覆盖与 W_h 候选权重（不下载、不改冻结文件）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
SB = Path("O:/data/qlib_cn/ext/cn_data/stock_basic.csv")
A = pd.read_csv(OUT.parent / "g2_universe_audit_gateA/universe_audit_by_stock.csv", dtype={"symbol": str})
A["code"] = A["symbol"].str.zfill(6)
B = set(str(x).zfill(6) for x in json.loads((OUT.parent / "c_ic/sample_manifest.json").read_text())["symbols"])
Ac = set(A.code)
U = sorted(Ac | B)
sb = pd.read_csv(SB, dtype=str)
sb["code"] = sb["symbol"].str.zfill(6)
sb = sb.drop_duplicates("code").set_index("code")

print("U", len(U), "stock_basic covered", len(set(U) & set(sb.index)),
      "missing", len(set(U) - set(sb.index)))
Bonly = sorted(B - Ac)
print("B-only", len(Bonly), "covered", len(set(Bonly) & set(sb.index)),
      "missing", len(set(Bonly) - set(sb.index)), "missing sample", list(set(Bonly) - set(sb.index))[:10])
print("A missing", len(Ac - set(sb.index)))

# sample 500 applicability using sb dates for all
s = pd.read_csv(OUT / "q1_download/sample_500.csv", dtype={"stock_code": str})


def years_for(code):
    if code not in sb.index:
        return None
    ld, dd = sb.at[code, "list_date"], sb.at[code, "delist_date"]
    return (ld if isinstance(ld, str) and ld else None, dd if isinstance(dd, str) and dd else None)


for mode in ["year_inclusive", "strict_after_yearend"]:
    ok = 0
    unknown = 0
    outside = []
    for r in s.itertuples():
        d = years_for(r.stock_code)
        y = int(r.fiscal_year)
        if d is None or not d[0]:
            unknown += 1
            continue
        ly = int(d[0][:4])
        dy = int(d[1][:4]) if d[1] else None
        if mode == "year_inclusive":
            good = (ly <= y) and (dy is None or dy >= y)
        else:
            good = (ly <= y) and (dy is None or d[1] > f"{y}-12-31")
        if good:
            ok += 1
        else:
            outside.append((r.stock_code, y, d[0], d[1]))
    print(mode, "applicable", ok, "outside", len(outside), "unknown", unknown)
    if outside:
        print("  outside sample", outside[:12])

# W_h candidate counts: U company-year universe by fiscal year; definitions
rows = []
for code in U:
    d = years_for(code)
    for y in range(2010, 2026):
        if d is None or not d[0]:
            rec = dict(code=code, fiscal_year=y, status_date="unknown")
            rows.append(rec)
            continue
        ld, dd = d
        ly = int(ld[:4])
        dy = int(dd[:4]) if dd else None
        status = "in_year_inclusive" if (ly <= y and (dy is None or dy >= y)) else "out"
        status_strict = "in" if (ly <= y and (dy is None or dd > f"{y}-12-31")) else "out"
        rows.append(dict(code=code, fiscal_year=y, listing_date=ld, delisting_date=dd,
                         in_year_inclusive=(status == "in_year_inclusive"),
                         in_strict=(status_strict == "in")))
x = pd.DataFrame(rows)
x["band"] = x.fiscal_year.map(lambda y: "2010-2013" if y <= 2013 else "2014-2017" if y <= 2017 else "2018-2021" if y <= 2021 else "2022-2025")
for col in ["in_year_inclusive", "in_strict"]:
    print("\n", col)
    print(x.groupby("band")[col].sum().to_string())
    print("total", int(x[col].sum()), "unknown", int((x.status_date == "unknown").sum()) if "status_date" in x else "n/a")
x.to_csv(OUT / "q1_frame_universe_3347_company_years.csv", index=False, encoding="utf-8-sig")
print("saved", len(x))
