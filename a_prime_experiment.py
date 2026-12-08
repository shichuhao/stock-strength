"""A-prime 预注册实验（v1.5.1 FINAL，唯一一次执行）。

严格按 research/A_PRIME_PREREGISTRATION_V15.md：
- 状态：等权市场代理（2606 PIT 池，>=800 只）、vol20=std(ddof=1)*sqrt(252)、
  pct_t 严格小于计数、参考窗 [t-750,t-1] >=500
- cohort：锚点 2012-02-21 每 20 交易日；按信号日归属 P1/P2；完整 20 日持有
- 信号 rev20；t+1 开盘入场（涨停封死/无价排除）；t+20 收盘 MTM（缺价记 0 保权）
- 成本 7.6/12.6bp；独立等权基准
- 主检验：Q 异质性，A 套零假设中心化 p（CRN，PCG64(20261211)/20261212）
- CI：B 套原始收益（μ_s 与 D），同 block 起点序列
- 判定 C1-C4；停止规则 S1-S7 机械执行
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import p04_impact_recompute as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "a_prime"
SYMS = pd.read_csv(ROOT / "output" / "g2_universe_audit_gateA" / "universe_audit_by_stock.csv",
                   dtype={"symbol": str}).symbol.tolist()
ANCHOR = pd.Timestamp("2012-02-21")
COST = P.COST_BUY + P.COST_SELL
MIN_AMT, MAX_W = P.MIN_AMT, P.MAX_W
REPS, BLOCK, SEED = 4000, 3, 20261211


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    Q = P.Q
    cal_all = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                              if x.strip()])
    cal = cal_all[(cal_all >= "2010-01-04") & (cal_all <= "2026-08-07")]
    ind = P.load_industry()
    panel = P.build(SYMS, cal, ind, cal_all)
    print(f"面板 {len(panel):,}", flush=True)

    # ---- 市场代理 ----
    adj_w = panel.pivot_table(index="date", columns="symbol", values="adj")
    ok = adj_w.notna() & adj_w.shift(1).notna()
    rets = (adj_w / adj_w.shift(1) - 1)[ok]
    mkt = rets.mean(axis=1)
    n_mkt = ok.sum(axis=1)
    vol20 = mkt.rolling(20, min_periods=15).std(ddof=1) * np.sqrt(252)
    hist, pct = [], []
    vals = vol20.to_numpy()
    for i in range(len(vals)):
        h = vals[max(0, i - 750):i]
        h = h[np.isfinite(h)]
        c = vals[i]
        pct.append(float((h < c).mean()) if len(h) >= 500 and np.isfinite(c) else np.nan)
    pct = pd.Series(pct, index=cal)
    state = pd.cut(pct, [-0.001, 1 / 3, 2 / 3, 1.001], labels=["low", "mid", "high"])
    mkt_df = pd.DataFrame({"mkt_ret": mkt, "n_stocks": n_mkt, "vol20": vol20,
                           "pct": pct, "state": state})
    mkt_df.to_csv(OUT / "state_series_v151.csv", encoding="utf-8-sig")
    preheat = [str(d.date()) for d in pd.date_range("2012-01-01", "2012-02-20")
               if d in set(cal)]
    low_cov = [str(d.date()) for d, v in n_mkt.items() if v < 800]
    print(f"状态有效 {state.notna().sum()} 天 | 首有效 {state.first_valid_index().date()}",
          flush=True)

    # ---- cohort ----
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    idx_all = {d: i for i, d in enumerate(cal)}
    i0 = idx_all[ANCHOR]
    signals = [cal[i0 + 20 * k] for k in range((len(cal) - i0) // 20)]
    rows = []
    for t in signals:
        if state.get(t) is None or pd.isna(state.get(t)):
            rows.append({"date": t, "state": None}); continue
        i = idx_all[t]
        ex_d, x_d = cal[i + 1], cal[i + 20]
        sd, ed, xd = bydate[t], bydate[ex_d], bydate[x_d]
        s = sd[sd.rev20.notna() & sd.amt20.ge(MIN_AMT) & sd.adj_open.notna()]
        if len(s) < 100:
            rows.append({"date": t, "state": str(state.get(t)), "skip": "n<100"}); continue
        k = max(5, len(s) // 5)
        longs = list(s.nlargest(k, "rev20").index)

        def enter(names):
            return [x for x in names if x in ed.index and np.isfinite(ed.loc[x, "adj_open"])
                    and not ed.loc[x, "buy_blocked"]]

        def val(names):
            return [float(xd.loc[x, "adj"] / ed.loc[x, "adj_open"] - 1)
                    if (x in xd.index and np.isfinite(xd.loc[x, "adj"])) else 0.0
                    for x in names]

        lo_ = enter(longs)
        lv = val(lo_)
        if len(lv) < 10:
            rows.append({"date": t, "state": str(state.get(t)), "skip": "long<10"}); continue
        wl = min(1 / len(lo_), MAX_W)
        net_l = float(np.mean(lv)) * len(lo_) * wl - len(lo_) * wl * COST
        bench_all = list(sd[sd.amt20.ge(MIN_AMT)].index)
        bo = enter(bench_all)
        bv = val(bo)
        if len(bv) < 10:
            rows.append({"date": t, "state": str(state.get(t)), "skip": "bench<10"}); continue
        wb = min(1 / len(bo), MAX_W)
        net_b = float(np.mean(bv)) * len(bo) * wb - len(bo) * wb * COST
        rows.append({"date": t, "state": str(state.get(t)), "n_eligible": len(s),
                     "n_long": len(lo_), "n_bench": len(bo),
                     "excess": net_l - net_b, "net_long": net_l, "net_bench": net_b})
    coh = pd.DataFrame([r for r in rows if "excess" in r])
    coh["date"] = pd.to_datetime(coh.date)
    coh.to_csv(OUT / "cohorts.csv", index=False, encoding="utf-8-sig")
    excl = [r for r in rows if "excess" not in r]
    print(f"cohort {len(coh)} | 排除 {len(excl)}", flush=True)

    # ---- 时期划分与统计 ----
    res = {"protocol": "v1.5.1", "seed": SEED, "reps": REPS, "block": BLOCK,
           "anchor": str(ANCHOR.date()),
           "preheat_excluded_days": preheat, "low_coverage_days": low_cov,
           "cohorts_total": int(len(coh)), "cohorts_excluded": excl,
           "state_distribution_all": {str(k): int(v) for k, v in
                                      state.value_counts().items()},
           "periods": {}, "primary": {}, "secondary": {}, "verdict": {}}
    seeds = {"P1": 20261211, "P2": 20261212}
    for pname, (a, b) in {"P1": ("2012-02-21", "2018-12-31"),
                          "P2": ("2019-01-01", "2026-08-07")}.items():
        d = coh[(coh.date >= a) & (coh.date <= b)].sort_values("date")
        y = d.excess.to_numpy(float)
        st = d.state.to_numpy()
        n = len(y)
        ns = {s_: int((st == s_).sum()) for s_ in ("low", "mid", "high")}
        mus = {s_: float(y[st == s_].mean()) for s_ in ns}
        pool = float(y.mean())
        Q_obs = sum(ns[s_] * (mus[s_] - pool) ** 2 for s_ in ns)
        # CRN bootstrap
        B = int(np.ceil(n / BLOCK))
        rng = np.random.Generator(np.random.PCG64(seeds[pname]))
        y0 = y - np.array([mus[s_] for s_ in st]) + pool
        qstars, mu_stars, dstars = [], [], []
        invalid = 0
        need = REPS
        while len(qstars) < need:
            starts = rng.integers(0, n, size=B)
            idx = np.concatenate([(np.arange(s0, s0 + BLOCK) % n) for s0 in starts])[:n]
            stt = st[idx]
            if len(set(stt)) < 3:
                invalid += 1
                continue
            grp = {s_: y0[idx][stt == s_] for s_ in ("low", "mid", "high")}
            mp = float(y0[idx].mean())
            qstars.append(sum(len(grp[s_]) * (grp[s_].mean() - mp) ** 2
                              for s_ in ("low", "mid", "high")))
            g2 = {s_: y[idx][stt == s_] for s_ in ("low", "mid", "high")}
            mu_stars.append({s_: float(g2[s_].mean()) for s_ in g2})
            dstars.append(mu_stars[-1]["high"] - mu_stars[-1]["low"])
        p_q = (1 + sum(1 for q in qstars if q >= Q_obs)) / (len(qstars) + 1)
        rec = {"n_cohorts": n, "n_states": ns, "mu_s": mus, "pool": pool,
               "Q_obs": Q_obs, "p": float(p_q),
               "invalid_ratio": invalid / (invalid + len(qstars)),
               "mu_s_ci": {s_: [float(np.quantile([m[s_] for m in mu_stars], 0.025)),
                                float(np.quantile([m[s_] for m in mu_stars], 0.975))]
                           for s_ in ns},
               "D": mus["high"] - mus["low"],
               "D_ci": [float(np.quantile(dstars, 0.025)),
                        float(np.quantile(dstars, 0.975))]}
        res["periods"][pname] = rec
    # BH over 2
    ps = [res["periods"][p]["p"] for p in ("P1", "P2")]
    order = np.argsort(ps); qs = [0.0, 0.0]; prev = 1.0
    for rank in range(1, -1, -1):
        i = order[rank]
        val = min(prev, ps[i] * 2 / (rank + 1)); qs[i] = val; prev = val
    res["primary"] = {"P1_q": qs[0], "P2_q": qs[1]}
    for p_, q_ in zip(("P1", "P2"), qs):
        res["periods"][p_]["q"] = float(q_)
    # C1-C4
    C1 = qs[0] <= 0.05
    C2 = qs[1] <= 0.05
    D1 = res["periods"]["P1"]["D"]; D2 = res["periods"]["P2"]["D"]
    C3 = (D1 != 0 and D2 != 0 and np.sign(D1) == np.sign(D2))
    ci1 = res["periods"]["P1"]["D_ci"]; ci2 = res["periods"]["P2"]["D_ci"]
    C4 = (ci1[0] > 0 or ci1[1] < 0) or (ci2[0] > 0 or ci2[1] < 0)
    res["verdict"] = {"C1": bool(C1), "C2": bool(C2), "C3": bool(C3), "C4": bool(C4),
                      "A_direction_established": bool(C1 and C2 and C3 and C4)}
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps({"periods": {p: {k: v for k, v in r.items() if k != "mu_s_ci"}
                                  for p, r in res["periods"].items()},
                      "primary": res["primary"], "verdict": res["verdict"]},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
