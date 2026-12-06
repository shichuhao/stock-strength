"""A2.0（修正口径 V1）：执行数据充分性审计。

修正：raw_open = open、raw_close = close，与 up_limit/down_limit 直接同量纲比较；
不再做 K 换算。旧目录 output/a2_0_audit/ 保留（量纲错误，无效）。
输出 output/a2_0_audit_v1/
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
DP = ROOT / "output" / "daily_panel" / "parts"
AUD = ROOT / "output" / "g2_universe_audit_gateA"
OUT = ROOT / "output" / "a2_0_audit_v1"
PERIODS = {"2010_2014": ("2010-01-04", "2014-12-31"),
           "2015_2026": ("2015-01-05", "2026-08-07")}
N_SAMPLE = 150
SEED = 20261209


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()
    rng = np.random.default_rng(SEED)
    sample = sorted(rng.choice(syms, size=min(N_SAMPLE, len(syms)), replace=False))
    cal = np.array([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                    if x.strip()])
    cal_dt = pd.to_datetime(cal)
    rows = []
    for sym in sample:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        ts = f"{sym}.{ex}"
        mp = HF / ex / f"{sym}.parquet"
        base = Q / "features" / ts
        if not mp.exists() or not (base / "close.day.bin").exists():
            continue
        m = pd.read_parquet(mp, columns=["timestamp", "high", "low", "close", "open", "turnover"])
        m["date"] = pd.to_datetime(m.timestamp).dt.normalize()
        g = m.groupby("date").agg(n=("close", "size"), hi=("high", "max"), lo=("low", "min"),
                                  op=("open", "first"), cl=("close", "last"),
                                  amt=("turnover", "sum"))
        def rb(name):
            p = base / name
            if not p.exists():
                return pd.Series(np.nan, index=cal_dt)
            a = np.fromfile(p, dtype="<f4")
            s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
            return pd.Series(v[:n], index=cal_dt[s:s + n]).reindex(cal_dt)
        close = rb("close.day.bin")
        open_ = rb("open.day.bin")
        up = rb("up_limit.day.bin")
        dn = rb("down_limit.day.bin")
        df = pd.DataFrame({"n": g.n, "hi": g.hi, "lo": g.lo,
                           "raw_open": open_, "raw_close": close,
                           "up": up, "dn": dn, "amt": g.amt})
        df["symbol"] = sym
        rows.append(df.reset_index().rename(columns={"index": "date"}))
    allrows = pd.concat(rows, ignore_index=True)
    allrows.to_parquet(OUT / "daily_exec_flags.parquet", index=False)
    res = {"sample_n": len(sample), "seed": SEED,
           "convention": "raw_open=open, raw_close=close, 与 up_limit/down_limit 直接比较",
           "periods": {}}
    for pname, (s0, e0) in PERIODS.items():
        d = allrows[(allrows.date >= s0) & (allrows.date <= e0)].copy()
        if d.empty:
            continue
        d["suspended"] = d.n.isna() | (d.n == 0)
        d["missing_minutes"] = (~d.suspended) & (d.n < 230)
        d["limit_up_open"] = d.raw_open >= d.up - 1e-6
        d["up_sealed"] = d.limit_up_open & (d.lo >= d.up - 1e-6)
        d["limit_dn_close"] = d.raw_close <= d.dn + 1e-6
        d["dn_sealed"] = d.limit_dn_close & (d.hi <= d.dn + 1e-6)
        n = len(d)
        res["periods"][pname] = {
            "stock_days": int(n),
            "suspended_pct": float(d.suspended.mean() * 100),
            "missing_minutes_pct": float(d.missing_minutes.mean() * 100),
            "limit_up_open_pct": float(d.limit_up_open.mean() * 100),
            "limit_up_sealed_pct_of_open": float(d.up_sealed.sum() /
                                                 max(1, d.limit_up_open.sum()) * 100),
            "limit_dn_close_pct": float(d.limit_dn_close.mean() * 100),
            "limit_dn_sealed_pct_of_close": float(d.dn_sealed.sum() /
                                                  max(1, d.limit_dn_close.sum()) * 100),
            "amount_available_pct": float(d.amt.notna().mean() * 100),
            "sanity_limit_up_plausible": bool(d.limit_up_open.mean() < 0.10),
        }
    res["verdict"] = {
        "verifiable": ["停牌（无 bar）", "分钟缺失", "开盘价是否等于涨停价",
                       "全天封死（high/low 判定）", "分钟成交额（参与率）"],
        "proxy_only": ["真实买入可行性（无盘口/委托队列）", "真实卖出可行性",
                       "部分成交与排队", "滑点"],
        "conclusion": "分钟 OHLCV 只能做执行代理；不得声称已完成真实执行验证",
    }
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
