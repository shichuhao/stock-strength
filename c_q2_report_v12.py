"""汇总 v1.2 第二轮 Q2 模拟结果。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

SIM = Path("output/c_pit/q2_sim_v12")
d = pd.read_csv(SIM / "results_fixed.csv")
pd.set_option("display.width", 260)
pd.set_option("display.max_columns", 60)
pd.set_option("display.max_rows", 400)
print("rows", len(d))

print("\n== calibration (unique cells, big) ==")
cal = d[d.method != "CALIB_FAIL"].drop_duplicates(["scale", "scenario", "rho", "p", "gamma"])
cols = ["scale", "scenario", "rho", "p", "gamma", "icc_pot", "icc_ann", "p_ann", "p_comp",
        "share", "spearman", "pearson"]
print(cal[cols].round(4).to_string(index=False))
print("\nCALIB_FAIL cells:", len(d[d.method == "CALIB_FAIL"]))
if len(d[d.method == "CALIB_FAIL"]):
    print(d[d.method == "CALIB_FAIL"][["scale", "scenario", "rho", "p", "gamma", "icc_pot", "share"]].round(4).to_string(index=False))

# gate table: p=0.2%, S2, big
for scale in ["big", "small"]:
    sub = d[(d.scale == scale) & (d.p == 0.002) & (d.scenario == "S2")].copy()
    sub = sub[sub.method.isin(["W0", "A1a", "A1b", "A4", "A2_boot", "D3_boot"])]
    sub["cov"] = (sub.coverage * 100).round(1)
    sub["pass"] = (sub.pass_prob * 100).round(1)
    sub["pass_se"] = (sub.pass_mcse * 100).round(2)
    sub["bias_pp"] = (sub.bias * 100).round(2)
    sub["w_pp"] = (sub.width_med * 100).round(2)
    print(f"\n== {scale} scale, p=0.2%, S2 ==")
    print(sub[["rho", "n", "design", "method", "cov", "pass", "pass_se", "bias_pp", "w_pp", "zero_event_rate"]]
          .sort_values(["rho", "n", "method"]).to_string(index=False))

# D1 all scenarios at n=500 & n=2000, big, p=0.2%
for n in [500, 2000]:
    sub = d[(d.scale == "big") & (d.p == 0.002) & (d.n == n) & (d.design == "D1")].copy()
    sub["cov"] = (sub.coverage * 100).round(1)
    sub["pass"] = (sub.pass_prob * 100).round(1)
    sub["w"] = (sub.width_med * 100).round(2)
    print(f"\n== big D1 n={n} p=0.2% ==")
    print(sub[["scenario", "rho", "gamma", "method", "cov", "pass", "w"]].sort_values(["scenario", "rho", "method"]).to_string(index=False))

# gate pass summary: all S2 rho cells, coverage>=95 & pass>=90 & |bias|<=0.0005
print("\n== gate scan (coverage>=95%, pass>=90%, |bias|<=0.05pp) ==")
g = d[(d.p == 0.002) & (d.scenario == "S2")].copy()
g["gate"] = (g.coverage >= 0.95) & (g.pass_prob >= 0.90) & (g.bias.abs() <= 0.0005)
for (scale, method, n), gg in g.groupby(["scale", "method", "n"]):
    if len(gg) >= 3 and gg.gate.all():
        print("PASS-ALL-S2:", scale, method, n, "min cov", round(gg.coverage.min(), 3))

# gamma diagnostics
print("\n== gamma sensitivity (big, p=0.2%) ==")
gm = cal[(cal.scale == "big") & (cal.p == 0.002) & (cal.gamma != 0)]
print(gm[["scenario", "rho", "gamma", "icc_pot", "p_ann", "p_comp", "share", "spearman", "pearson"]].round(4).to_string(index=False))

# save gate tables
d.to_csv(SIM / "results_with_gate.csv", index=False, encoding="utf-8-sig")
