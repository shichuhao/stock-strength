"""比较器反证 E–J：证明 compare_block1_rerun.py 的允许范围与字段校验是严的。

构造方式：以真实 Block 1（block_00000）为底，造出"原/新"两套目录，
把新运行的第 2 块命名为 block_00001，再逐项注入差异。

E 首日原 NaN -> 新实数            期望 PASS
F 首日原实数 -> 新实数（改数值）    期望 FAIL
G 首日原实数 -> 新 NaN            期望 FAIL
H 非首日迁移率变化                期望 FAIL
I 新文件增加额外统计列            期望 FAIL
J stock_beta 出现重复 symbol      期望 FAIL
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
    """orig 目录：单块 block_00000；可选把首日迁移率填成实数（用于 F/G）。"""
    d = WORK / name / "orig"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(SRC, d)
    if first_day_real:
        p = d / "blocks" / "ts_stats" / "block_00000.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        m = dd == dd.min()
        ts.loc[m, "bucket_migration_rate"] = 0.50
        ts.to_parquet(p, index=False)
    return d


def build_new(name: str, orig: Path, *, fill_first=0.78, first_real=False,
              extra_col=False, dup_symbol=False, mutate_nonfirst=None) -> Path:
    d = WORK / name / "new"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(orig, d)
    for sub, ext in (("ts_stats", "parquet"), ("stock_beta", "parquet"), ("beta_hist", "npz")):
        shutil.copy2(d / "blocks" / sub / f"block_00000.{ext}",
                     d / "blocks" / sub / f"block_00001.{ext}")

    p = d / "blocks" / "ts_stats" / "block_00001.parquet"
    ts = pd.read_parquet(p)
    dd = pd.to_datetime(ts["date"])
    first = dd.min()
    m = dd == first
    if not first_real:
        ts.loc[m, "bucket_migration_rate"] = fill_first       # 首日 NaN -> 实数
    if mutate_nonfirst is not None:
        ts.loc[~m, "bucket_migration_rate"] = mutate_nonfirst
    if extra_col:
        ts["ic_EXTRA_h5"] = 0.0
    ts.to_parquet(p, index=False)

    if dup_symbol:
        q = d / "blocks" / "stock_beta" / "block_00001.parquet"
        sb = pd.read_parquet(q)
        sb = pd.concat([sb, sb.head(1)], ignore_index=True)
        sb.to_parquet(q, index=False)
    return d


def run_cmp(orig: Path, new: Path, new_block: int = 1) -> tuple[int, str]:
    r = subprocess.run([PY, str(ROOT / "compare_block1_rerun.py"),
                        "--orig", str(orig), "--new", str(new),
                        "--orig-block", "0", "--new-block", str(new_block)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def mark(tag, name, expect_pass, rc, out):
    ok = (rc == 0) == expect_pass
    tail = [ln for ln in out.strip().splitlines() if ln.strip()][-1:] or [""]
    ROWS.append((tag, name, "PASS" if ok else "FAIL", rc, tail[0][:90]))
    print(f"  {'✅' if ok else '❌'} {tag} {name}: rc={rc} 期望{'PASS' if expect_pass else 'FAIL'} | {tail[0][:80]}")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    # E：原首日 NaN -> 新实数
    o = build_orig("E", first_day_real=False)
    n = build_new("E", o)
    rc, out = run_cmp(o, n); mark("E", "首日 NaN->实数", True, rc, out)

    # F：原首日实数 -> 新实数但改值
    o = build_orig("F", first_day_real=True)
    n = build_new("F", o, first_real=True)
    p = n / "blocks" / "ts_stats" / "block_00001.parquet"
    ts = pd.read_parquet(p); dd = pd.to_datetime(ts["date"]); m = dd == dd.min()
    ts.loc[m, "bucket_migration_rate"] = 0.55          # 原 0.50 -> 新 0.55
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("F", "首日实数改值", False, rc, out)

    # G：原首日实数 -> 新 NaN
    o = build_orig("G", first_day_real=True)
    n = build_new("G", o, first_real=True)
    p = n / "blocks" / "ts_stats" / "block_00001.parquet"
    ts = pd.read_parquet(p); dd = pd.to_datetime(ts["date"]); m = dd == dd.min()
    ts.loc[m, "bucket_migration_rate"] = np.nan
    ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n); mark("G", "首日实数->NaN", False, rc, out)

    # H：非首日迁移率被填/改
    o = build_orig("H", first_day_real=False)
    n = build_new("H", o, mutate_nonfirst=0.42)
    rc, out = run_cmp(o, n); mark("H", "非首日迁移率变化", False, rc, out)

    # I：新数据多出列
    o = build_orig("I", first_day_real=False)
    n = build_new("I", o, extra_col=True)
    rc, out = run_cmp(o, n); mark("I", "新文件多出统计列", False, rc, out)

    # J：stock_beta 重复 symbol
    o = build_orig("J", first_day_real=False)
    n = build_new("J", o, dup_symbol=True)
    rc, out = run_cmp(o, n); mark("J", "stock_beta 重复 symbol", False, rc, out)

    print("\n================ 反证结论 ================")
    for tag, name, res, rc, note in ROWS:
        print(f"  {res:4s} {tag} {name:22s} rc={rc}  {note}")
    bad = [r for r in ROWS if r[2] != "PASS"]
    print(f"\n{'ALL CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
