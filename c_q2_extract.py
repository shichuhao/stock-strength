import pandas as pd

d = pd.read_csv("output/c_pit/q2_sim/q2_sim_results.csv")
pd.set_option("display.width", 250)

x = d[(d.scale == "big") & (d.p == 0.002) & (d.n == 500) & (d.design == "D1")]
print("DIAG")
print(x[["scenario", "rho", "realized_leak", "real_icc", "top10_share", "top2_share",
         "mH", "mL", "theta", "kappa"]].to_string(index=False))

print("\nT1 n=500 p=0.002 big")
t = d[(d.scale == "big") & (d.p == 0.002) & (d.n == 500)].copy()
t["pass"] = (t.pass_prob * 100).round(1)
t["pass_se"] = (t.pass_mcse * 100).round(1)
t["cov"] = (t.coverage * 100).round(1)
t["w"] = (t.width_med * 100).round(2)
t["bias_pp"] = (t.bias * 100).round(2)
t["est_pct"] = (t.est_mean * 100).round(2)
print(t[["scenario", "rho", "design", "est_pct", "bias_pp", "cov", "w", "pass", "pass_se"]]
      .sort_values(["scenario", "rho", "design"]).to_string(index=False))

print("\nT2 S2 rho .4 p .002 big all n")
u = d[(d.scale == "big") & (d.p == 0.002) & (d.scenario == "S2") & (d.rho == 0.4)].copy()
u["pass"] = (u.pass_prob * 100).round(1)
u["cov"] = (u.coverage * 100).round(1)
u["w"] = (u.width_med * 100).round(2)
print(u[["design", "n", "pass", "cov", "w"]].sort_values(["design", "n"]).to_string(index=False))

print("\nT3 small scale n=2000 p=.002 S2 rho=.4")
v = d[(d.scale == "small") & (d.p == 0.002) & (d.scenario == "S2") & (d.rho == 0.4) & (d.n == 2000)].copy()
v["pass"] = (v.pass_prob * 100).round(1)
v["cov"] = (v.coverage * 100).round(1)
v["w"] = (v.width_med * 100).round(2)
print(v[["design", "n", "pass", "cov", "w"]].to_string(index=False))

print("\nS0 n=1000/2000 D1 D3 big")
y = d[(d.scale == "big") & (d.p == 0.002) & (d.scenario == "S0") & (d.n.isin([1000, 2000]))].copy()
y["pass"] = (y.pass_prob * 100).round(1)
y["cov"] = (y.coverage * 100).round(1)
y["w"] = (y.width_med * 100).round(2)
print(y[["design", "n", "pass", "cov", "w"]].sort_values(["design", "n"]).to_string(index=False))

print("\nkw pdf & cost")
b = d[d.scale == "big"].iloc[0]
print("kw_pdf", b.kw_pdf, "cap_ok", b.kw_pdf_cap_ok, "gb", round(b.kw_pdf * 0.85 / 1024, 1),
      "dl_h", round(b.kw_pdf / 1.9 / 3600, 1), "scan_h", round(b.kw_pdf * 0.83 / 3600, 1))
for n in [500, 1000, 2000, 5000]:
    print(n, "gb", round(n * 0.85 / 1024, 2), "dl_min", round(n / 1.9 / 60, 1), "scan_min", round(n * 0.83 / 60, 1))

print("\npass>=0.90 first n (big, p=0.002)")
s3 = d[(d.scale == "big") & (d.p == 0.002)]
for (scen, rho, des), g in s3.groupby(["scenario", "rho", "design"]):
    g = g.sort_values("n")
    ok = g[g.pass_prob >= 0.90]
    print(scen, rho, des, int(ok.n.iloc[0]) if len(ok) else "none")
