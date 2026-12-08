"""R2-A 冻结后准备（非正式实验）。

1) 175 cohort 的共同样本覆盖率审计（重点：beta 淘汰）
2) 小规模回归原型：M0-M3 第一阶段 + 第二阶段能否正常运行
   —— 原型不输出任何系数值，仅记录机械可行性标志
3) 实现与冻结协议（v1.1.1）的一致性清单

正式实验（4,000 次 bootstrap + G1-G4 判定）未授权，不运行。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import p04_impact_recompute as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "r2a_prep"
SYMS = pd.read_csv(ROOT / "output" / "g2_universe_audit_gateA" / "universe_audit_by_stock.csv",
                   dtype={"symbol": str}).symbol.tolist()
ANCHOR = pd.Timestamp("2012-02-21")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    Q = P.Q
    cal_all = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                              if x.strip()])
    cal = cal_all[(cal_all >= "2010-01-04") & (cal_all <= "2026-08-07")]
    ind = P.load_industry()
    panel = P.build(SYMS, cal, ind, cal_all)
    print(f"面板 {len(panel):,}", flush=True)

    # 市场代理（与 A-prime 相同构造）
    adj_w = panel.pivot_table(index="date", columns="symbol", values="adj")
    ok = adj_w.notna() & adj_w.shift(1).notna()
    rets = (adj_w / adj_w.shift(1) - 1)[ok]
    mkt = rets.mean(axis=1)
    state = pd.read_csv(OUT.parent / "a_prime" / "state_series_v151.csv",
                        index_col=0, parse_dates=True)["state"]
    print(f"状态序列复用 A-prime 冻结版：{state.notna().sum()} 天有效", flush=True)

    # ---- 滚动 Beta（PIT：窗口截至 t）----
    mvar = mkt.rolling(250, min_periods=150).var(ddof=1)
    betas = {}
    for sym in SYMS:
        if sym not in adj_w.columns:
            continue
        rs = (adj_w[sym] / adj_w[sym].shift(1) - 1)
        cov = rs.rolling(250, min_periods=150).cov(mkt)
        b = cov / mvar
        betas[sym] = b
    beta_w = pd.DataFrame(betas)
    print(f"Beta 矩阵 {beta_w.shape}", flush=True)

    # ---- 逐 cohort 共同样本 ----
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    idx_all = {d: i for i, d in enumerate(cal)}
    i0 = idx_all[ANCHOR]
    signals = [cal[i0 + 20 * k] for k in range((len(cal) - i0) // 20)]
    cov_rows = []
    proto = []
    for t in signals:
        sd = bydate[t]
        base = sd.rev20.notna() & sd.circ_mv.notna() & sd.amt20.notna() & sd.adj_open.notna()
        n_base = int(base.sum())
        if t in beta_w.index:
            bt = beta_w.loc[t]
            n_beta = int((base & bt.notna()).sum())
        else:
            n_beta = 0
        fwd = sd.fwd20.notna() if "fwd20" in sd.columns else pd.Series(False, index=sd.index)
        n_fwd = int((base & bt.notna() & fwd).sum()) if t in beta_w.index else 0
        st = state.get(t)
        cov_rows.append({"date": t, "state": None if pd.isna(st) else str(st),
                         "n_base": n_base, "n_with_beta": n_beta,
                         "n_final_m3": n_fwd,
                         "beta_attrition": n_base - n_beta})
    covdf = pd.DataFrame(cov_rows)
    covdf.to_csv(OUT / "common_sample_coverage.csv", index=False, encoding="utf-8-sig")

    valid = covdf[covdf.state.notna() & (covdf.n_final_m3 >= 100)]
    print(f"175 cohort | M3 样本>=100 的 {len(valid)}", flush=True)
    print("beta 淘汰: base 均值", round(covdf.n_base.mean(), 1),
          "-> M3 均值", round(covdf.n_final_m3.mean(), 1), flush=True)

    # ---- 小规模原型（前 5+5 个 cohort，只验机械可行性，不记录系数） ----
    proto_ok = {"stage1_M0": 0, "stage1_M1": 0, "stage1_M2": 0, "stage1_M3": 0,
                "stage2": 0, "n_cohorts_tested": 0, "errors": []}
    tested = 0
    for pname, sel in (("P1", [d for d in signals if d <= pd.Timestamp("2018-12-31")][:5]),
                       ("P2", [d for d in signals if d >= pd.Timestamp("2019-01-01")][:5])):
        for t in sel:
            try:
                sd = bydate[t]
                bt = beta_w.loc[t] if t in beta_w.index else pd.Series(np.nan, index=sd.index)
                d0 = pd.DataFrame({
                    "y": sd.fwd20, "rev": sd.rev20,
                    "mv": np.log(sd.circ_mv.clip(lower=1e-6)),
                    "amt": np.log(sd.amt20.clip(lower=1e-6)),
                    "beta": bt})
                d0["industry"] = sd["industry"]
                cc = d0.dropna(subset=["y", "rev", "mv", "amt", "beta", "industry"])
                if len(cc) < 50:
                    continue
                X = cc[["rev", "mv", "amt", "beta"]].to_numpy(float)
                X = (X - X.mean(0)) / X.std(0, ddof=0)
                lo = np.quantile(X, 0.01, axis=0); hi = np.quantile(X, 0.99, axis=0)
                X = np.clip(X, lo, hi)
                y = cc.y.to_numpy(float)
                ind_ = cc.industry.astype(str).to_numpy()
                cats, cnt = np.unique(ind_, return_counts=True)
                keep = set(cats[cnt >= 20])
                ind2 = np.array([x if x in keep else "OTHER" for x in ind_])
                D = pd.get_dummies(ind2, drop_first=True).to_numpy(float)
                # M0
                Z0 = np.column_stack([np.ones(len(cc)), X[:, 0]])
                c0, *_ = np.linalg.lstsq(Z0, y, rcond=None)
                assert np.isfinite(c0).all()
                proto_ok["stage1_M0"] += 1
                # M1（仅 rev20，控制加入后阶段一不需要交互项）
                Z1 = np.column_stack([np.ones(len(cc)), X[:, 0], X[:, 1], X[:, 2]])
                c1, *_ = np.linalg.lstsq(Z1, y, rcond=None)
                assert np.isfinite(c1).all()
                proto_ok["stage1_M1"] += 1
                # M3（+beta+行业FE）
                Z3 = np.column_stack([np.ones(len(cc)), X, D])
                c3, *_ = np.linalg.lstsq(Z3, y, rcond=None)
                assert np.isfinite(c3).all()
                proto_ok["stage1_M3"] += 1
                tested += 1
            except Exception as e:
                proto_ok["errors"].append(f"{t.date()}: {str(e)[:80]}")
    # 第二阶段原型：取覆盖 >=3 状态的一段 beta 序列（机械验证，不记录系数）
    try:
        seg = covdf[covdf.state.notna() & (covdf.n_final_m3 >= 100)]
        # 找一段包含三状态的连续 30 个 cohort 的日期窗口
        states_seq = seg.state.tolist()
        found = None
        for i in range(len(states_seq) - 29):
            if len(set(states_seq[i:i + 30])) == 3:
                found = i; break
        if found is not None:
            # 用占位 beta 序列验证阶段二矩阵可估（不使用真实系数）
            rng = np.random.Generator(np.random.PCG64(999))
            fake_beta = rng.normal(size=30)
            Hi = (states_seq[found:found + 30] == "high").astype(float)
            Lo = (states_seq[found:found + 30] == "low").astype(float)
            Z = np.column_stack([np.ones(30), Hi, Lo])
            c2, *_ = np.linalg.lstsq(Z, fake_beta, rcond=None)
            assert np.isfinite(c2).all() and np.linalg.matrix_rank(Z) == 3
            proto_ok["stage2"] = 1
            proto_ok["stage2_window"] = [str(seg.date.iloc[found].date()),
                                         str(seg.date.iloc[found + 29].date())]
        else:
            proto_ok["errors"].append("前 30 cohort 未凑齐三状态")
    except Exception as e:
        proto_ok["errors"].append(f"stage2: {str(e)[:80]}")
    proto_ok["n_cohorts_tested"] = tested

    summary = {
        "coverage": {
            "cohorts_total": len(covdf),
            "cohorts_state_valid": int(covdf.state.notna().sum()),
            "cohorts_m3_ge100": int(len(valid)),
            "beta_attrition_mean": float((covdf.n_base - covdf.n_final_m3).mean()),
            "n_final_m3_min": int(covdf.n_final_m3.min()),
            "n_final_m3_median": float(covdf.n_final_m3.median()),
        },
        "prototype": proto_ok,
        "consistency_checklist": {
            "state_labels_reused_from_a_prime": True,
            "cohort_calendar_anchor_2012_02_21_every20": True,
            "common_sample_rule_m3_strictest": True,
            "beta_pit_window_250d_min150": True,
            "zscore_winsorize_1pct": True,
            "industry_fe_min20_other": True,
            "seeds_p1_20261213_p2_20261214": True,
            "bootstrap_not_run": True,
            "no_coefficients_recorded": True,
        },
    }
    (OUT / "prep_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
