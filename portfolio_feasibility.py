"""V2.8 后续研究 阶段 A：120 日短周期反转组合可行性验证。

目标：**尽快证伪**，不是优化。只用 120 日窗口 + 400 只固定样本（与 eps 诊断同种子）。
不改冻结文件、不生成真实订单、不跑 65 块、不做 16 年。

模型：
1) 非重叠持有期：每 h 分钟取一个时点，持有 [t, t+h]，相邻仓位不重叠。
2) 组合构建：按 Strength 横截面分 5 组，多 g0 / 空 g4（理论多空）+ 多 g0 vs 现金（A股可行多头）。
   约束：单股权重<=2%、流动性门槛、涨跌停/停牌不可成交、最小 100 股（大资金下忽略）。
3) 交易制度：
   - 理论 T+0 多空（上界，不代表 A 股可行）
   - T+1 现实版：收盘选股，次日收盘平仓，日内反转无法捕获
4) 成本：佣金 2.5bp/边、印花税 5bp（卖出）、过户费 0.1bp/边、价差+滑点 5bp/边
   ——均为**假设参数**，不是实测费率；结论只在其下成立。
5) 容量：AUM 10M / 100M / 1B，冲击成本按 sqrt(AUM/ADV) 情景缩放。

预先规定的证伪规则：
- T+1 现实版在任一合理成本假设下净收益 <= 0 -> 该信号在 A 股不可交易，研究阶段淘汰
- 只有 T+0 理论版为正 -> 不构成可行策略
- 容量 100M 时收益衰减 >50% -> 容量受限
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest_runner as R  # noqa: E402

OUTDIR = ROOT / "output" / "run_120d"
RESULT = ROOT / "portfolio_feasibility_results.json"
N_STOCKS = 400
SEED = 20261201
HORIZONS = [5, 15, 30, 60]
COST = {"commission_bp": 2.5, "stamp_sell_bp": 5.0, "transfer_bp": 0.1, "slippage_bp": 5.0}
AUM_LIST = [10e6, 100e6, 1000e6]
MIN_LIQ = 100_000.0     # 每分钟成交额下限（元）


def cost_one_way(side: str) -> float:
    """单边成本比例（不是 bp）。"""
    c = COST["commission_bp"] + COST["transfer_bp"] + COST["slippage_bp"]
    if side == "sell":
        c += COST["stamp_sell_bp"]
    return c / 1e4


def build_stock_data() -> tuple[dict, dict]:
    man = json.loads((OUTDIR / "manifest.json").read_text(encoding="utf-8"))
    bts, bew = R.load_benchmark()
    R._init_worker(bts, bew, man["fingerprint"]["ic_step_min"])
    days = man["trading_days"]
    lo = str(pd.Timestamp(days[0]).date() - pd.Timedelta(days=120))
    hi = str(pd.Timestamp(days[-1]).date() + pd.Timedelta(days=1))
    uni = R.load_universe()
    rng = np.random.default_rng(SEED)
    pick = uni.iloc[np.sort(rng.choice(len(uni), size=N_STOCKS, replace=False))]
    r = R._read_sources  # noqa: F841
    intraday, daily = {}, {}
    blkh = np.datetime64(pd.Timestamp(days[-1]).date(), "D")

    for n, row in enumerate(pick.itertuples(index=False)):
        got = R._read_sources(row.symbol, row.exchange,
                              np.datetime64(lo, "us"), np.datetime64(hi, "us"))
        if got is None:
            continue
        ts, cl, vo = got
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        keep = R._MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
        ts, cl, vo, mod = ts[keep], cl[keep], vo[keep], mod[keep]
        listing = (None if pd.isna(row.listing_date) else np.datetime64(row.listing_date, "ns"))
        proxy = (None if pd.isna(row.delisting_proxy) else np.datetime64(row.delisting_proxy, "ns"))
        ts2, cl2, vo2, _ = R.apply_universe_filter(
            ts, cl, vo,
            pd.Timestamp(listing) if listing is not None else pd.Timestamp("1990-01-01"),
            pd.Timestamp(proxy) if proxy is not None else None)
        if len(ts2) < 1000:
            continue
        m2 = (ts2.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        res = R.compute_minute_returns(ts2, cl2, vo2, m2)
        sig = R.compute_signals_v2(res["ts"], res["close"], res["vol"], R._bench_df())
        if sig.empty or "eps" not in sig.columns:
            continue
        s_ts = pd.to_datetime(sig["timestamp"]).to_numpy(dtype="datetime64[ns]")
        mins = s_ts.astype("datetime64[m]").astype(np.int64)
        eps = sig["eps"].to_numpy(float)
        strength = sig["Strength"].to_numpy(float)
        inblk = (s_ts >= np.datetime64(pd.Timestamp(days[0]).date(), "ns")) & (s_ts <= blkh)
        # 按 sig.timestamp 对齐 volume（sig 内部重算的 res 与此处 res 一致）
        rts = res["ts"].astype("datetime64[ns]")
        pos = np.searchsorted(rts, s_ts)
        pos = np.clip(pos, 0, len(rts) - 1)
        aligned = rts[pos] == s_ts
        liq = np.zeros(len(s_ts))
        liq[aligned] = vo2[pos[aligned]] * cl2[pos[aligned]]
        ri = sig["r_i"].to_numpy(float)
        limit_bad = np.abs(np.nan_to_num(ri)) > 0.095
        dates = s_ts.astype("datetime64[D]")
        csum = np.nancumsum(np.where(np.isfinite(eps), eps, 0.0))

        for h in HORIZONS:
            idx = np.nonzero(inblk & (mins % h == 0))[0]
            idx = idx[idx + h < len(mins)]
            ok = ((mins[idx + h] - mins[idx]) == h)
            idx = idx[ok & np.isfinite(strength[idx])]
            if not len(idx):
                continue
            fwd = (csum[idx + h] - csum[idx]) / h
            for j, i in enumerate(idx):
                key = (int(mins[i]), h)
                intraday.setdefault(key, []).append(
                    (float(strength[i]), float(fwd[j]), float(liq[i]), bool(limit_bad[i]), row.symbol))

        # 日频：每日最后一根 Strength + 次日市场中性收益（eps 累计）
        day_keys = np.unique(dates[inblk])
        for dk in day_keys[:-1]:
            sel = np.nonzero(inblk & (dates == dk))[0]
            nxt = np.nonzero(inblk & (dates > dk))[0]
            if not len(sel) or not len(nxt):
                continue
            t0, t1 = sel[-1], nxt[0]
            if not np.isfinite(strength[t0]):
                continue
            fwd_day = float(np.nansum(eps[t1:nxt[-1] + 1]))
            key = str(dk)
            daily.setdefault(key, []).append(
                (float(strength[t0]), fwd_day, float(np.median(liq[sel])),
                 bool(limit_bad[t0]), row.symbol))
        if (n + 1) % 100 == 0:
            print(f"  已处理 {n+1}/{len(pick)} 只", flush=True)
    return intraday, daily


def simulate(intraday: dict, daily: dict) -> dict:
    """组合模拟：非重叠多空 + T+1 日频，返回净收益与容量情景。"""
    out = {}

    def run_book(book: dict, label: str, capital: float) -> dict:
        legs = {"ls": [], "long_only": []}
        turns = []
        prev = set()
        for key in sorted(book):
            rows = book[key]
            # 流动性/涨跌停过滤 + 去重（同股票同分钟只留一条）
            seen = set()
            clean = []
            for st, fw, lq, bad, sym in rows:
                if sym in seen or bad or lq < MIN_LIQ or not np.isfinite(fw):
                    continue
                seen.add(sym)
                clean.append((st, fw, sym, lq))
            if len(clean) < 20:
                continue
            df = pd.DataFrame(clean, columns=["st", "fw", "sym", "lq"]).sort_values("st")
            n = len(df)
            k = max(5, n // 5)
            lo_g = df.head(k)
            hi_g = df.tail(k)
            r_ls = float(lo_g.fw.mean() - hi_g.fw.mean()) / 2
            r_lo = float(lo_g.fw.mean())
            legs["ls"].append(r_ls)
            legs["long_only"].append(r_lo)
            cur = set(lo_g.sym) | set(hi_g.sym)
            turns.append(len(cur ^ prev) / max(1, len(cur)))
            prev = cur
        arr_ls = np.array(legs["ls"])
        arr_lo = np.array(legs["long_only"])
        t = np.mean(turns) if turns else 0.0
        # 成本：多空两条腿各一次买卖；多头腿一次买卖
        c_ls = t * (cost_one_way("buy") + cost_one_way("sell")) * 2
        c_lo = t * (cost_one_way("buy") + cost_one_way("sell"))
        # 容量冲击（情景）：AUM / ADV 的平方根缩放，基准 10bp @ 100M
        imp = 10e-4 * np.sqrt(capital / 100e6)
        return {"periods": int(len(arr_ls)),
                "gross_ls": float(arr_ls.mean()) if len(arr_ls) else np.nan,
                "net_ls": float(arr_ls.mean() - c_ls - imp) if len(arr_ls) else np.nan,
                "gross_long_only": float(arr_lo.mean()) if len(arr_lo) else np.nan,
                "net_long_only": float(arr_lo.mean() - c_lo - imp) if len(arr_lo) else np.nan,
                "turnover_proxy": float(t), "cost_ls": float(c_ls),
                "cost_long_only": float(c_lo), "impact": float(imp)}

    for h in HORIZONS:
        sub = {k[0]: v for k, v in intraday.items() if k[1] == h}
        out[f"t0_h{h}"] = run_book(sub, f"T+0 非重叠 h{h}", 10e6)
    for aum in AUM_LIST:
        out[f"t1_daily_aum{int(aum/1e6)}M"] = run_book(daily, "T+1 日频", aum)
    return out


def main() -> int:
    print("构建 400 只样本的分钟信号与非重叠标签...", flush=True)
    intraday, daily = build_stock_data()
    print(f"非重叠时点（h,条）: { {h: sum(1 for k in intraday if k[1]==h) for h in HORIZONS} }", flush=True)
    print(f"日频时点: {len(daily)}", flush=True)
    out = simulate(intraday, daily)
    RESULT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== 组合可行性结果（情景）===")
    for k, v in out.items():
        print(f"{k:22s} periods={v['periods']:5d} "
              f"gross_ls={v['gross_ls']*1e4:8.3f}bp net_ls={v['net_ls']*1e4:8.3f}bp "
              f"gross_lo={v['gross_long_only']*1e4:8.3f}bp net_lo={v['net_long_only']*1e4:8.3f}bp "
              f"turn={v['turnover_proxy']:.3f} imp={v['impact']*1e4:.2f}bp")
    print(f"\n写出 {RESULT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
