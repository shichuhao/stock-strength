"""合并 36 条 eligible 版本链并做独立一致性审计。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"

pilot = pd.read_csv(OUT / "version_chain_pilot6.csv", dtype={"stock_code": str})
pilot["record_status"] = pilot["status"].fillna("no_restatement_found")
pilot["status"] = "first"
p2 = pd.read_csv(OUT / "p2_chains_29.csv", dtype={"stock_code": str})
# 000752 2016 单独：首披一条
iso = pd.DataFrame([dict(
    stock_code="000752", fiscal_year=2016, version=1, effective_from="2017-04-21",
    value=7974252.92, source_art_code="AN201704200517346460",
    source_type="annual_report", change_reason="首次披露", previous_value=None,
    evidence="16条更正链均未提及2016；2016年报归母7,974,252.92",
    status="first", record_status="no_restatement_found")])

for d in (pilot, p2, iso):
    for c in ("source_art_code", "status"):
        if c not in d:
            d[c] = ""
cols = ["stock_code", "fiscal_year", "version", "effective_from", "value",
        "source_art_code", "source_type", "change_reason", "previous_value",
        "evidence", "status", "record_status"]
allc = pd.concat([pilot[cols], p2[cols], iso[cols]], ignore_index=True)
allc["stock_code"] = allc.stock_code.astype(str).str.zfill(6)
allc = allc.sort_values(["stock_code", "fiscal_year", "version"]).reset_index(drop=True)
allc.to_csv(OUT / "p2_chains_36.csv", index=False, encoding="utf-8-sig")

# ---- 独立审计 ----
b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
el = b[b.dim_eligibility == "eligible"]
recs = allc.groupby(["stock_code", "fiscal_year"]).ngroups
assert recs == 36 and set(zip(allc.stock_code, allc.fiscal_year)) == set(zip(el.stock_code, el.fiscal_year))
assert allc.stock_code.str.match(r"^\d{6}$").all()

for (code, yr), g in allc.groupby(["stock_code", "fiscal_year"]):
    g = g.sort_values("version")
    assert list(g.version) == list(range(1, len(g) + 1)), (code, yr)
    assert g.effective_from.is_monotonic_increasing, (code, yr)
    for r in g.itertuples(index=False):
        if not r.source_art_code:
            raise AssertionError(f"missing art_code {code} {yr} v{r.version}")
        lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
        assert r.source_art_code in {x["art_code"] for x in lst}, (code, r.source_art_code)

# 与基线最终值一致性：编号最高版本的 value == L3_final_value
for r in el.itertuples(index=False):
    g = allc[(allc.stock_code == r.stock_code) & (allc.fiscal_year == r.fiscal_year)].sort_values("version")
    last = g.iloc[-1]
    assert abs(float(last.value) - float(r.L3_final_value)) < 1, (r.stock_code, r.fiscal_year)

print("审计通过：36 条 / 6位代码 / art_code 存在 / 版本连续 / 日期递增 / 末版值=基线")
print("总行数:", len(allc), "| 状态:", allc.record_status.value_counts().to_dict())
print("多版本记录:", int((allc.groupby(['stock_code','fiscal_year']).size() > 1).sum()))
print("pit_eligible:", int(b.pit_eligible.sum()), "| eligibility:", b.dim_eligibility.value_counts().to_dict())
# 确认资格未变
assert sorted(b.dim_eligibility.value_counts().to_dict().items()) == [('conditional', 105), ('eligible', 36), ('excluded', 52)]
