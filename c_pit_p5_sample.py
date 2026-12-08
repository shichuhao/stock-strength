"""第4轮：114 条未验证记录中分层抽 30（8/8/7/7），种子 20261220。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
SEED = 20261220
ALLOC = {"delisted": 8, "high_send": 8, "ST": 7, "normal": 7}

fin = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
v12 = pd.read_csv(OUT / "v12_ledger.csv", dtype={"stock": str})[["stock", "year", "v12_value"]]
fin = fin.merge(v12, on=["stock", "year"], how="left")

# 已验证集：P1 诊断 15 + P2 15 + P3 15（去重）
used = set()
for f in ("p1_sample15.csv", "p2_sample15.csv", "p3_sample15.csv"):
    d = pd.read_csv(OUT / f, dtype={"stock": str})
    used |= {(s, int(y)) for s, y in zip(d.stock, d.year)}

pop = fin[fin.v12_value.notna()].copy()
pop["is_verified"] = pop.apply(lambda r: (r.stock, int(r.year)) in used, axis=1)
unv = pop[~pop.is_verified].copy()
unv.to_csv(OUT / "p5_population_unverified.csv", index=False, encoding="utf-8-sig")
print("可用:", len(pop), "| 已验证:", int(pop.is_verified.sum()), "| 未验证:", len(unv))
print("未验证分类:", unv.category.value_counts().to_dict())

rng = np.random.default_rng(SEED)
picks = []
for cat, n in ALLOC.items():
    pool = unv[unv.category == cat]
    take = min(n, len(pool))
    idx = rng.choice(pool.index.to_numpy(), size=take, replace=False)
    picks.append(pool.loc[idx])
s = pd.concat(picks).reset_index(drop=True)
s.to_csv(OUT / "p5_sample30.csv", index=False, encoding="utf-8-sig")
meta = {"seed": SEED, "n": len(s), "pop_unverified": len(unv),
        "pop_by_cat": unv.category.value_counts().to_dict(),
        "alloc": ALLOC, "sample_by_cat": s.category.value_counts().to_dict(),
        "exclusion": "P1/P2/P3 已用样本（30 条去重后）",
        "verified_before": int(pop.is_verified.sum())}
json.dump(meta, open(OUT / "p5_sampling_meta.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print(json.dumps(meta, ensure_ascii=False, indent=2))
print(s[["stock", "year", "category", "v12_value", "status"]].to_string(index=False))
