"""R1：方向 A 的状态变量可行性审查（只算状态序列，不算 IC、不跑回归）。

检验：
1) 能否用现有日频数据构造三个预注册状态变量
2) 历史覆盖、缺失、逐年分布
3) PIT 可行性：扩展窗口分位 vs 全样本分位（避免前视）
输出 output/r1_feasibility/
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
OUT = ROOT / "output" / "r1_feasibility"
START, END = "2010-01-04", "2026-08-07"


def rb(ts: str, name: str, cal: pd.DatetimeIndex) -> pd.Series:
    p = Q / "features" / ts / name
    if not p.exists():
        return pd.Series(dtype=float)
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
    return pd.Series(v[:n], index=cal[s:s + n])


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                          if x.strip()])
    cal = cal[(cal >= START) & (cal <= END)]
    rets, amts = [], []
    for sym in syms:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        c = rb(f"{sym}.{ex}", "close.day.bin", cal).reindex(cal)
        f = rb(f"{sym}.{ex}", "factor.day.bin", cal).reindex(cal)
        if c.empty:
            continue
        adj = c * f
        rets.append(adj.pct_change())
        tp = DP / f"{sym}.parquet"
        if tp.exists():
            d = pd.read_parquet(tp, columns=["date", "turnover"])
            d["date"] = pd.to_datetime(d.date)
            amts.append(d.set_index("date")["turnover"].reindex(cal))
    R = pd.concat(rets, axis=1)
    A = pd.concat(amts, axis=1)
    # 市场等权日收益与覆盖
    mkt = R.mean(axis=1)
    n_stocks = R.notna().sum(axis=1)
    vol20 = mkt.rolling(20, min_periods=15).std() * np.sqrt(252)
    ret20 = mkt.rolling(20, min_periods=15).apply(lambda x: (1 + x).prod() - 1, raw=True)
    med_amt = A.median(axis=1)
    liq_yoy = med_amt / med_amt.shift(250) - 1

    df = pd.DataFrame({"mkt_ret": mkt, "vol20": vol20, "ret20": ret20,
                       "med_amt": med_amt, "liq_yoy": liq_yoy, "n_stocks": n_stocks})
    # 状态：全样本三分位（仅诊断）与扩展窗口三分位（PIT 可用）
    df["vol_q_full"] = pd.qcut(df.vol20, 3, labels=["low", "mid", "high"])
    df["ret_sign_full"] = np.where(df.ret20 > 0, "up", "down")
    df["liq_q_full"] = pd.qcut(df.liq_yoy, 3, labels=["low", "mid", "high"])
    exp_q = []
    for i in range(len(df)):
        s = df.vol20.iloc[:i + 1].dropna()
        v = df.vol20.iloc[i]
        if len(s) < 250 or not np.isfinite(v):
            exp_q.append(np.nan)
        else:
            exp_q.append(float((s < v).mean()))
    df["vol_pct_expanding"] = exp_q
    df["vol_tercile_pit"] = pd.cut(df.vol_pct_expanding, [0, 1 / 3, 2 / 3, 1],
                                   labels=["low", "mid", "high"], include_lowest=True)

    df.to_csv(OUT / "state_series.csv", encoding="utf-8-sig")
    yearly = df.groupby(df.index.year).agg(
        days=("mkt_ret", "size"),
        n_stocks_median=("n_stocks", "median"),
        vol_valid=("vol20", lambda x: int(x.notna().sum())),
        ret20_valid=("ret20", lambda x: int(x.notna().sum())),
        liq_valid=("liq_yoy", lambda x: int(x.notna().sum())),
        pit_valid=("vol_tercile_pit", lambda x: int(x.notna().sum())))
    res = {
        "universe_n": len(syms), "days": int(len(df)),
        "mkt_ret_missing": int(df.mkt_ret.isna().sum()),
        "n_stocks_median": float(df.n_stocks.median()),
        "n_stocks_min": int(df.n_stocks.min()),
        "vol20_missing": int(df.vol20.isna().sum()),
        "ret20_missing": int(df.ret20.isna().sum()),
        "liq_yoy_missing": int(df.liq_yoy.isna().sum()),
        "pit_tercile_missing": int(df.vol_tercile_pit.isna().sum()),
        "pit_first_valid": str(df.vol_tercile_pit.first_valid_index().date())
        if df.vol_tercile_pit.notna().any() else None,
        "full_sample_tercile_counts": df.vol_q_full.value_counts().to_dict(),
        "pit_tercile_counts": df.vol_tercile_pit.value_counts().to_dict(),
        "yearly": yearly.reset_index().astype(str).to_dict("records"),
        "notes": [
            "市场收益用 2,606 只等权构造，无指数数据",
            "PIT 分位用扩展窗口（≥250 日），避免全样本前视",
            "流动性同比用 250 交易日滞后",
        ],
    }
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps({k: v for k, v in res.items() if k != "yearly"},
                     ensure_ascii=False, indent=2))
    print("\n逐年:")
    print(yearly.to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
