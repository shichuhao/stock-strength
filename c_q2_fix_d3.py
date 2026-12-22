"""重算 D3（修正 add-half 为聚合层），支持断点续跑；结果写 d3_fixed.csv。"""
import argparse
import importlib.util
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

OUT = Path("output/c_pit/q2_sim_v12")
D3FILE = OUT / "d3_fixed.csv"

cells = []
for p in [0.0, 0.002, 0.005, 0.01]:
    cells.append(("S0", 0.0, 0.0, p, 0.0))
for p in [0.002, 0.005, 0.01]:
    cells.append(("S1", 0.10, 0.10, p, 0.0))
for rho in [0.25, 0.325, 0.40]:
    for p in [0.002, 0.005, 0.01]:
        if abs(rho - 0.25) < 1e-9 and abs(p - 0.01) < 1e-9:
            continue
        cells.append(("S2", 0.02, rho, p, 0.0))
for g in (-0.5, 0.5):
    cells.append(("S1", 0.10, 0.10, 0.002, g))
    cells.append(("S2", 0.02, 0.40, 0.002, g))
ns = [500, 1000, 2000, 5000]
scales = [("big", 2606), ("small", 250)]

ap = argparse.ArgumentParser()
ap.add_argument("--scale", choices=["big", "small"], required=True)
ap.add_argument("--start", type=int, default=0)
args = ap.parse_args()

have = pd.read_csv(D3FILE) if D3FILE.exists() else pd.DataFrame()
done = set()
if len(have):
    for r in have.itertuples():
        done.add((r.scale, r.scenario, r.rho, r.p, r.gamma, int(r.n)))

rows = []
emp = m.load_emp_counts()
for si, (sname, N) in enumerate(scales):
    if sname != args.scale:
        continue
    setup = m.setup_scale(N, emp, seed=50000 + si)
    for ci, (scen, q, rho, p, gamma) in enumerate(cells):
        if ci < args.start:
            continue
        for ni, n in enumerate(ns):
            if (sname, scen, rho, p, gamma, n) in done:
                continue
            try:
                pc, diag, ok = m.calibrate(setup["M_c"], p, q, rho, gamma, seed=70000 + si * 100 + ci)
                if not ok:
                    continue
                rng = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(si, ci, 2, ni)))
                res = m.run_d3(setup, pc, p, n, 4000, rng)
                rows.append(dict(scale=sname, scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                 n=n, design="D3", method="D3_boot", reps=4000, B=1000, **res,
                                 **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in diag.items()}))
            except Exception:
                print("ERR", sname, scen, rho, p, gamma, n, flush=True)
                traceback.print_exc()
        if rows:
            out = pd.concat([have, pd.DataFrame(rows)], ignore_index=True)
            out.to_csv(D3FILE, index=False, encoding="utf-8-sig")
            have = out
            rows = []
        print(sname, ci, scen, rho, p, gamma, "done", flush=True)
print("total", len(have))
