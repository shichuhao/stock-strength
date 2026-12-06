"""G2 历史留出验证（已获 Shi 明确批准 2026-12-06）。

严格按 research/G2_PREREGISTRATION.md + G2_UNIVERSE_GATE.md §七：
- 窗口 2010-01-04 ~ 2014-12-31（1,212 交易日）
- 候选池 2,606（显式排除 3 只无日线；4 只代码复用因窗口内成交额=0 被流动性门槛自动排除）
- 主信号 rev20，对照 rev60；C1 不纳入
- PIT 股票池：instruments start/end 约束
- t+1 开盘入场（只查入场日涨停），t+L 收盘 MTM；退出日约束只统计不反向筛选
- 成本沿用 B-R.1.1；缺价保留权重收益记 0
- 独立等权基准（全流动性合格股票，不依赖信号有效性）
- 时间块 bootstrap：block=20(L20)/60(L60)，4000 次，seed 20261207，percentile 95% CI
- 判定：多头净-基准净 >0 且 CI 下界 >0 -> 支持；否则未通过（不是证明零）

不建净值、不报 MDD/年化、不改冻结件、不启动 65 块。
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
OUT = ROOT / "output" / "g2_holdout"
START, END = pd.Timestamp("2010-01-04"), pd.Timestamp("2014-12-31")
LS = (20, 60)
COST_BUY = (2.5 + 0.1 + 5.0) / 1e4
COST_SELL = (2.5 + 0.1 + 5.0 + 5.0) / 1e4
MIN_AMT = 2e7
MAX_W = 0.02
REPS, SEED = 4000, 20261207


def rb(p: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
    return pd.Series(v[:n], index=cal[s:s + n])


def boot_ci(x, block, reps=REPS, seed=SEED):
    x = np.asarray(x, float); x = x[np.isfinite(x)]
    n = len(x)
    if n < 4:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    b = min(block, max(1, n // 2))
    nb = int(np.ceil(n / b))
    st = rng.integers(0, n - b + 1, size=(reps, nb))
    idx = st[:, :, None] + np.arange(b)[None, None, :]
    m = x[idx].reshape(reps, -1)[:, :n].mean(axis=1)
    return (float(np.quantile(m, 0.025)), float(np.quantile(m, 0.975)))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    audit = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str})
    syms = audit.symbol.tolist()
    inst = pd.read_csv(Q / "instruments" / "all.txt", sep="\t", header=None,
                       names=["code", "start", "end"])
    inst["sym"] = inst.code.str.split(".").str[0]
    inst_idx = inst.set_index("sym")

    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= START) & (cal_full <= END)]
    print(f"窗口 {len(cal)} 日 | 候选 {len(syms)} 只", flush=True)

    frames = []
    for sym in syms:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        ts = f"{sym}.{ex}"
        base = Q / "features" / ts
        if not (base / "close.day.bin").exists():
            continue
        d = pd.DataFrame(index=cal)
        for field, name in (("close.day.bin", "adj"), ("open.day.bin", "adj_open"),
                            ("factor.day.bin", "fac"),
                            ("up_limit.day.bin", "up_lim"), ("down_limit.day.bin", "down_lim")):
            fp = base / field
            if fp.exists():
                d[name] = rb(fp, cal_full).reindex(cal).to_numpy()
        # PIT 区间（instruments 裁剪到 2010-01-04）
        it = inst_idx.loc[sym] if sym in inst_idx.index else None
        if it is not None:
            s0 = pd.Timestamp(it.start); e0 = pd.Timestamp(it.end)
            d = d.loc[(d.index >= s0) & (d.index <= e0)]
        if len(d) < 100:
            continue
        tp = DP / f"{sym}.parquet"
        if tp.exists():
            a = pd.read_parquet(tp, columns=["date", "turnover"])
            a["date"] = pd.to_datetime(a["date"])
            d["amt"] = a.set_index("date")["turnover"].reindex(d.index).to_numpy()
        # 原始价系数 K（用 HF 原始收盘）
        hf = pd.read_parquet(tp, columns=["date", "close"]) if tp.exists() else None
        K = np.nan
        if hf is not None:
            hf["date"] = pd.to_datetime(hf["date"])
            raw = hf.set_index("date")["close"].reindex(d.index)
            j = np.isfinite(raw) & np.isfinite(d["adj"]) & np.isfinite(d["fac"]) & (d["adj"] > 0)
            if j.sum() > 20:
                ratio = (raw[j] * d.loc[j, "fac"] / d.loc[j, "adj"]).replace(
                    [np.inf, -np.inf], np.nan).dropna()
                if len(ratio) > 20:
                    K = float(ratio.median())
        d["K"] = K
        d["raw_open"] = d["adj_open"] * K / d["fac"]
        d["raw_close"] = d["adj"] * K / d["fac"]
        d["buy_blocked"] = d["raw_open"] >= d["up_lim"] - 1e-6
        d["exit_limit_down"] = d["raw_close"] <= d["down_lim"] + 1e-6
        d["amt20"] = d["amt"].rolling(20, min_periods=10).median()
        for L in LS:
            d[f"rev_{L}"] = -(d["adj"] / d["adj"].shift(L) - 1)
        d["symbol"] = sym
        frames.append(d.reset_index().rename(columns={"index": "date"}))
    panel = pd.concat(frames, ignore_index=True)
    print(f"面板 {len(panel):,} 行", flush=True)
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}

    res = {}
    for L in LS:
        sig = f"rev_{L}"
        rows = []
        for i0, d in enumerate(cal[::L]):
            i = cal.get_loc(d)
            if i + L >= len(cal):
                break
            ex_d, x_d = cal[i + 1], cal[i + L]
            sd, ed, xd = bydate[d], bydate[ex_d], bydate[x_d]
            valid = sd[sig].notna() & sd.amt20.ge(MIN_AMT) & sd.adj_open.notna()
            s = sd[valid]
            if len(s) < 100:
                continue
            k = max(5, len(s) // 5)
            long_names = list(s.nlargest(k, sig).index)
            short_names = list(s.nsmallest(k, sig).index)
            planned = len(long_names) + len(short_names)

            def enter(names):
                ok, block, miss = [], 0, 0
                for sym in names:
                    if sym not in ed.index or not np.isfinite(ed.loc[sym, "adj_open"]) \
                            or ed.loc[sym, "adj_open"] <= 0:
                        miss += 1; continue
                    if ed.loc[sym, "buy_blocked"]:
                        block += 1; continue
                    ok.append(sym)
                return ok, block, miss

            l_ok, l_blk, l_miss = enter(long_names)
            s_ok, s_blk, s_miss = enter(short_names)

            def value(names):
                vals, miss, lim = [], 0, 0
                for sym in names:
                    if sym not in xd.index or not np.isfinite(xd.loc[sym, "adj"]):
                        miss += 1; vals.append((sym, 0.0)); continue
                    if xd.loc[sym, "exit_limit_down"]:
                        lim += 1
                    vals.append((sym, float(xd.loc[sym, "adj"] /
                                            ed.loc[sym, "adj_open"] - 1)))
                return vals, miss, lim

            lv, l_vmiss, l_lim = value(l_ok)
            sv, s_vmiss, s_lim = value(s_ok)
            if len(lv) < 10 or len(sv) < 10:
                continue
            w_l = min(1.0 / len(l_ok), MAX_W)
            w_s = min(1.0 / len(s_ok), MAX_W)
            gross_l = float(np.mean([v for _, v in lv])) * len(l_ok) * w_l
            gross_s = float(np.mean([v for _, v in sv])) * len(s_ok) * w_s
            cost_l = len(l_ok) * w_l * (COST_BUY + COST_SELL)
            cost_s = len(s_ok) * w_s * (COST_BUY + COST_SELL)
            net_l, net_s = gross_l - cost_l, gross_s - cost_s
            gross_ls, net_ls = (gross_l - gross_s) / 2, (net_l - net_s) / 2

            bench_all = sd[sd.amt20.ge(MIN_AMT)].index
            b_ok, _, _ = enter(list(bench_all))
            bv, _, _ = value(b_ok)
            if bv:
                wb = min(1.0 / len(b_ok), MAX_W)
                net_b = float(np.mean([v for _, v in bv])) * len(b_ok) * wb \
                        - len(b_ok) * wb * (COST_BUY + COST_SELL)
            else:
                net_b = np.nan
            rows.append({"date": str(d.date()), "planned": planned,
                         "n_entered": len(l_ok) + len(s_ok),
                         "entry_blocked": l_blk + s_blk, "entry_missing": l_miss + s_miss,
                         "exit_unvaluable": l_vmiss + s_vmiss,
                         "exit_limit_down": l_lim + s_lim,
                         "gross_long": gross_l, "gross_short": gross_s,
                         "net_long": net_l, "net_short": net_s,
                         "gross_ls": gross_ls, "net_ls": net_ls, "net_bench": net_b,
                         "excess": net_l - net_b})
        df = pd.DataFrame(rows)
        if df.empty:
            continue
        lo, hi = boot_ci(df.excess.to_numpy(float), block=L)
        rec = {"n_cohorts": int(len(df)),
               "gross_ls_bp": float(df.gross_ls.mean() * 1e4),
               "net_ls_bp": float(df.net_ls.mean() * 1e4),
               "gross_long_bp": float(df.gross_long.mean() * 1e4),
               "net_long_bp": float(df.net_long.mean() * 1e4),
               "net_bench_bp": float(df.net_bench.mean() * 1e4),
               "excess_bp": float(df.excess.mean() * 1e4),
               "excess_ci95_bp": [lo * 1e4, hi * 1e4],
               "bootstrap_block": L, "bootstrap_reps": REPS, "bootstrap_seed": SEED,
               "pass_preregistered": bool(df.excess.mean() > 0 and lo > 0),
               "entry_block_rate": float(df.entry_blocked.sum() / max(1, df.planned.sum())),
               "exit_unvaluable_total": int(df.exit_unvaluable.sum()),
               "exit_limit_down_total": int(df.exit_limit_down.sum()),
               "n_entered_total": int(df.n_entered.sum())}
        res[sig] = rec
        df.to_csv(OUT / f"{sig}.csv", index=False, encoding="utf-8-sig")

    out = {"window": [str(START.date()), str(END.date())], "n_days": int(len(cal)),
           "universe_n": len(syms), "universe_source": "G2 gateA PASS (2606, ex3)",
           "signals": res,
           "note": "历史留出验证（非严格前向OOS）；MTM估值、统一假设成本、非可实现收益"}
    (OUT / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    for k, v in res.items():
        print(f"{k}: cohorts={v['n_cohorts']} excess={v['excess_bp']:+.2f}bp "
              f"CI95=[{v['excess_ci95_bp'][0]:+.2f},{v['excess_ci95_bp'][1]:+.2f}] "
              f"PASS={v['pass_preregistered']} | net_long={v['net_long_bp']:+.2f} "
              f"bench={v['net_bench_bp']:+.2f} block={v['entry_block_rate']:.1%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
