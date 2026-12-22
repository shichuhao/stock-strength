import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
b["stock_code"] = b["stock_code"].str.zfill(6)
ann = {f.stem.replace("ann_", ""): json.loads(f.read_text(encoding="utf-8")) for f in CACHE.glob("ann_*.json")}
art = {x["art_code"]: x["notice_date"][:10] for l in ann.values() for x in l}
b["d0"] = b.source_document.map(art.get)
emp = np.array([sum(1 for x in ann[r.stock_code] if x["notice_date"][:10] > r.d0) for r in b.itertuples()])
rng = np.random.default_rng(3)
N = 2606
K = 16
kw = 835 / 15699
mrec = rng.choice(emp, size=(N, K))
M_c = np.maximum(1, np.round(mrec * (1 - kw)).astype(int)).sum(1).astype(float)
Mtot = M_c.sum()
order_M = np.argsort(M_c)


def systematic_set(order, k, rng):
    n = len(order)
    step = n / k
    u = rng.random() * step
    idx = np.floor(u + np.arange(k) * step).astype(int) % n
    return order[idx]


def test(q, rho, p, reps=500):
    pL = 0.2 * p / (1 - q)
    pV = (rho * p * (1 - p) + p * p - 0.2 * p * pL) / (0.8 * p)
    alpha = 0.8 * p / (q * pV)
    kS = int(round(q * alpha * N))
    kZ = int(round(q * (1 - alpha) * N))
    kq = max(1, int(round(q * N)))
    shares, anns = [], []
    for _ in range(reps):
        S = systematic_set(order_M, kS, rng)
        mask = np.ones(N, bool)
        mask[S] = False
        rest = order_M[mask]
        Z = systematic_set(rest, kZ, rng)
        pc = np.full(N, pL)
        pc[S] = pV
        pc[Z] = 0.0
        contr = M_c * pc
        top = np.argsort(-contr)[:kq]
        shares.append(contr[top].sum() / contr.sum())
        anns.append(contr.sum() / Mtot)
    shares = np.array(shares)
    anns = np.array(anns)
    print(f"q={q} rho={rho} p={p}: share mean {shares.mean():.4f} sd {shares.std():.4f} "
          f"dev>0.02 {np.mean(abs(shares - 0.8) > 0.02):.3f} | "
          f"p_ann rel dev mean {np.mean(abs(anns - p) / p):.4f} max {np.max(abs(anns - p) / p):.4f} "
          f">5% {np.mean(abs(anns - p) / p > 0.05):.3f}")


for (q, rho, p) in [(0.1, 0.1, 0.002), (0.02, 0.25, 0.002), (0.02, 0.325, 0.002),
                    (0.02, 0.4, 0.002), (0.02, 0.4, 0.005), (0.1, 0.1, 0.01)]:
    test(q, rho, p)
