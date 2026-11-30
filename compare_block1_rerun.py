"""Block 1 重算口径比较器：原独立运行 vs 120 日连续运行的 block 1.

严格规则（对应验收约束）：
  允许的差异**只有一处**——block 首日的 bucket_migration_rate：
    · 原运行首日 prev_buckets=None -> 该列在首日为 NaN
    · 120 日运行首日继承前块末状态 -> 该列首日为实数
  除此外任何字段、任何日期、任何时点的差异都算违规。

比较内容：
  ts_stats      按 (date, minute_slot) 对齐，逐格比较全部数值列
  stock_beta    按 symbol 对齐，逐列比较
  beta_hist     years / hist / yint / yfloat / edges（run_id 按设计不同，不比）
另外强制：新运行首日的 48 个时点必须齐全，不得出现额外缺失。

用法：
  python compare_block1_rerun.py --orig output/formal_trial_block1 \
      --new output/run_120d --new-block 1
  # 自测（同一个目录比自己，应 0 差异）
  python compare_block1_rerun.py --orig X --new X --new-block 0
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd


def parse():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orig", required=True, help="原独立运行的输出目录")
    ap.add_argument("--new", required=True, help="120 日连续运行的输出目录")
    ap.add_argument("--orig-block", type=int, default=0)
    ap.add_argument("--new-block", type=int, required=True)
    ap.add_argument("--tol", type=float, default=0.0,
                    help="数值容差，默认 0（要求逐位相同）")
    return ap.parse_args()


def _num(df: pd.DataFrame, cols) -> pd.DataFrame:
    return df[cols].apply(pd.to_numeric, errors="coerce")


def main() -> int:
    a = parse()
    ob, nb = a.orig_block, a.new_block
    p_o = Path(a.orig) / "blocks"
    p_n = Path(a.new) / "blocks"

    ts_o = pd.read_parquet(p_o / "ts_stats" / f"block_{ob:05d}.parquet")
    ts_n = pd.read_parquet(p_n / "ts_stats" / f"block_{nb:05d}.parquet")
    key = ["date", "minute_slot"]
    for d in (ts_o, ts_n):
        d["date"] = pd.to_datetime(d["date"])

    so = set(map(tuple, ts_o[key].to_numpy()))
    sn = set(map(tuple, ts_n[key].to_numpy()))
    print(f"ts_stats 原 {len(ts_o)} 行 / 新 {len(ts_n)} 行")
    if so != sn:
        print(f"❌ (date,slot) 网格不一致：仅原 {len(so - sn)}，仅新 {len(sn - so)}")
        return 1

    first_day = ts_o["date"].min()
    n_first = int((ts_n["date"] == first_day).sum())
    n_first_total = int((ts_o["date"] == first_day).sum())
    print(f"首个交易日 {first_day.date()} 时点数：原 {n_first_total} / 新 {n_first}（要求 48 且一致）")
    if n_first != 48 or n_first_total != 48:
        print("❌ 首日时点数不是 48，可能存在额外缺失")
        return 1

    cols = [c for c in ts_o.columns if c not in ("date", "minute_slot")]
    cols_n = [c for c in ts_n.columns if c not in ("date", "minute_slot")]
    miss = set(cols) - set(cols_n)
    extra = set(cols_n) - set(cols)
    if miss:
        print(f"❌ 新运行缺列：{sorted(miss)}")
        return 1
    if extra:
        print(f"❌ 新运行多出列（字段集合必须完全一致）：{sorted(extra)}")
        return 1
    common = cols

    m = ts_o[key + common].merge(ts_n[key + common], on=key, suffixes=("_o", "_n"))
    assert len(m) == len(ts_o)

    violations, allowed = [], 0
    print("\n=== ts_stats 逐格比较 ===")
    for c in common:
        x = pd.to_numeric(m[f"{c}_o"], errors="coerce").to_numpy(float)
        y = pd.to_numeric(m[f"{c}_n"], errors="coerce").to_numpy(float)
        is_first = (m["date"] == first_day).to_numpy()
        nan_x, nan_y = np.isnan(x), np.isnan(y)
        # --- NaN 模式：唯一允许方向 = 首日 + bucket_migration_rate + 原 NaN -> 新实数 ---
        if not (nan_x == nan_y).all():
            orig_nan_new_ok = int((nan_x & ~nan_y).sum())
            orig_ok_new_nan = int((~nan_x & nan_y).sum())
            allowed_mask = ((nan_x & ~nan_y & is_first)
                            if c == "bucket_migration_rate" else np.zeros_like(nan_x))
            n_allowed = int(allowed_mask.sum())
            n_illegal_nan = orig_nan_new_ok - n_allowed
            if n_allowed:
                allowed += n_allowed
                if n_allowed != n_first_total:
                    violations.append(
                        f"{c}: 首日仅 {n_allowed}/{n_first_total} 个时点满足 NaN->实数，其余不合预期")
            if n_illegal_nan or orig_ok_new_nan:
                violations.append(
                    f"{c}: NaN 模式违规（非法 NaN->实数 {n_illegal_nan}，"
                    f"原实数->新 NaN {orig_ok_new_nan}）")

        # --- 有限值：任何列任何时点的数值差异都算违规（首日也不例外）---
        val = np.isfinite(x) & np.isfinite(y)
        d = np.abs(x[val] - y[val])
        n_diff = int((d > a.tol).sum())
        worst = float(d.max()) if d.size else 0.0
        if n_diff:
            if c == "bucket_migration_rate":
                n_first_diff = int((d[is_first[val]] > a.tol).sum())
                violations.append(
                    f"{c}: {n_diff} 处数值差异（首日 {n_first_diff} 处）max|Δ|={worst:.3e}；"
                    f"首日只允许 NaN->实数，已存在的实数不得改值")
            else:
                violations.append(f"{c}: {n_diff} 处差异（max|Δ|={worst:.3e}）")
        print(f"  {c:26s} 差异 {n_diff:5d}  max|Δ|={worst:.3e}"
              + ("  ← 首日迁移率（允许）" if c == "bucket_migration_rate" and n_diff else ""))

    # stock_beta
    print("\n=== stock_beta 逐股比较 ===")
    sb_o = pd.read_parquet(p_o / "stock_beta" / f"block_{ob:05d}.parquet")
    sb_n = pd.read_parquet(p_n / "stock_beta" / f"block_{nb:05d}.parquet")
    for nm, d_ in (("原", sb_o), ("新", sb_n)):
        if int(d_["symbol"].duplicated().sum()) != 0:
            violations.append(f"stock_beta({nm}) 存在重复 symbol")
            print(f"  ❌ {nm} stock_beta 有重复 symbol")
    extra_sb = set(sb_n.columns) - set(sb_o.columns)
    if extra_sb:
        violations.append(f"stock_beta 多出列：{sorted(extra_sb)}")
    if set(sb_o.symbol) != set(sb_n.symbol):
        violations.append(f"stock_beta 股票集合不同：仅原 {len(set(sb_o.symbol)-set(sb_n.symbol))} / "
                          f"仅新 {len(set(sb_n.symbol)-set(sb_o.symbol))}")
        print("  ❌ 股票集合不同")
    else:
        j = sb_o.merge(sb_n, on="symbol", suffixes=("_o", "_n"))
        for c in [x for x in sb_o.columns if x != "symbol" and x in sb_n.columns]:
            x = pd.to_numeric(j[f"{c}_o"], errors="coerce").to_numpy(float)
            y = pd.to_numeric(j[f"{c}_n"], errors="coerce").to_numpy(float)
            if not (np.isnan(x) == np.isnan(y)).all():
                violations.append(f"stock_beta.{c}: NaN 模式不一致")
                continue
            v = np.isfinite(x) & np.isfinite(y)
            d = np.abs(x[v] - y[v])
            if d.size and float(d.max()) > a.tol:
                violations.append(f"stock_beta.{c}: max|Δ|={float(d.max()):.3e}")
        print(f"  {len(sb_o)} 只 / {len(sb_o.columns)} 列 已比较")

    # beta_hist
    print("\n=== beta_hist 数组比较 ===")
    with np.load(p_o / "beta_hist" / f"block_{ob:05d}.npz") as zo, \
         np.load(p_n / "beta_hist" / f"block_{nb:05d}.npz") as zn:
        extra_k = set(zn.files) - set(zo.files) - {"run_id"}
        if extra_k:
            violations.append(f"beta_hist 多出数组：{sorted(extra_k)}")
        for k in ("years", "hist", "yint", "yfloat", "edges"):
            x, y = zo[k], zn[k]
            if x.shape != y.shape:
                violations.append(f"beta_hist.{k}: 形状 {x.shape} vs {y.shape}")
                continue
            d = np.abs(x.astype(np.float64) - y.astype(np.float64))
            worst = float(d.max()) if d.size else 0.0
            print(f"  {k:8s} max|Δ|={worst:.3e}")
            if worst > a.tol:
                violations.append(f"beta_hist.{k}: max|Δ|={worst:.3e}")

    print("\n=== 结论 ===")
    print(f"允许的差异格数（首日迁移率 NaN->实数）：{allowed}")
    if violations:
        print(f"❌ 违规 {len(violations)} 项：")
        for v in violations[:12]:
            print("   -", v)
        return 1
    print("✅ 除首日迁移率外，全部字段逐格一致；首日 48 时点齐全")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
