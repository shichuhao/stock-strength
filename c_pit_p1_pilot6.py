"""P1 抽样：6 条 eligible，优先有更正候选者，覆盖类别与年份，公司不重复。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
SEED = 20261224
N = 6

base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv",
                   dtype={"stock_code": "string"})
led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
cls = pd.read_csv(OUT / "pit_cls_eligible37.csv", dtype={"stock": str})

el = base[base.dim_eligibility == "eligible"].merge(
    led[["stock", "year", "category"]],
    left_on=["stock_code", "fiscal_year"], right_on=["stock", "year"], how="left")
# 已做完整版本链的排除
el = el[~((el.stock_code == "600750") & (el.fiscal_year == 2023))]

# 每个 (stock, year) 的相关公告数
risk = cls[cls.label.str.startswith("relevant")].groupby(["stock", "year"]).size().rename("n_cand")
el = el.merge(risk.reset_index(), left_on=["stock_code", "fiscal_year"],
              right_on=["stock", "year"], how="left")
el["n_cand"] = el.n_cand.fillna(0)

# 优先候选数>0，且公司不重复、类别/年份尽量分散
rng = np.random.default_rng(SEED)
picked, used = [], set()
high = el[el.n_cand > 0].sort_values(["n_cand", "fiscal_year"], ascending=[False, True])
for r in high.itertuples(index=False):
    if len(picked) >= N:
        break
    if r.stock_code in used:
        continue
    picked.append(r)
    used.add(r.stock_code)

# 按类别配额补齐（不同公司）
quota = {"high_send": 2, "normal": 2, "ST": 1, "delisted": 1}
for cat, k in quota.items():
    if len(picked) >= N:
        break
    pool = el[(el.category == cat) & (~el.stock_code.isin(used))]
    if pool.empty:
        continue
    take = min(k, N - len(picked), pool.stock_code.nunique())
    codes = rng.choice(pool.stock_code.unique(), size=take, replace=False)
    for c in codes:
        row = pool[pool.stock_code == c].sample(n=1, random_state=int(rng.integers(1e6)))
        picked.append(row.iloc[0])
        used.add(c)

s = pd.DataFrame(picked).head(N).reset_index(drop=True)
s.to_csv(OUT / "p1_pilot6.csv", index=False, encoding="utf-8-sig")
print("样本:", len(s), "| 不同公司:", s.stock_code.nunique())
print(s[["stock_code", "fiscal_year", "category", "n_cand", "L3_final_value"]]
      .to_string(index=False))
