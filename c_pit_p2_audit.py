"""P2 验收审计：状态、完整性、可追溯、资格未动。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
d = pd.read_csv(OUT / "p2_download_result.csv", dtype={"stock_code": str, "art_code": str})
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})

# 30 条记录各自的状态
rec = d.groupby(["stock_code", "fiscal_year"]).agg(
    n_rows=("art_code", "size"),
    n_batch=("download_action", lambda s: int((s == "batch_download").sum())),
    n_done=("status", lambda s: int(s.isin(["cached", "downloaded"]).sum())),
    n_fail=("status", lambda s: int((s == "failed").sum())),
    n_iso=("status", lambda s: int((s == "isolated_high_cost").sum())),
    is_high=("is_high_cost", "first"),
).reset_index()
print("记录数:", len(rec))
print("全部有明确状态:", bool((rec.n_done + rec.n_fail + rec.n_iso == rec.n_rows).all()))
print("有失败:", int(rec.n_fail.sum()), "| 隔离记录:", rec[rec.is_high].stock_code.tolist())

# 完整性
bad = []
for r in d.itertuples(index=False):
    if r.status not in ("cached", "downloaded"):
        continue
    p = Path(r.path)
    if not p.exists() or p.stat().st_size < 1000 or not p.read_bytes()[:4] == b"%PDF":
        bad.append(r.art_code); continue
    if hashlib.sha256(p.read_bytes()).hexdigest() != r.sha256:
        bad.append(r.art_code)
print("完整性失败:", bad)

# 可追溯
print("每行有 art_code:", bool((d[d.status.isin(['cached','downloaded','failed'])].art_code.str.len() > 0).all()))
print("唯一成功 PDF:", d[d.status.isin(['cached','downloaded'])].art_code.nunique())

# 基线未动
print("pit_eligible:", int(base.pit_eligible.sum()), "| eligibility:", base.dim_eligibility.value_counts().to_dict())
print("eligible 数:", int((base.dim_eligibility == "eligible").sum()))
