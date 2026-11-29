"""V2.6 反例测试：11 项必须被拒绝的失败路径（含日志与源码哈希绑定）。

每个案例都在基线运行的副本上注入一处损坏，再调用 finalize / memguard / run，
要求非 0 退出。最终打印一张表，并把本次执行器的 SHA256 写进结论——
验收时可直接比对"日志里的 SHA == 归档源码的 SHA"。
"""
from __future__ import annotations

import hashlib
import json
import math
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
BASE_DIR = ROOT / "output" / "v26_base"
SM = ["--start", "2015-05-04", "--end", "2015-05-15", "--block-days", "10",
      "--limit-stocks", "80", "--workers", "2"]
ROWS: list[tuple[str, str, int, str]] = []


def sha16(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()[:16]


def run(args: list[str], out: Path) -> tuple[int, str]:
    r = subprocess.run([PY, str(RUNNER), *args, "--out", str(out)],
                       capture_output=True, text=True, encoding="utf-8", errors="replace")
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def case(name: str, expect_fail: bool, rc: int, log: str, needle: str) -> None:
    hit = needle in log
    ok = (rc != 0) == expect_fail and hit
    ROWS.append((name, "PASS" if ok else "FAIL", rc, needle if hit else f"未命中: {needle}"))
    print(f"  {'✅' if ok else '❌'} {name}: exit={rc} "
          f"{'命中' if hit else '未命中'}「{needle[:48]}」")


def cp(name: str) -> Path:
    d = ROOT / "output" / f"v26_{name}"
    if d.exists():
        shutil.rmtree(d)
    shutil.copytree(BASE_DIR, d)
    return d


def main() -> int:
    print(f"runner sha256 = {sha16(RUNNER)}")
    print(f"python        = {sys.version.split()[0]}")

    if BASE_DIR.exists():
        shutil.rmtree(BASE_DIR)
    rc, log = run(["--stage", "all", *SM], BASE_DIR)
    if rc != 0:
        print(log[-3000:])
        return 1
    print(f"基线运行完成：rc={rc}，final/ 文件 {len(list((BASE_DIR/'final').iterdir()))} 个")

    # 0) 日志里的 runner SHA 必须等于归档源码 SHA
    first = [ln for ln in log.splitlines() if "backtest_runner v" in ln]
    log_sha = first[0].split("sha=")[1].split()[0] if first and "sha=" in first[0] else "?"
    real_sha = sha16(RUNNER)
    ok = log_sha == real_sha
    ROWS.append(("00 日志 SHA 与源码一致", "PASS" if ok else "FAIL", rc, f"log={log_sha} file={real_sha}"))
    print(f"  {'✅' if ok else '❌'} 00 日志 SHA={log_sha} 源码 SHA={real_sha}")

    # 1) 删除 stock_beta 的 block 列
    d = cp("no_block")
    p = d / "blocks" / "stock_beta" / "block_00000.parquet"
    pd.read_parquet(p).drop(columns=["block"]).to_parquet(p, index=False)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("01 删 stock_beta.block 列", True, rc, log, "缺列")

    # 2) 改 block 编号
    d = cp("bad_block")
    p = d / "blocks" / "stock_beta" / "block_00000.parquet"
    df = pd.read_parquet(p); df["block"] = 7; df.to_parquet(p, index=False)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("02 stock_beta.block 编号改错", True, rc, log, "block 列并非全等于")

    # 3) hist 出现负数
    d = cp("neg_hist")
    p = d / "blocks" / "beta_hist" / "block_00000.npz"
    with np.load(p) as z:
        arr = {k: z[k] for k in z.files}
    arr["hist"] = arr["hist"].astype(np.int64).copy()
    arr["hist"][0, 0] = -5
    arr["hist"][0, 1] = arr["hist"][0, 1] + 10      # 保持总和不变，模拟"正负抵消"
    arr["ystats"] = arr["ystats"].astype(np.int64).copy()
    np.savez_compressed(p, **arr)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("03 hist 负计数（总和不变）", True, rc, log, "负计数")

    # 4) ystats 非整数 / 负计数
    d = cp("bad_ystats")
    p = d / "blocks" / "beta_hist" / "block_00000.npz"
    with np.load(p) as z:
        arr = {k: z[k] for k in z.files}
    arr["ystats"] = arr["ystats"].astype(np.float64).copy()
    arr["ystats"][0, 0] = arr["ystats"][0, 0] - 0.5
    np.savez_compressed(p, **arr)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("04 ystats 非整数类型", True, rc, log, "非整数类型")

    # 4b) ystats 负计数（整数类型）
    d = cp("neg_ystats")
    p = d / "blocks" / "beta_hist" / "block_00000.npz"
    with np.load(p) as z:
        arr = {k: z[k] for k in z.files}
    arr["ystats"] = arr["ystats"].astype(np.int64).copy()
    arr["ystats"][0, 6] = -1
    np.savez_compressed(p, **arr)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("04b ystats 负计数", True, rc, log, "负计数")

    # 5) 三个数组同时丢年（整体截空，长度仍一致）
    d = cp("drop_year")
    p = d / "blocks" / "beta_hist" / "block_00000.npz"
    with np.load(p) as z:
        arr = {k: z[k] for k in z.files}
    arr["years"] = arr["years"][:0]
    arr["hist"] = arr["hist"][:0]
    arr["ystats"] = arr["ystats"][:0]
    np.savez_compressed(p, **arr)
    rc, log = run(["--stage", "finalize", *SM], d)
    case("05 三数组同时丢年（长度一致）", True, rc, log, "年份集合不完整")

    # 6/7/8) RSS：未来时间戳 / NaN / 数据指纹不一致（走 memguard，与正式同一 strict 判定）
    d = cp("rss_future")
    st = d / "state" / "worker_rss.json"
    info = {"per_worker_rss": 3.0e8, "workers": 2, "block_days": 10, "ic_step_min": 5,
            "runner_sha": sha16(RUNNER),
            "source_manifest_sha": json.loads((ROOT / "output" / "source_data_manifest.json")
                                              .read_text(encoding="utf-8"))["sha"],
            "measured_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 86400))}
    st.write_text(json.dumps(info), encoding="utf-8")
    rc, log = run(["--stage", "memguard", *SM, "--allow-full-run"], d)
    case("06 RSS 时间戳在未来", True, rc, log, "时间在未来")

    d = cp("rss_nan")
    info2 = dict(info); info2["measured_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    info2["per_worker_rss"] = float("nan")
    (d / "state" / "worker_rss.json").write_text(json.dumps(info2), encoding="utf-8")
    rc, log = run(["--stage", "memguard", *SM, "--allow-full-run"], d)
    case("07 RSS 数值为 NaN", True, rc, log, "不可信")

    d = cp("rss_otherdata")
    info3 = dict(info); info3["measured_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    info3["source_manifest_sha"] = "deadbeefdeadbeef"
    (d / "state" / "worker_rss.json").write_text(json.dumps(info3), encoding="utf-8")
    rc, log = run(["--stage", "memguard", *SM, "--allow-full-run"], d)
    case("08 RSS 来自不同数据指纹", True, rc, log, "配置与本次不一致")

    # 9) final 与备份 run_id 不一致 -> 停止自动清理
    d = cp("final_identity")
    fin, prev = d / "final", d / "_final_prev"
    shutil.copytree(fin, prev)
    meta = json.loads((prev / "_final_meta.json").read_text(encoding="utf-8"))
    meta["run_id"] = "deadbeefcafe"
    (prev / "_final_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    rc, log = run(["--stage", "finalize", *SM], d)
    case("09 备份 run_id 与 manifest 不符", True, rc, log, "身份无法确认")
    still = (d / "_final_prev").exists() and (d / "final").exists()
    ROWS.append(("09b 备份未被误删", "PASS" if still else "FAIL", rc,
                 f"_final_prev 存在={prev.exists()} final 存在={fin.exists()}"))

    # 10) 数据基线损坏
    dm = ROOT / "output" / "source_data_manifest.json"
    backup = dm.read_bytes()
    try:
        dm.write_text('{"sha": "abc", "n_files": ', encoding="utf-8")     # 截断的 JSON
        d = cp("bad_baseline")
        rc, log = run(["--stage", "finalize", *SM], d)
        case("10 数据基线损坏", True, rc, log, "基线")
    finally:
        dm.write_bytes(backup)

    print("\n================ 结论 ================")
    print(f"runner sha256 = {sha16(RUNNER)}")
    bad = [r for r in ROWS if r[1] != "PASS"]
    for name, res, rc, note in ROWS:
        print(f"  {res:4s} {name:32s} exit={rc:3d}  {note[:70]}")
    print(f"\n{'ALL NEGATIVE CASES PASS' if not bad else 'SOME CASES FAILED'}"
          f"（{len(ROWS) - len(bad)}/{len(ROWS)}）")
    return 0 if not bad else 1


if __name__ == "__main__":
    raise SystemExit(main())
