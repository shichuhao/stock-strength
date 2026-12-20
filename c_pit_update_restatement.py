"""更新统一基线：000752 2017 / 600753 2023 -> 已确认重述。

保留旧值（git 历史 + 变更记录），不覆盖历史文件。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
EV = {
    ("000752", 2017): ("verified_原文_已确认重述", "restatement_confirmed", "conditional",
                       "2025-04-25更正公告：归母9,523,725.85→7,678,104.92(-1,845,620.93)；"
                       "F10为重述值，沿用原公告日"),
    ("600753", 2023): ("verified_原文_已确认重述", "restatement_confirmed", "conditional",
                       "2026-04-11更正公告：归母-51,495,343.33→-51,359,348.50(+135,994.83)；"
                       "F10为重述值，沿用原公告日"),
}
files = [
    (OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", "stock_code", "fiscal_year"),
    (OUT / "c_pit_evidence_status_55.csv", "stock", "year"),
]
for path, col_code, col_year in files:
    d = pd.read_csv(path, dtype={col_code: str})
    status_col = "L2_status" if "L2_status" in d.columns else "status"
    rel_col = "dim_f10_relation" if "dim_f10_relation" in d.columns else None
    elig_col = "dim_eligibility" if "dim_eligibility" in d.columns else None
    ev_col = "L2_evidence" if "L2_evidence" in d.columns else "evidence"
    for i, r in enumerate(d.itertuples(index=False)):
        k = (getattr(r, col_code), int(getattr(r, col_year)))
        if k not in EV:
            continue
        st, rel, elig, note = EV[k]
        d.at[i, status_col] = st
        if rel_col:
            d.at[i, rel_col] = rel
        if elig_col:
            d.at[i, elig_col] = elig
        d.at[i, ev_col] = note
    d.to_csv(path, index=False, encoding="utf-8-sig")
    print("updated", path.name)

# 状态计数
b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
print("\n状态:", b.L2_status.value_counts().to_dict())
print("f10:", b.dim_f10_relation.value_counts().to_dict())
print("eligibility:", b.dim_eligibility.value_counts().to_dict())
print("pit_eligible:", int(b.pit_eligible.sum()))
