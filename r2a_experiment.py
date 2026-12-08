"""R2-A 正式实验（v1.1.1 FINAL，唯一一次执行）。

严格按 research/R2A_PREREGISTRATION_V11.md：
- 第一阶段：逐 cohort 横截面回归，M0/M1/M2/M3 得 β_t
- 第二阶段：β_t ~ μ + γ_H·High + γ_L·Low（mid 基组）
- 共同样本：M3 最严（rev20/mv/amt20/beta250/industry/fwd）
- Bootstrap：A 套零假设序列 β^(0)=μ̂+γ̂_L·Low+û 求单侧 p；
              B 套原始 β 求 CI；CRN 共用 block 起点
- block=3 cohort，B=ceil(n/3)，4000 次有效，PCG64 P1=20261213 / P2=20261214
- G2 用 γ_H(M1)，G3 用 γ_H(M3)（含衰减≥0.5），G4 两个稳健口径
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import p04_impact_recompute as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "r2a"
SYMS = pd.read_csv(ROOT / "output" / "g2_universe_audit_gateA" / "universe_audit_by_stock.csv",
                   dtype={"symbol": str}).symbol.tolist()
ANCHOR = pd.Timestamp("2012-02-21")
REPS, BLOCK = 4000, 3
SEEDS = {"P1": 20261213, "P2": 20261214}


def build_beta(adj_w, mkt, window):
    betas = {}
    for sym in adj_w.columns:
        rs = adj_w[sym] / adj_w[sym].shift(1) - 1
        mask = rs.notna() & mkt.notna()
        x = mkt.where(mask); y = rs.where(mask)
        mx = x.rolling(window, min_periods=int(window * 0.6)).mean()
        my = y.rolling(window, min_periods=int(window * 0.6)).mean()
        mxx = (x * x).rolling(window, min_periods=int(window * 0.6)).mean()
        mxy = (x * y).rolling(window, min_periods=int(window * 0.6)).mean()
        betas[sym] = (mxy - mx * my) / (mxx - mx * mx)
    return pd.DataFrame(betas)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    Q = P.Q
    cal_all = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                              if x.strip()])
    cal = cal_all[(cal_all >= "2010-01-04") & (cal_all <= "2026-08-07")]
    ind = P.load_industry()
    panel = P.build(SYMS, cal, ind, cal_all)
    print(f"面板 {len(panel):,}", flush=True)

    adj_w = panel.pivot_table(index="date", columns="symbol", values="adj")
    ok = adj_w.notna() & adj_w.shift(1).notna()
    mkt = (adj_w / adj_w.shift(1) - 1)[ok].mean(axis=1)
    state_a = pd.read_csv(ROOT / "output" / "a_prime" / "state_series_v151.csv",
                          index_col=0, parse_dates=True)["state"]
    beta250 = build_beta(adj_w, mkt, 250)
    beta120 = build_beta(adj_w, mkt, 120)
    print("beta 矩阵完成", flush=True)

    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    idx_all = {d: i for i, d in enumerate(cal)}
    i0 = idx_all[ANCHOR]
    signals = [cal[i0 + 20 * k] for k in range((len(cal) - i0) // 20)]

    rows = []
    for t in signals:
        sd = bydate[t]
        st = state_a.get(t)
        if pd.isna(st):
            continue
        b250 = beta250.loc[t] if t in beta250.index else pd.Series(np.nan, index=sd.index)
        b120 = beta120.loc[t] if t in beta120.index else pd.Series(np.nan, index=sd.index)
        d0 = pd.DataFrame({"y": sd.fwd20, "rev": sd.rev20,
                           "mv": np.log(sd.circ_mv.clip(lower=1e-6)),
                           "amt": np.log(sd.amt20.clip(lower=1e-6)),
                           "beta": b250, "beta120": b120,
                           "industry": sd["industry"]})
        cc = d0.dropna(subset=["y", "rev", "mv", "amt", "beta", "industry"])
        if len(cc) < 100:
            continue
        X = cc[["rev", "mv", "amt", "beta"]].to_numpy(float)
        mu, sdv = X.mean(0), X.std(0, ddof=0)
        X = (X - mu) / sdv
        X = np.clip(X, np.quantile(X, 0.01, axis=0), np.quantile(X, 0.99, axis=0))
        y = cc.y.to_numpy(float)
        indv = cc.industry.astype(str).to_numpy()
        cats, cnt = np.unique(indv, return_counts=True)
        keep = set(cats[cnt >= 20])
        ind2 = np.array([x if x in keep else "OTHER" for x in indv])
        D = pd.get_dummies(ind2, drop_first=True).to_numpy(float)
        I = np.ones((len(cc), 1))
        specs = {"M0": np.column_stack([I, X[:, :1]]),
                 "M1": np.column_stack([I, X[:, :3]]),
                 "M2": np.column_stack([I, X[:, :4]]),
                 "M3": np.column_stack([I, X, D])}
        rec = {"date": str(t.date()), "state": str(st), "n": len(cc)}
        for name, Z in specs.items():
            c, *_ = np.linalg.lstsq(Z, y, rcond=None)
            rec[f"beta_{name}"] = float(c[1])
        # G4①：120 日 beta 的 M3
        cc2 = d0.dropna(subset=["y", "rev", "mv", "amt", "beta120", "industry"])
        if len(cc2) >= 100:
            X2 = cc2[["rev", "mv", "amt", "beta120"]].to_numpy(float)
            X2 = (X2 - X2.mean(0)) / X2.std(0, ddof=0)
            X2 = np.clip(X2, np.quantile(X2, 0.01, axis=0), np.quantile(X2, 0.99, axis=0))
            y2 = cc2.y.to_numpy(float)
            iv = cc2.industry.astype(str).to_numpy()
            ct, cn = np.unique(iv, return_counts=True)
            kp = set(ct[cn >= 20])
            D2 = pd.get_dummies(np.array([x if x in kp else "OTHER" for x in iv]),
                                drop_first=True).to_numpy(float)
            Z2 = np.column_stack([np.ones(len(cc2)), X2, D2])
            c2, *_ = np.linalg.lstsq(Z2, y2, rcond=None)
            rec["beta_M3_beta120"] = float(c2[1])
        # G4②：剔除流动性最低十分位的 M3
        thr = cc.amt.quantile(0.10)
        sub = cc[cc.amt > thr]
        if len(sub) >= 100:
            X3 = sub[["rev", "mv", "amt", "beta"]].to_numpy(float)
            X3 = (X3 - X3.mean(0)) / X3.std(0, ddof=0)
            X3 = np.clip(X3, np.quantile(X3, 0.01, axis=0), np.quantile(X3, 0.99, axis=0))
            y3 = sub.y.to_numpy(float)
            iv3 = sub.industry.astype(str).to_numpy()
            ct3, cn3 = np.unique(iv3, return_counts=True)
            kp3 = set(ct3[cn3 >= 20])
            D3 = pd.get_dummies(np.array([x if x in kp3 else "OTHER" for x in iv3]),
                                drop_first=True).to_numpy(float)
            Z3 = np.column_stack([np.ones(len(sub)), X3, D3])
            c3, *_ = np.linalg.lstsq(Z3, y3, rcond=None)
            rec["beta_M3_exliq"] = float(c3[1])
        rows.append(rec)
    bt = pd.DataFrame(rows)
    bt.to_csv(OUT / "stage1_slopes.csv", index=False, encoding="utf-8-sig")
    print(f"第一阶段完成：{len(bt)} cohort", flush=True)

    def stage2(beta, hi, lo):
        Z = np.column_stack([np.ones(len(beta)), hi, lo])
        c, *_ = np.linalg.lstsq(Z, beta, rcond=None)
        return c

    def run_period(pname, a, b, col):
        d = bt[(bt.date >= a) & (bt.date <= b)].copy()
        st = d.state.to_numpy()
        y = d[col].to_numpy(float)
        hi = (st == "high").astype(float)
        lo = (st == "low").astype(float)
        c = stage2(y, hi, lo)
        mu_hat, gH, gL = float(c[0]), float(c[1]), float(c[2])
        resid = y - c[0] - c[1] * hi - c[2] * lo
        y0 = mu_hat + gL * lo + resid          # H0: γ_H = 0
        n = len(y)
        B = int(np.ceil(n / BLOCK))
        rng = np.random.Generator(np.random.PCG64(SEEDS[pname]))
        gh0, ghr, glr = [], [], []
        invalid = 0
        while len(gh0) < REPS:
            starts = rng.integers(0, n, size=B)
            idx = np.concatenate([(np.arange(s, s + BLOCK) % n) for s in starts])[:n]
            s2 = st[idx]
            if len(set(s2)) < 3:
                invalid += 1
                continue
            h2 = (s2 == "high").astype(float); l2 = (s2 == "low").astype(float)
            c0 = stage2(y0[idx], h2, l2)
            cr = stage2(y[idx], h2, l2)
            gh0.append(float(c0[1]))          # A 套（零假设）
            ghr.append(float(cr[1]))          # B 套（原始）
            glr.append(float(cr[2]))
        p = (1 + sum(1 for v in gh0 if v >= gH)) / (len(gh0) + 1)
        return {"n": n, "n_states": {s: int((st == s).sum()) for s in ("low", "mid", "high")},
                "gamma_H": gH, "gamma_L": gL,
                "ci_H": [float(np.quantile(ghr, 0.025)), float(np.quantile(ghr, 0.975))],
                "ci_L": [float(np.quantile(glr, 0.025)), float(np.quantile(glr, 0.975))],
                "p": float(p), "invalid_ratio": invalid / (invalid + REPS)}

    res = {"protocol": "v1.1.1", "seeds": SEEDS, "reps": REPS, "block": BLOCK,
           "cohorts": int(len(bt)), "periods": {}, "variants": {}}
    for pname, (a, b) in {"P1": ("2012-02-21", "2018-12-31"),
                          "P2": ("2019-01-01", "2026-08-07")}.items():
        res["periods"][pname] = {
            "M1": run_period(pname, a, b, "beta_M1"),
            "M3": run_period(pname, a, b, "beta_M3")}
        print(f"{pname} 完成", flush=True)
    for col in ("beta_M3_beta120", "beta_M3_exliq"):
        if bt[col].notna().sum() < 20:
            continue
        res["variants"][col] = {}
        for pname, (a, b) in {"P1": ("2012-02-21", "2018-12-31"),
                              "P2": ("2019-01-01", "2026-08-07")}.items():
            res["variants"][col][pname] = run_period(pname, a, b, col)

    def bh2(p1, p2):
        ps = np.array([p1, p2]); order = np.argsort(ps)
        q = np.ones(2); prev = 1.0
        for rank in range(1, -1, -1):
            i = order[rank]
            v = min(prev, ps[i] * 2 / (rank + 1)); q[i] = v; prev = v
        return float(q[0]), float(q[1])

    q1_g2, q2_g2 = bh2(res["periods"]["P1"]["M1"]["p"], res["periods"]["P2"]["M1"]["p"])
    q1_g3, q2_g3 = bh2(res["periods"]["P1"]["M3"]["p"], res["periods"]["P2"]["M3"]["p"])
    res["periods"]["P1"]["M1"]["q"] = q1_g2; res["periods"]["P2"]["M1"]["q"] = q2_g2
    res["periods"]["P1"]["M3"]["q"] = q1_g3; res["periods"]["P2"]["M3"]["q"] = q2_g3

    def att(p):
        return res["periods"][p]["M3"]["gamma_H"] / res["periods"][p]["M1"]["gamma_H"]
    G2 = all(res["periods"][p]["M1"]["gamma_H"] > 0 and res["periods"][p]["M1"]["q"] <= 0.05
             for p in ("P1", "P2"))
    G3 = all(res["periods"][p]["M3"]["gamma_H"] > 0
             and res["periods"][p]["M3"]["ci_H"][0] > 0
             and res["periods"][p]["M3"]["q"] <= 0.05
             and att(p) >= 0.5 for p in ("P1", "P2"))
    g4_ok = True
    g4_any_sig = False
    for col, rec in res["variants"].items():
        for p in ("P1", "P2"):
            v = rec[p]
            if v["gamma_H"] <= 0:
                g4_ok = False
            if v["ci_H"][0] > 0:
                g4_any_sig = True
    G4 = bool(g4_ok and g4_any_sig)
    res["gates"] = {"G1": True, "G2": bool(G2), "G3": bool(G3), "G4": G4,
                    "attenuation": {p: float(att(p)) for p in ("P1", "P2")}}
    res["verdict"] = {"A_direction_supported": bool(G2 and G3 and G4)}
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps({"periods": res["periods"], "gates": res["gates"],
                      "verdict": res["verdict"]}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
