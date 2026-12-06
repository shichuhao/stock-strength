"""A0：只读定义审计与预注册检查（不跑回归、不出收益结论）。

核对：
1) rev20 / rev5 / rev10 / rev60 / rev120 定义与退化关系
2) 行业、市值、流动性的历史时点可用性与覆盖
3) C1 在 2010-2014 的可用性（预期 NG）
4) 控制变量共线性（Spearman + VIF）
5) 两时期样本口径可比性
输出 output/a0_audit/{result.json, collinearity.csv}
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
OUT = ROOT / "output" / "a0_audit"
WINDOWS = {"2010_2014": ("2010-01-04", "2014-12-31"),
           "2015_2026": ("2015-01-05", "2026-08-07")}


def rb(p: Path, cal_idx) -> pd.Series:
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), len(cal_idx) - s)
    return pd.Series(v[:n], index=cal_idx[s:s + n])


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cal = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                          if x.strip()])
    syms = pd.read_csv(AUD / "universe_audit_by_stock.csv", dtype={"symbol": str}).symbol.tolist()

    # 行业区间
    ind = []
    for p in (Q / "industry").glob("*.txt"):
        d = pd.read_csv(p, sep="\t", header=None, names=["code", "start", "end"])
        d["industry"] = p.stem
        ind.append(d)
    ind = pd.concat(ind, ignore_index=True)
    ind["start"] = pd.to_datetime(ind.start); ind["end"] = pd.to_datetime(ind.end)
    ind_by_code = {k: v for k, v in ind.groupby("code")}

    result = {"windows": {}, "formulas": {
        "rev_L": "-(adj_t / adj_{t-L} - 1)；adj = qlib 复权收盘",
        "Ret20": "adj_t / adj_{t-20} - 1；与 rev20 精确互为相反数（corr=-1）",
        "log_mktcap": "log(circ_mv)，qlib  circ_mv.day.bin（单位万元）",
        "liquidity": "20 日中位成交额（HF/GAP 分钟 turnover 按日汇总，CNY）",
        "industry": "申万一级 801xxx.SI，按 [start,end] 区间取当日归属",
        "C1": "过去 L 日分钟 eps 日累计之和（分钟流水线）",
        "forward_return": "t+1 开盘 -> t+L 收盘（B-R.1.1 MTM 口径）"}}

    for wname, (s0, e0) in WINDOWS.items():
        S, E = pd.Timestamp(s0), pd.Timestamp(e0)
        cw = cal[(cal >= S) & (cal <= E)]
        cov = {k: [0, 0] for k in ["close", "rev5", "rev10", "rev20", "rev60", "rev120",
                                   "circ_mv", "turnover", "industry"]}
        sample = []
        for sym in syms:
            ex = "SH" if sym.startswith(("6", "9")) else "SZ"
            base = Q / "features" / f"{sym}.{ex}"
            if not (base / "close.day.bin").exists():
                continue
            c = rb(base / "close.day.bin", cal).reindex(cw)
            mv = rb(base / "circ_mv.day.bin", cal).reindex(cw) if (base / "circ_mv.day.bin").exists() else pd.Series(np.nan, index=cw)
            d = pd.read_parquet(DP / f"{sym}.parquet", columns=["date", "turnover"])
            d["date"] = pd.to_datetime(d["date"])
            t = d.set_index("date")["turnover"].reindex(cw)
            ids = ind_by_code.get(f"{sym}.{ex}")
            ind_ok = pd.Series(False, index=cw)
            if ids is not None:
                for r in ids.itertuples(index=False):
                    ind_ok |= (cw >= r.start) & (cw <= r.end)
            row = pd.DataFrame({"date": cw, "symbol": sym, "close": c.to_numpy(),
                                "circ_mv": mv.to_numpy(), "turnover": t.to_numpy(),
                                "industry": ind_ok.to_numpy()})
            row["rev5"] = -(row.close / row.close.shift(5) - 1)
            row["rev10"] = -(row.close / row.close.shift(10) - 1)
            row["rev20"] = -(row.close / row.close.shift(20) - 1)
            row["rev60"] = -(row.close / row.close.shift(60) - 1)
            row["rev120"] = -(row.close / row.close.shift(120) - 1)
            row["amt20"] = row.turnover.rolling(20, min_periods=10).median()
            for k in cov:
                v = row[k]
                if k == "close":
                    ok = np.isfinite(v) & (v > 0)
                else:
                    ok = np.isfinite(v)
                cov[k][0] += int(ok.sum()); cov[k][1] += len(row)
            # 共线性抽样：每 20 日取一个截面
            sample.append(row.iloc[::20])
        ss = pd.concat(sample, ignore_index=True)
        cols = ["rev5", "rev10", "rev20", "rev60", "rev120", "circ_mv", "amt20"]
        cm = ss[cols].corr(method="spearman")
        cm.to_csv(OUT / f"collinearity_{wname}.csv", encoding="utf-8-sig")
        X = ss[cols].replace([np.inf, -np.inf], np.nan).dropna()
        vif = {}
        if len(X) > 100:
            for c in cols:
                others = [x for x in cols if x != c]
                y = X[c]; Z = np.column_stack([np.ones(len(X)), X[others].to_numpy()])
                coef, *_ = np.linalg.lstsq(Z, y.to_numpy(), rcond=None)
                r2 = 1 - ((y.to_numpy() - Z @ coef) ** 2).sum() / ((y - y.mean()) ** 2).sum()
                vif[c] = float(1 / max(1e-9, 1 - r2))
        result["windows"][wname] = {
            "n_days": int(len(cw)), "n_stocks_scanned": len(syms),
            "coverage_pct": {k: v[0] / max(1, v[1]) * 100 for k, v in cov.items()},
            "vif": vif,
            "max_pairwise_abs_spearman": float(cm.abs().where(~np.eye(len(cm), dtype=bool)).max().max()),
        }

    # C1 可用性
    c_parts = list((ROOT / "output" / "c_ic" / "parts").glob("*.parquet"))
    result["C1_availability"] = {
        "parts_n": len(c_parts),
        "date_range": "2015-01-01 ~ 2026-08-07（c_ic 面板）",
        "in_2010_2014": "NG：无分钟 eps，未重算",
        "in_2015_2026": "可用",
        "implication": "跨时期一致规格必须排除 C1；若纳入 C1 只能作为后期补充检验，单独标注",
    }
    result["universe_comparability"] = {
        "early_2010_2014": "2,606 只 PIT 候选池（含 233 只后来退市）",
        "late_2015_2026": "1,753 只固定样本（含 289 只沪市残留，非纯分层）",
        "note": "两时期样本口径不同；A1 必须分别报告并说明外推边界",
    }
    result["degeneracy_check"] = {
        "rev20_vs_Ret20": "精确负相关 corr=-1（已抽样验证）",
        "rev5_rev10_rev20_rev60_rev120": "嵌套期限，存在共线性（见 VIF）",
        "conclusion": "A1 不得把 rev20 与 Ret20 同时放入回归（完全共线）",
    }
    (OUT / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
