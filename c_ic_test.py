"""C（残差动量）预测有效性检验：IC + 移动块 bootstrap + BH-FDR。

口径（冻结，不调参）：
  C1_L = 过去 L 日 eps 日累计之和（L=20,60）
  C2_L = C1_L / std(eps 日累计, L)
  eps  : 冻结定义（1-min r_i − beta·r_m），日累计
  前向收益：用 qlib 复权收盘计算 L 日非重叠收益（每 L 日取一个截面）
  检验族：{C1,C2} × {20,60} = 4 个，BH-FDR 5%

窗口：2015-01-01 ~ 2026-08-07（分钟数据），前向收益到 2026-09-30（qlib）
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
Q = Path("O:/data/qlib_cn/ext/cn_data")
OUT = ROOT / "output" / "c_ic"
PARTS = OUT / "parts"
START = pd.Timestamp("2015-01-01")
READ_FROM = pd.Timestamp("2013-06-01")     # beta 预热
MIN_END = pd.Timestamp("2026-08-07")
LS = (20, 60)


def _one(item):
    sym, ex = item
    p = HF / ex / f"{sym}.parquet"
    if not p.exists():
        return None
    got = R._read_sources(sym, ex, np.datetime64(READ_FROM, "us"), np.datetime64(MIN_END, "us"))
    if got is None:
        return None
    ts, cl, vo = got
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = R._MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
    ts, cl, vo = ts[keep], cl[keep], vo[keep]
    if len(ts) < 5000:
        return None
    ts2, cl2, vo2, _ = R.apply_universe_filter(ts, cl, vo, pd.Timestamp("1990-01-01"), None)
    if len(ts2) < 5000:
        return None
    m2 = (ts2.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    res = R.compute_minute_returns(ts2, cl2, vo2, m2)
    sig = R.compute_signals_v2(res["ts"], res["close"], res["vol"], R._bench_df())
    if sig.empty:
        return None
    s_ts = pd.to_datetime(sig["timestamp"])
    g = pd.DataFrame({"date": s_ts.dt.normalize(), "eps": sig["eps"].to_numpy(float),
                      "st": sig["Strength"].to_numpy(float)}).groupby("date").agg(
        eps=("eps", "sum"), st=("st", "last"))
    g = g[g.index >= START]
    if len(g) < 500:
        return None
    g = g.reset_index()
    g["symbol"] = sym
    g.to_parquet(PARTS / f"{sym}.parquet", index=False)
    return sym


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal) - start)
    return pd.Series(v[:n], index=cal[start:start + n])


def boot_ci(x: np.ndarray, reps=4000, block=3, seed=20261204):
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    if len(x) < 8:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(len(x) / block))
    st = rng.integers(0, max(1, len(x) - block + 1), size=(reps, nb))
    idx = st[:, :, None] + np.arange(block)[None, None, :]
    s = x[idx].reshape(reps, -1)[:, :len(x)]
    m = s.mean(axis=1)
    return (float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975)))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    PARTS.mkdir(parents=True, exist_ok=True)
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--n-stocks", type=int, default=1500)
    ap.add_argument("--workers", type=int, default=12)
    args = ap.parse_args()

    done_syms = {p.stem for p in PARTS.glob("*.parquet")}
    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    pool_all = [(r.symbol, r.exchange) for r in cov.itertuples(index=False)
                if r.exchange in ("SH", "SZ")]
    # 分层抽样：按代码前缀分组后等比例抽，保证各板块都有
    rng = np.random.default_rng(20261204)
    def bucket(sym):
        return sym[:2]
    by = {}
    for it in pool_all:
        by.setdefault(bucket(it[0]), []).append(it)
    picked = []
    for k, v in by.items():
        need = max(1, int(round(len(v) / len(pool_all) * args.n_stocks)))
        idx = rng.choice(len(v), size=min(need, len(v)), replace=False)
        picked += [v[i] for i in idx]
    have = set(done_syms)
    items = [it for it in picked if it[0] not in have]
    print(f"抽样 {len(picked)} 只（已完成 {len(have)}），待跑 {len(items)}，"
          f"窗口 {START.date()} ~ {MIN_END.date()}", flush=True)
    if items:
        bts, bew = R.load_benchmark()
        from multiprocessing import Pool
        with Pool(processes=args.workers, initializer=R._init_worker,
                  initargs=(bts, bew, 5)) as pool:
            done = 0
            for _ in pool.imap_unordered(_one, items, chunksize=8):
                done += 1
                if done % 500 == 0:
                    print(f"  已处理 {done}/{len(items)}", flush=True)
    n = len(list(PARTS.glob("*.parquet")))
    print(f"有效股票 {n}", flush=True)

    df = pd.concat([pd.read_parquet(p) for p in PARTS.glob("*.parquet")], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["symbol", "date"])
    gp = df.groupby("symbol", group_keys=False)
    for L in LS:
        df[f"C1_{L}"] = gp["eps"].apply(lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum())
        df[f"C2_{L}"] = gp["eps"].apply(
            lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum()
            / s.rolling(L, min_periods=int(L * 0.8)).std())
    print(f"面板 {len(df):,} 行 / {df.symbol.nunique()} 只 / {df.date.nunique()} 日", flush=True)

    # 前向收益（qlib 复权收盘，非重叠）
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                          if x.strip()])
    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    ex_map = dict(zip(cov.symbol, cov.exchange))
    adj = []
    for sym, g in df.groupby("symbol"):
        code = f"{sym}.{ex_map.get(sym, 'SZ')}"
        p = Q / "features" / code / "close.day.bin"
        if not p.exists():
            continue
        s = read_bin(p, cal)
        s = s.reindex(g.date.to_numpy())
        adj.append(pd.DataFrame({"symbol": sym, "date": g.date.to_numpy(), "px": s.to_numpy()}))
    adj = pd.concat(adj, ignore_index=True)
    df = df.merge(adj, on=["symbol", "date"], how="left").sort_values(["symbol", "date"])
    for L in LS:
        # shift 而不是 groupby.apply，避免多重索引
        df[f"fwd_{L}"] = df.groupby("symbol")["px"].shift(-L) / df["px"] - 1
        df.loc[~np.isfinite(df[f"fwd_{L}"]), f"fwd_{L}"] = np.nan

    res = {"window": [str(START.date()), str(MIN_END.date())], "n_stocks": int(df.symbol.nunique()),
           "n_days": int(df.date.nunique()), "tests": {}}
    pvals = []
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            dts = np.array(sorted(df.date.unique()))[::L]      # 非重叠
            ics = []
            for d in dts:
                s = df[df.date == d]
                s = s.dropna(subset=[c, f"fwd_{L}"])
                if len(s) < 100:
                    continue
                ic = s[c].corr(s[f"fwd_{L}"], method="spearman")
                if np.isfinite(ic):
                    ics.append(ic)
            ics = np.array(ics)
            lo, hi = boot_ci(ics)
            mean = float(ics.mean()) if len(ics) else np.nan
            sd = float(ics.std(ddof=1)) if len(ics) > 1 else np.nan
            t = mean / (sd / np.sqrt(len(ics))) if len(ics) > 2 and sd > 0 else np.nan
            from scipy import stats as st
            p = float(2 * (1 - st.t.cdf(abs(t), df=len(ics) - 1))) if np.isfinite(t) else np.nan
            pvals.append(p)
            res["tests"][f"{c}_h{L}"] = {
                "n_periods": int(len(ics)), "ic_mean": mean, "ic_std": sd,
                "ci_lo": lo, "ci_hi": hi, "naive_t": t, "p_value": p,
                "neg_frac": float((ics < 0).mean()) if len(ics) else np.nan}

    # BH-FDR
    keys = list(res["tests"])
    ps = np.array([res["tests"][k]["p_value"] for k in keys], float)
    order = np.argsort(np.where(np.isfinite(ps), ps, 1.0))
    m = len(ps)
    adj_p = np.ones(m)
    prev = 1.0
    for rank, i in enumerate(reversed(order)):
        r = m - rank
        val = min(prev, ps[i] * m / r) if np.isfinite(ps[i]) else 1.0
        adj_p[i] = val
        prev = val
    for k, q in zip(keys, adj_p):
        res["tests"][k]["bh_q"] = float(q)

    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print("\n=== C 的 IC 检验（非重叠，BH-FDR）===")
    print(f"{'test':10s} {'periods':>8s} {'IC':>8s} {'95%CI':>18s} {'t':>7s} {'p':>8s} {'q':>8s}")
    for k, v in res["tests"].items():
        print(f"{k:10s} {v['n_periods']:8d} {v['ic_mean']:+8.4f} "
              f"[{v['ci_lo']:+.4f},{v['ci_hi']:+.4f}] {v['naive_t']:+7.2f} "
              f"{v['p_value']:8.4f} {v['bh_q']:8.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
