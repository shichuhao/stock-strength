"""修正 29 条版本链中的两条特殊记录并做独立审计。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
d = pd.read_csv(OUT / "p2_chains_29.csv", dtype={"stock_code": str, "source_art_code": str})

def patch(code, yr):
    return (d.stock_code == code) & (d.fiscal_year == yr)

# 000507 2019: 2023 追溯仅2021 -> not_affected
m = patch("000507", 2019)
d.loc[m, "record_status"] = "no_restatement_found"
d.loc[m, "evidence"] = "2023-04-27公告追溯调整仅涉及2021年度，不涉及2019"

# 000632 2015: 首披为 2016-04-23 摘要；“已取消”年报不能算首披；更新后年报同日2026-06-23值不变
m = patch("000632", 2015)
d = d[~m].copy()
new = pd.DataFrame([
    dict(stock_code="000632", fiscal_year=2015, version=1, effective_from="2016-04-23",
         value=12162099.00, source_art_code="AN201604220014496001",
         source_type="annual_report_summary", change_reason="首次披露（摘要；同日披露的年度报告已取消）",
         previous_value=None, evidence="摘要：归母12,162,099.00", status="first",
         record_status="no_restatement_found"),
    dict(stock_code="000632", fiscal_year=2015, version=2, effective_from="2016-06-23",
         value=12162099.00, source_art_code="AN201606220016164339",
         source_type="annual_report_updated", change_reason="更新后年报，数值未变",
         previous_value=12162099.00, evidence="更新后年报同值；补充公告仅管理层讨论",
         status="updated_no_change", record_status="no_restatement_found"),
])
d = pd.concat([d, new], ignore_index=True).sort_values(["stock_code", "fiscal_year", "version"])
d.to_csv(OUT / "p2_chains_29.csv", index=False, encoding="utf-8-sig")

print("记录数:", d.groupby(["stock_code", "fiscal_year"]).ngroups)
print("状态:", d.record_status.value_counts().to_dict())
print("异常状态:", d[d.record_status != "no_restatement_found"][["stock_code","fiscal_year"]].to_string(index=False))

# 独立审计
assert len(d[d.record_status == "unresolved"]) == 0
for code, g in d.groupby(["stock_code", "fiscal_year"]):
    g = g.sort_values("version")
    assert list(g.version) == list(range(1, len(g) + 1)), code
    if len(g) > 1:
        assert g.effective_from.is_monotonic_increasing, code
print("审计通过：版本连续、日期递增、0 unresolved")
print(d.groupby(["stock_code","fiscal_year"]).size().value_counts().to_dict())
