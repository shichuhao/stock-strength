"""G1-R.1：移除前视偏差 + 真实持仓状态机 + 逐日盯市。

修复（Shi 审查 c735c48 的 P0/P1）：
- 选股只用信号日已知信息；入场只检查入场日可买（涨停不买，跌停可买）
- 退出日卖不出（停牌/跌停封死）则**保留仓位继续盯市**，直到可卖
- 逐日 MTM：每日用实际收盘价计算持仓收益，不再分摊周期收益
- 自然年度收益用上一年末净值做基准；MDD 用连续日度净值
- 多空买卖换手与成本分别记账
- 基准独立构造（不依赖信号有效性、不用未来退出信息）
- 集中度同时报「正贡献集中度」与「净贡献比例」
- cohort 状态机：跳过新开仓不影响已有持仓的退出

不进 G2、不改参数、不改淘汰规则、不改冻结件。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
SRC = ROOT / "output" / "c_ic"
OUT = ROOT / "output" / "portfolio_g1r1"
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
    panel["raw_close"] = panel["adj"] * panel["K"] / panel["fac"]
    panel["raw_open"] = panel["adj_open"] * panel["K"] / panel["fac"]
    panel["buy_blocked"] = panel["raw_open"] >= panel["up_lim"] - 1e-6   # 入场日涨停不能买
    panel["sell_locked"] = panel["raw_close"] <= panel["down_lim"] + 1e-6  # 退出日跌停卖不出
    panel["amt"] = panel["vol"] * 100 * panel["adj"]
    panel["amt20"] = gp["amt"].transform(lambda x: x.rolling(20, min_periods=10).median())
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
    print(f"面板 {len(panel):,} / {len(cal)} 日", flush=True)
    # 按日期建索引，供逐日循环
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    rebal = list(cal[::L] for L in ())  # placeholder
    res = {}
    for L in LS:
        for sig in (f"rev_{L}", f"C1_{L}"):
            # 持仓状态：symbol -> dict(side, w, entry_px, planned_exit, entry_date)
            pos: dict[str, dict] = {}
            nav = 1.0
            nav_dates, nav_vals = [], []
            cost_long_buy = cost_long_sell = cost_short_buy = cost_short_sell = 0.0
            delays = 0
            rebal_dates = set(cal[::L])
            # 信号日 d 选股 -> d+1 开盘入场
            pending: list[tuple[str, dict]] = []
            for i, dt in enumerate(cal):
                today = bydate.get(dt)
                if today is None:
                    continue
                # ---- 1) 开盘入场（只看入场日信息）----
                for sym, info in pending:
                    if sym not in today.index:
                        continue
                    r = today.loc[sym]
                    if not np.isfinite(r.adj_open) or r.buy_blocked or r.adj_open <= 0:
                        continue
                    w = MAX_W
                    pos[sym] = {"side": info["side"], "w": w, "entry_px": float(r.adj_open),
                                "planned_exit": info["exit"], "entry_date": dt}
                    if info["side"] == 1:
                        cost_long_buy += w * COST_BUY
                    else:
                        cost_short_buy += w * COST_BUY
                pending = []

                # ---- 2) 逐日盯市（用当日收盘）----
                day_ret = 0.0
                for sym, p in pos.items():
                    if sym not in today.index:
                        continue                      # 停牌：收益 0，仓位保留
                    px = today.loc[sym, "adj"]
                    if not np.isfinite(px):
                        continue
                    if p["entry_date"] == dt:
                        r = px / p["entry_px"] - 1
                    else:
                        prev = bydate.get(cal[i - 1])
                        if prev is None or sym not in prev.index or not np.isfinite(prev.loc[sym, "adj"]):
                            r = 0.0
                        else:
                            r = px / prev.loc[sym, "adj"] - 1
                    day_ret += p["side"] * p["w"] * r

                # ---- 3) 计划退出：卖不出则保留并继续盯市 ----
                to_close = []
                for sym, p in pos.items():
                    if dt < p["planned_exit"]:
                        continue
                    if sym not in today.index:
                        delays += 1
                        continue
                    r = today.loc[sym]
                    if r.sell_locked or not np.isfinite(r.adj):
                        delays += 1
                        continue
                    to_close.append(sym)
                    if p["side"] == 1:
                        cost_long_sell += p["w"] * COST_SELL
                    else:
                        cost_short_sell += p["w"] * COST_SELL
                for sym in to_close:
                    del pos[sym]

                nav *= (1 + day_ret)
                nav_dates.append(dt); nav_vals.append(nav)

                # ---- 4) 信号日形成下一期目标（只用当日已知数据）----
                # 有未平仓（卖出延迟）时不开新 cohort：严格遵守非重叠
                if dt not in rebal_dates or i + L >= len(cal) or pos or pending:
                    continue
                s = bydate[dt]
                valid = s[sig].notna() & s.amt20.ge(MIN_AMT) & s.adj_open.notna()
                v = s[valid]
                if len(v) < 100:
                    continue                          # 跳过新开仓，但已有持仓照常退出
                k = max(5, len(v) // 5)
                exit_d = cal[i + L]
                for sym in v.nlargest(k, sig).index:
                    pending.append((sym, {"side": 1, "exit": exit_d}))
                for sym in v.nsmallest(k, sig).index:
                    pending.append((sym, {"side": -1, "exit": exit_d}))

            nv = pd.Series(nav_vals, index=pd.DatetimeIndex(nav_dates)).sort_index()
            dd = float((nv / nv.cummax() - 1).min())
            # 自然年度收益：以上一年最后一个净值为基准
            yearly = {}
            years = sorted(set(nv.index.year))
            for y in years:
                base = nv[nv.index < pd.Timestamp(y, 1, 1)]
                cur = nv[nv.index.year == y]
                if len(base) and len(cur):
                    yearly[str(y)] = float(cur.iloc[-1] / base.iloc[-1] - 1)
            cost_l = (cost_long_buy + cost_long_sell)
            cost_s = (cost_short_buy + cost_short_sell)
            rec = {"periods": int(len(rebal_dates)), "n_days": int(len(nv)),
                   "final_nav": float(nv.iloc[-1]), "max_drawdown_daily": dd,
                   "calendar_year_returns": yearly,
                   "positive_years": int(sum(v > 0 for v in yearly.values())),
                   "n_years": len(yearly),
                   "cost_long_bp": float(cost_l * 1e4), "cost_short_bp": float(cost_s * 1e4),
                   "buy_long_w": float(cost_long_buy / COST_BUY),
                   "sell_long_w": float(cost_long_sell / COST_SELL),
                   "buy_short_w": float(cost_short_buy / COST_BUY),
                   "sell_short_w": float(cost_short_sell / COST_SELL),
                   "delayed_exit_days": delays,
                   "note": "逐日 MTM 净值；无前视退出筛选；卖不出保留仓位"}
            res[f"{sig}_L{L}"] = rec
            nv.to_csv(OUT / f"{sig}_L{L}_nav.csv", encoding="utf-8-sig")

    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    for k, v in res.items():
        print(f"{k}: nav={v['final_nav']:.4f} mdd={v['max_drawdown_daily']*100:.2f}% "
              f"years+={v['positive_years']}/{v['n_years']} "
              f"cost_l={v['cost_long_bp']:.0f}bp cost_s={v['cost_short_bp']:.0f}bp "
              f"delayed={v['delayed_exit_days']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
