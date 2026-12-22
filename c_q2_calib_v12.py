"""v1.2 场景校准求解（三点分布，ICC 与集中度独立控制；全总体）。

p_c = v*t_c, t_c=(M_c/median)^gamma；H 高组(kS, pV)、Z 零组(kZ)、R 其余(pL)。
约束：p*_ann = p；top-q（按 M p 贡献）份额 = 0.80；ICC_pot = rho。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"


def load_M(N: int, seed: int):
    b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
    b["stock_code"] = b["stock_code"].str.zfill(6)
    ann = {f.stem.replace("ann_", ""): json.loads(f.read_text(encoding="utf-8")) for f in CACHE.glob("ann_*.json")}
    art = {x["art_code"]: x["notice_date"][:10] for l in ann.values() for x in l}
    b["d0"] = b.source_document.map(art.get)
    emp = np.array([sum(1 for x in ann[r.stock_code] if x["notice_date"][:10] > r.d0) for r in b.itertuples()])
    rng = np.random.default_rng(seed)
    K = 16
    mrec = rng.choice(emp, size=(N, K))
    mprime = np.maximum(1, np.round(mrec * (1 - 835 / 15699)).astype(int))
    return mprime, mprime.sum(1).astype(float)


def calibrate(M_c, p, q, rho, gamma, seed=1):
    N = len(M_c)
    if p <= 0:
        return np.zeros(N), dict(feasible=False, reason="p=0 degenerate (ICC/share undefined)")
    t = (M_c / np.median(M_c)) ** gamma if gamma != 0 else np.ones(N)
    tM = M_c * t
    Mtot = M_c.sum()
    qN = int(round(q * N))
    pLf = 0.2 * p / (1 - q)
    pVf = (rho * p * (1 - p) + p * p - 0.2 * p * pLf) / (0.8 * p)
    alpha_f = 0.8 * p / (q * pVf)
    kS0 = max(1, int(round(q * alpha_f * N)))
    rng = np.random.default_rng(seed)
    perm = rng.permutation(N)
    best = None
    for kS in range(max(1, kS0 - 4), min(qN - 1, kS0 + 4) + 1):
        H = perm[:kS]
        for kZ in range(0, qN - kS + 1):
            Z = perm[kS:kS + kZ]
            R = perm[kS + kZ:]
            nT = qN - kS
            if len(R) < nT:
                continue
            orderR = R[np.argsort(-tM[R])]
            T = orderR[:nT]
            denom = tM[R].sum() - tM[T].sum()
            if denom <= 0:
                continue
            pL = 0.2 * p * Mtot / denom
            SHt = tM[H].sum()
            pV = (p * Mtot - pL * tM[R].sum()) / SHt
            if not (0 < pL < pV <= 1):
                continue
            if nT > 0 and pV * tM[H].min() <= pL * tM[T].max():
                continue
            pc = np.full(N, pL)
            pc[H] = pV
            pc[Z] = 0.0
            pc = pc * t
            pbar = pc.mean()
            icc = pc.var() / (pbar * (1 - pbar))
            dev = abs(icc - rho)
            if best is None or dev < best[0]:
                best = (dev, kS, kZ, pV, pL, pc, icc)
        # 若已找到满足容差的解，可提前退出（保留最小偏差）
        if best is not None and best[0] <= 0.005:
            break
    if best is None:
        return None, dict(feasible=False, reason="no solution")
    dev, kS, kZ, pV, pL, pc, icc = best
    # 统计诊断
    p_ann = (M_c * pc).sum() / Mtot
    p_comp = pc.mean()
    contrib = M_c * pc
    kq = max(1, int(round(q * N)))
    top = np.argsort(-contrib)[:kq]
    share = contrib[top].sum() / contrib.sum()
    icc_pot = pc.var() / (p_comp * (1 - p_comp))
    denom_pair = (M_c * (M_c - 1)).sum()
    e12 = (M_c * (M_c - 1) * pc ** 2).sum() / denom_pair
    icc_ann = (e12 - p_ann ** 2) / (p_ann * (1 - p_ann))
    rho_s = pd.Series(M_c).corr(pd.Series(pc), method="spearman")
    rho_p = np.corrcoef(M_c, pc)[0, 1]
    return pc, dict(feasible=True, kS=kS, kZ=kZ, pV=float(pV), pL=float(pL), icc_target=rho,
                    icc_pot=float(icc_pot), icc_ann=float(icc_ann),
                    p_ann=float(p_ann), p_comp=float(p_comp), share=float(share),
                    spearman=float(rho_s), pearson=float(rho_p), dev=float(dev),
                    max_pc=float(pc.max()))


if __name__ == "__main__":
    mprime, M_c = load_M(2606, 50000)
    cells = []
    for p in [0.002, 0.005, 0.01]:
        cells.append(("S1", 0.10, p, 0.0))
        for r in [0.25, 0.325, 0.4]:
            cells.append(("S2", 0.02, p, r))
    for (scen, q, p, r) in cells:
        if scen == "S2" and abs(r - 0.25) < 1e-9 and abs(p - 0.01) < 1e-9:
            continue
        pc, d = calibrate(M_c, p, q, r, 0.0, seed=7)
        print(scen, p, r, {k: round(v, 4) if isinstance(v, float) else v for k, v in d.items()})
