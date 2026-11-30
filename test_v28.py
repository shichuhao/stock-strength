"""V2.8 验收测试：7 项（单 worker 看门狗 4 / 真超时 resume 2 / seen 双向 2）。

测试 04 严格按第七轮意见重做：第一次必须真的超时失败，第二次必须真的补跑，
并且失败注入的股票代码从实际 universe.parquet 读取，不靠猜。
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
PY = sys.executable
RUNNER = ROOT / "backtest_runner.py"
ROWS: list[tuple[str, str, str]] = []


def sha16(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()[:16]


def run(args, env=None, timeout=90):
    e = dict(os.environ)
    if env:
        e.update(env)
    t0 = time.time()
    try:
        r = subprocess.run([PY, str(RUNNER), *args], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", env=e, timeout=timeout)
        return r.returncode, (r.stdout or "") + (r.stderr or ""), time.time() - t0
    except subprocess.TimeoutExpired as ex:
        out = ex.stdout or ""
        if isinstance(out, bytes):
            out = out.decode("utf-8", "replace")
        return 124, out, time.time() - t0


def mark(name: str, ok: bool, note: str) -> None:
    ROWS.append((name, "PASS" if ok else "FAIL", note))
    print(f"  {'✅' if ok else '❌'} {name}: {note}")


def cmpdir(a: Path, b: Path) -> tuple[bool, str]:
    """比较两次运行的块产物与 final CSV（忽略 run_id 元数据文件）。"""
    worst, bad = 0.0, []
    for sub in ("ts_stats", "stock_beta"):
        for p in sorted((a / "blocks" / sub).glob("*.parquet")):
            q = b / "blocks" / sub / p.name
            if not q.exists():
                bad.append(p.name)
                continue
            x, y = pd.read_parquet(p), pd.read_parquet(q)
            if "symbol" in x.columns:
                x = x.sort_values("symbol").reset_index(drop=True)
                y = y.sort_values("symbol").reset_index(drop=True)
            if x.shape != y.shape:
                bad.append(f"{p.name}:shape")
                continue
            for c in x.columns:
                if c in ("date", "symbol"):
                    if not (x[c].astype(str).to_numpy() == y[c].astype(str).to_numpy()).all():
                        bad.append(f"{p.name}:{c}")
                    continue
                u = pd.to_numeric(x[c], errors="coerce").to_numpy(float)
                v = pd.to_numeric(y[c], errors="coerce").to_numpy(float)
                if not (np.isnan(u) == np.isnan(v)).all():
                    bad.append(f"{p.name}:{c}:NaN")
                    continue
                m = np.isfinite(u) & np.isfinite(v)
                d = float(np.abs(u[m] - v[m]).max()) if m.any() else 0.0
                worst = max(worst, d)
                if d != 0:
                    bad.append(f"{p.name}:{c}:{d:.2e}")
    # --- NPZ：beta_hist / seen / seen_block（run_id 按设计不同，不参与比较）---
    for p in sorted((a / "blocks" / "beta_hist").glob("*.npz")):
        q = b / "blocks" / "beta_hist" / p.name
        if not q.exists():
            bad.append(p.name + ":missing")
            continue
        with np.load(p) as za, np.load(q) as zb:
            for k in ("hist", "yint", "yfloat", "years", "edges"):
                if k not in za.files or k not in zb.files:
                    bad.append(f"{p.name}:{k}:missing")
                    continue
                x, y = za[k], zb[k]
                if x.shape != y.shape:
                    bad.append(f"{p.name}:{k}:shape")
                    continue
                d = float(np.abs(x.astype(np.float64) - y.astype(np.float64)).max())                     if x.size else 0.0
                worst = max(worst, d)
                if d != 0:
                    bad.append(f"{p.name}:{k}:{d:.2e}")
    for rel in ["state/seen.npz"] + [f"state/seen_block/{x.name}"
                                     for x in sorted((a / "state" / "seen_block").glob("*.npz"))]:
        p, q = a / rel, b / rel
        if not (p.exists() and q.exists()):
            bad.append(rel + ":missing")
            continue
        with np.load(p) as za, np.load(q) as zb:
            for k in ("years", "flags"):
                if k not in za.files:
                    continue
                x, y = za[k], zb[k]
                if x.shape != y.shape:
                    bad.append(f"{rel}:{k}:shape")
                    continue
                d = int(np.abs(x.astype(np.int64) - y.astype(np.int64)).max()) if x.size else 0
                worst = max(worst, float(d))
                if d != 0:
                    bad.append(f"{rel}:{k}:{d}")

    for name in ("ic_daily.csv", "group_returns_daily.csv", "migration_daily.csv",
                 "beta_diagnostics.csv", "beta_by_stock_block.csv"):
        p, q = a / "final" / name, b / "final" / name
        if not (p.exists() and q.exists()):
            bad.append(name + ":missing")
            continue
        x, y = pd.read_csv(p), pd.read_csv(q)
        key = "year" if name == "beta_diagnostics.csv" else ("date" if "daily" in name else "block")
        if key in x.columns and key in y.columns:
            x = x.sort_values(key).reset_index(drop=True)
            y = y.sort_values(key).reset_index(drop=True)
        if x.shape != y.shape:
            bad.append(name + ":shape")
            continue
        for c in x.columns:
            if not pd.api.types.is_numeric_dtype(x[c]):
                if not (x[c].astype(str).to_numpy() == y[c].astype(str).to_numpy()).all():
                    bad.append(f"{name}:{c}")
                continue
            u, v = x[c].to_numpy(float), y[c].to_numpy(float)
            if not (np.isnan(u) == np.isnan(v)).all():
                bad.append(f"{name}:{c}:NaN")
                continue
            m = np.isfinite(u) & np.isfinite(v)
            d = float(np.abs(u[m] - v[m]).max()) if m.any() else 0.0
            worst = max(worst, d)
            if d != 0:
                bad.append(f"{name}:{c}:{d:.2e}")
    return (len(bad) == 0), (f"max|Δ|={worst:.3e}" if not bad else f"差异 {bad[:3]}")


def main() -> int:
    R = sha16(RUNNER)
    print(f"runner sha256 = {R}\n")
    d0 = ROOT / "output" / "v28_w1_normal"
    if d0.exists():
        shutil.rmtree(d0)
    BASE = ["--start", "2015-05-04", "--end", "2015-05-15", "--block-days", "10",
            "--limit-stocks", "5", "--workers", "1"]

    # 03) workers=1 正常跑（先做，拿到真实股票池）
    print("=== 03 workers=1 正常运行 ===")
    rc, log, sec = run(["--stage", "run", *BASE, "--out", str(d0)], timeout=120)
    mark("03 workers=1 正常", rc == 0, f"exit={rc}, {sec:.1f}s")
    uni = pd.read_parquet(d0 / "state" / "universe.parquet")
    sym = str(uni.sort_values("sidx")["symbol"].iloc[1])
    print(f"   实际股票池第 2 只 = {sym}（后面故障注入用它）")

    # 01) workers=1 + 永久 sleep
    print("=== 01 workers=1 + 永久 sleep ===")
    d = ROOT / "output" / "v28_w1_hang"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", *BASE, "--out", str(d)],
                       env={"BT_TEST_HANG": sym, "BT_STALL_TIMEOUT": "8"}, timeout=60)
    mark("01 w1 永久卡死有界退出", rc != 0 and sec < 45 and "无结果" in log,
         f"exit={rc}, {sec:.1f}s（限 45s）, 命中看门狗=" + str("无结果" in log))

    # 02) workers=1 + os._exit
    print("=== 02 workers=1 + os._exit ===")
    d = ROOT / "output" / "v28_w1_osexit"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", *BASE, "--out", str(d)],
                       env={"BT_TEST_OSEXIT": sym, "BT_STALL_TIMEOUT": "8"}, timeout=60)
    mark("02 w1 os._exit 有界退出", rc != 0 and sec < 45,
         f"exit={rc}, {sec:.1f}s（限 45s）")

    # 04) workers=0 启动前拒绝
    print("=== 04 workers=0 ===")
    d = ROOT / "output" / "v28_w0"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-05-15",
                        "--block-days", "10", "--limit-stocks", "3", "--workers", "0",
                        "--out", str(d)], timeout=30)
    mark("04 workers=0 拒绝", rc == 2 and "workers 必须 >= 1" in log, f"exit={rc}")

    # 05) 真超时后 resume
    print("=== 05 真超时后 resume ===")
    clean = ROOT / "output" / "v28_clean"
    fail = ROOT / "output" / "v28_timeout_resume"
    for x in (clean, fail):
        if x.exists():
            shutil.rmtree(x)
    RB = ["--start", "2015-05-04", "--end", "2015-06-12", "--block-days", "10",
          "--limit-stocks", "8", "--workers", "2"]
    rc_clean, _, _ = run(["--stage", "all", *RB, "--out", str(clean)], timeout=300)
    mark("05a 干净基线", rc_clean == 0, f"exit={rc_clean}")

    rc1, log1, sec1 = run(["--stage", "run", *RB, "--max-blocks", "1", "--out", str(fail)],
                          timeout=120)
    ck1 = fail / "checkpoint.jsonl"
    n1 = len([x for x in ck1.read_text(encoding="utf-8").splitlines() if x.strip()]) if ck1.exists() else 0
    uni2 = pd.read_parquet(fail / "state" / "universe.parquet")
    hang_sym = str(uni2.sort_values("sidx")["symbol"].iloc[2])   # 确定存在的股票

    rc2, log2, sec2 = run(["--stage", "run", *RB, "--resume", "--out", str(fail)],
                          env={"BT_TEST_HANG": hang_sym, "BT_STALL_TIMEOUT": "7"}, timeout=120)
    ck2 = fail / "checkpoint.jsonl"
    n2 = len([x for x in ck2.read_text(encoding="utf-8").splitlines() if x.strip()]) if ck2.exists() else 0
    watchdog_hit = ("无结果" in log2) or ("疑似子进程卡死" in log2)
    mark("05b 第一次确实超时失败", rc2 != 0 and watchdog_hit and n2 == n1,
         f"exit={rc2}, {sec2:.1f}s, 看门狗命中={watchdog_hit}, "
         f"checkpoint {n1}->{n2}（只保留连续完成块）, 注入股票={hang_sym}")

    rc3, log3, sec3 = run(["--stage", "run", *RB, "--resume", "--out", str(fail)], timeout=300)
    ran2 = "本次跑了 2 块" in log3
    ck3 = fail / "checkpoint.jsonl"
    n3 = len([x for x in ck3.read_text(encoding="utf-8").splitlines() if x.strip()]) if ck3.exists() else 0
    mark("05c 第二次真的补跑", rc3 == 0 and ran2 and n3 == 3,
         f"exit={rc3}, checkpoint={n3}, 日志含『本次跑了 2 块』={ran2}")

    rc4, _, _ = run(["--stage", "finalize", *RB, "--out", str(fail)], timeout=120)
    ok_cmp, note = cmpdir(clean, fail)
    mark("05d resume 与干净运行逐字段一致", rc4 == 0 and ok_cmp, note)

    # 06/07) 全局 seen 双向校验
    print("=== 06/07 全局 seen 多一个/少一个 True ===")
    for tag, do_add in (("globs_extra", True), ("globs_missing", False)):
        x = ROOT / "output" / f"v28_{tag}"
        if x.exists():
            shutil.rmtree(x)
        shutil.copytree(clean, x)
        p = x / "state" / "seen.npz"
        with np.load(p) as z:
            arr = {k: z[k].copy() for k in z.files}
        fl = arr["flags"].astype(bool)
        gyears = [int(y) for y in arr["years"]]
        if do_add:
            # 找一个块级为 False、全局也为 False 的槽位，人为加 True
            done = False
            for bp in sorted((x / "state" / "seen_block").glob("*.npz")):
                with np.load(bp) as bz:
                    bys, bf = [int(y) for y in bz["years"]], bz["flags"].astype(bool)
                for i, yy in enumerate(bys):
                    if yy in gyears and (~bf[i]).any():
                        fl[gyears.index(yy), int(np.argmax(~bf[i]))] = True
                        done = True
                        break
                if done:
                    break
        else:
            # 找一个块级为 True 的股票，把全局对应位清掉 -> 全局少一个 True
            done = False
            for bp in sorted((x / "state" / "seen_block").glob("*.npz")):
                with np.load(bp) as bz:
                    bys, bf = [int(y) for y in bz["years"]], bz["flags"].astype(bool)
                for i, yy in enumerate(bys):
                    if yy in gyears and bf[i].any():
                        fl[gyears.index(yy), int(np.argmax(bf[i]))] = False
                        done = True
                        break
                if done:
                    break
        arr["flags"] = fl
        np.savez_compressed(p, **arr)
        rc5, log5, _ = run(["--stage", "finalize", *RB, "--out", str(x)], timeout=120)
        hit = "全局 seen 与块级 OR 不一致" in log5
        mark(f"07 全局 seen {tag}", rc5 != 0 and hit,
             f"exit={rc5}, 命中双向校验=" + str(hit))

    print("\n================ 结论 ================")
    print(f"runner sha256 = {R}")
    for name, res, note in ROWS:
        print(f"  {res:4s} {name:30s} {note[:90]}")
    bad = [r for r in ROWS if r[1] != "PASS"]
    print(f"\n{'ALL V2.8 TESTS PASS' if not bad else 'SOME TESTS FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
