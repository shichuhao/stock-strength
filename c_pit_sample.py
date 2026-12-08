"""生成 C 方向 20 只互斥验证样本（退市 > 高送转 > ST > 常规）。"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
OUT = ROOT / "output" / "c_pit"
OUT.mkdir(parents=True, exist_ok=True)

u = pd.read_csv(ROOT / "output" / "g2_universe_audit_gateA" / "universe_audit_by_stock.csv",
                dtype={"symbol": str})
sb = pd.read_csv(Q / "stock_basic.csv", dtype=str)
name = dict(zip(sb.symbol, sb.name))
status = dict(zip(sb.symbol, sb.list_status))

cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                      if x.strip()])


def max_jump(sym: str) -> float:
    ex = "SH" if sym.startswith(("6", "9")) else "SZ"
    p = Q / "features" / f"{sym}.{ex}" / "factor.day.bin"
    if not p.exists():
        return 1.0
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]
    ser = pd.Series(v, index=cal[s:s + len(v)]).dropna()
    if len(ser) < 50:
        return 1.0
    return float((ser / ser.shift(1)).max())


df = u[["symbol"]].copy()
df["name"] = df.symbol.map(name).fillna("")
df["list_status"] = df.symbol.map(status).fillna("")
df["delisting_a"] = pd.to_datetime(u.delisting_a, errors="coerce")
df["is_delisted"] = ((df.list_status == "D") | df.delisting_a.notna()
                     | (u.status_a == "D") | df.name.str.contains("退", na=False))
df["is_st"] = df.name.str.contains("ST", na=False)
df["jump"] = df.symbol.map(max_jump)
df["is_hs"] = df.jump >= 1.5

rng = np.random.default_rng(20261215)
df = df.sample(frac=1.0, random_state=20261215).reset_index(drop=True)
picked = []
for flag, cat, n in (("is_delisted", "delisted", 5), ("is_hs", "high_send", 5),
                     ("is_st", "ST", 5)):
    m = df[flag].copy()
    if cat == "high_send":
        m &= ~df.is_delisted
    if cat == "ST":
        m &= ~df.is_delisted & ~df.is_hs
    pool = df[m & ~df.symbol.isin([p[0] for p in picked])]
    for _, r in pool.head(n).iterrows():
        picked.append((r.symbol, cat, r["name"], round(r.jump, 3)))
# 常规：排除已选，优先长历史
pool = df[~df.symbol.isin([p[0] for p in picked]) & ~df.is_delisted & ~df.is_st]
for _, r in pool.head(5).iterrows():
    picked.append((r.symbol, "normal", r["name"], round(r.jump, 3)))

out = pd.DataFrame(picked, columns=["symbol", "category", "name", "max_factor_jump"])
out["ts_code"] = out.symbol + np.where(out.symbol.str.startswith(("6", "9")), ".SH", ".SZ")
out[["ts_code", "symbol", "category", "name", "max_factor_jump"]].to_csv(
    OUT / "sample_20.csv", index=False, encoding="utf-8-sig")
print(out.category.value_counts().to_dict())
print(out.to_string(index=False))
