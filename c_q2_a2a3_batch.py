"""A2/A3 补做总控：顺序跑完所有剩余分块，最后合并结果。

由 Windows 计划任务拉起，避免 WorkBuddy Job Object 回收长任务。
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
LOG = ROOT / "output/c_pit/q2_sim_v12/a2a3_batch.log"
OUT = ROOT / "output/c_pit/q2_sim_v12/a2a3_all.csv"


def log(msg):
    with LOG.open("a", encoding="utf-8") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def main():
    log("START")
    jobs = []
    for ni in range(4):
        jobs.append((["--scale", "big", "--n-index", str(ni),
                      "--out", f"output/c_pit/q2_sim_v12/a2a3_big_n{ni}.csv"],
                     f"big_n{ni}"))
    jobs.append((["--scale", "small", "--out", "output/c_pit/q2_sim_v12/a2a3_small.csv"], "small"))
    for extra, name in jobs:
        cmd = [sys.executable, "-u", str(ROOT / "c_q2_a2a3_run.py"),
               "--reps", "4000", "--B", "1000", *extra]
        log(f"RUN {name} {' '.join(cmd)}")
        with (ROOT / f"output/c_pit/q2_sim_v12/batch_{name}.log").open("a", encoding="utf-8") as lf:
            p = subprocess.run(cmd, cwd=ROOT, stdout=lf, stderr=subprocess.STDOUT)
        log(f"DONE {name} rc={p.returncode}")
    frames = []
    for ni in range(4):
        f = ROOT / f"output/c_pit/q2_sim_v12/a2a3_big_n{ni}.csv"
        if f.exists():
            frames.append(pd.read_csv(f))
    f = ROOT / "output/c_pit/q2_sim_v12/a2a3_small.csv"
    if f.exists():
        frames.append(pd.read_csv(f))
    if frames:
        df = pd.concat(frames, ignore_index=True)
        df.to_csv(OUT, index=False, encoding="utf-8-sig")
        log(f"MERGED {len(df)} rows -> {OUT}")
    log("FINISHED")


if __name__ == "__main__":
    main()
