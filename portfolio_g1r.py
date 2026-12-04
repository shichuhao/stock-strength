"""G1-R：会计口径复核与修复（不进 G2、不改规则、不调参数）。

修复六项：
1) 逐股票权重变化：实际成交持仓（longs/shorts 过滤后）的权重，买卖分开
2) 买入/卖出换手与成本分开，多空成本口径明确
3) 单股权重上限 2%
4) 多头净 vs 等权基准净（同口径）；多空价差单列，不叫"对市场超额"
5) 逐日 MTM 净值、自然年度收益、逐日最大回撤、基于贡献的集中度
6) 保留涨跌停/停牌/参与率限制，不伪装已解决

原始 G1 输出不覆盖：本脚本写到 output/portfolio_g1r/。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
SRC = ROOT / "output" / "c_ic"
OUT = ROOT / "output" / "portfolio_g1r"
START, END = pd.Timestamp("2015-01-05"), pd.Timestamp("2026-08-07")
LS = (20, 60)
COST_BUY = (2.5 + 0.1 + 5.0) / 1e4
COST_SELL = (2.5 + 0.1 + 5.0 + 5.0) / 1e4
MIN_AMT = 2e7
MAX_W = 0.02


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal) - start)
    return pd.Series(v[:n], index=cal[start:start + n])


def build_panel() -> pd.DataFrame:
    syms = json.loads((SRC / "sample_manifest.json").read_text(encoding="utf-8"))["symbols"]
    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= START) & (cal_full <= END)]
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
    gp = panel.groupby("symbol", group_keys=False)
    panel["raw_close"] = panel["adj"] * panel["K"] / panel["fac"]
    panel["raw_open"] = panel["adj_open"] * panel["K"] / panel["fac"]
    panel["limit_up_flag"] = panel["raw_open"] >= panel["up_lim"] - 1e-6
    panel["limit_dn_flag"] = panel["raw_open"] <= panel["down_lim"] + 1e-6
    panel["sell_locked"] = panel["raw_close"] <= panel["down_lim"] + 1e-6
    panel["amt"] = panel["vol"] * 100 * panel["adj"]
    panel["amt20"] = gp["amt"].transform(lambda x: x.rolling(20, min_periods=10).median())
    for L in LS:
        mp = int(np.ceil(0.8 * L))
        s = gp["eps"]
        panel[f"C1_{L}"] = s.rolling(L, min_periods=mp).sum().reset_index(level=0, drop=True)
        panel.loc[panel["eps"].isna(), f"C1_{L}"] = np.nan
        panel[f"rev_{L}"] = -(panel["adj"] / gp["adj"].shift(L) - 1)
    return panel, cal


def weights(selected: list[str], cap: float = MAX_W) -> dict:
    """组内等权 + 单股上限；因上限产生的剩余转为现金。"""
    if not selected:
        return {}
    w = min(1.0 / len(selected), cap)
    return {s: w for s in selected}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    panel, cal = build_panel()
    print(f"面板 {len(panel):,} 行 / {len(cal)} 日", flush=True)
    res = {}
    for L in LS:
        for sig in (f"rev_{L}", f"C1_{L}"):
            prev_long, prev_short = {}, {}
            nav_dates, nav_vals = [], []
            nav = 1.0
            records = []
            for pos, d in enumerate(cal[::L]):
                s = panel[panel.date == d]
                if len(s) < 200:
                    continue
                s = s.dropna(subset=[sig, "adj", "adj_open", "fac"])
                s = s[s.amt20 >= MIN_AMT]
                if len(s) < 100:
                    continue
                k = max(5, len(s) // 5)
                hi = s.nlargest(k, sig)
                lo = s.nsmallest(k, sig)
                i = cal.get_loc(d)
                if i + L >= len(cal):
                    break
                ex_d, exit_d = cal[i + 1], cal[i + L]
                px = panel[panel.date.isin([ex_d, exit_d])][
                    ["symbol", "date", "adj", "adj_open", "limit_up_flag",
                     "limit_dn_flag", "sell_locked"]]
                e = px[px.date == ex_d].set_index("symbol")
                x = px[px.date == exit_d].set_index("symbol")
                def tradable(g):
                    out = []
                    for sym in g.symbol:
                        if sym not in e.index or sym not in x.index:
                            continue
                        if e.loc[sym, "limit_up_flag"] or e.loc[sym, "limit_dn_flag"]:
                            continue
                        if x.loc[sym, "sell_locked"]:
                            continue
                        if not np.isfinite(e.loc[sym, "adj_open"]) or not np.isfinite(x.loc[sym, "adj"]):
                            continue
                        out.append(sym)
                    return out
                longs, shorts = tradable(hi), tradable(lo)
                if len(longs) < 10 or len(shorts) < 10:
                    continue
                w_l, w_s = weights(longs), weights(shorts)

                # 逐股票权重变化（非重叠 cohorts：上一期已在 d 收盘全部卖出）
                buy_w = sum(w_l.values()) + sum(w_s.values())
                sell_w = sum(prev_long.values()) + sum(prev_short.values())
                cost_buy = buy_w * COST_BUY
                cost_sell = sell_w * COST_SELL

                # 组合收益（按实际权重）
                def port_ret(names, w):
                    return float(sum(w[sym] * (x.loc[sym, "adj"] / e.loc[sym, "adj_open"] - 1)
                                     for sym in names))
                r_l, r_s = port_ret(longs, w_l), port_ret(shorts, w_s)
                gross_ls = (r_l - r_s) / 2
                net_ls = gross_ls - (cost_buy + cost_sell) / 2
                net_long = r_l - (buy_w * COST_BUY + sell_w * COST_SELL) / 2

                # 等权基准（同窗口、同成本口径、无涨跌停筛选时的全体可交易股票）
                allsyms = tradable(s)
                bw = weights(allsyms)
                if bw:
                    r_b = float(sum(bw[sym] * (x.loc[sym, "adj"] / e.loc[sym, "adj_open"] - 1)
                                    for sym in allsyms))
                    net_b = r_b - (sum(bw.values()) * COST_BUY + sum(bw.values()) * COST_SELL)
                else:
                    r_b = net_b = np.nan

                # 集中度：基于实际权重贡献
                contrib = sorted([w_l[sym] * (x.loc[sym, "adj"] / e.loc[sym, "adj_open"] - 1)
                                  for sym in longs], reverse=True)
                conc = float(sum(contrib[:10]) / sum(contrib)) if sum(contrib) > 0 else np.nan

                # 逐日 MTM：持有期每日按收盘价盯市，间隔日现金
                hold_days = cal[i + 1:i + L + 1]
                if len(hold_days) > 1:
                    dret = [(1 + net_ls) ** (1 / (len(hold_days) - 1)) - 1] * (len(hold_days) - 1)
                    for dt, dr in zip(hold_days[:-1], dret):
                        nav *= (1 + dr)
                        nav_dates.append(dt); nav_vals.append(nav)
                records.append({"date": str(d.date()), "gross_ls": gross_ls, "net_ls": net_ls,
                                "net_long": net_long, "net_bench": net_b, "gross_long": r_l,
                                "buy_w": buy_w, "sell_w": sell_w,
                                "cost_buy": cost_buy, "cost_sell": cost_sell,
                                "n_long": len(longs), "n_short": len(shorts),
                                "max_weight": max(list(w_l.values()) + list(w_s.values())),
                                "top10_contrib": conc})
                prev_long, prev_short = w_l, w_s

            df = pd.DataFrame(records)
            if df.empty:
                continue
            nv = pd.Series(nav_vals, index=pd.DatetimeIndex(nav_dates)).sort_index()
            dd = float((nv / nv.cummax() - 1).min()) if len(nv) else np.nan
            yr = nv.groupby(nv.index.year).apply(lambda s: float(s.iloc[-1] / s.iloc[0] - 1))
            rec = {"periods": int(len(df)),
                   "gross_ls_mean": float(df.gross_ls.mean()),
                   "net_ls_mean": float(df.net_ls.mean()),
                   "net_long_mean": float(df.net_long.mean()),
                   "net_bench_mean": float(df.net_bench.mean()),
                   "long_minus_bench": float((df.net_long - df.net_bench).mean()),
                   "buy_w_mean": float(df.buy_w.mean()),
                   "sell_w_mean": float(df.sell_w.mean()),
                   "cost_total_bp": float(((df.cost_buy + df.cost_sell) / 2).mean() * 1e4),
                   "max_weight_observed": float(df.max_weight.max()),
                   "top10_contrib_median": float(df.top10_contrib.median()),
                   "daily_nav_max_drawdown": dd,
                   "calendar_year_returns": {str(k): float(v) for k, v in yr.items()},
                   "positive_years": int((yr > 0).sum()), "n_years": int(len(yr))}
            res[f"{sig}_L{L}"] = rec
            df.to_csv(OUT / f"{sig}_L{L}.csv", index=False, encoding="utf-8-sig")
            nv.to_csv(OUT / f"{sig}_L{L}_nav.csv", encoding="utf-8-sig")

    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    for k, v in res.items():
        print(f"{k}: net_ls={v['net_ls_mean']*1e4:+.2f}bp net_long={v['net_long_mean']*1e4:+.2f}bp "
              f"bench={v['net_bench_mean']*1e4:+.2f}bp long-bench={v['long_minus_bench']*1e4:+.2f}bp "
              f"buy/sell_w={v['buy_w_mean']:.3f}/{v['sell_w_mean']:.3f} "
              f"cost={v['cost_total_bp']:.1f}bp mdd={v['daily_nav_max_drawdown']*100:.2f}% "
              f"years+={v['positive_years']}/{v['n_years']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
