"""生成 6 条试点最终版本链（每条当前只有版本1，因更正均不影响目标年度）。"""
from __future__ import annotations

import json

from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
pilot = pd.read_csv(OUT / "p1_pilot6.csv", dtype={"stock_code": str})
draft = pd.read_csv(OUT / "p1_pilot6_chain_draft.csv", dtype={"stock_code": str})
first_art = {r.stock_code + "_" + str(r.fiscal_year): r.art_code
             for r in draft.itertuples(index=False) if r.role == "first_disclosure"}
# 000752 首次披露 art_code（复用版本链）
first_art["000752_2012"] = None

rows = []
for r in pilot.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    n_corr = int(r.n_cand) if pd.notna(r.n_cand) else 0
    rows.append({
        "stock_code": code, "fiscal_year": yr, "version": 1,
        "effective_from": None, "value": float(r.L3_final_value),
        "source_art_code": first_art.get(f"{code}_{yr}", ""),
        "source_type": "annual_report",
        "change_reason": "首次披露",
        "previous_value": None,
        "corrections_reviewed": n_corr,
        "status": "no_restatement_found",
        "evidence": "公告检索+原文复核：相关更正均不涉及目标年度归母净利润",
    })
df = pd.DataFrame(rows)
df["stock_code"] = df.stock_code.astype(str).str.zfill(6)
df.to_csv(OUT / "version_chain_pilot6.csv", index=False, encoding="utf-8-sig")

# 首次披露日期从公告缓存补
cache_dates = {}
for code in df.stock_code:
    lst = json.loads((OUT / f"cache/ann_{code}.json").read_text(encoding="utf-8")) \
        if (OUT / f"cache/ann_{code}.json").exists() else []
    cache_dates[code] = lst
for i, r in enumerate(df.itertuples(index=False)):
    lst = cache_dates[r.stock_code]
    art = r.source_art_code
    if art:
        rec = [x for x in lst if x["art_code"] == art]
        if rec:
            df.at[i, "effective_from"] = rec[0]["notice_date"][:10]
    if pd.isna(df.at[i, "effective_from"]):
        rec = [x for x in lst
               if f"{r.fiscal_year}年年度报告" in (x.get("title") or "")
               and "摘要" not in (x.get("title") or "")
               and "半年度" not in (x.get("title") or "")]
        if rec:
            df.at[i, "effective_from"] = min(x["notice_date"][:10] for x in rec)
            df.at[i, "source_art_code"] = sorted(rec, key=lambda x: x["notice_date"])[0]["art_code"]
df.to_csv(OUT / "version_chain_pilot6.csv", index=False, encoding="utf-8-sig")

import json
print(df.to_string(index=False))
