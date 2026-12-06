"""G1-R.2 / B-R：非重叠 cohort 收益复核（不是组合回测）。

严格按 Shi 的 B-R 定义：
- 选股只用信号日已知信息
- 入场 t+1 开盘，只检查入场日成交约束（涨停不买、缺价不买）
- 固定持有 L 个交易日，非重叠
- 退出 t+L 收盘价 **MTM 估值**，**不用退出日信息反向筛选选股**
- 退出日跌停/停牌/缺价只作为执行风险指标统计，**不修改已选名单**
- 成本用已修正公式，多空两腿分别记账
- 基准独立构建（不依赖信号有效性、不使用未来退出状态）
- 缺失不填零、不静默删除：计划数/入场数/退出可估值数/受限数逐项统计
- 输出 cohort 毛收益、假设成本、成本后收益、基准差值、有效样本数
- **不输出** NAV / 真实 MDD / 年化收益 / 可执行净利润

不覆盖 G1 / G1-R / G1-R.1 证据。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
SRC = ROOT / "output" / "c_ic"
OUT = ROOT / "output" / "br_cohort_r1_1"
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


def build_panel() -> tuple[pd.DataFrame, pd.DatetimeIndex]:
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
    panel["raw_open"] = panel["adj_open"] * panel["K"] / panel["fac"]
    panel["raw_close"] = panel["adj"] * panel["K"] / panel["fac"]
    panel["buy_blocked"] = panel["raw_open"] >= panel["up_lim"] - 1e-6
    panel["exit_limit_down"] = panel["raw_close"] <= panel["down_lim"] + 1e-6
    # 读取 HF/GAP 原始分钟 turnover 字段并按交易日求和（单位 CNY），不重算 volume*close
    amt_parts = []
    for p in (ROOT / "output" / "daily_panel" / "parts").glob("*.parquet"):
        a = pd.read_parquet(p, columns=["date", "turnover"])
        a["date"] = pd.to_datetime(a["date"])
        a["symbol"] = p.stem
        amt_parts.append(a)
    amt_df = pd.concat(amt_parts, ignore_index=True).rename(columns={"turnover": "amt"})
    panel = panel.merge(amt_df[["symbol", "date", "amt"]], on=["symbol", "date"], how="left")
    panel["amt20"] = panel.groupby("symbol", group_keys=False)["amt"].transform(
        lambda x: x.rolling(20, min_periods=10).median())
    for L in LS:
        mp = int(np.ceil(0.8 * L))
        s = gp["eps"]
        panel[f"C1_{L}"] = s.rolling(L, min_periods=mp).sum().reset_index(level=0, drop=True)
        panel.loc[panel["eps"].isna(), f"C1_{L}"] = np.nan
        panel[f"rev_{L}"] = -(panel["adj"] / gp["adj"].shift(L) - 1)
    return panel, cal


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    panel, cal = build_panel()
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    print(f"面板 {len(panel):,} / {len(cal)} 日", flush=True)
    # 日度成交额覆盖审计（研究区间内每个股票-交易日）
    cov = panel.groupby("symbol")["amt"].agg(n_finite=lambda x: int(np.isfinite(x).sum()),
                                              n_total="size").reset_index()
    cov["coverage_pct"] = cov.n_finite / cov.n_total * 100
    cov.to_csv(OUT / "amount_coverage_by_stock.csv", index=False, encoding="utf-8-sig")
    amount_audit = {"n_stocks": int(len(cov)),
                    "stock_day_total": int(cov.n_total.sum()),
                    "stock_day_finite": int(cov.n_finite.sum()),
                    "coverage_pct": float(cov.n_finite.sum() / cov.n_total.sum() * 100),
                    "min_stock_coverage_pct": float(cov.coverage_pct.min()),
                    "p05_stock_coverage_pct": float(cov.coverage_pct.quantile(0.05)),
                    "source": "HF/GAP 分钟 turnover 字段按交易日求和（原始 CNY），非重算 volume*close"}
    res = {}
    for L in LS:
        for sig in (f"rev_{L}", f"C1_{L}"):
            rows = []
            for i0, d in enumerate(cal[::L]):
                i = cal.get_loc(d)
                if i + L >= len(cal):
                    break
                ex_d, x_d = cal[i + 1], cal[i + L]
                sd = bydate[d]; ed = bydate[ex_d]; xd = bydate[x_d]
                n_universe = len(sd)

                # 信号日已知信息：信号有效 + 流动性；不使用任何退出日信息
                valid = sd[sig].notna() & sd.amt20.ge(MIN_AMT)
                s = sd[valid]
                n_signal = int(len(s))
                if len(s) < 100:
                    rows.append({"date": str(d.date()), "n_universe": n_universe,
                                 "n_signal": n_signal, "skip": "insufficient_signal"})
                    continue
                k = max(5, len(s) // 5)
                long_names = list(s.nlargest(k, sig).index)
                short_names = list(s.nsmallest(k, sig).index)
                planned = len(long_names) + len(short_names)

                # 入场（只用入场日信息）
                def enter(names):
                    ok, blocked, missing = [], 0, 0
                    for sym in names:
                        if sym not in ed.index or not np.isfinite(ed.loc[sym, "adj_open"]) \
                                or ed.loc[sym, "adj_open"] <= 0:
                            missing += 1
                            continue
                        if ed.loc[sym, "buy_blocked"]:
                            blocked += 1
                            continue
                        ok.append(sym)
                    return ok, blocked, missing

                l_ok, l_block, l_miss = enter(long_names)
                s_ok, s_block, s_miss = enter(short_names)
                planned_syms = long_names + short_names
                entry_up_missing = int(sum(1 for sym in planned_syms
                                            if sym in ed.index and not np.isfinite(ed.loc[sym, "up_lim"])))
                entry_down_missing = int(sum(1 for sym in planned_syms
                                             if sym in ed.index and not np.isfinite(ed.loc[sym, "down_lim"])))
                entry_judged = len(planned_syms)
                entry_unconfirmed = entry_up_missing
                overlap = set(l_ok) & set(s_ok)
                if overlap:
                    raise ValueError(f"long/short overlap: {overlap}")
                n_entered = len(l_ok) + len(s_ok)

                # 退出估值（t+L 收盘 MTM）；退出约束只统计，不反向筛选
                def value(names):
                    # 退出无法估值：保留该持仓权重，收益记 0（明确口径，不静默删除）
                    vals, miss, lim = [], 0, 0
                    for sym in names:
                        if sym not in xd.index or not np.isfinite(xd.loc[sym, "adj"]):
                            miss += 1
                            vals.append((sym, 0.0))
                            continue
                        if xd.loc[sym, "exit_limit_down"]:
                            lim += 1
                        vals.append((sym, float(xd.loc[sym, "adj"] /
                                                ed.loc[sym, "adj_open"] - 1)))
                    return vals, miss, lim

                lv, l_vmiss, l_lim = value(l_ok)
                sv, s_vmiss, s_lim = value(s_ok)
                if len(lv) < 5 or len(sv) < 5:
                    rows.append({"date": str(d.date()), "n_universe": n_universe,
                                 "n_signal": n_signal, "planned": planned,
                                 "n_entered": n_entered, "skip": "insufficient_valuable"})
                    continue
                w_l = min(1.0 / len(l_ok), MAX_W)
                w_s = min(1.0 / len(s_ok), MAX_W)
                gross_l = float(np.mean([v for _, v in lv])) * len(l_ok) * w_l
                gross_s = float(np.mean([v for _, v in sv])) * len(s_ok) * w_s
                buy_l, sell_l = len(l_ok) * w_l, len(l_ok) * w_l
                buy_s, sell_s = len(s_ok) * w_s, len(s_ok) * w_s
                cost_l = buy_l * COST_BUY + sell_l * COST_SELL
                cost_s = buy_s * COST_BUY + sell_s * COST_SELL
                net_l = gross_l - cost_l
                net_s = gross_s - cost_s
                gross_ls = (gross_l - gross_s) / 2
                net_ls = (net_l - net_s) / 2

                # 独立基准：全部流动性合格股票，不依赖信号有效性、不用退出信息筛选
                bench_all = sd[sd.amt20.ge(MIN_AMT)].index
                b_ok, _, _ = enter(list(bench_all))
                bv, b_vmiss, b_lim = value(b_ok)
                if bv:
                    wb = min(1.0 / len(b_ok), MAX_W)
                    gross_b = float(np.mean([v for _, v in bv])) * len(b_ok) * wb
                    cost_b = len(b_ok) * wb * (COST_BUY + COST_SELL)
                    net_b = gross_b - cost_b
                else:
                    net_b = np.nan

                rows.append({"date": str(d.date()), "n_universe": n_universe,
                             "entry_up_missing": entry_up_missing,
                             "entry_down_missing": entry_down_missing,
                             "entry_judged": entry_judged,
                             "entry_unconfirmed": entry_unconfirmed,
                             "n_signal": n_signal, "planned": planned,
                             "entry_blocked_buy": l_block + s_block,
                             "entry_missing": l_miss + s_miss,
                             "n_entered": n_entered,
                             "exit_unvaluable": l_vmiss + s_vmiss,
                             "exit_limit_down": l_lim + s_lim,
                             "n_exit_priced": len(lv) + len(sv) - l_vmiss - s_vmiss,
                             "n_exit_unvaluable": l_vmiss + s_vmiss,
                             "gross_long": gross_l, "gross_short": gross_s,
                             "cost_long": cost_l, "cost_short": cost_s,
                             "net_long": net_l, "net_short": net_s,
                             "gross_ls": gross_ls, "net_ls": net_ls,
                             "net_bench": net_b})

            df = pd.DataFrame(rows)
            valid = df[df.skip.isna()] if "skip" in df else df
            rec = {"planned_cohorts": int(len(df)),
                   "valuable_cohorts": int(len(valid)),
                   "n_universe_mean": float(df.n_universe.mean()),
                   "n_signal_mean": float(df.n_signal.mean()),
                   "n_entered_mean": float(valid.n_entered.mean()) if len(valid) else np.nan,
                   "entry_blocked_total": int(valid.entry_blocked_buy.sum()) if len(valid) else 0,
                   "entry_missing_total": int(valid.entry_missing.sum()) if len(valid) else 0,
                   "exit_unvaluable_total": int(valid.exit_unvaluable.sum()) if len(valid) else 0,
                   "exit_limit_down_total": int(valid.exit_limit_down.sum()) if len(valid) else 0,
                   "entry_up_missing_total": int(df.entry_up_missing.sum()),
                   "entry_down_missing_total": int(df.entry_down_missing.sum()),
                   "entry_judged_total": int(df.entry_judged.sum()),
                   "entry_unconfirmed_total": int(df.entry_unconfirmed.sum()),
                   "n_exit_priced_mean": float(df.n_exit_priced.mean()),
                   "n_exit_unvaluable_mean": float(df.n_exit_unvaluable.mean()),
                   "entry_block_rate_on_planned": float((valid.entry_blocked_buy.sum() /
                       max(1, valid.planned.sum()))),
                   "gross_long_bp": float(valid.gross_long.mean() * 1e4) if len(valid) else np.nan,
                   "gross_short_bp": float(valid.gross_short.mean() * 1e4) if len(valid) else np.nan,
                   "gross_ls_bp": float(valid.gross_ls.mean() * 1e4) if len(valid) else np.nan,
                   "cost_long_bp": float(valid.cost_long.mean() * 1e4) if len(valid) else np.nan,
                   "cost_short_bp": float(valid.cost_short.mean() * 1e4) if len(valid) else np.nan,
                   "net_ls_bp": float(valid.net_ls.mean() * 1e4) if len(valid) else np.nan,
                   "net_long_bp": float(valid.net_long.mean() * 1e4) if len(valid) else np.nan,
                   "net_bench_bp": float(valid.net_bench.mean() * 1e4) if len(valid) else np.nan,
                   "long_minus_bench_bp": float((valid.net_long - valid.net_bench).mean() * 1e4)
                   if len(valid) else np.nan,
                   "pos_cohorts_net_ls": float((valid.net_ls > 0).mean()) if len(valid) else np.nan}
            res[f"{sig}_L{L}"] = rec
            df.to_csv(OUT / f"{sig}_L{L}.csv", index=False, encoding="utf-8-sig")

    res["_amount_audit"] = amount_audit
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    for k, v in res.items():
        if k.startswith("_"):
            continue
        print(f"{k}: cohorts {v['valuable_cohorts']}/{v['planned_cohorts']} "
              f"gross_ls {v['gross_ls_bp']:+.2f}bp net_ls {v['net_ls_bp']:+.2f}bp "
              f"net_long {v['net_long_bp']:+.2f}bp bench {v['net_bench_bp']:+.2f}bp "
              f"long-bench {v['long_minus_bench_bp']:+.2f}bp "
              f"exit_lim {v['exit_limit_down_total']} blockrate {v['entry_block_rate_on_planned']:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
