"""Q2 纯模拟：C1 抽样在数千家公司规模下的可信度评估（G0 已通过；仅纯模拟）。

设计依据：research/C_RECON_PREREGISTRATION_V1_1.md §4 + C_RECON_G0_FREEZE_AND_Q2_AUTH.md
- 场景：S0 均匀（ICC=0）；S1 10% 公司贡献 80% 漏网、ICC=0.10；S2 2% 公司贡献 80% 漏网、ICC∈{0.25,0.325,0.40}
- 设计：D1 公告级；D2 公司级（n_comp 家 × 10 条）；D3 分层公告级（年段×公告量分位）
- R=2,000 次重复；D2/D3 Bootstrap B=1,000；种子 SeedSequence(20270101)
- 规模：R=41,696 公司-年（2,606 家 × 16 年）与 R=4,000（250 家 × 16 年）

只读既有 193 条记录的公告量分布；不下载、不改任何数据/资格字段。
输出：output/c_pit/q2_sim/q2_sim_results.csv
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
SIM = OUT / "q2_sim"
SIM.mkdir(parents=True, exist_ok=True)
CACHE = OUT / "cache"

Z = 1.959963984540054
KWFRAC = 835 / 15699  # 关键词公告占比（已测）


def load_emp_counts() -> np.ndarray:
    """193 条记录的'首次披露日之后公告数'（记录级公告量分布参数）。"""
    b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
    b["stock_code"] = b["stock_code"].str.zfill(6)
    ann = {}
    for f in CACHE.glob("ann_*.json"):
        ann[f.stem.replace("ann_", "")] = json.loads(f.read_text(encoding="utf-8"))
    art = {x["art_code"]: x["notice_date"][:10] for lst in ann.values() for x in lst}
    b["d0"] = b.source_document.map(art.get)
    cnt = []
    for r in b.itertuples():
        lst = ann[r.stock_code]
        cnt.append(sum(1 for x in lst if x["notice_date"][:10] > r.d0))
    return np.array(cnt, dtype=np.int64)


def wilson(k: np.ndarray, n: int):
    p = k / n
    z2 = Z * Z
    den = 1 + z2 / n
    center = (p + z2 / (2 * n)) / den
    half = Z / den * np.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return np.clip(center - half, 0, 1), np.clip(center + half, 0, 1)


def gen_pc(rng, reps: int, N: int, p: float, scenario: str, rho: float):
    """生成 (reps, N) 的公司级漏网概率 p_c，并返回诊计参数。"""
    if p <= 0:
        return np.zeros((reps, N), dtype=np.float32), dict(kappa=None, mH=0.0, mL=0.0, theta=0.0)
    if scenario == "S0":
        return np.full((reps, N), p, dtype=np.float32), dict(kappa=None, mH=p, mL=p, theta=0.0)
    q = 0.10 if scenario == "S1" else 0.02
    mH, mL = 0.8 * p / q, 0.2 * p / (1 - q)
    varB = q * (mH - p) ** 2 + (1 - q) * (mL - p) ** 2
    evar = q * mH * (1 - mH) + (1 - q) * mL * (1 - mL)
    target = rho * p * (1 - p)
    theta = max(0.0, (target - varB) / evar) if evar > 0 else 0.0
    if theta <= 0:
        g = rng.random((reps, N)) < q
        pc = np.where(g, mH, mL).astype(np.float32)
        return pc, dict(kappa=None, mH=mH, mL=mL, theta=0.0)
    kappa = (1 - theta) / theta
    g = rng.random((reps, N)) < q
    a = np.where(g, mH * kappa, mL * kappa)
    b_ = np.where(g, (1 - mH) * kappa, (1 - mL) * kappa)
    pc = rng.beta(a, b_).astype(np.float32)
    return pc, dict(kappa=kappa, mH=mH, mL=mL, theta=theta)


def cell_diag(pc, M_c, p, scenario, rho, rng):
    N = pc.shape[1]
    idx = rng.choice(N, size=min(500, N), replace=False)
    w = M_c[idx].astype(float)
    leak = pc[:, idx] * w[None, :]
    tot = leak.sum(1)
    share10 = np.array([(leak[i, np.argsort(-leak[i])[: max(1, int(0.10 * len(idx)))]].sum() / tot[i])
                        if tot[i] > 0 else np.nan for i in range(len(tot))])
    share2 = np.array([(leak[i, np.argsort(-leak[i])[: max(1, int(0.02 * len(idx)))]].sum() / tot[i])
                       if tot[i] > 0 else np.nan for i in range(len(tot))])
    real_icc = (pc.var(1) / max(1e-12, p * (1 - p))).mean() if p > 0 else 0.0
    return dict(realized_leak=float(np.mean((pc @ M_c) / M_c.sum())), real_icc=float(real_icc),
                top10_share=float(np.nanmean(share10)), top2_share=float(np.nanmean(share2)))


def metrics(est, lo, hi, p, reps):
    cov = np.mean((lo <= p) & (p <= hi))
    pp = np.mean(hi <= 0.01)
    return dict(est_mean=float(est.mean()), bias=float(est.mean() - p), est_sd=float(est.std(ddof=1)),
                coverage=float(cov), coverage_mcse=float(np.sqrt(cov * (1 - cov) / reps)),
                width_med=float(np.median(hi - lo)), width_mean=float(np.mean(hi - lo)),
                pass_prob=float(pp), pass_mcse=float(np.sqrt(pp * (1 - pp) / reps)),
                fail_prob=float(1 - pp))


def run_d1(pc, cdf, comp_of_rec, p, n, reps, rng):
    est = np.empty(reps)
    lo = np.empty(reps)
    hi = np.empty(reps)
    chunk = min(500, max(20, 1_000_000 // n))
    for s in range(0, reps, chunk):
        c = min(chunk, reps - s)
        U = rng.random((c, n))
        idx = np.searchsorted(cdf, U)
        comp = comp_of_rec[idx]
        ps = pc[s:s + c][np.arange(c)[:, None], comp]
        k = (rng.random((c, n)) < ps).sum(1)
        l, h = wilson(k.astype(float), n)
        est[s:s + c] = k / n
        lo[s:s + c] = l
        hi[s:s + c] = h
    return metrics(est, lo, hi, p, reps)


def run_d2(pc, M_c, p, n, reps, rng, B=1000):
    N_comp = pc.shape[1]
    n_comp = n // 10
    if n_comp > N_comp:
        return None
    chunk = min(100, max(10, 2_000_000 // (B and n_comp * 10)))
    chunk = max(10, min(chunk, 100))
    est = np.empty(reps)
    lo = np.empty(reps)
    hi = np.empty(reps)
    for s in range(0, reps, chunk):
        c = min(chunk, reps - s)
        r = rng.random((c, N_comp))
        sel = np.argpartition(r, n_comp - 1, axis=1)[:, :n_comp]
        psel = pc[s:s + c][np.arange(c)[:, None], sel]
        leaks = rng.binomial(10, psel).astype(np.float32)
        W = M_c[sel].astype(np.float32)
        den0 = 10 * W.sum(1)
        est[s:s + c] = (leaks * W).sum(1) / den0
        boot = np.empty((c, B), dtype=np.float32)
        bstep = max(50, 2_000_000 // (c * n_comp))
        for bb in range(0, B, bstep):
            bsz = min(bstep, B - bb)
            idx = rng.integers(0, n_comp, size=(c, bsz, n_comp), dtype=np.int16)
            lg = np.take_along_axis(leaks[:, None, :], idx, axis=2)
            wg = np.take_along_axis(W[:, None, :], idx, axis=2)
            boot[:, bb:bb + bsz] = (lg * wg).sum(2) / (10 * wg.sum(2))
        lo[s:s + c] = np.percentile(boot, 2.5, axis=1)
        hi[s:s + c] = np.percentile(boot, 97.5, axis=1)
    return metrics(est, lo, hi, p, reps)


def run_d3(pc, comp_of_rec, strata_cdfs, strata_w, p, n, reps, rng, B=1000):
    """strata_cdfs: list of (cdf, rec_idx); strata_w: weights W_h; allocation per n."""
    ns = np.array([max(1, int(round(n * w))) for w in strata_w])
    # 最大余数法调整到总 n
    diff = n - ns.sum()
    if diff != 0:
        order = np.argsort(-strata_w)
        i = 0
        while diff != 0:
            j = order[i % len(order)]
            if diff > 0:
                ns[j] += 1
                diff -= 1
            else:
                if ns[j] > 1:
                    ns[j] -= 1
                    diff += 1
            i += 1
    est = np.zeros(reps)
    Kh = []
    for h, (cdf_h, rec_idx) in enumerate(strata_cdfs):
        nh = int(ns[h])
        if nh == 0:
            Kh.append(np.zeros(reps))
            continue
        K = np.empty(reps)
        chunk = min(500, max(20, 1_000_000 // nh))
        for s in range(0, reps, chunk):
            c = min(chunk, reps - s)
            U = rng.random((c, nh))
            idx = np.searchsorted(cdf_h, U)
            comp = comp_of_rec[rec_idx[idx]]
            ps = pc[s:s + c][np.arange(c)[:, None], comp]
            K[s:s + c] = (rng.random((c, nh)) < ps).sum(1)
        Kh.append(K)
        est += strata_w[h] * K / nh
    # 分层 binomial bootstrap
    boot = np.zeros((reps, B), dtype=np.float32)
    for h, (cdf_h, rec_idx) in enumerate(strata_cdfs):
        nh = int(ns[h])
        if nh == 0:
            continue
        ph = (Kh[h] / nh)[:, None]
        kb = rng.binomial(nh, ph, size=(reps, B))
        boot += strata_w[h] * kb / nh
    lo = np.percentile(boot, 2.5, axis=1)
    hi = np.percentile(boot, 97.5, axis=1)
    return metrics(est, lo, hi, p, reps), ns.tolist()


def setup_scale(N_comp, K, emp, seed):
    rng = np.random.default_rng(seed)
    m_rec = rng.choice(emp, size=(N_comp, K))
    mprime = np.maximum(1, np.round(m_rec * (1 - KWFRAC)).astype(int))
    flat = mprime.reshape(-1)
    R = N_comp * K
    cdf = np.cumsum(flat) / flat.sum()
    cdf[-1] = 1.0
    comp_of_rec = np.repeat(np.arange(N_comp), K)
    M_c = mprime.sum(1).astype(np.float64)
    years = 2010 + np.tile(np.arange(K), N_comp)
    yb = (years - 2010) // 4
    q = np.quantile(flat, [0.25, 0.5, 0.75])
    vq = np.digitize(flat, q)
    st = yb * 4 + vq
    strata = []
    for h in range(16):
        mask = np.where(st == h)[0]
        if len(mask) == 0:
            strata.append((np.array([1.0]), np.array([0])))
            continue
        w = flat[mask].astype(float)
        c = np.cumsum(w) / w.sum()
        c[-1] = 1.0
        strata.append((c, mask))
    W = np.array([flat[np.where(st == h)[0]].sum() for h in range(16)], dtype=float)
    W = W / W.sum()
    return dict(mprime=mprime, flat=flat, cdf=cdf, comp_of_rec=comp_of_rec, M_c=M_c,
                strata=strata, W=W, R=R)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=2000)
    ap.add_argument("--quick", action="store_true")
    ap.add_argument("--ns", type=str, default="500,1000,2000,5000")
    ap.add_argument("--out", type=str, default=str(SIM / "q2_sim_results.csv"))
    args = ap.parse_args()
    reps = args.reps
    ns = [int(x) for x in args.ns.split(",")]
    emp = load_emp_counts()
    print("emp counts: n=%d mean=%.1f min=%d max=%d" % (len(emp), emp.mean(), emp.min(), emp.max()), flush=True)

    scales = [("big", 2606, 16), ("small", 250, 16)]
    if args.quick:
        scales = [("big", 2606, 16)]

    scenarios = []
    for p in [0.0, 0.002, 0.005, 0.01]:
        scenarios.append(("S0", 0.0, p))
    for p in [0.0, 0.002, 0.005, 0.01]:
        scenarios.append(("S1", 0.10, p))
    for rho in [0.25, 0.325, 0.40]:
        for p in [0.0, 0.002, 0.005, 0.01]:
            scenarios.append(("S2", rho, p))

    rows = []
    t0 = time.time()
    for si, (sname, N_comp, K) in enumerate(scales):
        setup = setup_scale(N_comp, K, emp, seed=50000 + si)
        print(f"== scale {sname}: N_comp={N_comp} R={setup['R']} ==", flush=True)
        for ci, (scen, rho, p) in enumerate(scenarios):
            rng_cell = np.random.default_rng(np.random.SeedSequence(20270101, spawn_key=(si, ci)))
            pc, pars = gen_pc(rng_cell, reps, N_comp, p, scen, rho)
            diag = cell_diag(pc, setup["M_c"], p, scen, rho, rng_cell)
            print(f"  [{sname}] {scen} rho={rho} p={p} diag={diag}", flush=True)
            for di, dname in enumerate(["D1", "D2", "D3"]):
                for ni, n in enumerate(ns):
                    rng = np.random.default_rng(np.random.SeedSequence(
                        20270101, spawn_key=(si, ci, di, ni)))
                    if dname == "D1":
                        res = run_d1(pc, setup["cdf"], setup["comp_of_rec"], p, n, reps, rng)
                        extra = {}
                    elif dname == "D2":
                        res = run_d2(pc, setup["M_c"], p, n, reps, rng)
                        extra = {}
                    else:
                        res, alloc = run_d3(pc, setup["comp_of_rec"], setup["strata"], setup["W"], p, n, reps, rng)
                        extra = {"alloc": ";".join(map(str, alloc))}
                    if res is None:
                        continue
                    row = dict(scale=sname, N_comp=N_comp, R=setup["R"], scenario=scen, rho=rho, p=p,
                               design=dname, n=n, **res, **diag, **extra,
                               reps=reps, B=1000,
                               kw_pdf=int(round(75.7 * N_comp)), kw_pdf_cap_ok=bool(75.7 * N_comp <= 200000),
                               sample_pdf=n, sample_gb=n * 0.85 / 1024,
                               sample_dl_min=n / 1.9 / 60, sample_scan_min=n * 0.83 / 60,
                               **pars)
                    rows.append(row)
            pd.DataFrame(rows).to_csv(args.out, index=False, encoding="utf-8-sig")
            print(f"    elapsed {time.time() - t0:.0f}s rows={len(rows)}", flush=True)
    pd.DataFrame(rows).to_csv(args.out, index=False, encoding="utf-8-sig")
    print("done", len(rows), "rows", flush=True)


if __name__ == "__main__":
    main()
