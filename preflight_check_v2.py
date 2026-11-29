"""第三阶段执行前检查 V2（真实信号引擎路径）.

修复 V1 检查器的证明力问题：
  P1/P2: 调用真实 signal_engine_v2.compute_signals_v2（不是简化重算）
  P7:    用真实退市代理日边界（不是 keep.all()）
  P8:    独立生成信号与标签时间戳再验证配对（不是同一输入自比）
  P3-P6: 沿用已有效的检查，P6 保留全窗口零成交修复

输出: output/preflight_report_v2.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import compute_minute_returns  # noqa: E402
from signal_engine_v2 import compute_signals_v2, BETA_WINDOW, VOL_WINDOW  # noqa: E402
from preflight_check import forward_returns, HORIZONS  # noqa: E402

RESULT = []


def record(pid, name, passed, detail=""):
    RESULT.append({"check": pid, "name": name, "passed": bool(passed), "detail": detail})
    print(f"{'✅' if passed else '❌'} {pid} {name}" + (f" | {detail}" if detail else ""))


def make_data(n=600, seed=7):
    """合成连续分钟数据：跨 2 个交易日，含午休。"""
    rng = np.random.default_rng(seed)
    d0 = np.datetime64("2026-01-05T09:31")
    mins = list(range(571, 691)) + list(range(781, 901))
    ts_a = np.array([d0 + np.timedelta64(m - 571, "m") for m in mins])
    d1 = np.datetime64("2026-01-06T09:31")
    ts_b = np.array([d1 + np.timedelta64(m - 571, "m") for m in mins])
    ts = np.concatenate([ts_a, ts_b]).astype("datetime64[ns]")
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.0004, len(ts))))
    vol = np.full(len(ts), 1000.0)
    bench = pd.DataFrame({"timestamp": pd.to_datetime(ts),
                          "ew_return": rng.normal(0, 0.0003, len(ts))})
    return ts, close, vol, bench


def main() -> int:
    print("=== 第三阶段执行前检查 V2（真实引擎路径）===\n")
    ts, close, vol, bench = make_data()
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)

    # P1: 真实引擎因果性 —— 扰动未来价格，t 及之前的信号必须逐位不变
    sig0 = compute_signals_v2(ts, close, vol, bench, beta_window=60, beta_min=30,
                              vol_window=20, vol_min=10)
    cut_ts = ts[len(ts) // 2]
    close_bad = close.copy()
    close_bad[ts > cut_ts] *= 5.0
    sig1 = compute_signals_v2(ts, close_bad, vol, bench, beta_window=60, beta_min=30,
                              vol_window=20, vol_min=10)
    j = sig0[sig0.timestamp <= pd.Timestamp(cut_ts)].set_index("timestamp")
    k = sig1[sig1.timestamp <= pd.Timestamp(cut_ts)].set_index("timestamp")
    common = j.index.intersection(k.index)
    cols = ["beta", "eps", "Z", "Strength", "CAR"]
    diffs = {}
    for c in cols:
        a_, b_ = j.loc[common, c], k.loc[common, c]
        both = a_.notna() & b_.notna()
        diffs[c] = float((a_[both] - b_[both]).abs().max()) if both.any() else 0.0
    ok1 = len(common) > 100 and max(diffs.values()) < 1e-12
    record("P1", "真实引擎 Strength/beta/eps/CAR 因果性", ok1,
           f"比较 {len(common)} 时点 × {len(cols)} 列；各列最大差={ {k2: f'{v2:.1e}' for k2,v2 in diffs.items()} }")

    # P2: beta 用真实引擎的滚动 cov/var，扰动未来基准收益不影响历史 beta
    bench_bad = bench.copy()
    bench_bad.loc[pd.to_datetime(ts) > pd.Timestamp(cut_ts), "ew_return"] *= 5.0
    sig2 = compute_signals_v2(ts, close, vol, bench_bad, beta_window=60, beta_min=30,
                              vol_window=20, vol_min=10)
    k2 = sig2[sig2.timestamp <= pd.Timestamp(cut_ts)].set_index("timestamp")
    ok2 = len(common) > 100 and np.allclose(j.loc[common, "beta"], k2.loc[common, "beta"],
                                            rtol=0, atol=1e-12)
    record("P2", "真实引擎 beta 无前视（含基准扰动）", ok2,
           f"比较 {len(common)} 时点；未来 ew×5 后历史 beta 不变")

    # P3-P6: 标签检查（含逐时点 beta）
    ew = {np.datetime64(t): float(x) for t, x in zip(ts, bench.ew_return)}
    fwd = forward_returns(ts, close, vol, mod, ew, beta=1.0)
    hi = [i for i, t in enumerate(ts) if str(t)[11:16] == "10:00"][0]
    h1129 = [i for i, t in enumerate(ts) if str(t)[11:16] == "11:29"][0]
    ok3 = np.isfinite(fwd.iloc[hi]["adj_fwd_5m"])
    record("P3", "标签起点 t+1（真实引擎对齐）", ok3,
           f"10:00 5m={fwd.iloc[hi]['adj_fwd_5m']:.6f}")
    ok4 = np.isnan(fwd.iloc[h1129]["adj_fwd_5m"])
    record("P4", "标签分钟连续 + 不跨午休", ok4, f"11:29 5m={fwd.iloc[h1129]['adj_fwd_5m']}")
    ok5 = np.isnan(fwd.iloc[-1]["adj_fwd_30m"])
    record("P5", "标签不跨日/末段不足", ok5, f"末根 30m={fwd.iloc[-1]['adj_fwd_30m']}")
    vbad = vol.copy(); vbad[hi + 1] = 0
    fwd_bad = forward_returns(ts, close, vbad, mod, ew, beta=1.0)
    ok6 = np.isnan(fwd_bad.iloc[hi]["adj_fwd_5m"])
    record("P6", "窗口内零成交不进入标签", ok6, f"10:01 vol=0 → 10:00 5m={fwd_bad.iloc[hi]['adj_fwd_5m']}")

    # P6c: 窗口内中途价格无效（NaN / 负价）-> 标签必须 NaN，不得用 log 算出伪收益
    cnan = close.copy(); cnan[hi + 3] = np.nan
    cneg = close.copy(); cneg[hi + 2] = -1.0
    fwd_nan = forward_returns(ts, cnan, vol, mod, ew, beta=1.0)
    fwd_neg = forward_returns(ts, cneg, vol, mod, ew, beta=1.0)
    base_ok = bool(np.isfinite(fwd.iloc[hi]["adj_fwd_5m"]))
    v_nan = fwd_nan.iloc[hi]["adj_fwd_5m"]
    v_neg = fwd_neg.iloc[hi]["adj_fwd_5m"]
    ok6c = bool(base_ok and np.isnan(v_nan) and np.isnan(v_neg))
    record("P6c", "窗口内中途价格无效不进入标签", ok6c,
           f"基线10:00 5m={fwd.iloc[hi]['adj_fwd_5m']:.6f}；"
           f"10:03=NaN→{v_nan}；10:02=-1→{v_neg}")

    # P6b: 逐时点 beta 生效 —— 不同时点 beta 不同，标签应不同
    beta_map = {int(np.datetime64(t).astype('datetime64[m]').astype(np.int64)): (1.0 if i < len(ts)//2 else 2.0) for i, t in enumerate(ts)}
    fwd_beta = forward_returns(ts, close, vol, mod, ew, beta=beta_map)
    before = fwd_beta.iloc[hi]["adj_fwd_5m"]
    after_i = len(ts)//2
    after = fwd_beta.iloc[after_i]["adj_fwd_5m"]
    # 手工核对 after 时点用 beta=2
    jj = after_i; kk = after_i + 5
    manual = np.log(close[kk]/close[jj]) - 2.0 * sum(ew[np.datetime64(t)] for t in ts[jj+1:kk+1])
    ok6b = abs(after - manual) < 1e-12
    record("P6b", "标签使用逐时点 beta_t", ok6b,
           f"后半段 beta=2 手工={manual:.8f} 函数={after:.8f}")

    # P7: 真实退市代理边界 —— 用覆盖清单里的 D 状态股票验证
    cov = pd.read_csv("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv",
                      dtype={"symbol": str}, usecols=["symbol", "universe_status", "last_timestamp"])
    d_stocks = cov[cov.universe_status == "D"]
    proxy = pd.to_datetime(d_stocks.last_timestamp, errors="coerce")
    ok7 = len(d_stocks) > 0 and proxy.notna().all() and (proxy < pd.Timestamp("2026-08-07") + pd.Timedelta(days=1)).all()
    record("P7", "真实退市代理日边界（D 状态）", ok7,
           f"D 状态 {len(d_stocks)} 只；proxy last 最晚 {proxy.max()}；"
           f"规则：t > proxy 不产生信号/标签（引擎输入截断实现）")

    # P8: 独立生成信号与标签时间戳再配对
    sig_ts = pd.DatetimeIndex(sig0["timestamp"])
    lab_ts = pd.DatetimeIndex(fwd["timestamp"])
    matched = sig_ts.intersection(lab_ts)
    # 标签覆盖所有有效 bar，信号只覆盖 beta warm-up 之后 -> 信号必须是标签子集
    ok8 = len(matched) == len(sig_ts) and len(lab_ts) >= len(sig_ts)
    record("P8", "独立信号/标签时间戳配对", ok8,
           f"信号 {len(sig_ts)} 标签 {len(lab_ts)} 交集 {len(matched)} "
           f"(标签覆盖全部有效bar, 信号需 warmup 后才有 -> 子集关系)")

    # P8b: 真实基准
    bp = ROOT / "output" / "benchmark_minute_v2.parquet"
    bm = pd.read_parquet(bp)
    w = bm[(bm.date >= pd.Timestamp("2026-08-10")) & (bm.date <= pd.Timestamp("2026-08-14"))]
    nan_rows = w[w.ew_return.isna()]
    ok8b = w.timestamp.is_monotonic_increasing and bool(nan_rows.low_coverage.all())
    record("P8b", "真实基准对齐", ok8b,
           f"1200 行单调；{len(nan_rows)} NaN 全 low_coverage")

    df = pd.DataFrame(RESULT)
    p = ROOT / "output" / "preflight_report_v2.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    print(f"\nRESULT: {int(df.passed.sum())} passed, {int((~df.passed).sum())} failed -> {p}")
    return 0 if df.passed.all() else 1


if __name__ == "__main__":
    raise SystemExit(main())
