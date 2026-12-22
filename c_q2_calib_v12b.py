"""校准求解 v2：三点 + 边界分数公司，三方程 (p_ann, share, ICC_pot) 用 least_squares 求解。"""
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import least_squares

OUT = Path("output/c_pit")
CACHE = OUT / "cache"


def load_M(N, seed):
    b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
    b["stock_code"] = b["stock_code"].str.zfill(6)
    ann = {f.stem.replace("ann_", ""): json.loads(f.read_text(encoding="utf-8")) for f in CACHE.glob("ann_*.json")}
    art = {x["art_code"]: x["notice_date"][:10] for l in ann.values() for x in l}
    b["d0"] = b.source_document.map(art.get)
    emp = np.array([sum(1 for x in ann[r.stock_code] if x["notice_date"][:10] > r.d0) for r in b.itertuples()])
    rng = np.random.default_rng(seed)
    mr = rng.choice(emp, size=(N, 16))
    mp = np.maximum(1, np.round(mr * (1 - 835 / 15699)).astype(int))
    return mp, mp.sum(1).astype(float)


def build(M_c, p, q, rho, gamma, seed=7):
    N = len(M_c)
    t = (M_c / np.median(M_c)) ** gamma if gamma != 0 else np.ones(N)
    tM = M_c * t
    Mtot = M_c.sum()
    qN = int(round(q * N))
    pLf = 0.2 * p / (1 - q)
    pVf = (rho * p * (1 - p) + p * p - 0.2 * p * pLf) / (0.8 * p)
    alpha_f = 0.8 * p / (q * pVf)
    kS = max(1, int(round(q * alpha_f * N))) - 1
    kZ = max(0, qN - kS - 1)
    rng = np.random.default_rng(seed)
    perm = rng.permutation(N)
    H = perm[:kS]
    B = perm[kS]
    Z = perm[kS + 1:kS + 1 + kZ]
    R = perm[kS + 1 + kZ:]
    rest = np.concatenate([[B], R])
    kq = max(1, int(round(q * N)))

    def vec(x):
        pV, pL, w = x
        v = np.full(N, pL)
        v[H] = pV
        v[B] = w * pV
        v[Z] = 0.0
        return v * t

    def resid(x):
        pc = vec(x)
        p_ann = (M_c * pc).sum() / Mtot
        contrib = M_c * pc
        top = np.argsort(-contrib)[:kq]
        share = contrib[top].sum() / max(contrib.sum(), 1e-300)
        pbar = pc.mean()
        icc = pc.var() / (pbar * (1 - pbar))
        return np.array([(p_ann - p) / p, share - 0.80, (icc - rho)])

    x0 = np.array([min(pVf, 0.99), pLf, 0.5])
    lo = np.array([1e-7, 0.0, 0.0])
    hi = np.array([1.0, 1.0, 1.0])
    res = least_squares(resid, x0, bounds=(lo, hi), xtol=1e-12, ftol=1e-12, gtol=1e-12, max_nfev=200)
    pc = vec(res.x)
    return pc, res


if __name__ == "__main__":
    mp, M_c = load_M(2606, 50000)
    tests = [("S1", 0.10, 0.002, 0.10), ("S1", 0.10, 0.005, 0.10), ("S1", 0.10, 0.01, 0.10),
             ("S2", 0.02, 0.002, 0.25), ("S2", 0.02, 0.002, 0.325), ("S2", 0.02, 0.002, 0.40),
             ("S2", 0.02, 0.005, 0.40), ("S2", 0.02, 0.01, 0.40)]
    for scen, q, p, rho in tests:
        pc, res = build(M_c, p, q, rho, 0.0)
        p_ann = (M_c * pc).sum() / M_c.sum()
        contrib = M_c * pc
        kq = int(round(q * len(M_c)))
        top = np.argsort(-contrib)[:kq]
        share = contrib[top].sum() / contrib.sum()
        pbar = pc.mean()
        icc = pc.var() / (pbar * (1 - pbar))
        print(scen, p, rho, "cost", round(res.cost, 6), "p_ann", round(p_ann, 6), "share", round(share, 4),
              "icc", round(icc, 4), "pV,pL,w", np.round(res.x, 4), "maxpc", round(pc.max(), 3))
