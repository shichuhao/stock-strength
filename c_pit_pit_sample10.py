"""PIT 补证可行性：10 条 eligible 分层抽样 + 公告检索。

只做检索与标签，不改 pit_eligible。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
CACHE = OUT / "cache"
SEED = 20261221
N = 10

base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
el = base[base.dim_eligibility == "eligible"].merge(
    led[["stock", "year", "category"]],
    left_on=["stock_code", "fiscal_year"], right_on=["stock", "year"], how="left")
print("eligible:", len(el), "| 类别:", el.category.value_counts().to_dict())
print("年份范围:", int(el.fiscal_year.min()), "-", int(el.fiscal_year.max()))

# 分层：按类别比例，且限制同一公司最多 1 条
alloc = {c: max(1, round(n / len(el) * N)) for c, n in el.category.value_counts().items()}
print("初始配额:", alloc)
rng = np.random.default_rng(SEED)
picked, used_co = [], set()
for cat, k in sorted(alloc.items(), key=lambda x: -x[1]):
    pool = el[(el.category == cat) & (~el.stock_code.isin(used_co))]
    take = min(k, len(pool))
    if take:
        idx = rng.choice(pool.index.to_numpy(), size=take, replace=False)
        body = pool.loc[idx]
        picked.append(body)
        used_co |= set(body.stock_code)
s = pd.concat(picked)
# 补齐/裁剪到 10，仍保证不同公司
rest = el[(~el.stock_code.isin(used_co))]
while len(s) < N and len(rest):
    i = rng.choice(rest.index.to_numpy(), size=1)[0]
    s = pd.concat([s, rest.loc[[i]]])
    used_co |= {rest.loc[i, "stock_code"]}
    rest = rest[~rest.stock_code.isin(used_co)]
s = s.head(N)
s.to_csv(OUT / "pit_probe_sample10.csv", index=False, encoding="utf-8-sig")
print("\n样本:", len(s), "| 不同公司:", s.stock_code.nunique())
print(s[["stock_code", "fiscal_year", "category", "L3_final_value"]].to_string(index=False))

# 公告缓存覆盖范围
cov = []
for code in s.stock_code:
    f = CACHE / f"ann_{code}.json"
    if not f.exists():
        cov.append({"stock": code, "ann_count": 0, "min": "", "max": ""})
        continue
    lst = json.loads(f.read_text(encoding="utf-8"))
    dates = sorted(x.get("notice_date", "") for x in lst)
    cov.append({"stock": code, "ann_count": len(lst),
                "min": dates[0] if dates else "", "max": dates[-1] if dates else ""})
print("\n公告缓存覆盖:")
print(pd.DataFrame(cov).to_string(index=False))
