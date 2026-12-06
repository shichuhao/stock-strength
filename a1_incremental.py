"""A1：rev20 增量信息检验（按 A0 + A1 补充条款冻结方案执行）。

规格：S0 仅 rev20；S1 + rev5/10/60/120；S2 + log_mv + log_amt20；
      S3 + 行业固定效应；S4（仅后期，探索）= S3 + C1_20
样本：每时期构造共同完整样本，S0–S3 同一样本
缺失：仅列表删除，不填补
推断：时间块 bootstrap（block=20, 4000 次, seed 20261208），
      零假设中心化 p，8 个检验（S0–S3 × 2 时期）合并 BH-FDR
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
DP = ROOT / "output" / "daily_panel" / "parts"
AUD = ROOT / "output" / "g2_universe_audit_gateA"
OUT = ROOT / "output" / "a1_incremental"
PERIODS = {"2010_2014": ("2010-01-04", "2014-12-31", "early"),
           "2015_2026": ("2015-01-05", "2026-08-07", "late")}
L = 20
REPS, BLOCK, SEED = 4000, 20, 20261208
MIN_XS = 100
MIN_IND = 20


def rb(p: Path, cal_idx) -> pd.Series:
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), cal_idx - s)
    return pd.Series(v[:n], index=cal_idx[s:s + n])


def load_industry():
    rows = []
    for p in (Q / "industry").glob("*.txt"):
        d = pd.read_csv(p, sep="\t", header=None, names=["code", "start", "end"])
        d["industry"] = p.stem
        rows.append(d)
    ind = pd.concat(rows, ignore_index=True)
    ind["start"] = pd.to_datetime(ind.start); ind["end"] = pd.to_datetime(ind.end)
    return ind


def build_panel(period: str, syms: list[str], cal: pd.DatetimeIndex, ind: pd.DataFrame):
    frames = []
    for sym in syms:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        ts = f"{sym}.{ex}"
        base = Q / "features" / ts
        if not (base / "close.day.bin").exists():
            continue
        c = rb(base / "close.day.bin", len(cal)).reindex(cal) if False else None
        # rb 需要完整日历长度；用闭包重读
        a = np.fromfile(base / "close.day.bin", dtype="<f4")
        s0 = int(a[0]); v = a[1:]
        n = min(len(v), len(cal) - s0)
        c = pd.Series(v[:n], index=cal[s0:s0 + n])
        o = None
        op = base / "open.day.bin"
        if op.exists():
            b = np.fromfile(op, dtype="<f4"); s1 = int(b[0]); v1 = b[1:]
            n1 = min(len(v1), len(cal) - s1)
            o = pd.Series(v1[:n1], index=cal[s1:s1 + n1])
        mv = None
        mp = base / "circ_mv.day.bin"
        if mp.exists():
            b = np.fromfile(mp, dtype="<f4"); s2 = int(b[0]); v2 = b[1:]
            n2 = min(len(v2), len(cal) - s2)
            mv = pd.Series(v2[:n2], index=cal[s2:s2 + n2])
        tp = DP / f"{sym}.parquet"
        t = None
        if tp.exists():
            d = pd.read_parquet(tp, columns=["date", "turnover"])
            d["date"] = pd.to_datetime(d["date"])
            t = d.set_index("date")["turnover"].reindex(cal)
        d = pd.DataFrame({"adj": c, "adj_open": o, "circ_mv": mv, "turnover": t})
        d = d.reindex(cal)
        d["rev5"] = -(d.adj / d.adj.shift(5) - 1)
        d["rev10"] = -(d.adj / d.adj.shift(10) - 1)
        d["rev20"] = -(d.adj / d.adj.shift(20) - 1)
        d["rev60"] = -(d.adj / d.adj.shift(60) - 1)
        d["rev120"] = -(d.adj / d.adj.shift(120) - 1)
        d["amt20"] = d.turnover.rolling(20, min_periods=10).median()
        d["fwd"] = d.adj.shift(-L) / d.adj_open.shift(-1) - 1
        ids = ind[(ind.code == ts) & (ind.start <= cal.max()) & (ind.end >= cal.min())]
        d["industry"] = pd.Series([None] * len(d), index=d.index, dtype=object)
        for r in ids.itertuples(index=False):
            m = (d.index >= r.start) & (d.index <= r.end)
            d.loc[m, "industry"] = r.industry
        d["symbol"] = sym
        frames.append(d.reset_index().rename(columns={"index": "date"}))
    return pd.concat(frames, ignore_index=True)


def xs_regression(g: pd.DataFrame, spec: str) -> tuple[float, int]:
    cols = ["rev20"]
    if spec in ("S1", "S2", "S3"):
        cols += ["rev5", "rev10", "rev60", "rev120"]
    if spec in ("S2", "S3"):
        cols += ["log_mv", "log_amt20"]
    X = g[cols].to_numpy(float)
    # z-score + winsorize per cross-section
    X = (X - np.nanmean(X, axis=0)) / np.nanstd(X, axis=0, ddof=0)
    lo = np.nanquantile(X, 0.01, axis=0); hi = np.nanquantile(X, 0.99, axis=0)
    X = np.clip(X, lo, hi)
    blocks = [np.ones((len(g), 1)), X]
    if spec == "S3":
        ind = g["industry"].astype(str).to_numpy()
        cats, counts = np.unique(ind, return_counts=True)
        keep = set(cats[counts >= MIN_IND])
        ind2 = np.array([x if x in keep else "OTHER" for x in ind])
        dummies = pd.get_dummies(ind2, drop_first=True).to_numpy(float)
        blocks.append(dummies)
    Z = np.column_stack(blocks)
    y = g["fwd"].to_numpy(float)
    coef, *_ = np.linalg.lstsq(Z, y, rcond=None)
    return float(coef[1]), len(g)


def boot(x, block=BLOCK, reps=REPS, seed=SEED):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    n = len(x)
    if n < 8:
        return (np.nan, np.nan, np.nan)
    rng = np.random.default_rng(seed)
    b = min(block, max(1, n // 2)); nb = int(np.ceil(n / b))
    st = rng.integers(0, n - b + 1, size=(reps, nb))
    idx = st[:, :, None] + np.arange(b)[None, None, :]
    means = x[idx].reshape(reps, -1)[:, :n].mean(axis=1)
    lo, hi = np.quantile(means, [0.025, 0.975])
    y = x - x.mean()
    st2 = rng.integers(0, n - b + 1, size=(reps, nb))
    idx2 = st2[:, :, None] + np.arange(b)[None, None, :]
    null = y[idx2].reshape(reps, -1)[:, :n].mean(axis=1)
    p = float((np.abs(null) >= abs(x.mean())).mean())
    return float(lo), float(hi), max(1.0 / reps, p)


def bh(ps):
    ps = np.asarray(ps, float); m = len(ps); order = np.argsort(ps)
    out = np.ones(m); prev = 1.0
    for rank in range(m - 1, -1, -1):
        i = order[rank]
        val = min(prev, ps[i] * m / (rank + 1)); out[i] = val; prev = val
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()
    ind = load_industry()
    res = {"design": {"L": L, "reps": REPS, "block": BLOCK, "seed": SEED,
                      "min_xs": MIN_XS, "min_ind": MIN_IND,
                      "fdr_family": "S0-S3 x 2 periods = 8 tests"},
           "periods": {}}
    betas = {}
    for pname, (s0, e0, _tag) in PERIODS.items():
        S, E = pd.Timestamp(s0), pd.Timestamp(e0)
        cal = cal_full[(cal_full >= S) & (cal_full <= E)]
        panel = build_panel(pname, syms, cal, ind)
        # 共同完整样本条件
        req = ["rev5", "rev10", "rev20", "rev60", "rev120", "circ_mv", "amt20",
               "industry", "fwd"]
        n0 = len(panel)
        cc = panel.dropna(subset=req).copy()
        cc["log_mv"] = np.log(cc.circ_mv.clip(lower=1e-6))
        cc["log_amt20"] = np.log(cc.amt20.clip(lower=1e-6))
        attrition = {"n_stock_days": int(n0), "n_complete": int(len(cc))}
        # 全样本 S0 诊断
        full = panel.dropna(subset=["rev20", "fwd"]).copy()
        xs_dates = list(cal[::L])
        series = {sp: [] for sp in ("S0", "S1", "S2", "S3")}
        series_full = []
        n_xs = 0
        for d in xs_dates:
            g = cc[cc.date == d]
            if len(g) < MIN_XS:
                continue
            n_xs += 1
            for sp in series:
                b, _ = xs_regression(g, sp)
                series[sp].append(b)
            gf = full[full.date == d]
            if len(gf) >= MIN_XS:
                series_full.append(xs_regression(gf, "S0")[0])
        rec = {"n_cross_sections": n_xs, "attrition": attrition,
               "specs": {}, "diagnostic_S0_full_sample": None}
        for sp, arr in series.items():
            lo, hi, p = boot(arr)
            rec["specs"][sp] = {"n": len(arr), "beta_mean": float(np.mean(arr)),
                                "ci_lo": lo, "ci_hi": hi, "p_boot": p}
            betas[f"{pname}_{sp}"] = arr
        if series_full:
            lo, hi, p = boot(series_full)
            rec["diagnostic_S0_full_sample"] = {"n": len(series_full),
                                                "beta_mean": float(np.mean(series_full)),
                                                "ci_lo": lo, "ci_hi": hi, "p_boot": p}
        res["periods"][pname] = rec
        print(f"{pname}: xs={n_xs} complete={len(cc):,}/{n0:,} "
              + " ".join(f"{sp}={rec['specs'][sp]['beta_mean']:+.4f}" for sp in series),
              flush=True)

    # 合并 BH（8 个）
    keys = [f"{p}_{sp}" for p in PERIODS for sp in ("S0", "S1", "S2", "S3")]
    ps = [res["periods"][p]["specs"][sp]["p_boot"] for p in PERIODS
          for sp in ("S0", "S1", "S2", "S3")]
    qs = bh(ps)
    res["fdr"] = {}
    for k, q in zip(keys, qs):
        p, sp = k.rsplit("_", 1)
        res["periods"][p]["specs"][sp]["bh_q"] = float(q)
        res["fdr"][k] = float(q)
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    for k, arr in betas.items():
        pd.DataFrame({"beta": arr}).to_csv(OUT / f"betas_{k}.csv", index=False,
                                           encoding="utf-8-sig")
    print("\n=== A1 结果（β 为每 1 个标准差）===")
    for p in PERIODS:
        for sp in ("S0", "S1", "S2", "S3"):
            v = res["periods"][p]["specs"][sp]
            print(f"{p} {sp}: beta={v['beta_mean']:+.4f} CI[{v['ci_lo']:+.4f},{v['ci_hi']:+.4f}] "
                  f"p={v['p_boot']:.4f} q={v.get('bh_q',float('nan')):.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
