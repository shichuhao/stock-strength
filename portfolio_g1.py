"""G1 小规模组合原型（预注册协议见 research/PORTFOLIO_PROTOCOL.md）。

主信号 rev20/rev60，对照 C1_20/C1_60；日频、每 L 日非重叠调仓；
t+1 开盘入场、t+L 收盘出场；涨跌停/停牌/流动性约束；成本与换手实测。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
SRC = ROOT / "output" / "c_ic"
OUT = ROOT / "output" / "portfolio_g1"
START, END = pd.Timestamp("2015-01-05"), pd.Timestamp("2026-08-07")
LS = (20, 60)
COST_BUY = (2.5 + 0.1 + 5.0) / 1e4        # 佣金+过户+滑点（买）
COST_SELL = (2.5 + 0.1 + 5.0 + 5.0) / 1e4  # 加印花税（卖）
MIN_AMT = 2e7                              # 20 日中位成交额 >= 2000 万元


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal) - start)
    return pd.Series(v[:n], index=cal[start:start + n])


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = json.loads((SRC / "sample_manifest.json").read_text(encoding="utf-8"))["symbols"]
    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= START) & (cal_full <= END)]
    print(f"样本 {len(syms)} 只 / 日历 {len(cal)} 日", flush=True)

    # 原始收盘（HF，用于把 qlib 涨跌停价换算到同一量纲）
    raw_close = pd.read_csv(ROOT / "output" / "daily_panel" / "coverage_by_stock.csv",
                            dtype={"symbol": str})
    del raw_close
    hf = {}
    for p in (ROOT / "output" / "c_independence" / "parts").glob("*.parquet"):
        d = pd.read_parquet(p, columns=["date", "close"])
        hf[p.stem] = d.set_index("date")["close"]

    frames = []
    for sym in syms:
        d = pd.read_parquet(SRC / "parts" / f"{sym}.parquet")
        d["date"] = pd.to_datetime(d["date"])
        d = d.set_index("date").reindex(cal)
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        for field, name in (("close.day.bin", "adj"), ("open.day.bin", "adj_open"),
                            ("up_limit.day.bin", "up_lim"), ("down_limit.day.bin", "down_lim"),
                            ("volume.day.bin", "vol"), ("factor.day.bin", "fac")):
            fp = Q / "features" / f"{sym}.{ex}" / field
            if fp.exists():
                d[name] = read_bin(fp, cal_full).reindex(cal).to_numpy()
        # 换算系数 K：raw = adj * K / factor（用 HF 原始收盘求 K）
        K = np.nan
        if sym in hf:
            j = d.index.intersection(hf[sym].index)
            if len(j) > 100:
                ratio = (hf[sym].reindex(j) * d.loc[j, "fac"] / d.loc[j, "adj"]).replace(
                    [np.inf, -np.inf], np.nan).dropna()
                if len(ratio) > 50:
                    K = float(ratio.median())
        d["K"] = K
        frames.append(d.reset_index().rename(columns={"index": "date"}).assign(symbol=sym))
    panel = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
    print(f"面板 {len(panel):,} 行", flush=True)

    # 用 qlib 因子还原原始价，并与涨跌停价同量纲比较
    gp = panel.groupby("symbol", group_keys=False)
    for L in LS:
        mp = int(np.ceil(0.8 * L))
        s = gp["eps"]
        panel[f"C1_{L}"] = s.rolling(L, min_periods=mp).sum().reset_index(level=0, drop=True)
        panel.loc[panel["eps"].isna(), f"C1_{L}"] = np.nan
        panel[f"rev_{L}"] = -(panel["adj"] / gp["adj"].shift(L) - 1)
        # 成交额代理：volume(手) * 100 * 原始价（用 adj 作比例，仅用于流动性排序）
        panel["amt"] = panel["vol"] * 100 * panel["adj"]
        panel["amt20"] = gp["amt"].transform(lambda x: x.rolling(20, min_periods=10).median())

    # 用 qlib 原始涨跌停价判断（不是收益阈值近似）
    # raw = adj * K / factor；开盘同理
    panel["raw_close"] = panel["adj"] * panel["K"] / panel["fac"]
    panel["raw_open"] = panel["adj_open"] * panel["K"] / panel["fac"]
    panel["limit_up_flag"] = panel["raw_open"] >= panel["up_lim"] - 1e-6
    panel["limit_dn_flag"] = panel["raw_open"] <= panel["down_lim"] + 1e-6
    # 卖出日跌停封死（收盘价在跌停）也不可成交
    panel["sell_locked"] = panel["raw_close"] <= panel["down_lim"] + 1e-6

    def grp_syms(g):
        return g["symbol"].tolist() if hasattr(g, "symbol") else g["symbol"]

    res = {}
    for L in LS:
        for sig in (f"rev_{L}", f"C1_{L}"):
            rows = []
            dts = cal[::L]
            prev_set = set()
            for d in dts:
                s = panel[panel.date == d]
                if len(s) < 200:
                    continue
                s = s.dropna(subset=[sig, "adj", "adj_open"]).copy()
                s = s[s.amt20 >= MIN_AMT]
                if len(s) < 100:
                    continue
                k = max(5, len(s) // 5)
                hi = s.nlargest(k, sig)       # rev 最高 / C 最高
                lo = s.nsmallest(k, sig)
                ex_d = cal[cal.get_loc(d) + 1] if cal.get_loc(d) + 1 < len(cal) else None
                exit_d = cal[cal.get_loc(d) + L] if cal.get_loc(d) + L < len(cal) else None
                if ex_d is None or exit_d is None:
                    continue
                px = panel[panel.date.isin([ex_d, exit_d])][["symbol", "date", "adj", "adj_open",
                             "limit_up_flag", "limit_dn_flag", "sell_locked"]]
                px_e = px[px.date == ex_d].set_index("symbol")
                px_x = px[px.date == exit_d].set_index("symbol")
                def ret_for(grp):
                    vals = []
                    for sym in grp.symbol:
                        if sym not in px_e.index or sym not in px_x.index:
                            continue
                        if px_e.loc[sym, "limit_up_flag"]:      # 涨停买不进
                            continue
                        if px_e.loc[sym, "limit_dn_flag"]:          # 跌停开盘不买
                            continue
                        if px_x.loc[sym, "sell_locked"]:            # 出场日跌停封死，卖不出
                            continue
                        o = px_e.loc[sym, "adj_open"]
                        c = px_x.loc[sym, "adj"]
                        if not np.isfinite(o) or not np.isfinite(c) or o <= 0:
                            continue
                        vals.append((sym, c / o - 1))
                    return vals
                longs = ret_for(hi)
                shorts = ret_for(lo)
                if len(longs) < 10 or len(shorts) < 10:
                    continue
                r_l = np.mean([v for _, v in longs])
                r_s = np.mean([v for _, v in shorts])
                # 换手按实际持有的组合（多+空）计算，不是整个横截面
                cur = set(grp_syms(hi)) | set(grp_syms(lo))
                turn = len(cur ^ prev_set) / max(1, len(cur))
                gross_ls = (r_l - r_s) / 2
                cost_ls = turn * (COST_BUY + COST_SELL) * 2
                gross_lo = r_l
                cost_lo = turn * (COST_BUY + COST_SELL)
                # 等权基准：同一入场/出场窗口内所有可交易股票的平均收益
                bench_vals = [v for sym, v in ret_for(s) if np.isfinite(v)]
                bench = float(np.mean(bench_vals)) if bench_vals else np.nan
                top10 = sorted([v for _, v in longs], reverse=True)[:10]
                conc = float(sum(top10) / sum(v for _, v in longs)) if longs and sum(v for _, v in longs) else np.nan
                rows.append({"date": str(d.date()), "bench": bench, "top10_share": conc,
                             "n_long": len(longs), "n_short": len(shorts),
                             "gross_ls": gross_ls, "net_ls": gross_ls - cost_ls,
                             "gross_long": gross_lo, "net_long": gross_lo - cost_lo,
                             "turnover": turn, "cost_ls": cost_ls, "cost_long": cost_lo})
                prev_set = cur
            df = pd.DataFrame(rows)
            if df.empty:
                continue
            eq = (1 + df.net_ls).cumprod()
            dd = float((eq / eq.cummax() - 1).min())
            yr = pd.to_datetime(df.date).dt.year
            ygrp = df.groupby(yr)["net_ls"].mean()
            rec = {"periods": int(len(df)),
                   "max_drawdown_net_ls": dd,
                   "positive_years": int((ygrp > 0).sum()), "n_years": int(len(ygrp)),
                   "bench_mean": float(df.bench.mean()),
                   "excess_ls_mean": float((df.net_ls - df.bench).mean()),
                   "top10_share_median": float(df.top10_share.median()),
                   "gross_ls_mean": float(df.gross_ls.mean()),
                   "net_ls_mean": float(df.net_ls.mean()),
                   "gross_long_mean": float(df.gross_long.mean()),
                   "net_long_mean": float(df.net_long.mean()),
                   "turnover_mean": float(df.turnover.mean()),
                   "pos_periods_net_ls": float((df.net_ls > 0).mean()),
                   "net_ls_annualized": float(df.net_ls.mean() * (244 / L)),
                   "net_long_annualized": float(df.net_long.mean() * (244 / L))}
            res[f"{sig}_L{L}"] = rec
            df.to_csv(OUT / f"{sig}_L{L}.csv", index=False, encoding="utf-8-sig")

    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== G1 组合原型结果（成本为假设）===")
    print(f"{'signal':14s} {'n':>5s} {'gross_ls':>10s} {'net_ls':>10s} "
          f"{'net_ls_ann':>11s} {'net_long_ann':>12s} {'turn':>7s} {'pos%':>7s} {'exc':>9s} {'mdd':>8s}")
    for k, v in res.items():
        print(f"{k:14s} {v['periods']:5d} {v['gross_ls_mean']*1e4:+9.2f}bp "
              f"{v['net_ls_mean']*1e4:+9.2f}bp {v['net_ls_annualized']*100:+10.2f}% "
              f"{v['net_long_annualized']*100:+11.2f}% {v['turnover_mean']:7.3f} "
              f"{v['pos_periods_net_ls']:7.0%} {v['excess_ls_mean']*1e4:+8.2f}bp "
              f"{v['max_drawdown_net_ls']*100:+7.2f}%")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
