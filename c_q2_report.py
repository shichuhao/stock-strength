"""Q2 模拟结果汇总：读 q2_sim_results.csv，输出关键表格（markdown/CSV）供报告使用。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

SIM = Path("output/c_pit/q2_sim")
d = pd.read_csv(SIM / "q2_sim_results.csv")

pd.set_option("display.width", 220)
pd.set_option("display.max_columns", 40)

print("rows", len(d), "| scales", d.scale.unique(), "| ns", sorted(d.n.unique()),
      "| scenarios", d.scenario.unique(), "| rhos", sorted(d.rho.unique()))

# 1) 关键词 PDF 硬约束
big = d[d.scale == "big"].iloc[0]
print("\nkw_pdf big:", big.kw_pdf, "cap_ok:", big.kw_pdf_cap_ok,
      "| small:", d[d.scale == "small"].iloc[0].kw_pdf)

# 2) 关键判据表：p=0.2%，S2（三个 rho），各 n，各设计
sub = d[(d.p == 0.002) & (d.scenario == "S2")].copy()
sub["pass"] = (sub.pass_prob * 100).round(1)
sub["mcse"] = (sub.pass_mcse * 100).round(1)
sub["cov"] = (sub.coverage * 100).round(1)
sub["bias_pp"] = (sub.bias * 100).round(2)
sub["w_pp"] = (sub.width_med * 100).round(2)
cols = ["scale", "rho", "n", "design", "pass", "mcse", "cov", "bias_pp", "w_pp"]
print("\n== p=0.2%, S2 ==")
print(sub[cols].sort_values(["scale", "n", "rho", "design"]).to_string(index=False))

# 3) p=0.2% 三场景对比（big scale）
sub2 = d[(d.p == 0.002) & (d.scale == "big")].copy()
sub2["pass"] = (sub2.pass_prob * 100).round(1)
sub2["cov"] = (sub2.coverage * 100).round(1)
sub2["bias_pp"] = (sub2.bias * 100).round(2)
sub2["w_pp"] = (sub2.width_med * 100).round(2)
print("\n== big scale, p=0.2%, all scenarios ==")
print(sub2[["scenario", "rho", "n", "design", "pass", "cov", "bias_pp", "w_pp"]]
      .sort_values(["scenario", "rho", "n", "design"]).to_string(index=False))

# 4) 达 90% 的 n（big scale, p=0.002, 各场景最差 rho）
print("\n== min n achieving pass_prob>=0.90 (big, p=0.002) ==")
sub3 = d[(d.scale == "big") & (d.p == 0.002)]
for (scen, rho, des), g in sub3.groupby(["scenario", "rho", "design"]):
    g = g.sort_values("n")
    ok = g[g.pass_prob >= 0.90]
    print(f"{scen:3s} rho={rho:<5} {des}: " + (f"n>={int(ok.n.iloc[0])}" if len(ok) else "none in grid"))

# 5) 覆盖率/宽度/variance ratio by scenario at n=500 (big)
print("\n== big scale, n=500, p=0.002: coverage & median width ==")
s500 = d[(d.scale == "big") & (d.n == 500) & (d.p == 0.002)].copy()
s500["cov"] = (s500.coverage * 100).round(1)
s500["w_pp"] = (s500.width_med * 100).round(2)
print(s500[["scenario", "rho", "design", "cov", "w_pp", "bias"]].to_string(index=False))

# 导出关键表
sub.to_csv(SIM / "table_s2_p02.csv", index=False, encoding="utf-8-sig")
sub2.to_csv(SIM / "table_all_p02.csv", index=False, encoding="utf-8-sig")
print("\nsaved table_s2_p02.csv / table_all_p02.csv")
