"""比较器反证 P/Q/R：补 stock_beta 的 Inf 符号与非数值列。

P stock_beta 原 +Inf -> 新 -Inf    期望 FAIL
Q stock_beta 原 -Inf -> 新 +Inf    期望 FAIL
R 新 ts_stats 数值列出现字符串     期望 FAIL（拒绝以 NaN 放过）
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
WORK = ROOT / "output" / "_cmp_cases_pqr"
ROWS = []


def setup(name: str) -> tuple[Path, Path]:
    o = WORK / name / "orig"
    n = WORK / name / "new"
    for d in (o, n):
        if d.exists():
            shutil.rmtree(d)
    shutil.copytree(SRC, o)
    shutil.copytree(SRC, n)
    for sub, ext in (("ts_stats", "parquet"), ("stock_beta", "parquet"), ("beta_hist", "npz")):
        shutil.copy2(n / "blocks" / sub / f"block_00000.{ext}",
                     n / "blocks" / sub / f"block_00001.{ext}")
    # 基准：首日迁移率 NaN -> 0.78（合法，避免无关违规干扰）
    for d in (o, n):
        p = d / "blocks" / "ts_stats" / f"block_{'00000' if d == o else '00001'}.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        if d == n:
            ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.78
            ts.to_parquet(p, index=False)
    return o, n


def run_cmp(o: Path, n: Path):
    r = subprocess.run([PY, str(ROOT / "compare_block1_rerun.py"),
                        "--orig", str(o), "--new", str(n),
                        "--orig-block", "0", "--new-block", "1"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def mark(tag, name, expect_pass, rc, out, needle=""):
    hit = needle in out if needle else True
    ok = ((rc == 0) == expect_pass) and hit
    lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
    msg = next((ln for ln in lines if needle and needle in ln), "")
    if not msg:
        msg = next((ln for ln in lines if "❌" in ln), lines[-1] if lines else "")
    ROWS.append((tag, name, "PASS" if ok else "FAIL", rc, msg[:100]))
    print(f"  {'✅' if ok else '❌'} {tag} {name}: rc={rc} 期望{'PASS' if expect_pass else 'FAIL'} "
          f"| {msg[:85]}")


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    # P：原 +Inf -> 新 -Inf
    o, n = setup("P")
    for d, sign, blk in ((o, 1.0, "00000"), (n, -1.0, "00001")):
        q = d / "blocks" / "stock_beta" / f"block_{blk}.parquet"
        sb = pd.read_parquet(q)
        sb["beta_mean"] = sb["beta_mean"].astype(float)
        sb.loc[sb.index[0], "beta_mean"] = sign * np.inf
        sb.to_parquet(q, index=False)
    rc, out = run_cmp(o, n)
    mark("P", "原 +Inf -> 新 -Inf", False, rc, out, "Inf 符号不一致")

    # Q：原 -Inf -> 新 +Inf
    o, n = setup("Q")
    for d, sign, blk in ((o, -1.0, "00000"), (n, 1.0, "00001")):
        q = d / "blocks" / "stock_beta" / f"block_{blk}.parquet"
        sb = pd.read_parquet(q)
        sb["beta_mean"] = sb["beta_mean"].astype(float)
        sb.loc[sb.index[0], "beta_mean"] = sign * np.inf
        sb.to_parquet(q, index=False)
    rc, out = run_cmp(o, n)
    mark("Q", "原 -Inf -> 新 +Inf", False, rc, out, "Inf 符号不一致")

    # R：两侧新增一个字符串列（非数值列必须被拒绝，而不是被 coerce 成 NaN 放过）
    o, n = setup("R")
    for d, blk in ((o, "00000"), (n, "00001")):
        q = d / "blocks" / "ts_stats" / f"block_{blk}.parquet"
        ts = pd.read_parquet(q)
        ts["note_col"] = "x"
        ts.to_parquet(q, index=False)
    rc, out = run_cmp(o, n)
    mark("R", "新增非数值列 note_col", False, rc, out, "非数值列")

    print("\n================ 结论 ================")
    for tag, name, res, rc, note in ROWS:
        print(f"  {res:4s} {tag} {name:24s} rc={rc}  {note[:80]}")
    bad = [r for r in ROWS if r[2] != "PASS"]
    print(f"\n{'ALL CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
