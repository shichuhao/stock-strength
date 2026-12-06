"""P0.4 影响量化 + P0.5 重算（adj = close × factor；raw = close）。

输出 output/p04_impact/
  impact.json  修复前后 rev20 的排序/分组/IC 变化
  g2.json      G2 历史留出重算
  a1.json      A1 增量检验重算（S0–S3，8 检验合并 BH）
  br.json      B-R.1.1（2015–2026）rev20/rev60 重算
旧结果目录不覆盖。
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
OUT = ROOT / "output" / "p04_impact"
PERIODS = {"2010_2014": ("2010-01-04", "2014-12-31"),
           "2015_2026": ("2015-01-05", "2026-08-07")}
COST_BUY = (2.5 + 0.1 + 5.0) / 1e4
COST_SELL = (2.5 + 0.1 + 5.0 + 5.0) / 1e4
MIN_AMT = 2e7
MAX_W = 0.02
REPS, BLOCK, SEED = 4000, 20, 20261210


def rb(ts: str, name: str, cal: np.ndarray) -> pd.Series:
    p = Q / "features" / ts / name
    if not p.exists():
        return pd.Series(dtype=float)
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
    return pd.Series(v[:n], index=pd.to_datetime(cal[s:s + n]))


def load_industry():
    rows = []
    for p in (Q / "industry").glob("*.txt"):
        d = pd.read_csv(p, sep="\t", header=None, names=["code", "start", "end"])
        d["industry"] = p.stem
        rows.append(d)
    ind = pd.concat(rows, ignore_index=True)
    ind["start"] = pd.to_datetime(ind.start); ind["end"] = pd.to_datetime(ind.end)
    return ind


def build(syms, cal, ind, cal_full):
    frames = []
    for sym in syms:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        ts = f"{sym}.{ex}"
        c = rb(ts, "close.day.bin", cal_full).reindex(cal)
        if c.empty:
            continue
        f = rb(ts, "factor.day.bin", cal_full).reindex(cal)
        o = rb(ts, "open.day.bin", cal_full).reindex(cal)
        mv = rb(ts, "circ_mv.day.bin", cal_full).reindex(cal)
        up = rb(ts, "up_limit.day.bin", cal_full).reindex(cal)
        dn = rb(ts, "down_limit.day.bin", cal_full).reindex(cal)
        tp = DP / f"{sym}.parquet"
        t = None
        if tp.exists():
            d = pd.read_parquet(tp, columns=["date", "turnover"])
            d["date"] = pd.to_datetime(d.date)
            t = d.set_index("date")["turnover"].reindex(c.index)
        d = pd.DataFrame({"raw": c, "fac": f, "raw_open": o, "circ_mv": mv,
                          "up": up, "dn": dn, "turnover": t})
        d["adj"] = d.raw * d.fac
        d["adj_open"] = d.raw_open * d.fac
        d["rev5"] = -(d.adj / d.adj.shift(5) - 1)
        d["rev10"] = -(d.adj / d.adj.shift(10) - 1)
        d["rev20"] = -(d.adj / d.adj.shift(20) - 1)
        d["rev60"] = -(d.adj / d.adj.shift(60) - 1)
        d["rev120"] = -(d.adj / d.adj.shift(120) - 1)
        d["rev20_raw"] = -(d.raw / d.raw.shift(20) - 1)
        d["amt20"] = d.turnover.rolling(20, min_periods=10).median()
        d["fwd20"] = d.adj.shift(-20) / d.adj_open.shift(-1) - 1
        d["buy_blocked"] = d.raw_open >= d.up - 1e-6
        d["exit_limit_down"] = d.raw <= d.dn + 1e-6
        ids = ind[(ind.code == ts)]
        d["industry"] = pd.Series([None] * len(d), index=d.index, dtype=object)
        for r in ids.itertuples(index=False):
            m = (d.index >= r.start) & (d.index <= r.end)
            d.loc[m, "industry"] = r.industry
        d["symbol"] = sym
        frames.append(d.reset_index().rename(columns={"index": "date"}))
    return pd.concat(frames, ignore_index=True)


def boot(x, block=BLOCK, reps=REPS, seed=SEED):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    n = len(x)
    if n < 8:
        return (np.nan, np.nan, np.nan)
    rng = np.random.default_rng(seed)
    b = min(block, max(1, n // 2)); nb = int(np.ceil(n / b))
    st = rng.integers(0, n - b + 1, size=(reps, nb))
    idx = st[:, :, None] + np.arange(b)[None, None, :]
    m = x[idx].reshape(reps, -1)[:, :n].mean(axis=1)
    lo, hi = np.quantile(m, [0.025, 0.975])
    y = x - x.mean()
    st2 = rng.integers(0, n - b + 1, size=(reps, nb))
    idx2 = st2[:, :, None] + np.arange(b)[None, None, :]
    nul = y[idx2].reshape(reps, -1)[:, :n].mean(axis=1)
    p = float((np.abs(nul) >= abs(x.mean())).mean())
    return float(lo), float(hi), max(1.0 / reps, p)


def bh(ps):
    ps = np.asarray(ps, float); m = len(ps); order = np.argsort(ps)
    out = np.ones(m); prev = 1.0
    for rank in range(m - 1, -1, -1):
        i = order[rank]; val = min(prev, ps[i] * m / (rank + 1)); out[i] = val; prev = val
    return out


def xs_reg(g, spec, ycol):
    cols = ["rev20"]
    if spec in ("S1", "S2", "S3"):
        cols += ["rev5", "rev10", "rev60", "rev120"]
    if spec in ("S2", "S3"):
        cols += ["log_mv", "log_amt20"]
    X = g[cols].to_numpy(float)
    X = (X - np.nanmean(X, axis=0)) / np.nanstd(X, axis=0, ddof=0)
    lo = np.nanquantile(X, 0.01, axis=0); hi = np.nanquantile(X, 0.99, axis=0)
    X = np.clip(X, lo, hi)
    blocks = [np.ones((len(g), 1)), X]
    if spec == "S3":
        ind = g["industry"].astype(str).to_numpy()
        cats, counts = np.unique(ind, return_counts=True)
        keep = set(cats[counts >= 20])
        ind2 = np.array([x if x in keep else "OTHER" for x in ind])
        blocks.append(pd.get_dummies(ind2, drop_first=True).to_numpy(float))
    Z = np.column_stack(blocks)
    y = g[ycol].to_numpy(float)
    coef, *_ = np.linalg.lstsq(Z, y, rcond=None)
    return float(coef[1])


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()
    cal_all = np.array([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                        if x.strip()])
    ind = load_industry()
    panels = {}
    for pname, (s0, e0) in PERIODS.items():
        cal = pd.to_datetime(cal_all[(cal_all >= s0) & (cal_all <= e0)])
        panels[pname] = build(syms, cal, ind, cal_all)
        print(f"{pname} 面板 {len(panels[pname]):,}", flush=True)

    # ---- P0.4 影响量化 ----
    impact = {}
    for pname, (s0, e0) in PERIODS.items():
        p = panels[pname]
        d = p.dropna(subset=["rev20", "rev20_raw", "fwd20"])
        dts = pd.to_datetime(sorted(d.date.unique()))[::20]
        rhos, top_ov, bot_ov, ic_new, ic_old = [], [], [], [], []
        for dt in dts:
            g = d[d.date == dt]
            if len(g) < 200:
                continue
            rhos.append(g.rev20.corr(g.rev20_raw, method="spearman"))
            k = max(5, len(g) // 5)
            tn = set(g.nlargest(k, "rev20").symbol); to = set(g.nlargest(k, "rev20_raw").symbol)
            bn = set(g.nsmallest(k, "rev20").symbol); bo = set(g.nsmallest(k, "rev20_raw").symbol)
            top_ov.append(len(tn & to) / k); bot_ov.append(len(bn & bo) / k)
            ic_new.append(g.rev20.corr(g.fwd20, method="spearman"))
            ic_old.append(g.rev20_raw.corr(g.fwd20, method="spearman"))
        impact[pname] = {"n_cross_sections": len(rhos),
                         "spearman_new_vs_old_median": float(np.nanmedian(rhos)),
                         "top_quintile_overlap": float(np.nanmean(top_ov)),
                         "bottom_quintile_overlap": float(np.nanmean(bot_ov)),
                         "ic_new_median": float(np.nanmedian(ic_new)),
                         "ic_old_median": float(np.nanmedian(ic_old))}
    (OUT / "impact.json").write_text(json.dumps(impact, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(impact, ensure_ascii=False, indent=2), flush=True)

    # ---- P0.5 G2 重算 ----
    g2 = {}
    for pname in PERIODS:
        p = panels[pname]
        cal = pd.to_datetime(sorted(p.date.unique()))
        bydate = {d: g.set_index("symbol") for d, g in p.groupby("date")}
        for L, sig in ((20, "rev20"), (60, "rev60")):
            rows = []
            for d in cal[::L]:
                i = cal.get_loc(d)
                if i + L >= len(cal):
                    break
                ex_d, x_d = cal[i + 1], cal[i + L]
                sd, ed, xd = bydate.get(d), bydate.get(ex_d), bydate.get(x_d)
                if sd is None or ed is None or xd is None:
                    continue
                s = sd[sd[sig].notna() & sd.amt20.ge(MIN_AMT) & sd.adj_open.notna()]
                if len(s) < 100:
                    continue
                k = max(5, len(s) // 5)
                ln, sn = list(s.nlargest(k, sig).index), list(s.nsmallest(k, sig).index)

                def enter(names):
                    ok = []
                    for sym in names:
                        if sym not in ed.index or not np.isfinite(ed.loc[sym, "adj_open"]):
                            continue
                        if ed.loc[sym, "buy_blocked"]:
                            continue
                        ok.append(sym)
                    return ok

                def val(names):
                    out = []
                    for sym in names:
                        if sym not in xd.index or not np.isfinite(xd.loc[sym, "adj"]):
                            out.append(0.0); continue
                        out.append(float(xd.loc[sym, "adj"] / ed.loc[sym, "adj_open"] - 1))
                    return out

                lo_, so_ = enter(ln), enter(sn)
                lv, sv = val(lo_), val(so_)
                if len(lv) < 10 or len(sv) < 10:
                    continue
                wl, ws = min(1 / len(lo_), MAX_W), min(1 / len(so_), MAX_W)
                gl = float(np.mean(lv)) * len(lo_) * wl
                gs = float(np.mean(sv)) * len(so_) * ws
                nl = gl - len(lo_) * wl * (COST_BUY + COST_SELL)
                ns = gs - len(so_) * ws * (COST_BUY + COST_SELL)
                ball = list(sd[sd.amt20.ge(MIN_AMT)].index)
                bo = enter(ball); bv = val(bo)
                nb = (float(np.mean(bv)) * len(bo) * min(1 / len(bo), MAX_W)
                      - len(bo) * min(1 / len(bo), MAX_W) * (COST_BUY + COST_SELL)) if bv else np.nan
                rows.append({"net_long": nl, "net_ls": (nl - ns) / 2, "bench": nb,
                             "excess": nl - nb})
            df = pd.DataFrame(rows)
            if df.empty:
                continue
            lo95, hi95, p = boot(df.excess.to_numpy(float), block=L)
            g2[f"{pname}_{sig}"] = {"n": len(df),
                                    "net_long_bp": float(df.net_long.mean() * 1e4),
                                    "net_ls_bp": float(df.net_ls.mean() * 1e4),
                                    "bench_bp": float(df.bench.mean() * 1e4),
                                    "excess_bp": float(df.excess.mean() * 1e4),
                                    "ci95_bp": [lo95 * 1e4, hi95 * 1e4], "p": p}
    (OUT / "g2.json").write_text(json.dumps(g2, ensure_ascii=False, indent=2), encoding="utf-8")
    print("G2 重算:", json.dumps(g2, ensure_ascii=False), flush=True)

    # ---- P0.5 A1 重算 ----
    a1 = {}
    for pname in PERIODS:
        p = panels[pname].copy()
        p["log_mv"] = np.log(p.circ_mv.clip(lower=1e-6))
        p["log_amt20"] = np.log(p.amt20.clip(lower=1e-6))
        req = ["rev5", "rev10", "rev20", "rev60", "rev120", "circ_mv", "amt20",
               "industry", "fwd20"]
        cc = p.dropna(subset=req)
        dts = pd.to_datetime(sorted(cc.date.unique()))[::20]
        ser = {sp: [] for sp in ("S0", "S1", "S2", "S3")}
        for dt in dts:
            g = cc[cc.date == dt]
            if len(g) < 100:
                continue
            for sp in ser:
                ser[sp].append(xs_reg(g, sp, "fwd20"))
        a1[pname] = {"n_xs": len(ser["S0"]), "specs": {}}
        for sp, arr in ser.items():
            lo95, hi95, pv = boot(arr)
            a1[pname]["specs"][sp] = {"beta": float(np.mean(arr)), "ci": [lo95, hi95], "p": pv}
    keys = [(p, sp) for p in PERIODS for sp in ("S0", "S1", "S2", "S3")]
    qs = bh([a1[p]["specs"][sp]["p"] for p, sp in keys])
    for (p, sp), q in zip(keys, qs):
        a1[p]["specs"][sp]["bh_q"] = float(q)
    (OUT / "a1.json").write_text(json.dumps(a1, ensure_ascii=False, indent=2), encoding="utf-8")
    print("A1 重算:", json.dumps(a1, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
