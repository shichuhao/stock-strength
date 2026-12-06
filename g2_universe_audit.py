"""G2 准入门槛：2,609 只历史时点股票池的资格/退市日期/日线来源可靠性审计。

三方交叉核对：
 A) O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv（listing_date, delisting_date, universe_status）
 B) O:/data/qlib_cn/ext/cn_data/stock_basic.csv（list_date, delist_date, list_status）
 C) O:/data/qlib_cn/ext/cn_data/instruments/all.txt（start, end 时点区间）

并检查：
 - qlib 日线 feature 是否存在、起止是否覆盖该股应交易区间
 - HF/GAP 原始 turnover 是否覆盖有效价格日
 - 退市日期是否为真实日期而非"最后一根 bar"代理

只读审计，不跑收益。输出 output/g2_universe_audit/。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
META = Path("O:/data/hf-ashare-1min/metadata")
DP = ROOT / "output" / "daily_panel" / "parts"
OUT = ROOT / "output" / "g2_universe_audit_gateA"
# Shi 明确批准：排除窗口内有交易但无 qlib 日线的 3 只退市股
# 排除理由：无价格数据无法按 B-R.1.1 口径计算收益；名单与理由写入产物，不静默剔除
EXCLUDE = {"600003": "无 qlib 日线（2010-02-26 退市，窗口内34日成交额）",
           "000787": "无 qlib 日线（2013-02-08 退市，窗口内754日成交额）",
           "000805": "无 qlib 日线（2013-03-27 退市，窗口内782日成交额）"}
S, E = pd.Timestamp("2010-01-04"), pd.Timestamp("2014-12-31")


def dt(x):
    if pd.isna(x) or str(x).strip() in ("", "None", "nan"):
        return pd.NaT
    return pd.to_datetime(str(x).strip()[:10], errors="coerce")


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    cov["listing_date"] = cov.listing_date.map(dt)
    cov["delisting_date"] = cov.delisting_date.map(dt)
    cov = cov[cov.exchange.isin(["SH", "SZ"])].copy()
    basic0 = pd.read_csv(Q / "stock_basic.csv", dtype={"symbol": str, "ts_code": str})
    basic0["code"] = basic0.ts_code.str[:6]
    basic0["delist_date_b0"] = basic0.delist_date.map(dt)
    cov = cov.merge(basic0[["code", "delist_date_b0"]].rename(columns={"code": "symbol"}),
                    on="symbol", how="left")
    # coverage 的 delisting_date 对 D 股为空 -> 权威用 stock_basic 的 delist_date
    cov["delist_auth"] = cov.delisting_date.fillna(cov.delist_date_b0)
    elig = cov[(cov.listing_date <= E) &
               ((cov.delisting_date.isna()) | (cov.delisting_date >= S))].copy()
    n_before_exclude = len(elig)
    elig = elig[~elig.symbol.isin(EXCLUDE)].copy()
    print(f"A) 资格股票 {n_before_exclude} - 显式排除 {n_before_exclude - len(elig)} = {len(elig)}", flush=True)

    basic = pd.read_csv(Q / "stock_basic.csv", dtype={"symbol": str, "ts_code": str})
    basic["code"] = basic.ts_code.str[:6]
    basic["list_date_b"] = basic.list_date.map(dt)
    basic["delist_date_b"] = basic.delist_date.map(dt)
    basic_idx = basic.set_index("code")

    inst = pd.read_csv(Q / "instruments" / "all.txt", sep="\t", header=None,
                       names=["code", "start", "end"])
    inst["start_i"] = inst.start.map(dt)
    inst["end_i"] = inst.end.map(dt)
    inst["sym"] = inst.code.str.split(".").str[0]
    inst_idx = inst.set_index("sym")

    cal = [x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines() if x.strip()]
    rows = []
    for i, r in enumerate(elig.itertuples(index=False)):
        sym, ex = r.symbol, r.exchange
        ts = f"{sym}.{ex}"
        b = basic_idx.loc[sym] if sym in basic_idx.index else None
        it = inst_idx.loc[sym] if sym in inst_idx.index else None
        fp = Q / "features" / ts / "close.day.bin"
        has_feat = fp.exists()
        feat_start = feat_end = pd.NaT
        if has_feat:
            a = np.fromfile(fp, dtype="<f4")
            st = int(a[0]); n = len(a) - 1
            feat_start = dt(cal[st]) if st < len(cal) else pd.NaT
            feat_end = dt(cal[st + n - 1]) if st + n - 1 < len(cal) else pd.NaT
        turn_path = DP / f"{sym}.parquet"
        has_turn = turn_path.exists()
        n_turn = 0
        if has_turn:
            td = pd.read_parquet(turn_path, columns=["date", "turnover"])
            td["date"] = pd.to_datetime(td["date"])
            n_turn = int(td[(td.date >= S) & (td.date <= E)]["turnover"].notna().sum())

        # 退市日期一致性
        b_delist = b.delist_date_b if b is not None else pd.NaT
        inst_end = it.end_i if it is not None else pd.NaT
        if pd.isna(b_delist):
            delist_agree = "not_delisted"
        elif pd.isna(inst_end):
            delist_agree = "inst_end_missing"
        else:
            gap = abs((b_delist - inst_end).days)
            delist_agree = "within_7d" if gap <= 7 else ("within_30d" if gap <= 30 else "mismatch")
        list_gap = int(abs((r.listing_date - b.list_date_b).days)) if b is not None and pd.notna(b.list_date_b) else None

        hf_first = pd.NaT
        c0 = cov[cov.symbol == sym]
        if len(c0) and pd.notna(c0.iloc[0].first_timestamp):
            hf_first = pd.to_datetime(str(c0.iloc[0].first_timestamp)[:10])
        # 代码复用应与 PIT 区间起点比较（instruments start 已裁剪到 2010-01-04），
        # 而不是原始上市日（1991 等早于数据起点会造成大量假阳性）
        pit_start = it.start_i if it is not None else r.listing_date
        reuse_gap = (hf_first - pit_start).days if pd.notna(hf_first) and pd.notna(pit_start) else None

        rows.append({
            "symbol": sym, "exchange": ex, "status_a": r.universe_status,
            "hf_first": str(hf_first.date()) if pd.notna(hf_first) else "",
            "listing_vs_hf_first_gap_days": reuse_gap,
            "listing_a": str(r.listing_date.date()) if pd.notna(r.listing_date) else "",
            "delisting_a": str(r.delisting_date.date()) if pd.notna(r.delisting_date) else "",
            "delisting_auth": str(r.delist_auth.date()) if pd.notna(r.delist_auth) else "",
            "delisting_b": str(b_delist.date()) if pd.notna(b_delist) else "",
            "delist_agree": delist_agree, "list_gap_days_a_vs_b": list_gap,
            "in_basic": b is not None, "in_instruments": it is not None,
            "inst_start": str(it.start_i.date()) if it is not None and pd.notna(it.start_i) else "",
            "inst_end": str(it.end_i.date()) if it is not None and pd.notna(it.end_i) else "",
            "has_qlib_features": has_feat,
            "feat_start": str(feat_start.date()) if pd.notna(feat_start) else "",
            "feat_end": str(feat_end.date()) if pd.notna(feat_end) else "",
            "has_turnover_file": has_turn, "n_turnover_days_2010_2014": n_turn,
        })
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "universe_audit_by_stock.csv", index=False, encoding="utf-8-sig")

    D = df[df.status_a == "D"]
    summary = {
        "eligible_n": int(len(df)),
        "explicit_exclusion": {"n_before": n_before_exclude, "n_removed": n_before_exclude - len(df),
                               "list": EXCLUDE,
                               "authorized_by": "Shi 2026-12-06 明确批准"},
        "status": df.status_a.value_counts().to_dict(),
        "in_basic": int(df.in_basic.sum()),
        "in_instruments": int(df.in_instruments.sum()),
        "has_qlib_features": int(df.has_qlib_features.sum()),
        "has_turnover_file": int(df.has_turnover_file.sum()),
        "n_turnover_days_total": int(df.n_turnover_days_2010_2014.sum()),
        "stocks_with_zero_turnover_days": int((df.n_turnover_days_2010_2014 == 0).sum()),
        "delisted_n": int(len(D)),
        "delist_agreement_all": df.delist_agree.value_counts().to_dict(),
        "delist_agreement_D": D.delist_agree.value_counts().to_dict(),
        "list_gap_stats_a_vs_b": {
            "n_compared": int(df.list_gap_days_a_vs_b.notna().sum()),
            "exact": int((df.list_gap_days_a_vs_b == 0).sum()),
            "within_3d": int((df.list_gap_days_a_vs_b <= 3).sum()),
            "max": int(df.list_gap_days_a_vs_b.max()) if df.list_gap_days_a_vs_b.notna().any() else None,
        },
        "code_reuse_suspects": int((df.listing_vs_hf_first_gap_days.fillna(0) > 180).sum()),
        "n_missing_qlib_features": int((~df.has_qlib_features).sum()),
        "remaining_code_reuse_symbols": df.loc[df.listing_vs_hf_first_gap_days.fillna(0) > 180,
                                                 "symbol"].tolist(),
        "code_reuse_zero_turnover": bool((df.loc[
            df.listing_vs_hf_first_gap_days.fillna(0) > 180,
            "n_turnover_days_2010_2014"] == 0).all()),
        "gate": "PASS" if (
            df.has_qlib_features.sum() == len(df) and
            df.in_basic.sum() == len(df) and
            df.in_instruments.sum() == len(df) and
            (D.delist_agree.isin(["within_7d", "within_30d"])).sum() == len(D) and
            (df.loc[df.listing_vs_hf_first_gap_days.fillna(0) > 180,
                    "n_turnover_days_2010_2014"] == 0).all()
        ) else "FAIL",
        "gate_rule": "方案A（Shi 2026-12-06 批准）：代码复用疑点若窗口内 HF 成交额=0，"
                     "则被 B-R.1.1 既有流动性门槛 amt20>=2000万 自动排除，"
                     "视为不构成污染；不新增排除规则",
        "note": "gate=PASS 要求：全部有 qlib 日线/在 basic/在 instruments；D 股 basic 退市日期与 "
                "instruments end 相差<=30d；代码复用疑点窗口内成交额均为0（自动排除）",
    }
    (OUT / "result.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
