"""核对 118+24=142 与 73+49=122 的 4 条差异去向。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

v = pd.read_csv(OUT / "p0_v11_ledger.csv", dtype={"stock": str})
p0 = pd.read_csv(OUT / "p0_final_ledger.csv", dtype={"stock": str})
fin = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})

p0_ok = p0[p0.verification_status.isin(["verified", "changed"])].copy()
p0_ok = p0_ok[p0_ok.new_value.notna()]
v_ok = v[v.v11_value.notna()]
gap = p0_ok.merge(v_ok[["stock", "year"]], on=["stock", "year"], how="left", indicator=True)
lost = gap[gap._merge == "left_only"].copy()

print("P0 有值:", len(p0_ok), "| v11 有值:", len(v_ok), "| 差:", len(lost))
rows = []
for r in lost.itertuples(index=False):
    f = fin[(fin.stock == r.stock) & (fin.year == int(r.year))]
    st = f.status.iloc[0] if len(f) else "NOT_IN_FINAL"
    val = f.value.iloc[0] if len(f) else None
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "p0_value": r.new_value, "v11_value": None,
                 "final_status": st, "final_value": val})
df = pd.DataFrame(rows)
print(df.to_string(index=False))
df.to_csv(OUT / "reconcile_4.csv", index=False, encoding="utf-8-sig")

print("\n最终台账状态:", fin.status.value_counts().to_dict())
print("最终可用:", int(fin.value.notna().sum()))
