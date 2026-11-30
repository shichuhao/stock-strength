"""Block 1 重算口径比较器：原独立运行 vs 120 日连续运行的 block 1.

规则（唯一允许的差异，**无条件强制**）：
    block 首日的 bucket_migration_rate：
        · 原独立运行：首日 48 个时点必须**全部为 NaN**（无前序分组状态）
        · 新连续运行：首日 48 个时点必须**全部为有限实数**（继承 Block 0 分组状态）
    满足则计为 48 格允许差异；不满足即违规。
    除此之外，任何字段、任何时点、任何数值差异（含 ±Inf、NaN 模式）都算违规。

结构校验（先于数值比较，任一不满足即拒绝）：
    · 两侧 (date, minute_slot) 各自唯一（duplicated == 0）
    · 行数相等
    · 键集合完全相等
    · 首日时点数 48 / 48
    · ts_stats 列集合双向相等
    · stock_beta 列集合双向相等，两侧 symbol 均不重复
    · beta_hist 数组集合一致（run_id 除外）

用法：
  python compare_block1_rerun.py --orig output/formal_trial_block1 --orig-block 0 \
      --new output/run_120d --new-block 1
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
import pandas as pd

KEY = ["date", "minute_slot"]
MIG = "bucket_migration_rate"


def parse():
    ap = argparse.ArgumentParser()
    ap.add_argument("--orig", required=True)
    ap.add_argument("--new", required=True)
    ap.add_argument("--orig-block", type=int, default=0)
    ap.add_argument("--new-block", type=int, required=True)
    ap.add_argument("--tol", type=float, default=0.0)
    return ap.parse_args()


def fail(msg: str) -> int:
    print(f"❌ {msg}")
    return 1


def arrays_equal(a: np.ndarray, b: np.ndarray) -> bool:
    if a.shape != b.shape:
        return False
    return bool(np.array_equal(a.astype(np.float64), b.astype(np.float64), equal_nan=True))


def main() -> int:
    a = parse()
    ob, nb = a.orig_block, a.new_block
    p_o = Path(a.orig) / "blocks"
    p_n = Path(a.new) / "blocks"

    ts_o = pd.read_parquet(p_o / "ts_stats" / f"block_{ob:05d}.parquet")
    ts_n = pd.read_parquet(p_n / "ts_stats" / f"block_{nb:05d}.parquet")
    for d in (ts_o, ts_n):
        d["date"] = pd.to_datetime(d["date"])

    # ---------- 0. 主键唯一性 / 行数 / 键集合 ----------
    for nm, d in (("原", ts_o), ("新", ts_n)):
        dup = int(d.duplicated(KEY).sum())
        if dup:
            return fail(f"{nm} ts_stats 存在重复主键 (date, minute_slot)：{dup} 行")
    if len(ts_o) != len(ts_n):
        return fail(f"ts_stats 行数不同：原 {len(ts_o)} / 新 {len(ts_n)}")
    so = set(map(tuple, ts_o[KEY].to_numpy()))
    sn = set(map(tuple, ts_n[KEY].to_numpy()))
    print(f"ts_stats 原 {len(ts_o)} 行 / 新 {len(ts_n)} 行")
    if so != sn:
        return fail(f"(date,slot) 网格不一致：仅原 {len(so - sn)}，仅新 {len(sn - so)}")

    # ---------- 1. 首日时点数 ----------
    first_day = ts_o["date"].min()
    n_first_total = int((ts_o["date"] == first_day).sum())
    n_first = int((ts_n["date"] == first_day).sum())
    print(f"首个交易日 {first_day.date()} 时点数：原 {n_first_total} / 新 {n_first}（要求 48 且一致）")
    if n_first != 48 or n_first_total != 48:
        return fail("首日时点数不是 48，可能存在额外缺失")

    # ---------- 2. 列集合双向相等 ----------
    cols = [c for c in ts_o.columns if c not in KEY]
    cols_n = [c for c in ts_n.columns if c not in KEY]
    if set(cols) != set(cols_n):
        miss, extra = sorted(set(cols) - set(cols_n)), sorted(set(cols_n) - set(cols))
        return fail(f"ts_stats 列集合不一致：缺 {miss} / 多 {extra}")

    m = ts_o[KEY + cols].merge(ts_n[KEY + cols], on=KEY, suffixes=("_o", "_n"))
    if len(m) != len(ts_o):
        return fail(f"merge 后行数 {len(m)} != {len(ts_o)}")

    is_first = (m["date"] == first_day).to_numpy()
    off_first = ~is_first
    violations: list[str] = []
    allowed = 0

    # ---------- 3. 逐列比较 ----------
    print("\n=== ts_stats 逐格比较 ===")
    for c in cols:
        if not (pd.api.types.is_numeric_dtype(ts_o[c]) and pd.api.types.is_numeric_dtype(ts_n[c])):
            violations.append(f"{c}: 非数值列（类型 {ts_o[c].dtype}/{ts_n[c].dtype}）")
            print(f"  {c:26s} ❌ 非数值列")
            continue
        x = pd.to_numeric(m[f"{c}_o"], errors="coerce").to_numpy(float)
        y = pd.to_numeric(m[f"{c}_n"], errors="coerce").to_numpy(float)
        x_nan, y_nan = np.isnan(x), np.isnan(y)
        x_inf, y_inf = np.isinf(x), np.isinf(y)
        x_fin, y_fin = np.isfinite(x), np.isfinite(y)
        n_diff = 0

        if c == MIG:
            # ===== 首日迁移率：无条件强制规则 =====
            n_orig_nan = int(np.isnan(x[is_first]).sum())
            n_new_fin = int(np.isfinite(y[is_first]).sum())
            if n_orig_nan != 48:
                violations.append(
                    f"{c}: 原独立运行首日仅 {n_orig_nan}/48 个迁移率为 NaN"
                    f"（预期全部 NaN：独立运行没有前序分组状态）")
            if n_new_fin != 48:
                kinds = []
                if int(np.isnan(y[is_first]).sum()):
                    kinds.append(f"NaN {int(np.isnan(y[is_first]).sum())}")
                if int(np.isinf(y[is_first]).sum()):
                    kinds.append(f"Inf {int(np.isinf(y[is_first]).sum())}")
                violations.append(
                    f"{c}: 新连续运行首日仅 {n_new_fin}/48 个迁移率为有限实数"
                    f"（应从 Block 0 继承分组状态；异常值：{'、'.join(kinds) or '非有限'}）")
            # 非首日必须逐格一致（NaN / Inf 位置与符号 / 数值）
            nm_bad = int((x_nan != y_nan)[off_first].sum())
            inf_pos_bad = int((x_inf != y_inf)[off_first].sum())
            both_inf = x_inf & y_inf & off_first
            inf_sign_bad = int((np.signbit(x) != np.signbit(y))[both_inf].sum())
            both = x_fin & y_fin & off_first
            dv = np.abs(x[both] - y[both])
            nv = int((dv > a.tol).sum())
            worst_off = float(dv.max()) if dv.size else 0.0
            if nm_bad or inf_pos_bad or inf_sign_bad or nv:
                violations.append(
                    f"{c}: 非首日不一致（NaN {nm_bad} / Inf 位置 {inf_pos_bad} / "
                    f"Inf 符号 {inf_sign_bad} / 数值 {nv}，max|Δ|={worst_off:.3e}）")
            if (n_orig_nan == 48 and n_new_fin == 48
                    and not (nm_bad or inf_pos_bad or inf_sign_bad or nv)):
                allowed += 48
            print(f"  {c:26s} 首日 原NaN {n_orig_nan}/48 → 新有限 {n_new_fin}/48"
                  f"  非首日差异 {nm_bad + inf_pos_bad + inf_sign_bad + nv}")
            continue

        # ===== 其余列：NaN / Inf / 有限值全量严格比较 =====
        if not np.array_equal(x_nan, y_nan):
            violations.append(
                f"{c}: NaN 模式不一致（仅原 {int((x_nan & ~y_nan).sum())} / 仅新 "
                f"{int((~x_nan & y_nan).sum())}）")
            n_diff += int((x_nan != y_nan).sum())
        if not np.array_equal(x_inf, y_inf):
            violations.append(f"{c}: Inf 模式不一致 {int((x_inf != y_inf).sum())} 处")
            n_diff += int((x_inf != y_inf).sum())
        elif x_inf.any():
            sb_ = int((np.signbit(x) != np.signbit(y))[x_inf].sum())
            if sb_:
                violations.append(f"{c}: Inf 符号不一致 {sb_} 处")
                n_diff += sb_
        both = x_fin & y_fin
        d = np.abs(x[both] - y[both])
        n_val = int((d > a.tol).sum())
        worst = float(d.max()) if d.size else 0.0
        if n_val:
            violations.append(f"{c}: {n_val} 处差异（max|Δ|={worst:.3e}）")
            n_diff += n_val
        print(f"  {c:26s} 差异 {n_diff:5d}  max|Δ|={worst:.3e}")

    # ---------- 4. stock_beta ----------
    print("\n=== stock_beta 逐股比较 ===")
    sb_o = pd.read_parquet(p_o / "stock_beta" / f"block_{ob:05d}.parquet")
    sb_n = pd.read_parquet(p_n / "stock_beta" / f"block_{nb:05d}.parquet")
    if set(sb_o.columns) != set(sb_n.columns):
        miss, extra = sorted(set(sb_o.columns) - set(sb_n.columns)), \
            sorted(set(sb_n.columns) - set(sb_o.columns))
        return fail(f"stock_beta 列集合不一致：缺 {miss} / 多 {extra}")
    for nm, d_ in (("原", sb_o), ("新", sb_n)):
        if int(d_["symbol"].duplicated().sum()) != 0:
            violations.append(f"stock_beta({nm}) 存在重复 symbol")
            print(f"  ❌ {nm} stock_beta 有重复 symbol")
    if set(sb_o.symbol) != set(sb_n.symbol):
        violations.append(f"stock_beta 股票集合不同：仅原 "
                          f"{len(set(sb_o.symbol) - set(sb_n.symbol))} / 仅新 "
                          f"{len(set(sb_n.symbol) - set(sb_o.symbol))}")
    else:
        # block 列是"运行内位置标签"（原运行=0，重算=1），不是统计值：
        # 各侧自校验等于自己的块号，不参与跨运行数值 diff
        for nm, d_, want in (("原", sb_o, ob), ("新", sb_n, nb)):
            if "block" not in d_.columns:
                violations.append(f"stock_beta({nm}) 缺 block 列（必需字段，缺失即拒绝）")
            elif not (pd.to_numeric(d_["block"]).to_numpy() == want).all():
                violations.append(f"stock_beta({nm}).block 并非全等于自身块号 {want}")
        j = sb_o.merge(sb_n, on="symbol", suffixes=("_o", "_n"))
        for c in [x for x in sb_o.columns if x != "symbol" and x != "block"]:
            if not (pd.api.types.is_numeric_dtype(sb_o[c])
                    and pd.api.types.is_numeric_dtype(sb_n[c])):
                violations.append(f"stock_beta.{c}: 非数值列，拒绝以 NaN 方式放过")
                continue
            x = pd.to_numeric(j[f"{c}_o"], errors="coerce").to_numpy(float)
            y = pd.to_numeric(j[f"{c}_n"], errors="coerce").to_numpy(float)
            if not np.array_equal(np.isnan(x), np.isnan(y)):
                violations.append(f"stock_beta.{c}: NaN 模式不一致")
                continue
            if not np.array_equal(np.isinf(x), np.isinf(y)):
                violations.append(f"stock_beta.{c}: Inf 模式不一致")
                continue
            if np.isinf(x).any() and not np.array_equal(
                    np.signbit(x[np.isinf(x)]), np.signbit(y[np.isinf(x)])):
                violations.append(f"stock_beta.{c}: Inf 符号不一致（+Inf vs -Inf）")
                continue
            both = np.isfinite(x) & np.isfinite(y)
            d = np.abs(x[both] - y[both])
            if d.size and float(d.max()) > a.tol:
                violations.append(f"stock_beta.{c}: max|Δ|={float(d.max()):.3e}")
        print(f"  {len(sb_o)} 只 / {len(sb_o.columns)} 列 已比较（列集合双向一致）")

    # ---------- 5. beta_hist ----------
    print("\n=== beta_hist 数组比较 ===")
    with np.load(p_o / "beta_hist" / f"block_{ob:05d}.npz") as zo, \
         np.load(p_n / "beta_hist" / f"block_{nb:05d}.npz") as zn:
        extra_k = set(zn.files) - set(zo.files) - {"run_id"}
        miss_k = set(zo.files) - set(zn.files) - {"run_id"}
        if extra_k or miss_k:
            violations.append(f"beta_hist 数组集合不一致：缺 {sorted(miss_k)} / 多 {sorted(extra_k)}")
        for k in ("years", "hist", "yint", "yfloat", "edges"):
            same = arrays_equal(zo[k], zn[k])
            print(f"  {k:8s} {'一致' if same else '不一致'}")
            if not same:
                violations.append(f"beta_hist.{k}: 数组不一致（含 Inf/NaN 与形状）")

    print("\n=== 结论 ===")
    print(f"允许的差异格数（首日迁移率 原48NaN → 新48有限实数）：{allowed}")
    if violations:
        print(f"❌ 违规 {len(violations)} 项：")
        for v in violations[:12]:
            print("   -", v)
        return 1
    print("✅ 首日迁移率 48 个时点全部由 NaN 变为有限实数；其余字段逐格一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
