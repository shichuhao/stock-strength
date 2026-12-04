"""统计推断最后一环：零假设中心化的块 bootstrap p + BH-FDR + 样本来源审计。

不重跑分钟流水线、不重建面板；只使用 output/c_ic_fixed/daily_ic.csv 的逐期 IC。

修复（Shi 审查）：
  旧 p = P(原始序列重抽样均值 <=0 或 >=0) —— 分布中心在样本均值，不是零假设
  新 p = P(|mean(x* - xbar)| >= |xbar|) —— 零假设中心化后抽取连续块

CI 仍用原始序列的 percentile block bootstrap（与 p 分开说明，不混为一谈）。
"""
from __future__ import annotations

import hashlib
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
    cov_path = Path("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv")
    sha = hashlib.sha256()
    with cov_path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha.update(chunk)
    extra = sorted(fixed - orig)

    def dist(codes):
        by_ex = {}
        by_prefix = {}
        for c in codes:
            ex = "SH" if c.startswith("6") or c.startswith("9") else "SZ"
            by_ex[ex] = by_ex.get(ex, 0) + 1
            pref = c[:2]
            by_prefix[pref] = by_prefix.get(pref, 0) + 1
        return {"by_exchange": by_ex, "by_prefix_2": dict(sorted(by_prefix.items()))}

    return {"fixed_n": len(fixed),
            "original_stratified_n": len(orig),
            "fixed_in_original": len(fixed & orig),
            "fixed_not_in_original": len(extra),
            "extra_distribution": dist(extra),
            "fixed_distribution": dist(sorted(fixed)),
            "parts_n": len(part_syms),
            "fixed_equals_parts": fixed == part_syms,
            "coverage_sha256": sha.hexdigest(),
            "coverage_path": str(cov_path),
            "coverage_bytes": cov_path.stat().st_size,
            "sampling_rule": "按 symbol 前两位代码前缀分层，按各层占全池比例分配名额，"
                             "numpy.random.default_rng(20261204).choice 不重复抽样；"
                             "n_stocks=1500 -> 实际 1501 只",
            "sample_union_rule": "1501 只分层样本 + 此前全量运行已产出的 parts（按 exchange 顺序，"
                                 "先 SH 后 SZ），取并集 = 1753 只",
            "note": "并非纯粹分层随机样本；289 只额外样本全部为 SH 6xxxxx，外推时需声明"}


def main() -> int:
    d = pd.read_csv(SRC / "daily_ic.csv")
    res = {"reps": REPS, "block": BLOCK, "seed": SEED,
           "ci_method": "percentile block bootstrap on original series",
           "ci_reps": REPS, "ci_block": BLOCK, "ci_seed": SEED,
           "p_reps": REPS, "p_block": BLOCK, "p_seed": SEED,
           "p_floor_note": "p = max(1/REPS, raw); 0.00005 is the Monte Carlo resolution floor, "
                           "not an exact measurement",
           "p_method": "null-centered block bootstrap (x - mean), "
                       "p = P(|boot_mean| >= |observed_mean|)",
           "tests": {}}
    ps = []
    for c in d.columns:
        x = d[c].to_numpy(float)
        x = x[np.isfinite(x)]
        obs = float(x.mean())
        boot_orig = boot_blocks(x, reps=REPS)
        lo, hi = np.quantile(boot_orig, [0.025, 0.975])
        y = x - obs
        boot_null = boot_blocks(y, reps=REPS)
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
    sa = res["sample_audit"]
    man = json.loads((SRC / "sample_manifest.json").read_text(encoding="utf-8"))
    fixed = set(man["symbols"])
    cov = pd.read_csv("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv",
                      dtype={"symbol": str})
    pool = [(r.symbol, r.exchange) for r in cov.itertuples(index=False)
            if r.exchange in ("SH", "SZ")]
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
    extra = sorted(fixed - orig)
    pd.DataFrame({"symbol": sorted(orig), "source": "stratified_seed_20261204"}).to_csv(
        SRC / "original_stratified_list.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame({"symbol": extra, "source": "prior_full_run_residual",
                  "exchange": ["SH" if c.startswith(("6", "9")) else "SZ" for c in extra]
                  }).to_csv(SRC / "extra_289_list.csv", index=False, encoding="utf-8-sig")

    (SRC / "inference_result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                               encoding="utf-8")
    EVID.mkdir(parents=True, exist_ok=True)
    for f in ("result.json", "daily_ic.csv", "sample_manifest.json", "inference_result.json",
              "original_stratified_list.csv", "extra_289_list.csv"):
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
