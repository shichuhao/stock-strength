"""比较器反证 S/T：首日迁移率的强制规则（不允许两侧同为 NaN 或同为实数）.

S 两侧首日迁移率全部为 NaN            期望 FAIL（新连续运行应继承 Block 0 状态）
T 两侧首日迁移率全为相同有限值          期望 FAIL（原独立运行首日应为 NaN）
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
PY = sys.executable
SRC = ROOT / "output" / "formal_trial_block1"
WORK = ROOT / "output" / "_cmp_cases_st"
ROWS = []


def run_cmp(orig: Path, new: Path):
    r = subprocess.run([PY, str(ROOT / "compare_block1_rerun.py"),
                        "--orig", str(orig), "--new", str(new),
                        "--orig-block", "0", "--new-block", "1"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def mark(tag, name, expect_pass, rc, out):
    ok = (rc == 0) == expect_pass
    hit = next((ln for ln in out.splitlines()
                if ("首日仅" in ln and "迁移率" in ln)), "")
    ROWS.append((tag, name, "PASS" if ok else "FAIL", rc, hit[:110]))
    print(f"  {'✅' if ok else '❌'} {tag} {name}: rc={rc} 期望{'PASS' if expect_pass else 'FAIL'} "
          f"| {hit[:95]}")


def prep(name: str, fill_first_day: bool) -> tuple[Path, Path]:
    """orig=单块 block_00000；new=复制为 block_00001。可选把 new 首日填成实数。"""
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

    q = d / "blocks" / "stock_beta" / "block_00001.parquet"
    sb = pd.read_parquet(q)
    sb["block"] = 1                     # 新运行的第 2 块：块号标签必须是 1
    sb.to_parquet(q, index=False)
    if fill_first_day:
        p = n / "blocks" / "ts_stats" / "block_00001.parquet"
        ts = pd.read_parquet(p)
        dd = pd.to_datetime(ts["date"])
        ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.78
        ts.to_parquet(p, index=False)
    return o, n


def main() -> int:
    WORK.mkdir(parents=True, exist_ok=True)

    # S：两侧首日迁移率都是 NaN
    o, n = prep("S", fill_first_day=False)
    rc, out = run_cmp(o, n)
    mark("S", "两侧首日均为 NaN", False, rc, out)

    # T：两侧首日均为相同有限值（orig 也填，模拟"原运行首日本来就有实数"）
    o, n = prep("T", fill_first_day=True)
    p_o = o / "blocks" / "ts_stats" / "block_00000.parquet"
    ts = pd.read_parquet(p_o)
    dd = pd.to_datetime(ts["date"])
    ts.loc[dd == dd.min(), "bucket_migration_rate"] = 0.78   # 与 new 相同值
    ts.to_parquet(p_o, index=False)
    rc, out = run_cmp(o, n)
    mark("T", "两侧首日均为有限值", False, rc, out)

    print("\n================ 结论 ================")
    for tag, name, res, rc, note in ROWS:
        print(f"  {res:4s} {tag} {name:22s} rc={rc}  {note}")
    bad = [r for r in ROWS if r[2] != "PASS"]
    print(f"\n{'ALL CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
