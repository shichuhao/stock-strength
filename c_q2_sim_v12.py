"""Q2 第二轮纯模拟 v1.2（G0 已冻结；本轮获 Shi 授权执行）。

冻结参数：R=4,000；B=1,000；SeedSequence(20270201)；n∈{500,1000,2000,5000}；
γ∈{-0.5,0,0.5}；主规模 2,606 家 / 小规模 250 家；门槛不变。

实现要点：
- 场景总体按三点分布 + 边界分数公司，用 least_squares 解 (pV,pL,w) 使
  p*_ann=p、前 q 公司贡献=0.80、ICC_pot=ρ 同时成立（每个 cell 在全总体上检查）。
- 总体在每个 cell 固定（校准解一次生成），4,000 次重复为抽样重复；校准量逐次相同且报告。
- D1 区间：W0（Wilson，仅对照）、A1a（平均簇 n_eff）、A1b（不等簇 n_eff）、A4（CP 配 floor n_eff）。
- D2：ratio 加权估计 + 公司整群 bootstrap（add-half），仅在 p=0.2%、γ=0 的 5 个场景跑。
- D3：分层加权 + 层内 add-half 二项 bootstrap。
- A2（D1 的公司整群 bootstrap）与 A3（cluster bootstrap-t）标 not_implemented（见报告）。
输出：output/c_pit/q2_sim_v12/results.csv
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares
from scipy.stats import beta as sbeta

OUT = Path("output/c_pit")
SIM = OUT / "q2_sim_v12"
SIM.mkdir(parents=True, exist_ok=True)
CACHE = OUT / "cache"
Z = 1.959963984540054
KWFRAC = 835 / 15699


def load_emp_counts():
    b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
    b["stock_code"] = b["stock_code"].str.zfill(6)
    ann = {f.stem.replace("ann_", ""): json.loads(f.read_text(encoding="utf-8")) for f in CACHE.glob("ann_*.json")}
    art = {x["art_code"]: x["notice_date"][:10] for l in ann.values() for x in l}
    b["d0"] = b.source_document.map(art.get)
    return np.array([sum(1 for x in ann[r.stock_code] if x["notice_date"][:10] > r.d0) for r in b.itertuples()])


def setup_scale(N_comp, emp, seed):
    rng = np.random.default_rng(seed)
    K = 16
    m_rec = rng.choice(emp, size=(N_comp, K))
    mpr = np.maximum(1, np.round(m_rec * (1 - KWFRAC)).astype(int))
    flat = mpr.reshape(-1)
    R = N_comp * K
    cdf = np.cumsum(flat) / flat.sum()
    cdf[-1] = 1.0
    comp_of_rec = np.repeat(np.arange(N_comp), K)
    M_c = mpr.sum(1).astype(np.float64)
    years = 2010 + np.tile(np.arange(K), N_comp)
    yb = (years - 2010) // 4
    qs = np.quantile(flat, [0.25, 0.5, 0.75])
    vq = np.digitize(flat, qs)
    st = yb * 4 + vq
    strata = []
    for h in range(16):
        mask = np.where(st == h)[0]
        w = flat[mask].astype(float)
        c = np.cumsum(w) / w.sum()
        c[-1] = 1.0
        strata.append((c, mask))
    W = np.array([flat[np.where(st == h)[0]].sum() for h in range(16)], dtype=float)
    W = W / W.sum()
    return dict(N=N_comp, K=K, mpr=mpr, flat=flat, cdf=cdf, comp_of_rec=comp_of_rec,
                M_c=M_c, strata=strata, W=W, R=R)


def calibrate(M_c, p, q, rho, gamma, seed):
    """返回 pc (N,), diag dict, ok bool."""
    N = len(M_c)
    t = (M_c / np.median(M_c)) ** gamma if gamma != 0 else np.ones(N)
    if p == 0:
        pc = np.zeros(N)
        return pc, dict(p_ann=0.0, p_comp=0.0, icc_pot=0.0, icc_ann=0.0, share=float("nan"),
                        spearman=float("nan"), pearson=float("nan"), feasible=True, note="p=0"), True
    if q == 0:  # S0
        pc = np.full(N, p)
        return pc, dict(p_ann=p, p_comp=p, icc_pot=0.0, icc_ann=0.0, share=float("nan"),
                        spearman=float("nan"), pearson=float("nan"), feasible=True, note="S0"), True
    tM = M_c * t
    Mtot = M_c.sum()
    qN = int(round(q * N))
    pLf = 0.2 * p / (1 - q)
    pVf = (rho * p * (1 - p) + p * p - 0.2 * p * pLf) / (0.8 * p)
    alpha_f = 0.8 * p / (q * pVf)
    kS = max(1, int(round(q * alpha_f * N)) - 1)
    kQ = max(1, int(round(q * alpha_f * N)))
    kS = min(kS, qN - 2)
    kZ = max(0, qN - kS - 1)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(N)
    Sset = perm[:qN]
    if kS > qN - 1:
        kS = max(1, qN - 1)
    H = Sset[:kS]
    bed = Sset[kS:]
    kq = qN
    m_b = len(bed)

    def vec(x):
        pV, pL, w1, w2 = x
        v = np.full(N, pL)
        v[H] = pV
        if m_b >= 1:
            v[bed[0]] = w1 * pV
        if m_b >= 2:
            v[bed[1]] = w2 * pV
        if m_b >= 3:
            v[bed[2:]] = 0.0
        return v * t

    def resid(x):
        pc = vec(x)
        p_ann = (M_c * pc).sum() / Mtot
        contrib = M_c * pc
        top = np.argsort(-contrib)[:kq]
        share = contrib[top].sum() / max(contrib.sum(), 1e-300)
        pbar = pc.mean()
        icc = pc.var() / (pbar * (1 - pbar))
        return np.array([(p_ann - p) / p, share - 0.80, icc - rho])

    best = None
    for w10, w20 in ((0.5, 0.3), (0.1, 0.05), (0.9, 0.6), (0.3, 0.1)):
        x0 = np.array([min(max(pVf, 0.01), 0.9), pLf, w10, w20])
        try:
            res = least_squares(resid, x0, bounds=([1e-7, 0.0, 0.0, 0.0], [1.0, 1.0, 1.0, 1.0]),
                                xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=300)
        except Exception:
            continue
        if best is None or res.cost < best.cost:
            best = res
    if best is None:
        return None, dict(feasible=False, reason="solver failed"), False
    pc = vec(best.x)
    p_ann = (M_c * pc).sum() / Mtot
    p_comp = pc.mean()
    contrib = M_c * pc
    top = np.argsort(-contrib)[:kq]
    share = contrib[top].sum() / contrib.sum()
    icc_pot = pc.var() / (p_comp * (1 - p_comp))
    den = (M_c * (M_c - 1)).sum()
    e12 = (M_c * (M_c - 1) * pc ** 2).sum() / den
    icc_ann = (e12 - p_ann ** 2) / (p_ann * (1 - p_ann))
    sp = pd.Series(M_c).corr(pd.Series(pc), method="spearman")
    pr = float(np.corrcoef(M_c, pc)[0, 1])
    diag = dict(p_ann=float(p_ann), p_comp=float(p_comp), icc_pot=float(icc_pot),
                icc_ann=float(icc_ann), share=float(share), spearman=float(sp), pearson=pr,
                feasible=True, max_pc=float(pc.max()), pV=float(best.x[0]), pL=float(best.x[1]),
                w=float(best.x[2]), kS=int(kS), kZ=int(kZ), cost=float(best.cost))
    ok = (abs(p_ann - p) / p <= 0.05) and (abs(share - 0.80) <= 0.02) and (abs(icc_pot - rho) <= 0.01)
    diag["calibrated"] = bool(ok)
    return pc, diag, ok


def wilson(k, n):
    p = k / n
    z2 = Z * Z
    den = 1 + z2 / n
    c = (p + z2 / (2 * n)) / den
    h = Z / den * np.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return np.clip(c - h, 0, 1), np.clip(c + h, 0, 1)


def wilson_peff(p, n):
    """Wilson 区间，p 为点估计（不重新用 k/n_eff 计算）。"""
    z2 = Z * Z
    den = 1 + z2 / n
    c = (p + z2 / (2 * n)) / den
    h = Z / den * np.sqrt(p * (1 - p) / n + z2 / (4 * n * n))
    return np.clip(c - h, 0, 1), np.clip(c + h, 0, 1)


def cp_interval(k, n):
    k = np.asarray(k)
    n = np.asarray(n)
    lo = np.where(k > 0, sbeta.ppf(0.025, k, n - k + 1), 0.0)
    hi = np.where(k < n, sbeta.ppf(0.975, k + 1, n - k), 1.0)
    return lo, hi


def metrics(est, lo, hi, p, reps):
    cov = np.mean((lo <= p) & (p <= hi))
    pp = np.mean(hi <= 0.01)
    return dict(est_mean=float(est.mean()), bias=float(est.mean() - p), est_sd=float(est.std(ddof=1)),
                coverage=float(cov), cov_mcse=float(np.sqrt(cov * (1 - cov) / reps)),
                width_med=float(np.median(hi - lo)), width_mean=float(np.mean(hi - lo)),
                pass_prob=float(pp), pass_mcse=float(np.sqrt(pp * (1 - pp) / reps)),
                zero_event_rate=float(np.mean(est == 0)))


def run_d1(setup, pc, p, n, reps, rng):
    flat, cdf, cor = setup["flat"], setup["cdf"], setup["comp_of_rec"]
    N = setup["N"]
    est = np.empty(reps)
    K = np.empty(reps, dtype=np.int64)
    rhos = np.empty(reps)
    mbars = np.empty(reps)
    mbars_w = np.empty(reps)
    chunk = max(50, min(500, 2_000_000 // n))
    pos = 0
    for s in range(0, reps, chunk):
        c = min(chunk, reps - s)
        U = rng.random((c, n))
        idx = np.searchsorted(cdf, U)
        comp = cor[idx]
        psel = pc[comp]
        leaks = (rng.random((c, n)) < psel)
        K[s:s + c] = leaks.sum(1)
        est[s:s + c] = K[s:s + c] / n
        # cluster stats per replicate
        for j in range(c):
            m = np.bincount(comp[j], minlength=N)
            y = np.bincount(comp[j], weights=leaks[j], minlength=N)
            pj = K[s + j] / n
            pm = (m * (m - 1)).sum()
            py = (y * (y - 1)).sum()
            qhat = py / pm if pm > 0 else 0.0
            if 0 < pj < 1:
                rho = (qhat - pj * pj) / (pj * (1 - pj))
                rho = float(np.clip(rho, 0.0, 0.99))
            else:
                rho = 0.0
            nj = m.sum()
            Cj = int((m > 0).sum())
            mb = nj / Cj if Cj > 0 else nj
            mbw = (m * m).sum() / nj if nj > 0 else 0
            rhos[s + j] = rho
            mbars[s + j] = mb
            mbars_w[s + j] = mbw
    out = {}
    # W0
    lo, hi = wilson(K.astype(float), n)
    out["W0"] = metrics(est, lo, hi, p, reps)
    ph = K / n
    # A1a, A1b
    d_a = 1 + (mbars - 1) * rhos
    d_b = 1 + (mbars_w - 1) * rhos
    neff_a = n / np.maximum(d_a, 1e-9)
    neff_b = n / np.maximum(d_b, 1e-9)
    lo, hi = wilson_peff(ph, neff_a)
    out["A1a"] = metrics(est, lo, hi, p, reps)
    lo, hi = wilson_peff(ph, neff_b)
    out["A1b"] = metrics(est, lo, hi, p, reps)
    # A4: Clopper-Pearson with floor n_eff (A1b d); 有效成功数 = round(p_hat * n_eff)
    nf = np.maximum(1, np.floor(neff_b)).astype(np.int64)
    keff = np.clip(np.round(ph * nf), 0, nf).astype(np.int64)
    lo, hi = cp_interval(keff, nf)
    out["A4"] = metrics(est, lo, hi, p, reps)
    out["_diag"] = dict(rho_hat_mean=float(rhos.mean()), mbar_mean=float(mbars.mean()),
                        mbar_w_mean=float(mbars_w.mean()), deff_a=float(d_a.mean()),
                        deff_b=float(d_b.mean()))
    return out


def run_d2(setup, pc, p, n, reps, rng, do_boot):
    N = setup["N"]
    C = n // 10
    M_c = setup["M_c"]
    if C > N:
        return None
    est = np.empty(reps)
    lo = np.full(reps, np.nan)
    hi = np.full(reps, np.nan)
    for j in range(reps):
        sel = rng.choice(N, size=C, replace=False)
        pj = pc[sel]
        y = rng.binomial(10, pj).astype(np.float64)
        w = M_c[sel]
        phat = (w * y).sum() / (10 * w.sum())
        est[j] = phat
        if do_boot:
            wbar = w.mean()
            num = np.empty(1000)
            den = np.empty(1000)
            for b in range(0, 1000, 200):
                bsz = min(200, 1000 - b)
                idx = rng.integers(0, C, size=(bsz, C))
                yy = y[idx].sum(1)
                ww = w[idx].sum(1)
                num[b:b + bsz] = yy * 0 + (w[idx] * y[idx]).sum(1)
                den[b:b + bsz] = 10 * ww
            ps = (num + 0.5 * wbar) / (den + wbar)
            lo[j], hi[j] = np.percentile(ps, [2.5, 97.5])
    if do_boot:
        return metrics(est, lo, hi, p, reps)
    return dict(est_mean=float(est.mean()), bias=float(est.mean() - p), est_sd=float(est.std(ddof=1)),
                coverage=float("nan"), width_med=float("nan"), pass_prob=float("nan"),
                zero_event_rate=float(np.mean(est == 0)))


def run_d3(setup, pc, p, n, reps, rng):
    strata = setup["strata"]
    W = setup["W"]
    N = setup["N"]
    ns = np.array([max(1, int(round(n * w))) for w in W])
    diff = n - ns.sum()
    order = np.argsort(-W)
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
    for h, (cdf_h, mask) in enumerate(strata):
        nh = int(ns[h])
        K = np.empty(reps)
        chunk = max(50, min(500, 2_000_000 // max(1, nh)))
        for s in range(0, reps, chunk):
            c = min(chunk, reps - s)
            U = rng.random((c, nh))
            idx = np.searchsorted(cdf_h, U)
            comp = setup["comp_of_rec"][mask[idx]]
            ps = pc[comp]
            leaks = (rng.random((c, nh)) < ps)
            K[s:s + c] = leaks.sum(1)
        Kh.append(K)
        est += W[h] * K / nh
    # stratified bootstrap（未加项）+ 聚合层 add-half：p*_adj = (n*p*_b + 0.5)/(n+1)
    boot = np.zeros((reps, 1000), dtype=np.float32)
    for h, (cdf_h, mask) in enumerate(strata):
        nh = int(ns[h])
        ph = (Kh[h] / nh)[:, None]
        Kb = rng.binomial(nh, np.clip(ph, 0, 1), size=(reps, 1000))
        boot += W[h] * Kb / nh
    boot = (n * boot + 0.5) / (n + 1)
    lo = np.percentile(boot, 2.5, axis=1)
    hi = np.percentile(boot, 97.5, axis=1)
    return metrics(est, lo, hi, p, reps)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reps", type=int, default=4000)
    ap.add_argument("--out", type=str, default=str(SIM / "results.csv"))
    args = ap.parse_args()
    reps = args.reps
    emp = load_emp_counts()
    print("emp", len(emp), emp.mean(), emp.min(), emp.max(), flush=True)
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
    rows = []
    t0 = time.time()
    for si, (sname, N) in enumerate(scales):
        setup = setup_scale(N, emp, seed=50000 + si)
        print(f"== {sname} N={N} ==", flush=True)
        for ci, (scen, q, rho, p, gamma) in enumerate(cells):
            pc, diag, ok = calibrate(setup["M_c"], p, q, rho, gamma, seed=70000 + si * 100 + ci)
            cell_diag = float(pd.Series(diag).get("x", np.nan)) if False else diag
            print(f"[{sname}] {scen} q={q} rho={rho} p={p} g={gamma} -> "
                  f"{ {k: (round(v,4) if isinstance(v,float) else v) for k,v in diag.items()} } ok={ok}", flush=True)
            if not ok:
                # 记录未通过校准的格，不进入结论
                rows.append(dict(scale=sname, scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                 n=np.nan, design="CALIB_FAIL", method="CALIB_FAIL",
                                 **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in diag.items()},
                                 reps=reps, B=1000))
                continue
            for di, dname in enumerate(["D1", "D2", "D3"]):
                for ni, n in enumerate(ns):
                    rng = np.random.default_rng(np.random.SeedSequence(
                        20270201, spawn_key=(si, ci, di, ni)))
                    if dname == "D1":
                        res = run_d1(setup, pc, p, n, reps, rng)
                        for meth in ["W0", "A1a", "A1b", "A4"]:
                            row = dict(scale=sname, scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                       n=n, design=dname, method=meth, reps=reps, B=1000,
                                       **res[meth], **res["_diag"],
                                       **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in diag.items()})
                            rows.append(row)
                    elif dname == "D2":
                        do_boot = (abs(p - 0.002) < 1e-12 and gamma == 0.0)
                        res = run_d2(setup, pc, p, n, reps, rng, do_boot)
                        if res is None:
                            continue
                        row = dict(scale=sname, scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                   n=n, design=dname, method=("A2_boot" if do_boot else "point_only"),
                                   reps=reps, B=1000, **res,
                                   **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in diag.items()})
                        rows.append(row)
                    else:
                        res = run_d3(setup, pc, p, n, reps, rng)
                        row = dict(scale=sname, scenario=scen, q=q, rho=rho, p=p, gamma=gamma,
                                   n=n, design=dname, method="D3_boot", reps=reps, B=1000, **res,
                                   **{k: (round(v, 6) if isinstance(v, float) else v) for k, v in diag.items()})
                        rows.append(row)
            pd.DataFrame(rows).to_csv(args.out, index=False, encoding="utf-8-sig")
            print(f"   elapsed {time.time()-t0:.0f}s rows={len(rows)}", flush=True)
    pd.DataFrame(rows).to_csv(args.out, index=False, encoding="utf-8-sig")
    print("done", len(rows), "rows", flush=True)


if __name__ == "__main__":
    main()
