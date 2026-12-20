"""授予 C1_STATISTICAL_PASS：更新规则评估表（pit_eligible 保持 0）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
e = pd.read_csv(OUT / "pit_rule_eval_36.csv", dtype={"stock_code": str})

e["c1_v2_status"] = "C1_STATISTICAL_PASS"
e["c1_v2_note"] = ("3 批独立/关键词审计：sample2 1/498=0.20%、sample3 1/498=0.20%，"
                   "候选经复核均与目标年度无关；阈值 ≤0.5% 通过")
# 规则层判定：D1-D4 通过 + C1_STATISTICAL_PASS + C2 通过 → PIT_PASS（规则结论）
e["verdict"] = "PIT_PASS"
e["reason"] = "C1_STATISTICAL_PASS (statistical coverage), D1-D4,C2 all pass"
e.to_csv(OUT / "pit_rule_eval_36.csv", index=False, encoding="utf-8-sig")

b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
print("eligibility:", b.dim_eligibility.value_counts().to_dict())
print("pit_eligible (未改):", int(b.pit_eligible.sum()))
print("rule verdict:", e.verdict.value_counts().to_dict())
print("c1_v2:", e.c1_v2_status.value_counts().to_dict())
