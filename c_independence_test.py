"""阶段 2：信号 C（残差动量）与 Strength / rev5 的独立性审计。

严格定义（预注册）：
  Strength  : 冻结口径，日末最后一根（1-min eps 的 EMA，halflife=5）
  C1_L      : 过去 L 日 eps 日累计之和（L=20,60）
  C2_L      : C1_L / std(eps 日累计, L)
  rev5      : -(close_t / close_{t-5} - 1)
对齐：同一股票交集、同一日期、同一 NaN 处理（不做任何插补）、同一预热（60 日 + beta 预热）。

窗口：2023-08-01 ~ 2026-08-07，**只用 HF 段**（避开 GAP 边界与市场状态混淆）。

判定（按设计书 C）：|rho(C, Strength)| < 0.5 才获得进入统计检验的资格；
                 与 rev5 要求 < 0.7；否则淘汰（非新信号）。
行业中性化：数据无行业字段 -> 无法执行，记为「无法判断」。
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

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
META = Path("O:/data/hf-ashare-1min/metadata")
OUT = ROOT / "output" / "c_independence"
PARTS = OUT / "parts"
START = pd.Timestamp("2023-08-01")
READ_FROM = pd.Timestamp("2022-01-01")     # 留 60 日 + beta 预热
END = pd.Timestamp("2026-08-07")
LS = (20, 60)


def _one(item):
    sym, ex = item
    p = HF / ex / f"{sym}.parquet"
    if not p.exists():
        return None
    got = R._read_sources(sym, ex, np.datetime64(READ_FROM, "us"), np.datetime64(END, "us"))
    if got is None:
        return None
    ts, cl, vo = got
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = R._MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
    ts, cl, vo = ts[keep], cl[keep], vo[keep]
    if len(ts) < 2000:
        return None
    ts2, cl2, vo2, _ = R.apply_universe_filter(ts, cl, vo, pd.Timestamp("1990-01-01"), None)
    if len(ts2) < 2000:
        return None
    m2 = (ts2.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    res = R.compute_minute_returns(ts2, cl2, vo2, m2)
    sig = R.compute_signals_v2(res["ts"], res["close"], res["vol"], R._bench_df())
    if sig.empty:
        return None
    s_ts = pd.to_datetime(sig["timestamp"])
    # close 按时间戳与 res 对齐（sig 行是 res 的子集）
    rts = res["ts"].astype("datetime64[ns]")
    pos = np.searchsorted(rts, s_ts.to_numpy("datetime64[ns]"))
    pos = np.clip(pos, 0, len(rts) - 1)
    close_aligned = np.where(rts[pos] == s_ts.to_numpy("datetime64[ns]"),
                             res["close"][pos], np.nan)
    d = pd.DataFrame({"date": s_ts.dt.normalize(), "eps": sig["eps"].to_numpy(float),
                      "st": sig["Strength"].to_numpy(float),
                      "close": close_aligned})
    g = d.groupby("date").agg(eps=("eps", "sum"), st=("st", "last"),
                              close=("close", "last"), n=("eps", "size"))
    g = g[g.index >= START]
    if len(g) < 100:
        return None
    g = g.reset_index()
    g["symbol"] = sym
    g.to_parquet(PARTS / f"{sym}.parquet", index=False)
    return sym


def _rho(a: np.ndarray, b: np.ndarray, method: str) -> float:
    m = np.isfinite(a) & np.isfinite(b)
    if m.sum() < 30:
        return np.nan
    x, y = a[m], b[m]
    if np.std(x) == 0 or np.std(y) == 0:
        return np.nan
    if method == "pearson":
        return float(np.corrcoef(x, y)[0, 1])
    return float(pd.Series(x).corr(pd.Series(y), method="spearman"))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    PARTS.mkdir(parents=True, exist_ok=True)
    for f in PARTS.glob("*.parquet"):
        f.unlink()

    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    items = list(zip(cov.symbol, cov.exchange))
    print(f"候选 {len(items)} 只；窗口 {START.date()} ~ {END.date()}（HF only）", flush=True)

    bts, bew = R.load_benchmark()
    step = 5
    from multiprocessing import Pool
    with Pool(processes=8, initializer=R._init_worker, initargs=(bts, bew, step)) as pool:
        done = 0
        for _ in pool.imap_unordered(_one, items, chunksize=8):
            done += 1
            if done % 500 == 0:
                print(f"  已处理 {done}/{len(items)}", flush=True)
    n = len(list(PARTS.glob("*.parquet")))
    print(f"有效 {n} 只", flush=True)

    df = pd.concat([pd.read_parquet(p) for p in PARTS.glob("*.parquet")], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["symbol", "date"])
    gp = df.groupby("symbol", group_keys=False)
    df["eps"] = df["eps"].replace([np.inf, -np.inf], np.nan)
    for L in LS:
        df[f"C1_{L}"] = gp["eps"].apply(lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum())
        df[f"C2_{L}"] = gp["eps"].apply(
            lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum()
            / s.rolling(L, min_periods=int(L * 0.8)).std())
    df["rev5"] = gp["close"].apply(lambda s: -(s / s.shift(5) - 1))
    df["st_lag1"] = gp["st"].shift(1)
    df = df[df.date >= START]
    print(f"面板 {len(df):,} 行 / {df.symbol.nunique()} 只 / {df.date.nunique()} 日", flush=True)

    res = {"window": [str(START.date()), str(END.date())], "n_stocks": int(df.symbol.nunique()),
           "n_days": int(df.date.nunique()), "pairs": {}}
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            for target in ("st", "st_lag1", "rev5"):
                pe, sp, days = [], [], []
                for d, s in df.groupby("date"):
                    x, y = s[c].to_numpy(float), s[target].to_numpy(float)
                    rp = _rho(x, y, "pearson")
                    rs = _rho(x, y, "spearman")
                    if np.isfinite(rp):
                        pe.append(rp); sp.append(rs); days.append(d)
                pe, sp = np.array(pe), np.array(sp)
                by_year = {}
                for yy in sorted({d.year for d in days}):
                    sel = np.array([d.year == yy for d in days])
                    if sel.sum() >= 20:
                        by_year[str(yy)] = {"pearson": float(np.nanmean(pe[sel])),
                                            "spearman": float(np.nanmean(sp[sel])),
                                            "n_days": int(sel.sum())}
                res["pairs"][f"{c}_vs_{target}"] = {
                    "pearson_mean": float(np.nanmean(pe)), "spearman_mean": float(np.nanmean(sp)),
                    "abs_pearson_median": float(np.nanmedian(np.abs(pe))),
                    "frac_abs_pearson_lt_0.5": float(np.nanmean(np.abs(pe) < 0.5)),
                    "frac_abs_pearson_lt_0.3": float(np.nanmean(np.abs(pe) < 0.3)),
                    "n_days": int(len(pe)), "by_year": by_year}

    # 判定
    verdicts = {}
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            ps = abs(res["pairs"][f"{c}_vs_st"]["pearson_mean"])
            pr = abs(res["pairs"][f"{c}_vs_rev5"]["pearson_mean"])
            v = "通过（可进入统计检验）" if (ps < 0.5 and pr < 0.7) else "淘汰（非新信号）"
            verdicts[f"{c}"] = {"abs_rho_strength": ps, "abs_rho_rev5": pr, "verdict": v,
                                "industry_neutral": "无法判断（无行业字段）"}
    res["verdicts"] = verdicts
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 独立性：|Pearson| 均值（按日截面）===")
    print(f"{'pair':22s} {'|rho|':>8s} {'rho':>8s} {'spearman':>9s} {'|rho|<0.5天占比':>14s}")
    for k, v in res["pairs"].items():
        print(f"{k:22s} {abs(v['pearson_mean']):8.3f} {v['pearson_mean']:+8.3f} "
              f"{v['spearman_mean']:+9.3f} {v['frac_abs_pearson_lt_0.5']:14.0%}")
    print("\n=== 分年度 |Pearson| ===")
    for k, v in res["pairs"].items():
        if "st" in k and "lag" not in k:
            ys = " ".join(f"{y}:{abs(d['pearson']):.3f}" for y, d in v["by_year"].items())
            print(f"{k:22s} {ys}")
    print("\n=== 判定 ===")
    for k, v in verdicts.items():
        print(f"{k:6s} |rho_st|={v['abs_rho_strength']:.3f} |rho_rev5|={v['abs_rho_rev5']:.3f} "
              f"-> {v['verdict']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
