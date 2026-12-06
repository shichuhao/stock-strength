"""A2.0 执行数据充分性审计（只读）。

回答：现有分钟 OHLCV 能否支持"实际可成交"判断，还是只能做价格代理。
检查项：
1) 停牌（交易日无 bar）
2) 分钟缺失（bar 数 < 230）
3) 开盘涨停：全天封死 vs 盘中打开（后者可能买得到）
4) 收盘跌停：全天封死 vs 盘中打开（后者可能卖得掉）
5) 部分日（末日截断）
6) 成交额字段可用性（参与率约束所需）
输出 output/a2_0_audit/{result.json, by_stock.csv}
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
OUT = ROOT / "output" / "a2_0_audit"
PERIODS = {"2010_2014": ("2010-01-04", "2014-12-31"),
           "2015_2026": ("2015-01-05", "2026-08-07")}
N_SAMPLE = 150
SEED = 20261209


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()
    rng = np.random.default_rng(SEED)
    sample = sorted(rng.choice(syms, size=min(N_SAMPLE, len(syms)), replace=False))
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                          if x.strip()])
    res = {"sample_n": len(sample), "seed": SEED, "periods": {}}
    rows = []
    for sym in sample:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        ts = f"{sym}.{ex}"
        mp = HF / ex / f"{sym}.parquet"
        if not mp.exists():
            continue
        m = pd.read_parquet(mp, columns=["timestamp", "open", "high", "low", "close", "turnover"])
        m["date"] = pd.to_datetime(m.timestamp).dt.normalize()
        g = m.groupby("date").agg(n=("close", "size"), hi=("high", "max"), lo=("low", "min"),
                                  op=("open", "first"), cl=("close", "last"),
                                  amt=("turnover", "sum"), first_ts=("timestamp", "min"))
        # 日线涨跌停与原始价
        base = Q / "features" / ts
        if not (base / "close.day.bin").exists():
            continue
        def rb(name):
            a = np.fromfile(base / name, dtype="<f4")
            s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
            return pd.Series(v[:n], index=cal[s:s + n])
        adj = rb("close.day.bin"); fac = rb("factor.day.bin")
        op = rb("open.day.bin") if (base / "open.day.bin").exists() else None
        up = rb("up_limit.day.bin"); dn = rb("down_limit.day.bin")
        tp = DP / f"{sym}.parquet"
        K = np.nan
        if tp.exists():
            d0 = pd.read_parquet(tp, columns=["date", "close"])
            d0["date"] = pd.to_datetime(d0.date)
            raw = d0.set_index("date")["close"].reindex(adj.index)
            j = np.isfinite(raw) & np.isfinite(adj) & np.isfinite(fac) & (adj > 0)
            if j.sum() > 20:
                ratio = (raw[j] * fac[j] / adj[j]).replace([np.inf, -np.inf], np.nan).dropna()
                if len(ratio) > 20:
                    K = float(ratio.median())
        raw_open = (op * K / fac) if op is not None else pd.Series(np.nan, index=adj.index)
        raw_close = adj * K / fac
        df = pd.DataFrame({"n": g.n, "hi": g.hi, "lo": g.lo, "raw_open": raw_open,
                           "raw_close": raw_close, "up": up, "dn": dn,
                           "amt": g.amt})
        df["date"] = df.index
        df["symbol"] = sym
        rows.append(df)
    allrows = pd.concat(rows, ignore_index=True) if rows else pd.DataFrame()
    if allrows.empty:
        print("no data"); return 1
    allrows.to_parquet(OUT / "daily_exec_flags.parquet", index=False)
    for pname, (s0, e0) in PERIODS.items():
        S, E = pd.Timestamp(s0), pd.Timestamp(e0)
        d = allrows[(allrows.date >= S) & (allrows.date <= E)].copy()
        if d.empty:
            continue
        d["suspended"] = d.n.isna() | (d.n == 0)
        d["missing_minutes"] = (~d.suspended) & (d.n < 230)
        d["limit_up_open"] = (d.raw_open >= d.up - 1e-6)
        d["up_sealed"] = d.limit_up_open & (d.lo >= d.up - 1e-6)
        d["up_broke"] = d.limit_up_open & ~d.up_sealed
        d["limit_dn_close"] = (d.raw_close <= d.dn + 1e-6)
        d["dn_sealed"] = d.limit_dn_close & (d.hi <= d.dn + 1e-6)
        d["dn_broke"] = d.limit_dn_close & ~d.dn_sealed
        n = len(d)
        res["periods"][pname] = {
            "stock_days": int(n),
            "suspended_pct": float(d.suspended.mean() * 100),
            "missing_minutes_pct": float(d.missing_minutes.mean() * 100),
            "limit_up_open_pct": float(d.limit_up_open.mean() * 100),
            "limit_up_sealed_pct_of_open": float(d.up_sealed.sum() / max(1, d.limit_up_open.sum()) * 100),
            "limit_up_broke_pct_of_open": float(d.up_broke.sum() / max(1, d.limit_up_open.sum()) * 100),
            "limit_dn_close_pct": float(d.limit_dn_close.mean() * 100),
            "limit_dn_sealed_pct_of_close": float(d.dn_sealed.sum() / max(1, d.limit_dn_close.sum()) * 100),
            "limit_dn_broke_pct_of_close": float(d.dn_broke.sum() / max(1, d.limit_dn_close.sum()) * 100),
            "amount_available_pct": float(d.amt.notna().mean() * 100),
        }
    res["verdict"] = {
        "verifiable": ["停牌（无 bar）", "分钟缺失", "开盘价是否等于涨停价",
                       "全天是否封死在涨停/跌停（high/low 判定）", "分钟成交额（参与率）"],
        "proxy_only": ["能否真正买入（无盘口/委托队列，只能按价格推断）",
                       "能否真正卖出（同上）", "部分成交与排队", "滑点"],
        "conclusion": "现有分钟 OHLCV 只能做执行代理；不得声称已完成真实执行验证",
    }
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
