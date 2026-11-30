"""比较器反证 U/V：
U stock_beta 两侧同一列都变成相同非数值内容     期望 FAIL（dtype 前置检查）
V 迁移率非首日 +Inf -> -Inf（位置相同）         期望 FAIL（Inf 符号检查）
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
WORK = ROOT / "output" / "_cmp_cases_uv"
ROWS = []


def run_cmp(orig: Path, new: Path):
    r = subprocess.run([PY, str(ROOT / "compare_block1_rerun.py"),
                        "--orig", str(orig), "--new", str(new),
                        "--orig-block", "0", "--new-block", "1"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def mark(tag, name, expect_pass, rc, out, needle=""):
    hit = needle in out if needle else True
    ok = ((rc == 0) == expect_pass) and hit
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    msg = next((ln for ln in lines if needle and needle in ln), "")
    if not msg:
        msg = next((ln for ln in lines if "❌" in ln or "✅" in ln), lines[-1] if lines else "")
    ROWS.append((tag, name, "PASS" if ok else "FAIL", rc, msg[:110]))
    print(f"  {'✅' if ok else '❌'} {tag} {name}: rc={rc} 期望{'PASS' if expect_pass else 'FAIL'} "
          f"| {msg[:90]}")


def base_pair(name: str) -> tuple[Path, Path]:
    """orig=block_00000；new=block_00001（同数据）+ 首日迁移率 0.78（合法方向）。"""
    o = WORK / name / "orig"
    n = WORK / name / "new"
    for d in (o, n):
        if d.exists():
            shutil.rmtree(d)
    shutil.copytree(SRC, o)
    shutil.copytree(SRC, n)
    # 新运行的第 2 块：先用 block_00000 的数据占位（再按用例注入差异）
    for sub, ext in (("ts_stats", "parquet"), ("stock_beta", "parquet"), ("beta_hist", "npz")):
        shutil.copy2(n / "blocks" / sub / f"block_00000.{ext}",
                     n / "blocks" / sub / f"block_00001.{ext}")
    q = n / "blocks" / "stock_beta" / "block_00001.parquet"
    sb = pd.read_parquet(q)
    sb["block"] = 1                     # 新运行的第 2 块：块号标签必须是 1
    sb.to_parquet(q, index=False)
    p = n / "blocks" / "ts_stats" / "block_00001.parquet"
    ts = pd.read_parquet(p)
    dd = pd.to_datetime(ts["date"])
    ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.78
    ts.to_parquet(p, index=False)
    return o, n


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    # U：stock_beta 两侧同一列都变成相同的字符串内容（数值 dtype 丢失）
    o, n = base_pair("U")
    for d, blk in ((o, "00000"), (n, "00001")):
        q = d / "blocks" / "stock_beta" / f"block_{blk}.parquet"
        sb = pd.read_parquet(q)
        sb["beta_mean"] = sb["beta_mean"].astype(float).map(lambda v: f"{v:.9f}")  # 变成字符串列
        sb.to_parquet(q, index=False)
    rc, out = run_cmp(o, n)
    mark("U", "stock_beta 两侧同列均非数值", False, rc, out, "非数值列")

    # V：迁移率非首日 +Inf -> -Inf（位置相同、符号相反）
    o, n = base_pair("V")
    dd_o = pd.to_datetime(pd.read_parquet(o / "blocks/ts_stats/block_00000.parquet")["date"])
    first = dd_o.min()
    for d, sign, blk in ((o, 1.0, "00000"), (n, -1.0, "00001")):
        p = d / "blocks" / "ts_stats" / f"block_{blk}.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        off = dd != first
        idx = ts.index[off][100]                      # 任取一个非首日格子
        ts.loc[idx, "bucket_migration_rate"] = sign * np.inf
        ts.to_parquet(p, index=False)
    rc, out = run_cmp(o, n)
    mark("V", "非首日 +Inf -> -Inf", False, rc, out, "Inf 符号")

    print("\n================ 结论 ================")
    for tag, name, res, rc, note in ROWS:
        print(f"  {res:4s} {tag} {name:28s} rc={rc}  {note[:85]}")
    bad = [r for r in ROWS if r[2] != "PASS"]
    print(f"\n{'ALL CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
