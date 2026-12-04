"""统计推断最后一环：零假设中心化的块 bootstrap p + BH-FDR + 样本来源审计。

不重跑分钟流水线、不重建面板；只使用 output/c_ic_fixed/daily_ic.csv 的逐期 IC。

修复（Shi 审查）：
  旧 p = P(原始序列重抽样均值 <=0 或 >=0) —— 分布中心在样本均值，不是零假设
  新 p = P(|mean(x* - xbar)| >= |xbar|) —— 零假设中心化后抽取连续块

CI 仍用原始序列的 percentile block bootstrap（与 p 分开说明，不混为一谈）。
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "output" / "c_ic_fixed"
EVID = ROOT / "evidence" / "ic_fixed"
REPS, BLOCK, SEED = 20000, 3, 20261206
MAIN = ["C1_20", "C2_20", "C1_60", "C2_60"]
EXPLORATORY = ["rev_20", "rev_60", "C1_20_t1", "C1_60_t1", "incr_20", "incr_60"]


def boot_blocks(x: np.ndarray, reps=REPS, block=BLOCK, seed=SEED) -> np.ndarray:
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    st = rng.integers(0, max(1, n - block + 1), size=(reps, nb))
    idx = st[:, :, None] + np.arange(block)[None, None, :]
    return x[idx].reshape(reps, -1)[:, :n].mean(axis=1)


def bh(ps):
    ps = np.asarray(ps, float)
    m = len(ps)
    order = np.argsort(ps)
    out = np.ones(m)
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        i = order[rank]
        val = min(prev, ps[i] * m / (rank + 1))
        out[i] = val
        prev = val
    return out


def sample_audit() -> dict:
    man = json.loads((SRC / "sample_manifest.json").read_text(encoding="utf-8"))
    fixed = set(man["symbols"])
    cov = pd.read_csv("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv",
                      dtype={"symbol": str})
    pool = [(r.symbol, r.exchange) for r in cov.itertuples(index=False)
            if r.exchange in ("SH", "SZ")]
    # 复现 c_ic_test.py 的分层抽样（种子 20261204，n_stocks=1500）
    rng = np.random.default_rng(20261204)
    by = {}
    for it in pool:
        by.setdefault(it[0][:2], []).append(it)
    orig = []
    for k, v in by.items():
        need = max(1, int(round(len(v) / len(pool) * 1500)))
        idx = rng.choice(len(v), size=min(need, len(v)), replace=False)
        orig += [v[i][0] for i in idx]
    orig = set(orig)
    part_syms = {p.stem for p in (ROOT / "output" / "c_ic" / "parts").glob("*.parquet")}
    return {"fixed_n": len(fixed),
            "original_stratified_n": len(orig),
            "fixed_in_original": len(fixed & orig),
            "fixed_not_in_original": len(fixed - orig),
            "not_in_original_examples": sorted(fixed - orig)[:10],
            "parts_n": len(part_syms),
            "fixed_equals_parts": fixed == part_syms,
            "note": "名单由『分层抽样 1501 只』与『此前全量运行残留 parts』合并而成，"
                    "并非纯粹分层随机样本；外推时需声明"}


def main() -> int:
    d = pd.read_csv(SRC / "daily_ic.csv")
    res = {"reps": REPS, "block": BLOCK, "seed": SEED,
           "ci_method": "percentile block bootstrap on original series",
           "p_method": "null-centered block bootstrap (x - mean), "
                       "p = P(|boot_mean| >= |observed_mean|)",
           "tests": {}}
    ps = []
    for c in d.columns:
        x = d[c].to_numpy(float)
        x = x[np.isfinite(x)]
        obs = float(x.mean())
        boot_orig = boot_blocks(x)
        lo, hi = np.quantile(boot_orig, [0.025, 0.975])
        y = x - obs
        boot_null = boot_blocks(y)
        p = float((np.abs(boot_null) >= abs(obs)).mean())
        p = max(1.0 / REPS, min(1.0, p))
        rec = {"n_periods": int(len(x)), "ic_mean": obs,
               "ci_lo": float(lo), "ci_hi": float(hi),
               "p_null_boot": p,
               "class": "primary" if c in MAIN else "exploratory"}
        res["tests"][c] = rec
        if c in MAIN:
            ps.append(p)
    qs = bh(ps)
    for c, q in zip(MAIN, qs):
        res["tests"][c]["bh_q"] = float(q)
    res["fdr"] = {"family": MAIN, "method": "Benjamini-Hochberg on null-centered bootstrap p"}
    res["sample_audit"] = sample_audit()

    (SRC / "inference_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    EVID.mkdir(parents=True, exist_ok=True)
    for f in ("result.json", "daily_ic.csv", "sample_manifest.json", "inference_result.json"):
        shutil.copy2(SRC / f, EVID / f)

    print("=== 零假设中心化 bootstrap p + percentile CI ===")
    print(f"{'test':12s} {'n':>5s} {'IC':>8s} {'95%CI':>18s} {'p':>8s} {'q':>8s} {'class':>12s}")
    for c, v in res["tests"].items():
        q = v.get("bh_q", float("nan"))
        print(f"{c:12s} {v['n_periods']:5d} {v['ic_mean']:+8.4f} "
              f"[{v['ci_lo']:+.4f},{v['ci_hi']:+.4f}] {v['p_null_boot']:8.4f} "
              f"{q:8.4f} {v['class']:>12s}")
    print("\n=== 样本来源审计 ===")
    print(json.dumps(res["sample_audit"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
