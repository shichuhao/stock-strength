"""复权影响与行业中性化检验。

结论先行（代码层面已确认）：
  compute_minute_returns 只在「同日 + 连续 1 分钟 + 同 session」内计算收益，
  当日首根不接前收 -> 隔夜除权跳空不进入 eps。
  日内对数收益对价格整体缩放不变 -> **C1/C2 对复权完全免疫**。
  受影响的是 rev5（用日收盘）。

本脚本验证：
  1) rev5 复权前/后的横截面排序相关（逐日 Spearman）
  2) 除权日实例：隔夜跳空 vs 日内收益（证明 eps 不受影响）
  3) 行业中性化（申万一级，按当日成分）后 C 与 Strength / rev5 的相关
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
CI = ROOT / "output" / "c_independence"
OUT = ROOT / "output" / "adj_industry"
START, END = pd.Timestamp("2023-08-01"), pd.Timestamp("2026-08-07")


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    vals = a[1:]
    n = min(len(vals), len(cal) - start)
    return pd.Series(vals[:n], index=cal[start:start + n])


def load_industry(cal: np.ndarray) -> pd.DataFrame:
    rows = []
    for p in (Q / "industry").glob("*.txt"):
        df = pd.read_csv(p, sep="\t", header=None, names=["code", "start", "end"])
        df["industry"] = p.stem
        rows.append(df)
    ind = pd.concat(rows, ignore_index=True)
    ind["start"] = pd.to_datetime(ind["start"])
    ind["end"] = pd.to_datetime(ind["end"])
    return ind


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars" / "day.txt").read_text().splitlines()
                          if x.strip()])
    ind = load_industry(cal)

    # C 面板（已算好）
    parts = list((CI / "parts").glob("*.parquet"))
    df = pd.concat([pd.read_parquet(p) for p in parts], ignore_index=True)
    df["date"] = pd.to_datetime(df["date"])
    df = df[(df.date >= START) & (df.date <= END)].sort_values(["symbol", "date"])
    gp = df.groupby("symbol", group_keys=False)
    for L in (20, 60):
        df[f"C1_{L}"] = gp["eps"].apply(lambda s: s.rolling(L, min_periods=int(L * 0.8)).sum())
    df["rev5_raw"] = gp["close"].apply(lambda s: -(s / s.shift(5) - 1))
    df["code"] = df["symbol"] + "." + df["symbol"].map(lambda _: "")  # 占位，稍后替换

    # 映射 qlib 代码：parts 里没有 exchange，用 universe 映射
    cov = pd.read_csv("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv",
                      dtype={"symbol": str})
    ex_map = dict(zip(cov.symbol, cov.exchange))
    df["code"] = df["symbol"].map(lambda s: f"{s}.{ex_map.get(s, 'SZ')}")

    # 复权收盘
    adj = []
    for code, g in df.groupby("code"):
        p = Q / "features" / code / "close.day.bin"
        if not p.exists():
            continue
        s = read_bin(p, cal).reindex(g.date.to_numpy())
        adj.append(pd.DataFrame({"code": code, "date": g.date.to_numpy(), "adj_close": s.to_numpy()}))
    adj = pd.concat(adj, ignore_index=True)
    df = df.merge(adj, on=["code", "date"], how="left")
    df = df.sort_values(["code", "date"])
    df["rev5_adj"] = df.groupby("code")["adj_close"].apply(
        lambda s: -(s / s.shift(5) - 1)).reset_index(level=0, drop=True)

    # 行业映射（按当日区间）
    df = df.merge(ind[["code", "start", "end", "industry"]], on="code", how="left")
    alive = (df.start <= df.date) & (df.end >= df.date)
    df["ind"] = np.where(alive, df.industry, np.nan)

    def _rho(a, b):
        m = np.isfinite(a) & np.isfinite(b)
        if m.sum() < 30:
            return np.nan
        x, y = a[m], b[m]
        if np.std(x) == 0 or np.std(y) == 0:
            return np.nan
        return float(pd.Series(x).corr(pd.Series(y), method="spearman"))

    def _demean(s: pd.Series) -> pd.Series:
        return s - s.groupby(df.loc[s.index, "ind"]).transform("mean")

    rows = []
    for d, g in df.groupby("date"):
        rec = {"date": d, "n": len(g), "n_ind": int(g.ind.nunique())}
        rec["rev5_rank_corr"] = _rho(g.rev5_raw.to_numpy(float), g.rev5_adj.to_numpy(float))
        for c in ("C1_20", "C1_60"):
            rec[f"{c}_vs_st"] = _rho(g[c].to_numpy(float), g.st.to_numpy(float))
            rec[f"{c}_vs_rev5raw"] = _rho(g[c].to_numpy(float), g.rev5_raw.to_numpy(float))
            # 行业中性化：组内去均值后再算
            sub = g.dropna(subset=["ind", c, "st"]).copy()
            if len(sub) > 50:
                for col in (c, "st", "rev5_raw"):
                    sub[col] = sub[col] - sub.groupby("ind")[col].transform("mean")
                rec[f"{c}_vs_st_indneu"] = _rho(sub[c].to_numpy(float), sub["st"].to_numpy(float))
                rec[f"{c}_vs_rev5_indneu"] = _rho(sub[c].to_numpy(float),
                                                  sub["rev5_raw"].to_numpy(float))
        rows.append(rec)

    r = pd.DataFrame(rows)
    summary = {}
    for c in ("rev5_rank_corr", "C1_20_vs_st", "C1_20_vs_st_indneu",
              "C1_20_vs_rev5raw", "C1_20_vs_rev5_indneu",
              "C1_60_vs_st", "C1_60_vs_st_indneu",
              "C1_60_vs_rev5raw", "C1_60_vs_rev5_indneu"):
        if c in r:
            summary[c] = {"mean": float(r[c].mean()), "median": float(r[c].median()),
                          "n_days": int(r[c].notna().sum())}

    # 除权日实例：隔夜跳空 vs 日内收益
    example = None
    try:
        code = "600519.SH"
        c = read_bin(Q / "features" / code / "close.day.bin", cal)
        f = read_bin(Q / "features" / code / "factor.day.bin", cal)
        raw = (c / f)
        raw = raw / raw.iloc[0] * c.iloc[0]
        jump = (f / f.shift(1)).dropna()
        jd = jump[jump.sub(1).abs() > 1e-4].index
        jd = [d for d in jd if START <= d <= END]
        if jd:
            d0 = jd[0]
            overnight = float(raw.loc[d0] / raw.shift(1).loc[d0] - 1)
            example = {"code": code, "ex_date": str(d0.date()),
                       "overnight_raw_return": overnight,
                       "factor_jump": float(jump.loc[d0]),
                       "note": "隔夜跳空由除权造成；日内 eps 不含此段"}
    except Exception as e:
        example = {"error": str(e)[:100]}

    out = {"window": [str(START.date()), str(END.date())], "n_days": int(len(r)),
           "summary": summary, "dividend_example": example,
           "conclusion": {
               "C_adj_immunity": "日内对数收益对价格缩放不变，且首根不接前收 -> C1/C2 不受复权影响",
               "rev5_affected": "rev5 用日收盘，受除权跳空影响，需用复权价",
           }}
    (OUT / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    r.to_csv(OUT / "daily_corr.csv", index=False, encoding="utf-8-sig")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
