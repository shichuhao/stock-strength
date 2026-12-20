"""执行最终资格：core36 pit_eligible=1 + C1 统计级元数据（只改 core36）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
before_elig = b.dim_eligibility.value_counts().to_dict()

b["pit_eligible"] = b["pit_eligible"].astype(int)

# 元数据列
for c in ("c1_level", "c1_method", "c1_exhaustive", "sample_role"):
    if c not in b.columns:
        b[c] = ""

core = b.dim_eligibility == "eligible"
b.loc[core, "pit_eligible"] = 1
b.loc[core, "c1_level"] = "STATISTICAL"
b.loc[core, "c1_method"] = "835_keyword_full_audit + independent_nonkeyword_sampling"
b.loc[core, "c1_exhaustive"] = "false"
b.loc[core, "sample_role"] = "core36_pit"

two = ((b.stock_code == "000752") & (b.fiscal_year == 2017)) | \
      ((b.stock_code == "600753") & (b.fiscal_year == 2023))
b.loc[two, "pit_eligible"] = 0
b.loc[two, "sample_role"] = "version_chain_sample"
b.loc[two, "c1_level"] = "STATISTICAL"
b.loc[two, "c1_method"] = "835_keyword_full_audit + independent_nonkeyword_sampling"
b.loc[two, "c1_exhaustive"] = "false"

b.to_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", index=False, encoding="utf-8-sig")

# 审查表同步
r = pd.read_csv(OUT / "pit_final_eligibility_review.csv", dtype={"stock_code": str})
r["pit_eligible_field"] = [1 if c == "core36" else 0 for c in r.cohort]
r["c1_level"] = "STATISTICAL"
r["c1_exhaustive"] = "false"
r.to_csv(OUT / "pit_final_eligibility_review.csv", index=False, encoding="utf-8-sig")

# ---- 断言 ----
b2 = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
core2 = b2[b2.sample_role == "core36_pit"]
two2 = b2[b2.sample_role == "version_chain_sample"]
assert len(core2) == 36 and (core2.pit_eligible == 1).all()
assert int((b2.pit_eligible == 1).sum()) == 36
assert len(two2) == 2 and (two2.pit_eligible == 0).all()
assert b2.dim_eligibility.value_counts().to_dict() == before_elig == {"conditional": 105, "excluded": 52, "eligible": 36}
assert (core2.c1_level == "STATISTICAL").all() and (core2.c1_exhaustive.astype(str).str.lower() == "false").all()
assert (b2.c1_exhaustive.astype(str).str.lower() != "true").all()
assert (core2.c1_method == "835_keyword_full_audit + independent_nonkeyword_sampling").all()

summary = {
    "pit_eligible_1": int((b2.pit_eligible == 1).sum()),
    "core36": len(core2), "version_chain_sample": len(two2),
    "eligibility": b2.dim_eligibility.value_counts().to_dict(),
    "c1_level_core": "STATISTICAL", "c1_exhaustive": False,
    "two_sample_pit_eligible": int(two2.pit_eligible.sum()),
}
(OUT / "pit_final_grant_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                                    encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
