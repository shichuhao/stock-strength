"""第2步：独立验证抽样（种子 20261218，按类别比例分配，层内无放回）。

总体 = c_pit_final_ledger.csv 中 value 非空（142 条）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
SEED = 20261218
N = 15

fin = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
pop = fin[fin.value.notna()].copy()
# 独立性：排除 P1 已用样本（预先规定的排除规则，不看结果）
p1 = pd.read_csv(OUT / "p1_sample15.csv", dtype={"stock": str})
p1_keys = set(zip(p1.stock, p1.year.astype(int)))
pop = pop[~pop.apply(lambda r: (r.stock, int(r.year)) in p1_keys, axis=1)].copy()
pop.to_csv(OUT / "p2_population.csv", index=False, encoding="utf-8-sig")

counts = pop.category.value_counts()
alloc = {c: counts[c] / len(pop) * N for c in counts.index}
base = {c: int(np.floor(v)) for c, v in alloc.items()}
rem = N - sum(base.values())
for c in sorted(alloc, key=lambda x: alloc[x] - base[x], reverse=True)[:rem]:
    base[c] += 1

rng = np.random.default_rng(SEED)
picks = []
for c, k in base.items():
    pool = pop[pop.category == c]
    idx = rng.choice(pool.index.to_numpy(), size=min(k, len(pool)), replace=False)
    picks.append(pool.loc[idx])
sample = pd.concat(picks).reset_index(drop=True)
sample.to_csv(OUT / "p2_sample15.csv", index=False, encoding="utf-8-sig")

meta = {"seed": SEED, "n": N, "population": len(pop),
        "population_by_category": counts.to_dict(),
        "alloc": base,
        "sample_by_category": sample.category.value_counts().to_dict()}
(OUT / "p2_sampling_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
print(json.dumps(meta, ensure_ascii=False, indent=2))
print(sample[["stock", "year", "category", "value", "status", "source"]].to_string(index=False))
