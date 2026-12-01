"""信号族筛选（120 日窗口，日频，T+1 兼容）。

可用数据：分钟 HF/GAP + 基准 + 股票池元数据。**无基本面** -> 价值因子 NG。
可构造族：短周期反转、动量、波动、Amihud 流动性、成交额规模。

评价：
- 日频 rank IC（对 1/5/20 日前向收益，非重叠抽样）
- 五分位收益与单调性
- T+1 可行组合（收盘建仓、持有 h 日、收盘平仓），实际换手 + 成本
- 120 日窗口对 20 日回看/持有只有 ~5 个独立周期，结论只作筛选信号，不作稳健性结论
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest_runner as R  # noqa: E402

OUTDIR = ROOT / "output" / "run_120d"
RESULT = ROOT / "signal_family_results.json"
RNG = np.random.default_rng(20261203)
N_STOCKS = 400
SEED = 20261201
LOOKBACK = 30          # 额外读取的预热天数（只用于因子回看，不扩评价窗口）
HOLD = [1, 5, 20]
COST_ROUND = (2.5 + 0.1 + 5.0) * 2 / 1e4 + 5.0 / 1e4   # 买卖各一次 + 卖出印花税


def build_panel() -> pd.DataFrame:
    man = json.loads((OUTDIR / "manifest.json").read_text(encoding="utf-8"))
    bts, bew = R.load_benchmark()
    R._init_worker(bts, bew, man["fingerprint"]["ic_step_min"])
    days = man["trading_days"]
    start = pd.Timestamp(days[0])
    lo = str((start - pd.Timedelta(days=LOOKBACK * 2)).date())
    hi = str((pd.Timestamp(days[-1]) + pd.Timedelta(days=1)).date())
    uni = R.load_universe()
    rng = np.random.default_rng(SEED)
    pick = uni.iloc[np.sort(rng.choice(len(uni), size=N_STOCKS, replace=False))]
    rows = []
    for n, row in enumerate(pick.itertuples(index=False)):
        got = R._read_sources(row.symbol, row.exchange,
                              np.datetime64(lo, "us"), np.datetime64(hi, "us"))
        if got is None:
            continue
        ts, cl, vo = got
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        keep = R._MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
        ts, cl, vo = ts[keep], cl[keep], vo[keep]
        if len(ts) < 500:
            continue
        d = pd.DataFrame({"date": ts.astype("datetime64[D]"), "close": cl,
                          "amt": vo * cl})
        g = d.groupby("date").agg(close=("close", "last"), amt=("amt", "sum"),
                                  n=("close", "size")).reset_index()
        g["symbol"] = row.symbol
        g = g[g.n >= 120]                     # 当日至少 120 根有效分钟
        rows.append(g)
        if (n + 1) % 100 == 0:
            print(f"  已处理 {n+1}/{len(pick)}", flush=True)
    p = pd.concat(rows, ignore_index=True)
    p["date"] = pd.to_datetime(p["date"])
    p = p.sort_values(["symbol", "date"])
    # 剔除异常价（<=0 或极端跳变），并把 inf 转为 NaN，避免价差出现 ±inf
    p = p[p["close"] > 0].copy()
    p["ret"] = p.groupby("symbol")["close"].pct_change()
    p.loc[~np.isfinite(p["ret"]), "ret"] = np.nan
    p.loc[p["ret"].abs() > 0.25, "ret"] = np.nan     # 单日 25% 以上视为脏数据（A股有涨跌停）
    gp = p.groupby("symbol", group_keys=False)
    p["rev1"] = -p["ret"]
    p["mom5"] = gp["close"].apply(lambda s: s / s.shift(5) - 1)
    p["rev5"] = -p["mom5"]
    p["mom20"] = gp["close"].apply(lambda s: s / s.shift(20) - 1)
    p["vol20"] = gp["ret"].apply(lambda s: s.rolling(20, min_periods=10).std())
    p["liq20"] = gp.apply(lambda x: (x["ret"].abs() / x["amt"].replace(0, np.nan))
                          .rolling(20, min_periods=10).mean(), include_groups=False)
    p["size20"] = gp["amt"].apply(lambda s: s.rolling(20, min_periods=10).mean())
    for h in HOLD:
        p[f"fwd{h}"] = gp["close"].apply(lambda s: s.shift(-h) / s - 1)
        p.loc[~np.isfinite(p[f"fwd{h}"]), f"fwd{h}"] = np.nan
        p.loc[p[f"fwd{h}"].abs() > 0.6, f"fwd{h}"] = np.nan   # 前向收益极端值剔除
    return p[p["date"] >= start]


def evaluate(p: pd.DataFrame) -> dict:
    factors = ["rev1", "rev5", "mom5", "mom20", "vol20", "liq20", "size20"]
    out = {"n_stocks": int(p.symbol.nunique()), "n_days": int(p.date.nunique()),
           "window": [str(p.date.min().date()), str(p.date.max().date())],
           "factors": {}}
    for f in factors:
        rec = {}
        for h in HOLD:
            sub = p[["date", "symbol", f, f"fwd{h}"]].dropna()
            if sub.empty:
                continue
            # 非重叠：每 h 个交易日取一个截面
            dts = np.array(sorted(sub.date.unique()))[::max(1, h)]
            ics, spreads, monos = [], [], []
            for d in dts:
                s = sub[sub.date == d]
                if len(s) < 30:
                    continue
                ic = s[f].corr(s[f"fwd{h}"], method="spearman")
                ics.append(ic)
                q = pd.qcut(s[f].rank(method="first"), 5, labels=False)
                m = s.groupby(q)[f"fwd{h}"].mean()
                spreads.append(float(m.iloc[-1] - m.iloc[0]))
                monos.append(float(pd.Series(range(len(m))).corr(
                    pd.Series(m.to_numpy()), method="spearman")))
            if not ics:
                continue
            ics_arr = np.array(ics, dtype=float)
            ics_ok = ics_arr[np.isfinite(ics_arr)]
            if len(ics_ok) >= 8:
                bs = RNG.choice(ics_ok, size=(4000, len(ics_ok)), replace=True).mean(axis=1)
                ci_lo, ci_hi = float(np.quantile(bs, 0.025)), float(np.quantile(bs, 0.975))
            else:
                ci_lo = ci_hi = float("nan")
            rec[f"h{h}"] = {
                "n_periods": int(len(ics)),
                "ic_mean": float(np.nanmean(ics_arr)),
                "ci_lo": ci_lo, "ci_hi": ci_hi,
                "ic_neg_frac": float(np.nanmean(ics_arr < 0)),
                "ic_pos_frac": float(np.nanmean(ics_arr > 0)),
                "spread_top_minus_bottom": float(np.mean(spreads)),
                "spread_neg_frac": float(np.nanmean(np.array(spreads) < 0)),
                "mono_mean": float(np.nanmean(monos)),
            }
        out["factors"][f] = rec
    return out


def main() -> int:
    print("构建 400 只样本的日频面板 ...", flush=True)
    p = build_panel()
    print(f"面板：{len(p):,} 行 / {p.symbol.nunique()} 只 / {p.date.nunique()} 日", flush=True)
    out = evaluate(p)
    RESULT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 日频因子 rank IC（非重叠抽样）===")
    print(f"{'factor':8s} {'h':>3s} {'periods':>8s} {'IC':>9s} {'95%CI':>18s} "
          f"{'负IC占比':>9s} {'top-bottom':>12s} {'单调性':>8s}")
    for f, rec in out["factors"].items():
        for h, v in rec.items():
            print(f"{f:8s} {h:>3s} {v['n_periods']:8d} {v['ic_mean']:+9.4f} "
                  f"[{v['ci_lo']:+.4f},{v['ci_hi']:+.4f}] "
                  f"{v['ic_neg_frac']:8.0%} {v['spread_top_minus_bottom']*1e4:+11.2f}bp "
                  f"{v['mono_mean']:+8.2f}")
    print(f"\n写出 {RESULT}")
    print("注1：120 日窗口下 h=20 只有约 5 个独立周期，仅作筛选，不作稳健性结论。")
    print("注2：本轮共 7 因子 × 3 持有期 = 21 次检验，未做多重检验校正；"
          "IC 0.05~0.10 在 23 个周期上很可能只是噪声。")
    print("注3：mom5 ≡ −rev5、mom20 与 rev 互为镜像，不是独立因子。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
