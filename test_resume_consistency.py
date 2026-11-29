"""断点状态回滚一致性对照（P0-1 证明，V2.4 扩展）.

场景（比"删块重跑"更严格）：
  目录 A：干净连续跑 3 块 + finalize。
  目录 B：跑 2 块后，删除 block 1 的三类产物与 checkpoint 末行，
          但**保留** state/after_block_00001.npz（模拟"状态已写、checkpoint 未写"的崩溃），
          续跑后再 finalize。

要求：B 续跑后与 A **逐字段一致**，覆盖
  ts_stats / stock_beta / beta_hist(hist,ystats,years,edges) / seen.npz(years,flags)
  / final 的 ic_daily / group_returns_daily / beta_diagnostics
（beta_hist 的 run_id 与状态快照的 meta 不比较：A/B 本就是两次独立运行）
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
BASE = ["--start", "2015-05-04", "--end", "2015-06-12", "--block-days", "10",
        "--limit-stocks", "200", "--workers", "4"]
A = ROOT / "output" / "ab_clean"
B = ROOT / "output" / "ab_resume"


def run(stage: str, out: Path, extra=()) -> int:
    cmd = [PY, str(ROOT / "backtest_runner.py"), "--stage", stage, *BASE,
           "--out", str(out), *extra]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    tail = [ln for ln in r.stdout.strip().splitlines() if ln.strip()]
    print("   " + (tail[-1] if tail else f"(no stdout) rc={r.returncode}"))
    if r.returncode != 0:
        print(r.stdout[-1500:], r.stderr[-1500:])
    return r.returncode


def cmp_frames(pa: Path, pb: Path, sort_col: str | None = "symbol"):
    if not (pa.exists() and pb.exists()):
        return False, np.nan, [f"缺文件 {pa.name}"]
    a, b = pd.read_parquet(pa), pd.read_parquet(pb)
    if sort_col and sort_col in a.columns:
        a = a.sort_values(sort_col).reset_index(drop=True)
        b = b.sort_values(sort_col).reset_index(drop=True)
    if a.shape != b.shape:
        return False, np.nan, [f"形状 {a.shape} vs {b.shape}"]
    worst, bad = 0.0, []
    for c in a.columns:
        if c in ("date", "symbol"):
            if not (a[c].astype(str).to_numpy() == b[c].astype(str).to_numpy()).all():
                bad.append(c)
            continue
        x = pd.to_numeric(a[c], errors="coerce").to_numpy(float)
        y = pd.to_numeric(b[c], errors="coerce").to_numpy(float)
        if not (np.isnan(x) == np.isnan(y)).all():
            bad.append(f"{c}(NaN模式)")
            continue
        m = np.isfinite(x) & np.isfinite(y)
        d = float(np.abs(x[m] - y[m]).max()) if m.any() else 0.0
        worst = max(worst, d)
        if d != 0.0:
            bad.append(f"{c}(max|Δ|={d:.3e})")
    return len(bad) == 0, worst, bad


def cmp_csv(pa: Path, pb: Path, by="date"):
    if not (pa.exists() and pb.exists()):
        return False, np.nan, [f"缺文件 {pa.name}"]
    a, b = pd.read_csv(pa), pd.read_csv(pb)
    keys = [by] if isinstance(by, str) else list(by)
    if all(k in a.columns for k in keys):
        a = a.sort_values(keys).reset_index(drop=True)
        b = b.sort_values(keys).reset_index(drop=True)
    if a.shape != b.shape:
        return False, np.nan, [f"形状 {a.shape} vs {b.shape}"]
    worst, bad = 0.0, []
    for c in a.columns:
        if not pd.api.types.is_numeric_dtype(a[c]):   # pandas 3 的 StringDtype 不被 np.issubdtype 接受
            if not (a[c].astype(str).to_numpy() == b[c].astype(str).to_numpy()).all():
                bad.append(c)
            continue
        x, y = a[c].to_numpy(float), b[c].to_numpy(float)
        if not (np.isnan(x) == np.isnan(y)).all():
            bad.append(f"{c}(NaN模式)")
            continue
        m = np.isfinite(x) & np.isfinite(y)
        d = float(np.abs(x[m] - y[m]).max()) if m.any() else 0.0
        worst = max(worst, d)
        if d != 0.0:
            bad.append(f"{c}(max|Δ|={d:.3e})")
    return len(bad) == 0, worst, bad


def main() -> int:
    for d in (A, B):
        if d.exists():
            shutil.rmtree(d)

    print("=== A: 干净连续 3 块 + finalize ===")
    if run("run", A) != 0:
        return 1
    if run("finalize", A) != 0:
        return 1
    print(f"   A checkpoint 行数 = {len((A / 'checkpoint.jsonl').read_text().splitlines())}")

    print("=== B: 跑 2 块后破坏 block1，再续跑 ===")
    if run("run", B, ["--max-blocks", "2"]) != 0:
        return 1
    for f in ("blocks/ts_stats/block_00001.parquet",
              "blocks/stock_beta/block_00001.parquet",
              "blocks/beta_hist/block_00001.npz"):
        p = B / f
        if p.exists():
            p.unlink()
    ck = B / "checkpoint.jsonl"
    lines = [ln for ln in ck.read_text(encoding="utf-8").splitlines() if ln.strip()]
    ck.write_text("\n".join(lines[:1]) + "\n", encoding="utf-8")
    assert (B / "state" / "after_block_00001.npz").exists(), "应保留超前快照以复现风险"
    print("   B: 保留 after_block_00001.npz（超前快照），checkpoint 截到 1 行")
    if run("run", B, ["--resume"]) != 0:
        return 1
    if run("finalize", B) != 0:
        return 1

    ok_all = True
    print("\n=== 块级逐字段 ===")
    for bi in range(3):
        for sub in ("ts_stats", "stock_beta"):
            ok, worst, bad = cmp_frames(A / "blocks" / sub / f"block_{bi:05d}.parquet",
                                        B / "blocks" / sub / f"block_{bi:05d}.parquet")
            ok_all &= ok
            print(f"  {'✅' if ok else '❌'} block{bi} {sub:11s} max|Δ|={worst:.3e}"
                  + ("" if ok else f"  {bad[:4]}"))

    print("\n=== beta_hist（hist / yint / yfloat / years / edges）===")
    for bi in range(3):
        pa = A / "blocks" / "beta_hist" / f"block_{bi:05d}.npz"
        pb = B / "blocks" / "beta_hist" / f"block_{bi:05d}.npz"
        with np.load(pa) as za, np.load(pb) as zb:
            worst, bad = 0.0, []
            for k in ("hist", "yint", "yfloat", "years", "edges"):
                xa, xb = za[k], zb[k]
                if xa.shape != xb.shape:
                    bad.append(f"{k}(shape {xa.shape} vs {xb.shape})")
                    continue
                d = float(np.abs(xa.astype(np.float64) - xb.astype(np.float64)).max())
                worst = max(worst, d)
                if d != 0.0:
                    bad.append(f"{k}(max|Δ|={d:.3e})")
            ra, rb = str(za["run_id"][0]), str(zb["run_id"][0])
        ok = len(bad) == 0
        ok_all &= ok
        print(f"  {'✅' if ok else '❌'} block{bi} beta_hist  max|Δ|={worst:.3e} "
              f"(run_id A={ra} B={rb}，按设计不同)" + ("" if ok else f"  {bad}"))

    print("\n=== seen.npz（years / flags）===")
    with np.load(A / "state" / "seen.npz") as za, np.load(B / "state" / "seen.npz") as zb:
        ya, yb = za["years"], zb["years"]
        fa, fb = za["flags"], zb["flags"]
    ok = bool(np.array_equal(ya, yb) and np.array_equal(fa, fb))
    ok_all &= ok
    print(f"  {'✅' if ok else '❌'} seen.npz  years 一致={np.array_equal(ya, yb)} "
          f"flags 一致={np.array_equal(fa, fb)} shape={fa.shape}")

    print("\n=== final 汇总 ===")
    for name, key in (("ic_daily.csv", "date"),
                      ("group_returns_daily.csv", "date"),
                      ("migration_daily.csv", "date"),
                      ("beta_diagnostics.csv", "year"),
                      ("beta_by_stock_block.csv", ["block", "symbol"])):
        ok, worst, bad = cmp_csv(A / "final" / name, B / "final" / name, key)
        ok_all &= ok
        print(f"  {'✅' if ok else '❌'} {name:26s} max|Δ|={worst:.3e}"
              + ("" if ok else f"  {bad[:3]}"))

    print(f"\nRESULT: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


if __name__ == "__main__":
    raise SystemExit(main())
