"""eps 自相关 / 微观结构诊断（方向 1，仅 120 日窗口）。

只读原始分钟数据，使用冻结定义（backtest_runner 的函数）重算 eps；
不改 model.py / signal_engine_v2.py / label_engine.py / backtest_runner.py；
不生成持仓、不做组合回测、不启动 65 块。

诊断项：
1) eps 的 lag 1/2/3/5/10/15/30/60 自相关（个股逐只 + 汇总）
2) 日内分段（开盘/早盘连续/午前收/午后开盘/午后连续/尾盘）的 lag1 ACF
3) Strength[t] 与未来 1~60 分钟累计 eps 的相关（分解负 IC 的滞后期）
4) 预先规定的结论等级：强支持 / 部分支持 / 不支持
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest_runner as R  # noqa: E402

OUTDIR = ROOT / "output" / "run_120d"
RESULT = ROOT / "eps_diagnostic_results.json"
LAGS = [1, 2, 3, 5, 10, 15, 30, 60]
HORIZONS = [1, 2, 3, 5, 10, 15, 30, 60]
SEGMENTS = {
    "开盘 09:31-09:45": (571, 585),
    # 配对起点边界：11:25=685 / 11:26=686 / 11:29=689 / 11:30=690
    "早盘连续 09:46-11:25": (586, 685),
    "午前收 11:26-11:30": (686, 689),
    "午后开盘 13:01-13:15": (781, 795),
    "午后连续 13:16-14:45": (796, 885),
    "尾盘 14:46-15:00": (886, 900),
}


def _corr(a: np.ndarray, b: np.ndarray) -> float:
    if len(a) < 30:
        return np.nan
    a, b = np.asarray(a, float), np.asarray(b, float)
    m = np.isfinite(a) & np.isfinite(b)
    if m.sum() < 30:
        return np.nan
    x, y = a[m], b[m]
    sx, sy = x.std(), y.std()
    if sx == 0 or sy == 0:
        return np.nan
    return float(np.mean((x - x.mean()) * (y - y.mean())) / (sx * sy))


def audit_one(pack: dict) -> dict:
    symbol, exchange = pack["symbol"], pack["exchange"]
    lo = np.datetime64(pack["lo"], "us")
    hi = np.datetime64(pack["hi"], "us")
    blk_lo = np.datetime64(pack["blk_lo"], "ns")
    listing = (None if pd.isna(pack["listing"]) else np.datetime64(pack["listing"], "ns"))
    proxy = (None if pd.isna(pack["proxy"]) else np.datetime64(pack["proxy"], "ns"))

    got = R._read_sources(symbol, exchange, lo, hi)
    if got is None:
        return {"symbol": symbol, "ok": False, "fail_reason": "no_source_rows"}
    ts, cl, vo = got
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = R._MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
    ts, cl, vo, mod = ts[keep], cl[keep], vo[keep], mod[keep]
    ts2, cl2, vo2, _ = R.apply_universe_filter(
        ts, cl, vo,
        pd.Timestamp(listing) if listing is not None else pd.Timestamp("1990-01-01"),
        pd.Timestamp(proxy) if proxy is not None else None)
    if len(ts2) < 1000:
        return {"symbol": symbol, "ok": False, "fail_reason": "bars_lt_1000_after_filter"}
    m2 = (ts2.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    res = R.compute_minute_returns(ts2, cl2, vo2, m2)
    sig = R.compute_signals_v2(res["ts"], res["close"], res["vol"], R._bench_df())
    if sig.empty or "eps" not in sig.columns:
        return {"symbol": symbol, "ok": False, "fail_reason": "signals_empty"}

    # 统一用 sig.timestamp 作时间轴：compute_signals_v2 内部已过滤
    # 个股无效分钟与基准缺失，相邻行时间差恰好 k 分钟 == 连续 k 个有效分钟。
    sig_ts = pd.to_datetime(sig["timestamp"]).to_numpy(dtype="datetime64[ns]")
    mint = sig_ts.astype("datetime64[m]").astype(np.int64)
    mask = sig_ts >= blk_lo
    eps = sig["eps"].to_numpy(np.float64)
    strength = sig["Strength"].to_numpy(np.float64)

    acf, acf_by_seg, fw = {}, {}, {}
    for k in LAGS:
        i = np.arange(len(mint) - k)
        ok = ((mint[i + k] - mint[i]) == k) & mask[i] & mask[i + k]
        ok &= np.isfinite(eps[i]) & np.isfinite(eps[i + k])
        idx = i[ok]
        acf[k] = _corr(eps[idx], eps[idx + k])
        if k == 1:
            mod_i = mint[idx] % (24 * 60)
            for seg, (a, b) in SEGMENTS.items():
                sel = (mod_i >= a) & (mod_i <= b)
                acf_by_seg[seg] = _corr(eps[idx[sel]], eps[idx[sel] + 1])

    # Strength[t] 与未来 h 分钟累计 eps 的相关（严格同 session 连续）
    csum = np.nancumsum(np.where(np.isfinite(eps), eps, 0.0))
    for h in HORIZONS:
        i = np.arange(len(mint) - h)
        ok = ((mint[i + h] - mint[i]) == h) & mask[i] & mask[i + h]
        fut = eps[(i[:, None] + np.arange(1, h + 1)[None, :])]   # fancy index，非切片
        ok &= np.isfinite(strength[i]) & np.isfinite(fut).all(axis=1)
        idx = i[ok]
        fw[h] = _corr(strength[idx], (csum[idx + h] - csum[idx]) / h)

    # 逐日 lag1 ACF（用于跨日稳定性）
    daily = {}
    dates = sig_ts.astype("datetime64[D]")
    i = np.arange(len(mint) - 1)
    ok = ((mint[i + 1] - mint[i]) == 1) & mask[i] & mask[i + 1] & (dates[i] == dates[i + 1])
    ok &= np.isfinite(eps[i]) & np.isfinite(eps[i + 1])
    idx = i[ok]
    for day in np.unique(dates[idx]):
        sel = dates[idx] == day
        daily[str(day)] = _corr(eps[idx[sel]], eps[idx[sel] + 1])
    return {"symbol": symbol, "ok": True, "acf": acf, "acf_by_seg": acf_by_seg,
            "fw": fw, "daily_acf1": daily, "n_bars": int(len(ts2))}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-stocks", type=int, default=400)
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args()

    man = json.loads((OUTDIR / "manifest.json").read_text(encoding="utf-8"))
    bts, bew = R.load_benchmark()
    cal = R.load_calendar()
    uni = R.load_universe()
    rng = np.random.default_rng(20261201)
    pick = uni.iloc[np.sort(rng.choice(len(uni), size=a.n_stocks, replace=False))]

    days = man["trading_days"]
    lo = str(pd.Timestamp(days[0]).date() - pd.Timedelta(days=120))
    hi = str(pd.Timestamp(days[-1]).date() + pd.Timedelta(days=1))
    blk_lo = str(pd.Timestamp(days[0]).date())
    packs = [{"symbol": r.symbol, "exchange": r.exchange,
              "lo": lo, "hi": hi, "blk_lo": blk_lo,
              "listing": r.listing_date, "proxy": r.delisting_proxy}
             for r in pick.itertuples(index=False)]
    print(f"诊断样本 {len(packs)} 只（固定种子 20261201），窗口 {days[0]}~{days[-1]}", flush=True)

    ctx = mp.get_context("spawn")
    with ctx.Pool(processes=a.workers, initializer=R._init_worker,
                  initargs=(bts, bew, man["fingerprint"]["ic_step_min"])) as pool:
        rows = pool.map(audit_one, packs, chunksize=4)

    good = [r for r in rows if r.get("ok")]
    print(f"有效样本 {len(good)}/{len(packs)}", flush=True)

    # 跨股票 bootstrap：给每个汇总均值一个 95% CI（股票为抽样单元）
    boot_rng = np.random.default_rng(20261202)

    def ci_of_mean(v: np.ndarray) -> tuple[float, float]:
        v = v[np.isfinite(v)]
        if len(v) < 10:
            return (np.nan, np.nan)
        b = boot_rng.choice(v, size=(2000, len(v)), replace=True).mean(axis=1)
        return (float(np.quantile(b, 0.025)), float(np.quantile(b, 0.975)))

    def summarize(keys, key):
        out = {}
        for k in keys:
            v = np.array([r[key][k] for r in good], dtype=float)
            lo, hi = ci_of_mean(v)
            out[str(k)] = {"mean": float(np.nanmean(v)), "median": float(np.nanmedian(v)),
                           "neg_frac": float(np.nanmean(v < 0)), "n": int(np.isfinite(v).sum()),
                           "ci_lo": lo, "ci_hi": hi}
        return out

    daily_vals = []
    for r in good:
        daily_vals.extend(r["daily_acf1"].values())
    daily_vals = np.array(daily_vals, dtype=float)
    from collections import Counter
    fails = Counter(r.get("fail_reason", "unknown") for r in rows if not r.get("ok"))
    result = {
        "n_stocks": len(good), "n_requested": len(packs),
        "fail_reasons": dict(fails),
        "window": [days[0], days[-1]],
        "acf": summarize(LAGS, "acf"),
        "acf_by_segment": summarize(list(SEGMENTS), "acf_by_seg"),
        "strength_future_eps": summarize(HORIZONS, "fw"),
        "daily_acf1": {"mean": float(np.nanmean(daily_vals)),
                       "neg_frac": float(np.nanmean(daily_vals < 0)),
                       "n": int(np.isfinite(daily_vals).sum())},
    }
    RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写出 {RESULT}", flush=True)
    print(json.dumps(result["acf"], ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
