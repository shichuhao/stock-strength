"""C 与简单反转（rev20/rev60）的冗余度检验。

问题：C 的 IC 显著为负，但会不会只是 20/60 日反转的另一种写法？
检查：
  1) 横截面相关：C1_20 vs rev20、C1_60 vs rev60
  2) 简单反转自身的 IC（同窗口、同非重叠）
  3) 正交化后 C 的增量 IC（C 对 rev 回归取残差）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
META = Path("O:/data/hf-ashare-1min/metadata")
Q = Path("O:/data/qlib_cn/ext/cn_data")
OUT = ROOT / "output" / "c_ic"


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal) - start)
    return pd.Series(v[:n], index=cal[start:start + n])


def main() -> int:
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                          if x.strip()])
    df = pd.concat([pd.read_parquet(p) for p in (OUT / "parts").glob("*.parquet")],
                   ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df = df.sort_values(["symbol", "date"])
    gp = df.groupby("symbol", group_keys=False)
    for L in (20, 60):
        df[f"C1_{L}"] = gp["eps"].apply(lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum())

    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    ex_map = dict(zip(cov.symbol, cov.exchange))
    adj = []
    for sym, g in df.groupby("symbol"):
        p = Q / "features" / f"{sym}.{ex_map.get(sym,'SZ')}" / "close.day.bin"
        if not p.exists():
            continue
        s = read_bin(p, cal).reindex(g.date.to_numpy())
        adj.append(pd.DataFrame({"symbol": sym, "date": g.date.to_numpy(), "px": s.to_numpy()}))
    adj = pd.concat(adj, ignore_index=True)
    df = df.merge(adj, on=["symbol", "date"], how="left").sort_values(["symbol", "date"])
    g2 = df.groupby("symbol")
    for L in (20, 60):
        df[f"rev_{L}"] = -(df["px"] / g2["px"].shift(L) - 1)
        df[f"fwd_{L}"] = g2["px"].shift(-L) / df["px"] - 1

    def _rho(a, b):
        m = np.isfinite(a) & np.isfinite(b)
        if m.sum() < 100:
            return np.nan
        return float(pd.Series(a[m]).corr(pd.Series(b[m]), method="spearman"))

    res = {}
    for L in (20, 60):
        dts = np.array(sorted(df.date.unique()))[::L]
        corr_ic, corr_c, rev_ic, inc_ic = [], [], [], []
        for d in dts:
            s = df[df.date == d].dropna(subset=[f"C1_{L}", f"rev_{L}", f"fwd_{L}"])
            if len(s) < 100:
                continue
            corr_c.append(_rho(s[f"C1_{L}"].to_numpy(float), s[f"rev_{L}"].to_numpy(float)))
            corr_ic.append(_rho(s[f"C1_{L}"].to_numpy(float), s[f"fwd_{L}"].to_numpy(float)))
            rev_ic.append(_rho(s[f"rev_{L}"].to_numpy(float), s[f"fwd_{L}"].to_numpy(float)))
            # 正交化：C 对 rev 做横截面 OLS，取残差
            x = s[f"rev_{L}"].to_numpy(float)
            y = s[f"C1_{L}"].to_numpy(float)
            X = np.column_stack([np.ones(len(x)), x])
            coef, *_ = np.linalg.lstsq(X, y, rcond=None)
            resid = y - X @ coef
            inc_ic.append(_rho(resid, s[f"fwd_{L}"].to_numpy(float)))
        res[f"L{L}"] = {
            "n_periods": len(corr_ic),
            "corr_C_vs_rev": float(np.nanmean(corr_c)),
            "ic_C": float(np.nanmean(corr_ic)),
            "ic_rev": float(np.nanmean(rev_ic)),
            "ic_C_resid": float(np.nanmean(inc_ic)),
            "frac_periods_C_resid_neg": float(np.nanmean(np.array(inc_ic) < 0)),
        }

    (OUT / "redundancy.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
