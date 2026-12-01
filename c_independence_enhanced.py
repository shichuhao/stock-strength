"""C 独立性审计加强项（Shi 要求的三项，均不需重跑分钟数据）。

1) 滚动相关性：按月计算 C 与 Strength / rev5 的横截面相关均值
2) 相关性分布：逐日横截面相关的 p10/p50/p90/p95，而非只看均值
3) 横截面残差检验：控制 beta / 规模(成交额) / 波动率 后，再算相关
   —— 明确标注：这**不能替代行业中性化**（无行业字段）

数据：output/c_independence/parts（C 与 Strength）+ output/daily_panel/parts（成交额）
控制变量均由**未复权**日收盘计算，故 beta/vol 含除权跳空噪声（已知缺陷）。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
CI = ROOT / "output" / "c_independence"
DP = ROOT / "output" / "daily_panel"
OUT = CI / "enhanced.json"
LS = (20, 60)


def load(parts: Path, cols: list[str]) -> pd.DataFrame:
    dfs = []
    for p in parts.glob("*.parquet"):
        try:
            dfs.append(pd.read_parquet(p, columns=cols))
        except Exception:
            pass
    df = pd.concat(dfs, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    return df


def main() -> int:
    print("加载 C/Strength 面板 ...", flush=True)
    a = load(CI / "parts", ["date", "symbol", "eps", "st", "close"])
    print(f"  {len(a):,} 行 / {a.symbol.nunique()} 只", flush=True)
    print("加载日频面板（成交额）...", flush=True)
    b = load(DP / "parts", ["date", "symbol", "close", "turnover"])
    b = b.rename(columns={"close": "px"})
    print(f"  {len(b):,} 行", flush=True)

    b = b.sort_values(["symbol", "date"])
    gp = b.groupby("symbol", group_keys=False)

    def _roll(col, w, fn):
        return gp[col].apply(lambda s: getattr(s.rolling(w, min_periods=int(w * 0.6)), fn)())

    b["ret"] = gp["px"].apply(lambda s: s.pct_change())
    b.loc[~np.isfinite(b["ret"]), "ret"] = np.nan
    b.loc[b["ret"].abs() > 0.25, "ret"] = np.nan          # 未复权下的除权跳空近似剔除
    b["size"] = np.log(_roll("turnover", 20, "mean").replace(0, np.nan))
    b["vol"] = _roll("ret", 20, "std")
    mkt = b.groupby("date")["ret"].mean().rename("mkt")
    b = b.join(mkt, on="date")
    g2 = b.groupby("symbol", group_keys=False)          # join 之后重建，才能看到 mkt

    def _beta(x):
        cov = x["ret"].rolling(60, min_periods=30).cov(x["mkt"])
        var = x["mkt"].rolling(60, min_periods=30).var()
        return cov / var.replace(0, np.nan)

    b["beta"] = g2.apply(_beta, include_groups=False).reset_index(level=0, drop=True)

    df = a.merge(b[["date", "symbol", "size", "vol", "beta"]], on=["date", "symbol"], how="inner")
    df = df[df.date >= pd.Timestamp("2023-08-01")].sort_values(["symbol", "date"])
    gp2 = df.groupby("symbol", group_keys=False)
    for L in LS:
        df[f"C1_{L}"] = gp2["eps"].apply(lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum())
        df[f"C2_{L}"] = gp2["eps"].apply(
            lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum()
            / s.rolling(L, min_periods=int(L * 0.8)).std())
    df["rev5"] = gp2["close"].apply(lambda s: -(s / s.shift(5) - 1))
    print(f"合并面板 {len(df):,} 行 / {df.symbol.nunique()} 只 / {df.date.nunique()} 日", flush=True)

    def _rho(x, y):
        m = np.isfinite(x) & np.isfinite(y)
        if m.sum() < 30:
            return np.nan
        x, y = x[m], y[m]
        if np.std(x) == 0 or np.std(y) == 0:
            return np.nan
        return float(np.corrcoef(x, y)[0, 1])

    def _resid(y, X):
        m = np.isfinite(y) & np.isfinite(X).all(axis=1)
        if m.sum() < 50:
            return np.full_like(y, np.nan)
        yy, XX = y[m], X[m]
        XX = np.column_stack([np.ones(len(XX)), XX])
        coef, *_ = np.linalg.lstsq(XX, yy, rcond=None)
        r = yy - XX @ coef
        out = np.full_like(y, np.nan)
        out[m] = r
        return out

    targets = ("st", "rev5")
    pairs = {}
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            for t in targets:
                rows = []
                for d, s in df.groupby("date"):
                    v = _rho(s[c].to_numpy(float), s[t].to_numpy(float))
                    if np.isfinite(v):
                        rows.append((d, v))
                if not rows:
                    continue
                sr = pd.Series(dict(rows)).sort_index()
                mon = sr.groupby([sr.index.year, sr.index.month]).mean()
                pairs[f"{c}_vs_{t}"] = {
                    "mean": float(sr.mean()),
                    "p10": float(sr.quantile(0.10)), "p50": float(sr.quantile(0.50)),
                    "p90": float(sr.quantile(0.90)), "p95": float(sr.quantile(0.95)),
                    "min": float(sr.min()), "max": float(sr.max()),
                    "n_days": int(len(sr)),
                    "monthly": {f"{y}-{m:02d}": float(v) for (y, m), v in mon.items()},
                    "monthly_min": float(mon.min()), "monthly_max": float(mon.max()),
                }

    # 残差相关：控制 beta / size / vol
    resid = {}
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            for t in ("st", "rev5"):
                rs = []
                for d, s in df.groupby("date"):
                    X = s[["beta", "size", "vol"]].to_numpy(float)
                    rx = _resid(s[c].to_numpy(float), X)
                    ry = _resid(s[t].to_numpy(float), X)
                    v = _rho(rx, ry)
                    if np.isfinite(v):
                        rs.append(v)
                resid[f"{c}_vs_{t}"] = {"mean": float(np.nanmean(rs)),
                                        "p50": float(np.nanmedian(rs)),
                                        "n_days": int(len(rs))}

    # 控制变量对 C 的解释力（横截面 R² 均值）
    r2 = {}
    for L in LS:
        for c in (f"C1_{L}", f"C2_{L}"):
            vals = []
            for d, s in df.groupby("date"):
                X = s[["beta", "size", "vol"]].to_numpy(float)
                y = s[c].to_numpy(float)
                m = np.isfinite(y) & np.isfinite(X).all(axis=1)
                if m.sum() < 50:
                    continue
                XX = np.column_stack([np.ones(m.sum()), X[m]])
                yy = y[m]
                coef, *_ = np.linalg.lstsq(XX, yy, rcond=None)
                resid_v = yy - XX @ coef
                ss_t = ((yy - yy.mean()) ** 2).sum()
                if ss_t > 0:
                    vals.append(1 - (resid_v ** 2).sum() / ss_t)
            r2[c] = float(np.nanmean(vals)) if vals else float("nan")

    out = {"window": ["2023-08-01", "2026-08-07"], "n_stocks": int(df.symbol.nunique()),
           "n_days": int(df.date.nunique()),
           "corr_dist": pairs, "residual_corr": resid, "control_r2": r2,
           "note": ["控制变量 beta/size/vol 由未复权日收盘计算，含除权噪声",
                    "本残差检验不能替代行业中性化（无行业字段）"]}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    print("\n=== 相关性分布（逐日横截面）===")
    print(f"{'pair':18s} {'mean':>7s} {'p10':>7s} {'p50':>7s} {'p90':>7s} {'p95':>7s} {'月度min':>8s} {'月度max':>8s}")
    for k, v in pairs.items():
        print(f"{k:18s} {v['mean']:+7.3f} {v['p10']:+7.3f} {v['p50']:+7.3f} "
              f"{v['p90']:+7.3f} {v['p95']:+7.3f} {v['monthly_min']:+8.3f} {v['monthly_max']:+8.3f}")
    print("\n=== 控制 beta/size/vol 后的残差相关 ===")
    for k, v in resid.items():
        print(f"{k:18s} mean {v['mean']:+7.3f}  median {v['p50']:+7.3f}  n={v['n_days']}")
    print("\n=== 控制变量对 C 的横截面 R²（均值）===")
    for k, v in r2.items():
        print(f"{k:8s} R²={v:.3f}")
    print(f"\n写出 {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
