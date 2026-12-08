"""P1 抽样：从 49 条 changed 中分层随机抽 15，固定种子，保存全名单/抽样名单。

分层依据（按错误机制）：
- unit        : 新旧值比值接近 1e4 / 1e8（单位换算）
- narrative   : 由叙述式文本恢复
- column      : 其余（列错位、季度表、其他）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
SEED = 20261217

led = pd.read_csv(OUT / "p0_final_ledger.csv", dtype={"stock": str})
ch = led[led.verification_status == "changed"].copy()
ch["ratio"] = (ch.new_value / ch.old_value.replace(0, np.nan)).abs()


def stratum(r):
    x = r.ratio
    if 9e3 < x < 1.1e4 or 9e7 < x < 1.1e8:
        return "unit"
    if "narrative" in str(r.change_reason):
        return "narrative"
    return "column"


ch["stratum"] = ch.apply(stratum, axis=1)
ch.to_csv(OUT / "p1_full49.csv", index=False, encoding="utf-8-sig")

counts = ch.stratum.value_counts()
alloc = {"unit": 3, "narrative": 4, "column": 8}
rng = np.random.default_rng(SEED)
picks = []
for s, k in alloc.items():
    pool = ch[ch.stratum == s]
    take = min(k, len(pool))
    idx = rng.choice(pool.index.to_numpy(), size=take, replace=False)
    picks.append(pool.loc[idx])
sample = pd.concat(picks)
# 若总数不足 15，从剩余池补齐
if len(sample) < 15:
    rest = ch.drop(sample.index)
    extra = rng.choice(rest.index.to_numpy(), size=min(15 - len(sample), len(rest)),
                       replace=False)
    sample = pd.concat([sample, rest.loc[extra]])
sample = sample.head(15)
sample.to_csv(OUT / "p1_sample15.csv", index=False, encoding="utf-8-sig")

print("49 条分层:", counts.to_dict())
print("抽样 15:")
print(sample[["stock", "year", "category", "stratum", "old_value", "new_value",
              "change_reason"]].to_string(index=False))
print("\n类别覆盖:", sample.category.value_counts().to_dict())
print("年份范围:", int(sample.year.min()), "-", int(sample.year.max()))
