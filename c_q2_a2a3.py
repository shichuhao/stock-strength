"""A2/A3 实现检查（只读、纯计算，小 reps 冒烟）。

A2：D1 公司整群 Bootstrap + Haldane add-half，百分位 CI。
A3：D1 公司整群 Bootstrap-t（studentized），百分位 t 区间。

严格复用 c_q2_sim_v12 的：总体校准、场景索引、抽样种子 (si,ci,0,ni)、
chunk 划分与随机抽取顺序，保证与 A1a/A1b/A4 可配对。
Bootstrap 种子单独派生：(si,ci,10,ni) / (si,ci,11,ni)。
"""
from __future__ import annotations

import argparse
import importlib.util
import time

import numpy as np

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

Z = 1.959963984540054


def sample_d1_clusters(setup, pc, n, reps, rng):
    """复刻 run_d1 的抽样随机流；返回每重复的 (m_i, y_i) 非零簇数组。"""
    flat, cdf, cor = setup["flat"], setup["cdf"], setup["comp_of_rec"]
    N = setup["N"]
    out = []
    chunk = max(50, min(500, 2_000_000 // n))
    for s in range(0, reps, chunk):
        c = min(chunk, reps - s)
        U = rng.random((c, n))
        idx = np.searchsorted(cdf, U)
        comp = cor[idx]
        leaks = rng.random((c, n)) < pc[comp]
        for j in range(c):
            mj = np.bincount(comp[j], minlength=N)
            yj = np.bincount(comp[j], weights=leaks[j], minlength=N)
            nz = mj > 0
            out.append((mj[nz].astype(np.float32), yj[nz].astype(np.float32)))
    return out


def _bootstrap_stats(clusters, B, rng):
    """返回 (kk, nn, ph)，向量化分块；严格公司整群重抽，无近似。"""
    L = len(clusters)
    Cmax = max(len(x[0]) for x in clusters)
    chunk = max(1, min(32, 20_000_000 // (B * Cmax)))
    kk_all = np.empty((L, B), dtype=np.float32)
    nn_all = np.empty((L, B), dtype=np.float32)
    ph = np.empty(L)
    for s in range(0, L, chunk):
        cc = min(chunk, L - s)
        mp = np.zeros((cc, Cmax), dtype=np.float32)
        yp = np.zeros((cc, Cmax), dtype=np.float32)
        for j in range(cc):
            mj, yj = clusters[s + j]
            mp[j, :len(mj)] = mj
            yp[j, :len(yj)] = yj
        idx = rng.integers(0, Cmax, size=(cc, B, Cmax), dtype=np.int16)
        # 无效簇（padding）权重置 0：用 mask 而非修改索引，保证每个整群样本来自真实公司
        valid = idx < np.array([len(x[0]) for x in clusters[s:s + cc]], dtype=np.int16)[:, None, None]
        mg = np.take_along_axis(mp[:, None, :], idx, axis=2)
        yg = np.take_along_axis(yp[:, None, :], idx, axis=2)
        nn = (mg * valid).sum(2)
        kk = (yg * valid).sum(2)
        kk_all[s:s + cc] = kk
        nn_all[s:s + cc] = nn
        ph[s:s + cc] = yp.sum(1) / mp.sum(1)
    return kk_all, nn_all, ph


def a2_intervals(clusters, reps, B, rng):
    kk, nn, ph = _bootstrap_stats(clusters, B, rng)
    ps = (kk + 0.5) / (nn + 1.0)
    return np.percentile(ps, 2.5, axis=1), np.percentile(ps, 97.5, axis=1)


def a3_intervals(clusters, reps, B, rng):
    kk, nn, ph = _bootstrap_stats(clusters, B, rng)
    ps = kk / nn
    lo = np.empty(reps)
    hi = np.empty(reps)
    degenerate = 0
    for j in range(reps):
        se = ps[j].std(ddof=1)
        if se <= 0:
            degenerate += 1
            lo[j] = hi[j] = ph[j]
            continue
        tstar = (ps[j] - ph[j]) / se
        qlo, qhi = np.percentile(tstar, [2.5, 97.5])
        lo[j] = ph[j] - qhi * se
        hi[j] = ph[j] - qlo * se
    return lo, hi, degenerate


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=100)
    ap.add_argument("--B", type=int, default=1000)
    ap.add_argument("--si", type=int, default=0)
    ap.add_argument("--ci", type=int, default=12)
    ap.add_argument("--n", type=int, default=2000)
    args = ap.parse_args()

    emp = m.load_emp_counts()
    N = [2606, 250][args.si]
    setup = m.setup_scale(N, emp, seed=50000 + args.si)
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
    scen, q, rho, p, gamma = cells[args.ci]
    pc, diag, ok = m.calibrate(setup["M_c"], p, q, rho, gamma, seed=70000 + args.si * 100 + args.ci)
    print("cell", args.si, args.ci, scen, rho, p, gamma, "calib", ok, "clusters", N, flush=True)

    ni = [500, 1000, 2000, 5000].index(args.n)
    rng = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(args.si, args.ci, 0, ni)))
    t0 = time.time()
    clusters = sample_d1_clusters(setup, pc, args.n, args.reps, rng)
    t_sample = time.time() - t0
    print("sample", round(t_sample, 2), "s | mean C", round(float(np.mean([len(x[0]) for x in clusters])), 1), flush=True)

    rng2 = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(args.si, args.ci, 10, ni)))
    t0 = time.time()
    lo2, hi2 = a2_intervals(clusters, args.reps, args.B, rng2)
    t_a2 = time.time() - t0
    rng3 = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(args.si, args.ci, 11, ni)))
    t0 = time.time()
    lo3, hi3, deg = a3_intervals(clusters, args.reps, args.B, rng3)
    t_a3 = time.time() - t0
    print("A2", round(t_a2, 2), "s | A3", round(t_a3, 2), "s | degenerate", deg, flush=True)
    print("A2 mean width", round(float(np.mean(hi2 - lo2)), 6), "| A3 mean width", round(float(np.mean(hi3 - lo3)), 6), flush=True)


if __name__ == "__main__":
    main()
