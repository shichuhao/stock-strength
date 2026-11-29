"""标签引擎等价性证明：forward_returns_fast == preflight_check.forward_returns.

不假设、不抽样：在真实分钟数据（含缺口 / 零成交 / 午休 / 跨日 / 退市股）
以及人为注入的异常上逐行比对，要求
  1. NaN 位置完全一致
  2. 有限值最大绝对误差 ≤ 1e-15（实测通常为 0）

真实数据来自 HF + GAP 两个源，退市股取 002499（2023-04-17 代理退市）。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import MINUTES, compute_minute_returns   # noqa: E402
from signal_engine_v2 import compute_signals_v2                      # noqa: E402
from preflight_check import forward_returns                          # noqa: E402
from label_engine import forward_returns_fast, HORIZONS              # noqa: E402

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
BENCH = ROOT / "output" / "benchmark_minute_v2.parquet"
TOL = 1e-15
ROWS: list[dict] = []


def load_stock(sym: str, ex: str, lo, hi):
    parts = [[], [], []]
    for p in (HF / ex / f"{sym}.parquet", GAP / ex / f"{sym}.parquet"):
        if p.exists():
            t = pq.read_table(
                p, columns=["timestamp", "close", "volume"],
                filters=[("timestamp", ">=", pd.Timestamp(lo).to_datetime64().astype("datetime64[us]"),
                          ), ("timestamp", "<=", pd.Timestamp(hi).to_datetime64().astype("datetime64[us]"))])
            parts[0].append(t["timestamp"].to_numpy().astype("datetime64[ns]"))
            parts[1].append(t["close"].to_numpy().astype(np.float64))
            parts[2].append(t["volume"].to_numpy().astype(np.float64))
            del t
    if not parts[0]:
        return None
    ts = np.concatenate(parts[0]); cl = np.concatenate(parts[1]); vo = np.concatenate(parts[2])
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = np.isin(mod, MINUTES)
    return ts[keep], cl[keep], vo[keep], mod[keep]


def compare(tag, ts, cl, vo, mod, bench, bw=2400, bm=600, vw=120, vm=30):
    res = compute_minute_returns(ts, cl, vo, mod)
    ts2, cl2, vo2 = res["ts"], res["close"], res["vol"]

    sig = compute_signals_v2(ts2, cl2, vo2, bench, beta_window=bw, beta_min=bm,
                             vol_window=vw, vol_min=vm)
    if sig.empty:
        print(f"  [跳过] {tag}: 无信号（样本不足）")
        return True

    b = bench.drop_duplicates("timestamp", keep="last").set_index(
        pd.to_datetime(bench["timestamp"]))["ew_return"].sort_index()
    ew = b.reindex(pd.DatetimeIndex(pd.to_datetime(ts2))).to_numpy(dtype=np.float64)

    # 参考实现的输入契约：ew 为 dict（np.datetime64 -> float），beta 为 epoch 分钟 dict
    ew_map = {np.datetime64(t): float(v) for t, v in zip(ts2, ew)}
    ts_m = ts2.astype("datetime64[m]").astype(np.int64)
    beta_map = {int(np.datetime64(r.timestamp).astype("datetime64[m]").astype(np.int64)): float(r.beta)
                for r in sig.itertuples(index=False)}
    beta_arr = pd.Series(np.nan, index=pd.DatetimeIndex(pd.to_datetime(ts2)))
    beta_arr.loc[pd.to_datetime(sig["timestamp"])] = sig["beta"].to_numpy()
    beta_arr = beta_arr.to_numpy(dtype=np.float64)

    t0 = __import__("time").time()
    ref = forward_returns(ts2, cl2, vo2, res["mod"], ew_map, beta=beta_map)
    t_ref = __import__("time").time() - t0
    t0 = __import__("time").time()
    fast = forward_returns_fast(ts2, cl2, vo2, res["mod"], ew, beta_arr)
    t_fast = __import__("time").time() - t0

    ok = True
    for h in HORIZONS:
        c = f"adj_fwd_{h}m"
        a, bl = ref[c].to_numpy(), fast[c].to_numpy()
        nan_same = bool((np.isnan(a) == np.isnan(bl)).all())
        both = np.isfinite(a) & np.isfinite(bl)
        max_abs = float(np.abs(a[both] - bl[both]).max()) if both.any() else 0.0
        both_n = int(both.sum())
        passed = nan_same and max_abs <= TOL and both_n > 0
        ok &= passed
        ROWS.append({"case": tag, "horizon": h, "n_bars": len(ts2),
                     "n_valid_ref": int(np.isfinite(a).sum()),
                     "n_valid_fast": int(np.isfinite(bl).sum()),
                     "nan_pattern_same": nan_same, "max_abs_diff": max_abs,
                     "ref_ms": round(t_ref * 1000, 1), "fast_ms": round(t_fast * 1000, 1),
                     "passed": passed})
        print(f"  {'✅' if passed else '❌'} {tag} h={h:2d}: bars={len(ts2):6d} "
              f"有效={both_n:6d} NaN同构={nan_same} max|Δ|={max_abs:.3e}")
    print(f"     速度: 参考 {t_ref*1000:.1f} ms vs 向量化 {t_fast*1000:.1f} ms "
          f"(×{t_ref/max(t_fast,1e-9):.1f})")
    return ok


def main() -> int:
    print("=== 标签引擎等价性证明（fast == reference）===\n")
    bench_all = pd.read_parquet(BENCH)
    all_ok = True

    cases = [
        ("600519_dense_2015", "600519", "SH", "2015-04-01", "2015-07-31", dict()),
        ("601318_dense_2021", "601318", "SH", "2021-03-01", "2021-06-30", dict()),
        ("002499_delisted_tail", "002499", "SZ", "2022-10-01", "2023-04-17", dict()),
        ("000858_frozen_params", "000858", "SZ", "2019-01-01", "2019-04-30",
         dict(bw=2400, bm=600, vw=120, vm=30)),
    ]

    for tag, sym, ex, lo, hi, kw in cases:
        r = load_stock(sym, ex, lo, hi)
        if r is None:
            print(f"  [缺失] {tag}")
            all_ok = False
            continue
        ts, cl, vo, mod = r
        bench = bench_all[(bench_all.timestamp >= pd.Timestamp(lo) - pd.Timedelta(days=30))
                          & (bench_all.timestamp <= pd.Timestamp(hi))]
        print(f"[真实] {tag}: bars={len(ts)} 区间 {lo}~{hi}")
        all_ok &= compare(tag, ts, cl, vo, mod, bench,
                          **{"bw": 2400, "bm": 600, "vw": 120, "vm": 30, **kw})

    # 人为注入异常：缺口 + 零成交 + NaN 价格 + 负价格 + 跨午休，全部必须被两侧同时拦截
    print("\n[注入异常] 600519 2015-05 基础上制造缺口/零成交/NaN价/负价")
    ts, cl, vo, mod = load_stock("600519", "SH", "2015-05-01", "2015-06-30")
    bench = bench_all[(bench_all.timestamp >= pd.Timestamp("2015-04-01"))
                      & (bench_all.timestamp <= pd.Timestamp("2015-06-30"))]
    rng = np.random.default_rng(3)
    keep = np.ones(len(ts), bool)
    drop_idx = rng.choice(np.arange(50, len(ts) - 50), size=40, replace=False)
    keep[drop_idx] = False                      # 随机缺口
    ts, cl, vo, mod = ts[keep], cl[keep], vo[keep], mod[keep]
    n = len(ts)
    vo[n // 4] = 0.0                            # 零成交
    cl[n // 3] = np.nan                         # NaN 价
    cl[n // 2] = -1.0                           # 负价
    vo[n // 5:(n // 5 + 30)] = 0.0              # 连续 30 根零成交
    all_ok &= compare("injected_anomalies", ts, cl, vo, mod, bench)

    df = pd.DataFrame(ROWS)
    p = ROOT / "output" / "label_equivalence.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    print(f"\n汇总: {int(df.passed.sum())}/{len(df)} 通过，"
          f"全期 max|Δ|={df.max_abs_diff.max():.3e}，"
          f"NaN 同构={bool(df.nan_pattern_same.all())}")
    print(f"加速: 参考均值 {df.ref_ms.mean():.0f} ms -> 向量化 {df.fast_ms.mean():.0f} ms")
    print(f"\nRESULT: {'PASS' if all_ok else 'FAIL'} -> {p}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
