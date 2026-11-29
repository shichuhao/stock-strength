"""V2.7 验收测试：9 项（看门狗 4 / Beta 精度 2 / 跨年与块级映射 2 / _final_tmp 2）。

所有子进程日志首行都会打印 runner SHA；本脚本在结论段打印自身计算的执行器 SHA，
用于证明这一轮证据绑定的是当前源码。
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
import psutil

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
        return 124, (ex.stdout or b"").decode("utf-8", "replace") if isinstance(ex.stdout, bytes) \
            else (ex.stdout or ""), time.time() - t0


def workers_alive() -> list[int]:
    me = os.getpid()
    out = []
    for p in psutil.process_iter(["pid", "cmdline"]):
        try:
            if p.info["pid"] == me:
                continue
            cl = " ".join(p.info["cmdline"] or [])
            if "--multiprocessing-fork" in cl:
                out.append(p.info["pid"])
        except Exception:
            pass
    return out


def mark(name: str, ok: bool, note: str) -> None:
    ROWS.append((name, "PASS" if ok else "FAIL", note))
    print(f"  {'✅' if ok else '❌'} {name}: {note}")


def main() -> int:
    R = sha16(RUNNER)
    print(f"runner sha256 = {R}")
    print("=== 1) worker 永久 sleep → 有界退出 ===")
    d = ROOT / "output" / "v27_hang"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-05-15",
                        "--block-days", "10", "--limit-stocks", "5", "--workers", "2",
                        "--out", str(d)],
                       env={"BT_TEST_HANG": "000002", "BT_STALL_TIMEOUT": "8"}, timeout=90)
    mark("01 worker 永久卡死", rc != 0 and sec < 60 and "无结果" in log,
         f"exit={rc}, {sec:.1f}s（限 60s）, 命中=" + str("无结果" in log))
    time.sleep(1)
    left = workers_alive()
    mark("01b 无遗留 worker", len(left) == 0, f"残留 {left}")

    time.sleep(3)
    print("=== 2) worker os._exit() → 有界退出 ===")
    d = ROOT / "output" / "v27_osexit"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-05-15",
                        "--block-days", "10", "--limit-stocks", "5", "--workers", "2",
                        "--out", str(d)],
                       env={"BT_TEST_OSEXIT": "000002", "BT_STALL_TIMEOUT": "8"}, timeout=90)
    mark("02 worker os._exit", rc != 0 and sec < 60,
         f"exit={rc}, {sec:.1f}s（限 60s）, 命中提示=" +
         str(("无结果" in log) or ("pool_error" in log) or ("异常" in log)))
    time.sleep(1)
    left = workers_alive()
    mark("02b 无遗留 worker", len(left) == 0, f"残留 {left}")

    time.sleep(3)
    print("=== 3) 部分结果已返回后再卡死 → 不得误判完成 ===")
    d = ROOT / "output" / "v27_partial"
    if d.exists():
        shutil.rmtree(d)
    rc, log, sec = run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-05-15",
                        "--block-days", "10", "--limit-stocks", "6", "--workers", "2",
                        "--out", str(d)],
                       env={"BT_TEST_HANG": "000006", "BT_STALL_TIMEOUT": "8"}, timeout=90)
    import re
    m = re.search(r"已收到 (\d+)/(\d+)", log)
    partial = bool(m and 0 < int(m.group(1)) < int(m.group(2)))
    mark("03 部分结果后卡死", rc != 0 and partial,
         f"exit={rc}, 收到 {m.group(0) if m else '未命中'}")

    time.sleep(3)
    print("=== 4) 超时后 resume → 从最后连续完成块恢复 ===")
    d = ROOT / "output" / "v27_resume"
    if d.exists():
        shutil.rmtree(d)
    run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-06-12", "--block-days", "10",
         "--limit-stocks", "8", "--workers", "2", "--out", str(d)],
        env={"BT_TEST_HANG": "000003", "BT_STALL_TIMEOUT": "6"}, timeout=90)
    # 制造一个已完成块：人工跑第一块（去掉故障注入）
    rc, log, sec = run(["--stage", "run", "--start", "2015-05-04", "--end", "2015-06-12",
                        "--block-days", "10", "--limit-stocks", "8", "--workers", "2",
                        "--resume", "--out", str(d)], timeout=120)
    ck = d / "checkpoint.jsonl"
    n_ck = len([x for x in ck.read_text(encoding="utf-8").splitlines() if x.strip()]) if ck.exists() else 0
    mark("04 超时后 resume", rc == 0 and n_ck == 3, f"exit={rc}, checkpoint={n_ck} 块")

    print("=== 5/6) Beta 年度总和 / 平方和与直接浮点聚合一致 ===")
    sys.path.insert(0, str(ROOT))
    import backtest_runner as runner_mod  # noqa: E402
    vals = np.array([0.123456789, -2.345678901, 1.000000001, 0.777777777])
    yi = np.zeros(6, np.int64)
    yf = np.zeros(2, np.float64)
    for v in vals:
        runner_mod.accumulate_year_stats(yi, yf, (1, float(v), float(v * v), 0, 0, 0, 0, 0))
    err_sum = abs(yf[0] - vals.sum())
    err_sq = abs(yf[1] - np.square(vals).sum())
    mean = yf[0] / yi[0]
    std = float(np.sqrt(max(yf[1] / yi[0] - mean * mean, 0.0)))
    mark("05 Beta 年度总和精度", err_sum <= 1e-12,
         f"ystats_sum={yf[0]:.12f} 直接={vals.sum():.12f} |Δ|={err_sum:.2e}")
    mark("06 Beta 年度平方和精度", err_sq <= 1e-12,
         f"ystats_sumsq={yf[1]:.12f} 直接={np.square(vals).sum():.12f} |Δ|={err_sq:.2e}; "
         f"mean={mean:.9f} std={std:.9f}")

    time.sleep(5)
    print("=== 7/8) 跨年 block 与块级 seen 映射 ===")
    base = ROOT / "output" / "v27_crossyear"
    if base.exists():
        shutil.rmtree(base)
    rc, log, sec = run(["--stage", "all", "--start", "2025-12-15", "--end", "2026-01-20",
                        "--block-days", "40", "--limit-stocks", "30", "--workers", "2",
                        "--out", str(base)], timeout=180)
    mark("07 跨年 block 合法通过", rc == 0, f"exit={rc}; " +
         ("完整性通过" if "完整性校验通过" in log else log[-120:]))
    if (base / "blocks" / "beta_hist").exists():
        bad = ROOT / "output" / "v27_mapmissing"
        if bad.exists():
            shutil.rmtree(bad)
        shutil.copytree(base, bad)
        p = next((bad / "state" / "seen_block").glob("*.npz"))
        with np.load(p) as z:
            arr = {k: z[k] for k in z.files}
        arr["flags"] = arr["flags"].astype(bool).copy()
        arr["flags"][:, 0] = False            # 抹掉股票 0 的年度标记
        np.savez_compressed(p, **arr)
        rc, log, _ = run(["--stage", "finalize", "--start", "2025-12-15", "--end", "2026-01-20",
                          "--block-days", "40", "--limit-stocks", "30", "--out", str(bad)], timeout=90)
        mark("08 块级映射缺失被拒", rc != 0, f"exit={rc}, 命中=" +
             str("没有任何年度样本" in log or "seen_block" in log))
    else:
        mark("08 块级映射缺失被拒", False, "跨年基线未生成")

    time.sleep(3)
    print("=== 9/10) _final_tmp 身份不符 / 无身份标记 ===")
    src = ROOT / "output" / "v27_crossyear"
    for tag, mutate in (("tmp_wrong", True), ("tmp_nometa", False)):
        d = ROOT / "output" / f"v27_{tag}"
        if d.exists():
            shutil.rmtree(d)
        if src.exists():
            shutil.copytree(src, d)
        tmp = d / "_final_tmp"
        if tmp.exists():
            shutil.rmtree(tmp)
        tmp.mkdir(parents=True)
        (tmp / "半成品.txt").write_text("x", encoding="utf-8")
        if mutate:
            (tmp / "_tmp_meta.json").write_text(json.dumps({"run_id": "deadbeefcafe"}), encoding="utf-8")
        rc, log, _ = run(["--stage", "finalize", "--start", "2025-12-15", "--end", "2026-01-20",
                          "--block-days", "40", "--limit-stocks", "30", "--out", str(d)], timeout=90)
        kept = tmp.exists()
        mark(f"09/10 _final_tmp {tag}", rc != 0 and kept,
             f"exit={rc}, 目录保留={kept}, 命中身份=" + str("身份" in log))

    print("\n================ 结论 ================")
    print(f"runner sha256 = {R}")
    for name, res, note in ROWS:
        print(f"  {res:4s} {name:28s} {note[:90]}")
    bad = [r for r in ROWS if r[1] != "PASS"]
    print(f"\n{'ALL V2.7 TESTS PASS' if not bad else 'SOME TESTS FAILED'}"
          f"（{len(ROWS)-len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
