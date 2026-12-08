"""R2-A 冻结后准备 v2（修正版）。

修正 Shi 指出的三处问题：
1) Beta 淘汰与最终共同样本淘汰分开报告；n_final_m3 补行业非缺失条件
2) 原型第二阶段 list 比较修复；补 M2 路径；阶段一加满秩检查
3) 一致性清单改为程序生成（状态序列比对/锚点/种子文本/市场代理覆盖/beta 手工复算）

不记录任何系数值；正式实验未授权不运行。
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
SEED_P1, SEED_P2 = 20261213, 20261214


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
    n_mkt = ok.sum(axis=1)
    state_a = pd.read_csv(ROOT / "output" / "a_prime" / "state_series_v151.csv",
                          index_col=0, parse_dates=True)["state"]
    print(f"状态序列复用 A-prime 冻结版：{state_a.notna().sum()} 天有效", flush=True)

    # ---- 滚动 Beta（PIT；协方差与方差使用同一组配对观测）----
    betas = {}
    for sym in SYMS:
        if sym not in adj_w.columns:
            continue
        rs = (adj_w[sym] / adj_w[sym].shift(1) - 1)
        mask = rs.notna() & mkt.notna()
        x = mkt.where(mask)
        y = rs.where(mask)
        m_x = x.rolling(250, min_periods=150).mean()
        m_y = y.rolling(250, min_periods=150).mean()
        m_xx = (x * x).rolling(250, min_periods=150).mean()
        m_xy = (x * y).rolling(250, min_periods=150).mean()
        var_x = m_xx - m_x * m_x
        cov_xy = m_xy - m_x * m_y
        betas[sym] = cov_xy / var_x
    beta_w = pd.DataFrame(betas)
    print(f"Beta 矩阵 {beta_w.shape}", flush=True)

    def beta_manual_at(sym: str, t: pd.Timestamp) -> float:
        rs = (adj_w[sym] / adj_w[sym].shift(1) - 1)
        win = rs.loc[:t].tail(250)
        pair = pd.concat([win, mkt.loc[win.index]], axis=1).dropna()
        return float(np.cov(pair.iloc[:, 0], pair.iloc[:, 1], ddof=1)[0, 1]
                     / pair.iloc[:, 1].var(ddof=1))

    # 手工复算 1：无缺失样本
    t_chk = pd.Timestamp("2019-01-14")
    b1_manual = beta_manual_at("600519", t_chk)
    b1_roll = float(beta_w.loc[t_chk, "600519"])
    chk1 = bool(abs(b1_manual - b1_roll) / max(abs(b1_roll), 1e-12) < 1e-6)

    # 手工复算 2：窗口内有个股缺失日的样本（检验配对样本口径）
    rs600519 = (adj_w["600519"] / adj_w["600519"].shift(1) - 1)
    miss_rank = []
    for sym in SYMS:
        if sym not in adj_w.columns:
            continue
        rs = (adj_w[sym] / adj_w[sym].shift(1) - 1)
        w = rs.loc[:t_chk].tail(250)
        miss_rank.append((int(w.isna().sum()), sym))
    miss_rank.sort(reverse=True)
    sym2 = None
    for n, s in miss_rank:
        if 0 < n < 100 and np.isfinite(beta_w.loc[t_chk, s]):
            sym2 = s
            break
    chk2 = None
    b2 = {}
    if sym2 is not None:
        b2_manual = beta_manual_at(sym2, t_chk)
        b2_roll = float(beta_w.loc[t_chk, sym2])
        chk2 = bool(abs(b2_manual - b2_roll) / max(abs(b2_roll), 1e-12) < 1e-6)
        b2 = {"sym": sym2, "manual": float(b2_manual), "rolling": float(b2_roll),
              "n_missing_in_window": int((adj_w[sym2] / adj_w[sym2].shift(1) - 1)
                                         .loc[:t_chk].tail(250).isna().sum())}

    # ---- 逐 cohort 覆盖（口径分离）----
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    idx_all = {d: i for i, d in enumerate(cal)}
    i0 = idx_all[ANCHOR]
    signals = [cal[i0 + 20 * k] for k in range((len(cal) - i0) // 20)]
    cov_rows = []
    for t in signals:
        sd = bydate[t]
        base = sd.rev20.notna() & sd.circ_mv.notna() & sd.amt20.notna() & sd.adj_open.notna()
        ind_valid = sd["industry"].notna()
        bt = beta_w.loc[t] if t in beta_w.index else pd.Series(np.nan, index=sd.index)
        fwd = sd.fwd20.notna()
        n_base = int(base.sum())
        n_beta = int((base & bt.notna()).sum())
        n_ind = int((base & bt.notna() & ind_valid).sum())
        n_final = int((base & bt.notna() & ind_valid & fwd).sum())
        st = state_a.get(t)
        cov_rows.append({"date": t, "state": None if pd.isna(st) else str(st),
                         "n_base": n_base,
                         "n_with_beta": n_beta,
                         "beta_attrition": n_base - n_beta,
                         "n_after_industry": n_ind,
                         "n_final_m3": n_final,
                         "final_attrition": n_base - n_final})
    covdf = pd.DataFrame(cov_rows)
    covdf.to_csv(OUT / "common_sample_coverage.csv", index=False, encoding="utf-8-sig")

    # ---- 小规模原型（含 M2 路径、满秩检查）----
    proto = {"stage1_M0": 0, "stage1_M1": 0, "stage1_M2": 0, "stage1_M3": 0,
             "stage1_rank_ok": 0, "stage2_real": 0, "n_cohorts_tested": 0,
             "stage2_input_cohorts": 0, "stage2_state_counts": {},
             "errors": []}
    tested = 0
    real_slopes = []
    for sel in ([d for d in signals if d <= pd.Timestamp("2018-12-31")][:5],
                [d for d in signals if d >= pd.Timestamp("2019-01-01")][:5]):
        for t in sel:
            try:
                sd = bydate[t]
                bt = beta_w.loc[t] if t in beta_w.index else pd.Series(np.nan, index=sd.index)
                d0 = pd.DataFrame({
                    "y": sd.fwd20, "rev": sd.rev20,
                    "mv": np.log(sd.circ_mv.clip(lower=1e-6)),
                    "amt": np.log(sd.amt20.clip(lower=1e-6)),
                    "beta": bt, "industry": sd["industry"]})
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
                specs = {
                    "M0": np.column_stack([np.ones(len(cc)), X[:, :1]]),
                    "M1": np.column_stack([np.ones(len(cc)), X[:, :3]]),
                    "M2": np.column_stack([np.ones(len(cc)), X[:, :4]]),
                    "M3": np.column_stack([np.ones(len(cc)), X, D])}
                for name, Z in specs.items():
                    c, *_ = np.linalg.lstsq(Z, y, rcond=None)
                    rank_ok = bool(np.linalg.matrix_rank(Z) == Z.shape[1]
                                   and np.isfinite(c).all())
                    proto[f"stage1_{name}"] += 1
                    if rank_ok:
                        proto["stage1_rank_ok"] += 1
                    if name == "M3":
                        st_t = state_a.get(t)
                        if not pd.isna(st_t):
                            real_slopes.append((str(st_t), float(c[1])))
                tested += 1
            except Exception as e:
                proto["errors"].append(f"{t.date()}: {str(e)[:80]}")
    # 第二阶段原型：用第一阶段真实 M3 斜率串联（不使用随机数）
    proto["n_cohorts_tested"] = tested
    proto["stage2_input_cohorts"] = len(real_slopes)
    if real_slopes:
        st_arr = np.array([s for s, _ in real_slopes])
        proto["stage2_state_counts"] = {s: int((st_arr == s).sum())
                                        for s in ("low", "mid", "high")}
        if len(set(st_arr)) == 3:
            try:
                b = np.array([v for _, v in real_slopes], float)
                Hi = (st_arr == "high").astype(float)
                Lo = (st_arr == "low").astype(float)
                Z = np.column_stack([np.ones(len(b)), Hi, Lo])
                c2, *_ = np.linalg.lstsq(Z, b, rcond=None)
                proto["stage2_real"] = int(bool(np.isfinite(c2).all()
                                                and np.linalg.matrix_rank(Z) == 3))
            except Exception as e:
                proto["errors"].append(f"stage2_real: {str(e)[:80]}")
        else:
            proto["errors"].append("测试 cohort 状态不足三态，未用随机数替代")
    else:
        proto["errors"].append("无可用第一阶段斜率")

    # ---- 程序化一致性清单 ----
    state_prep = pd.Series(covdf.state.values, index=pd.to_datetime(covdf.date))
    state_prep = state_prep[state_prep.notna()]
    state_cmp = state_a.reindex(state_prep.index)
    state_match = bool((state_prep.astype(str) == state_cmp.astype(str)).all())
    proto_txt = (ROOT / "research" / "R2A_PREREGISTRATION_V11.md").read_text(encoding="utf-8")
    checklist = {
        "state_labels_match_a_prime_frozen": state_match,
        "cohort_count_175": bool(len(covdf) == 175),
        "calendar_anchor_2012_02_21": bool(signals[0] == ANCHOR),
        "cohort_spacing_20_trading_days": bool(
            all(idx_all[signals[k]] - idx_all[signals[k - 1]] == 20
                for k in range(1, len(signals)))),
        "beta_pit_manual_600519": chk1,
        "beta_pit_manual_missing_sample": chk2,
        "beta_missing_sample_detail": b2,
        "market_proxy_days_below_800": int((n_mkt < 800).sum()),
        "seeds_in_protocol_text": bool(str(SEED_P1) in proto_txt and str(SEED_P2) in proto_txt
                                       and "PCG64" in proto_txt),
        "common_sample_rule_applied": bool(
            (covdf.n_final_m3 <= covdf.n_with_beta).all()
            and (covdf.n_final_m3 <= covdf.n_after_industry).all()),
        "zscore_winsorize_industry_fe": "code-review（结构性，见 r2a_prep.py 原型段）",
    }

    summary = {
        "coverage": {
            "cohorts_total": len(covdf),
            "cohorts_state_valid": int(covdf.state.notna().sum()),
            "cohorts_m3_ge100": int((covdf.n_final_m3 >= 100).sum()),
            "n_base_mean": float(covdf.n_base.mean()),
            "beta_attrition_mean": float(covdf.beta_attrition.mean()),
            "beta_attrition_pct_of_base": float(covdf.beta_attrition.mean()
                                                / covdf.n_base.mean() * 100),
            "final_attrition_mean": float(covdf.final_attrition.mean()),
            "n_final_m3_min": int(covdf.n_final_m3.min()),
            "n_final_m3_median": float(covdf.n_final_m3.median()),
        },
        "prototype": proto,
        "consistency_checklist": checklist,
        "note": "正式实验（bootstrap+G1-G4）未授权未运行；本脚本不记录任何系数值",
    }
    # 输出 schema 检查：原型结果只允许计数/标志字段，禁止任何系数类浮点
    allowed = {"stage1_M0", "stage1_M1", "stage1_M2", "stage1_M3",
               "stage1_rank_ok", "stage2_real", "n_cohorts_tested",
               "stage2_input_cohorts", "stage2_state_counts", "errors"}
    checklist["no_coefficients_in_output_schema"] = bool(
        set(proto) <= allowed
        and not any(isinstance(v, float) for v in proto.values()
                    if not isinstance(v, (list, dict))))
    summary["consistency_checklist"] = checklist

    (OUT / "prep_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
    # 证据同步：output 与 evidence 必须同一内容（避免跨 commit 错位）
    ev = ROOT / "evidence" / "r2a_prep"
    ev.mkdir(parents=True, exist_ok=True)
    for f in ("prep_summary.json", "common_sample_coverage.csv"):
        (ev / f).write_bytes((OUT / f).read_bytes())
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
