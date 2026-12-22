"""A2/A3 精确整群 Bootstrap 全量执行（仅 D1；复用 v1.2 配对抽样流）。

- 复用 c_q2_sim_v12 的总体校准、场景索引、D1 抽样种子 (si,ci,0,ni) 与 chunk 划分；
- A2 bootstrap 种子 (si,ci,10,ni)；A3 bootstrap 种子 (si,ci,11,ni)；
- R=4,000、B=1,000；精确按公司整群重抽（不做固定分母近似）；
- 输出 output/c_pit/q2_sim_v12/a2a3_results.csv（断点续跑）。
"""
from __future__ import annotations

import argparse
import importlib.util
import time
import traceback
from pathlib import Path

import numpy as np
import pandas as pd

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
spec2 = importlib.util.spec_from_file_location("aa", "c_q2_a2a3.py")
aa = importlib.util.module_from_spec(spec2)
spec2.loader.exec_module(aa)

OUT = Path("output/c_pit/q2_sim_v12")
RES = OUT / "a2a3_results.csv"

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
NS = [500, 1000, 2000, 5000]
SCALES = [("big", 2606), ("small", 250)]


def metrics(est, lo, hi, p, reps):
    cov = np.mean((lo <= p) & (p <= hi))
    pp = np.mean(hi <= 0.01)
    return dict(est_mean=float(est.mean()), bias=float(est.mean() - p), est_sd=float(est.std(ddof=1)),
                coverage=float(cov), cov_mcse=float(np.sqrt(cov * (1 - cov) / reps)),
                width_med=float(np.median(hi - lo)), width_mean=float(np.mean(hi - lo)),
                pass_prob=float(pp), pass_mcse=float(np.sqrt(pp * (1 - pp) / reps)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scale", choices=["big", "small"], required=True)
    ap.add_argument("--start", type=int, default=0)
    ap.add_argument("--end", type=int, default=999)
    ap.add_argument("--n-index", type=int, default=-1)
    ap.add_argument("--out", type=str, default=str(RES))
    ap.add_argument("--reps", type=int, default=4000)
    ap.add_argument("--B", type=int, default=1000)
    args = ap.parse_args()

    out_path = Path(args.out)
    have = pd.read_csv(out_path) if out_path.exists() else pd.DataFrame()
    done = set()
    if len(have):
        for r in have.itertuples():
            done.add((r.scale, r.method, r.scenario, r.rho, r.p, r.gamma, int(r.n)))

    emp = m.load_emp_counts()
    rows = []
    for si, (sname, N) in enumerate(SCALES):
        if sname != args.scale:
            continue
        setup = m.setup_scale(N, emp, seed=50000 + si)
        for ci, (scen, q, rho, p, gamma) in enumerate(cells):
            if ci < args.start or ci >= args.end:
                continue
            for ni, n in enumerate(NS):
                if args.n_index >= 0 and ni != args.n_index:
                    continue
                if (sname, "A2", scen, rho, p, gamma, n) in done:
                    continue
                t0 = time.time()
                try:
                    pc, diag, ok = m.calibrate(setup["M_c"], p, q, rho, gamma, seed=70000 + si * 100 + ci)
                    if not ok:
                        continue
                    rng = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(si, ci, 0, ni)))
                    clusters = aa.sample_d1_clusters(setup, pc, n, args.reps, rng)
                    est = np.array([y.sum() / mm.sum() for mm, y in clusters])
                    # A2
                    rng2 = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(si, ci, 10, ni)))
                    lo, hi = aa.a2_intervals(clusters, args.reps, args.B, rng2)
                    r2 = metrics(est, lo, hi, p, args.reps)
                    rows.append(dict(scale=sname, method="A2", scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                     n=n, design="D1", reps=args.reps, B=args.B, **r2,
                                     **{k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in diag.items()}))
                    # A3
                    rng3 = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(si, ci, 11, ni)))
                    lo3, hi3, deg = aa.a3_intervals(clusters, args.reps, args.B, rng3)
                    r3 = metrics(est, lo3, hi3, p, args.reps)
                    r3["degenerate_rate"] = deg / args.reps
                    rows.append(dict(scale=sname, method="A3", scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                     n=n, design="D1", reps=args.reps, B=args.B, **r3,
                                     **{k: (float(v) if isinstance(v, (int, float, np.floating)) else v) for k, v in diag.items()}))
                except Exception:
                    print("ERR", sname, ci, scen, rho, p, gamma, n, flush=True)
                    traceback.print_exc()
                print(sname, ci, scen, rho, p, gamma, n, round(time.time() - t0, 1), "s", flush=True)
                if rows:
                    out = pd.concat([have, pd.DataFrame(rows)], ignore_index=True)
                    out.to_csv(out_path, index=False, encoding="utf-8-sig")
                    have = out
                    rows = []
        print("scale done", sname, flush=True)
    print("total", len(have))


if __name__ == "__main__":
    main()
