"""比较器反证 E–O：证明 compare_block1_rerun.py 的允许范围与结构校验是严的。

E 首日原 NaN -> 新有限实数            期望 PASS
F 首日原实数 -> 新实数（改值）         期望 FAIL
G 首日原实数 -> 新 NaN               期望 FAIL
H 非首日迁移率变化                    期望 FAIL
I 新 ts_stats 多出统计列               期望 FAIL
J 新 stock_beta 重复 symbol           期望 FAIL
K 首日原 NaN -> 新 +Inf               期望 FAIL
L 任意 IC 原有限值 -> 新 +Inf           期望 FAIL
M 新 stock_beta 删除原有一列            期望 FAIL
N 新 ts_stats 出现重复主键              期望 FAIL
O beta_hist 数组出现 Inf 不一致          期望 FAIL
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
PY = sys.executable
SRC = ROOT / "output" / "formal_trial_block1"
WORK = ROOT / "output" / "_cmp_cases"
ROWS = []


def build_orig(name: str, first_day_real: bool) -> Path:
    d = WORK / name / "orig"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(SRC, d)
    if first_day_real:
        p = d / "blocks" / "ts_stats" / "block_00000.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.50
        ts.to_parquet(p, index=False)
    return d


def build_new(name: str, orig: Path, **kw) -> Path:
    d = WORK / name / "new"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(orig, d)
    for sub, ext in (("ts_stats", "parquet"), ("stock_beta", "parquet"), ("beta_hist", "npz")):
        shutil.copy2(d / "blocks" / sub / f"block_00000.{ext}",
                     d / "blocks" / sub / f"block_00001.{ext}")
    # 新运行的第 2 块：块号标签必须是 1（循环结束后统一改，避免读尚未复制的文件）
    q = d / "blocks" / "stock_beta" / "block_00001.parquet"
    sb = pd.read_parquet(q)
    sb["block"] = 1
    sb.to_parquet(q, index=False)
    if kw.get("fill_first") is not None:
        p = d / "blocks" / "ts_stats" / "block_00001.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        ts.loc[dd == dd.min(), "bucket_migration_rate"] = kw["fill_first"]
        ts.to_parquet(p, index=False)
    return d


def ts_path(d: Path) -> Path:
    return d / "blocks" / "ts_stats" / "block_00001.parquet"


def run_cmp(orig: Path, new: Path) -> tuple[int, str]:
    r = subprocess.run([PY, str(ROOT / "compare_block1_rerun.py"),
                        "--orig", str(orig), "--new", str(new),
                        "--orig-block", "0", "--new-block", "1"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def mark(tag, name, expect_pass, rc, out):
    ok = (rc == 0) == expect_pass
    lines = [ln for ln in out.strip().splitlines() if ln.strip()]
    hit = next((ln for ln in lines if ("❌" in ln or "✅" in ln)), lines[-1] if lines else "")
    ROWS.append((tag, name, "PASS" if ok else "FAIL", rc, hit[:100]))
    print(f"  {'✅' if ok else '❌'} {tag} {name}: rc={rc} 期望{'PASS' if expect_pass else 'FAIL'} | {hit[:80]}")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    # E
    o = build_orig("E", False); n = build_new("E", o, fill_first=0.78)
    rc, out = run_cmp(o, n); mark("E", "首日 NaN->实数", True, rc, out)

    # F
    o = build_orig("F", True); n = build_new("F", o)
    p = ts_path(n); ts = pd.read_parquet(p); dd = pd.to_datetime(ts["date"])
    ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.55
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("F", "首日实数改值", False, rc, out)

    # G
    o = build_orig("G", True); n = build_new("G", o)
    p = ts_path(n); ts = pd.read_parquet(p); dd = pd.to_datetime(ts["date"])
    ts.loc[dd == dd.min(), "bucket_migration_rate"] = np.nan
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("G", "首日实数->NaN", False, rc, out)

    # H
    o = build_orig("H", False); n = build_new("H", o, fill_first=0.78)
    p = ts_path(n); ts = pd.read_parquet(p); dd = pd.to_datetime(ts["date"])
    ts.loc[dd != dd.min(), "bucket_migration_rate"] = 0.42
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("H", "非首日迁移率变化", False, rc, out)

    # I
    o = build_orig("I", False); n = build_new("I", o, fill_first=0.78)
    p = ts_path(n); ts = pd.read_parquet(p); ts["ic_EXTRA_h5"] = 0.0
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("I", "新文件多出统计列", False, rc, out)

    # J
    o = build_orig("J", False); n = build_new("J", o, fill_first=0.78)
    q = n / "blocks" / "stock_beta" / "block_00001.parquet"
    sb = pd.read_parquet(q); pd.concat([sb, sb.head(1)], ignore_index=True).to_parquet(q, index=False)
    rc, out = run_cmp(o, n); mark("J", "stock_beta 重复 symbol", False, rc, out)

    # K 首日 NaN -> +Inf
    o = build_orig("K", False); n = build_new("K", o, fill_first=np.inf)
    rc, out = run_cmp(o, n); mark("K", "首日 NaN->+Inf", False, rc, out)

    # L 任意 IC 有限 -> +Inf
    o = build_orig("L", False); n = build_new("L", o, fill_first=0.78)
    p = ts_path(n); ts = pd.read_parquet(p)
    ic = [c for c in ts.columns if c.startswith("ic_")][0]
    ts.loc[ts.index[200], ic] = np.inf
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("L", f"{ic} 有限->+Inf", False, rc, out)

    # M 新 stock_beta 删除一列
    o = build_orig("M", False); n = build_new("M", o, fill_first=0.78)
    q = n / "blocks" / "stock_beta" / "block_00001.parquet"
    pd.read_parquet(q).drop(columns=["beta_std"]).to_parquet(q, index=False)
    rc, out = run_cmp(o, n); mark("M", "stock_beta 缺一列", False, rc, out)

    # N 新 ts_stats 重复主键
    o = build_orig("N", False); n = build_new("N", o, fill_first=0.78)
    p = ts_path(n); ts = pd.read_parquet(p)
    pd.concat([ts, ts.head(1)], ignore_index=True).to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("N", "ts_stats 重复主键", False, rc, out)

    # O beta_hist 出现 Inf 不一致
    o = build_orig("O", False); n = build_new("O", o, fill_first=0.78)
    bp = n / "blocks" / "beta_hist" / "block_00001.npz"
    with np.load(bp) as z:
        arr = {k: z[k] for k in z.files}
    arr["yfloat"] = arr["yfloat"].astype(np.float64).copy()
    arr["yfloat"][0, 0] = np.inf
    np.savez_compressed(bp, **arr)
    rc, out = run_cmp(o, n); mark("O", "beta_hist yfloat 出现 Inf", False, rc, out)

    print("\n================ 反证结论 ================")
    for tag, name, res, rc, note in ROWS:
        print(f"  {res:4s} {tag} {name:26s} rc={rc}  {note[:80]}")
    bad = [r for r in ROWS if r[2] != "PASS"]
    print(f"\n{'ALL CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
