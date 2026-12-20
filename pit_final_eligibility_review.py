"""最终资格审查（只读）：38 条逐条输出资格建议与拒绝原因。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
ch = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
ch2 = pd.read_csv(OUT / "version_chain_2cases.csv", dtype={"stock_code": str})
ev = pd.read_csv(OUT / "pit_rule_eval_36.csv", dtype={"stock_code": str})

recs = []
elig = base[base.dim_eligibility == "eligible"]
two = [("000752", 2017), ("600753", 2023)]


def get_chain(code, yr):
    g = ch[(ch.stock_code == code) & (ch.fiscal_year == yr)]
    return g if len(g) else ch2[(ch2.stock_code == code) & (ch2.fiscal_year == yr)]


def get_eval(code, yr):
    g = ev[(ev.stock_code == code) & (ev.fiscal_year == yr)]
    return g.iloc[0] if len(g) else None


for r in elig.itertuples(index=False):
    recs.append(dict(stock_code=r.stock_code, fiscal_year=int(r.fiscal_year),
                     cohort="core36"))
for c, y in two:
    recs.append(dict(stock_code=c, fiscal_year=y, cohort="restatement_sample2"))

rows = []
for x in recs:
    code, yr = x["stock_code"], x["fiscal_year"]
    g = get_chain(code, yr).sort_values("version")
    e = get_eval(code, yr)
    n_ver = len(g)
    first = g.iloc[0]
    last = g.iloc[-1]
    base_row = base[(base.stock_code == code) & (base.fiscal_year == yr)].iloc[0]
    has_timestamp = bool(str(first.effective_from)[:10] >= "2000-01-01"
                         and first.source_art_code)
    has_original_evidence = bool(e is not None and bool(e.D4))
    c1_stat = bool(e is not None and getattr(e, "c1_v2_status", "") == "C1_STATISTICAL_PASS")
    restated = bool(n_ver > 1 or str(getattr(base_row, "dim_f10_relation", "")) ==
                    "restatement_confirmed")
    if x["cohort"] == "restatement_sample2":
        rec_status = "ELIGIBLE_AS_VERSION_CHAIN_SAMPLE"
        reason = ("已确认重述记录，版本链完整；仅作版本链验证样本，不自动混入普通合格样本")
    elif has_timestamp and has_original_evidence and c1_stat:
        rec_status = "ELIGIBLE_FOR_PIT_BACKTEST_PENDING_APPROVAL"
        reason = ("D1-D4/C2 通过、C1 为 STATISTICAL 级；版本时间戳与原文证据完备；"
                  "pit_eligible 字段待单独授权")
    else:
        rec_status = "NOT_ELIGIBLE"
        miss = [k for k, v in dict(timestamp=has_timestamp, evidence=has_original_evidence,
                                   c1=c1_stat).items() if not v]
        reason = "missing:" + ",".join(miss)
    rows.append(dict(stock_code=code, fiscal_year=yr, cohort=x["cohort"],
                     n_versions=n_ver,
                     first_effective_from=str(first.effective_from)[:10],
                     first_artifact=first.source_art_code,
                     latest_value=float(last.value),
                     baseline_L3=float(base_row.L3_final_value),
                     has_version_timestamp=has_timestamp,
                     has_original_evidence=has_original_evidence,
                     c1_status=(getattr(e, "c1_v2_status", "") if e is not None else ""),
                     c1_level=("STATISTICAL" if c1_stat else "NONE"),
                     restated=restated,
                     rule_verdict=(getattr(e, "verdict", "") if e is not None else ""),
                     recommendation=rec_status,
                     reason=reason,
                     pit_eligible_field=int(base_row.pit_eligible)))

df = pd.DataFrame(rows)
df.to_csv(OUT / "pit_final_eligibility_review.csv", index=False, encoding="utf-8-sig")
print(df.groupby(["cohort", "recommendation"]).size().to_string())
print()
print(df[["stock_code", "fiscal_year", "cohort", "n_versions", "has_version_timestamp",
          "has_original_evidence", "c1_level", "recommendation"]].to_string(index=False))
print("\npit_eligible 字段:", df.pit_eligible_field.sum())
