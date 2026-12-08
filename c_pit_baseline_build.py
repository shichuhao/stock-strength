"""C_DIRECTION_DATA_AVAILABILITY_BASELINE 构建脚本。

三层：
  L1 原始记录（193）——解析值、来源页、解析路径、原文文档号
  L2 证据核验（55）——原文核验 / F10 交叉 / 状态变化
  L3 研究可用（142 候选）——资格判定 + PIT 判定

五个维度互不替代：数值证据 / F10关系 / 披露时间 / 表格来源 / 研究资格。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
CACHE = OUT / "cache"

led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
v12 = pd.read_csv(OUT / "v12_ledger.csv", dtype={"stock": str})[
    ["stock", "year", "v12_value", "v12_page", "v12_reason"]]
led = led.merge(v12, on=["stock", "year"], how="left")
ev = pd.read_csv(OUT / "c_pit_evidence_status_55.csv", dtype={"stock": str})
f10 = pd.read_csv(OUT / "f10_crosscheck_55.csv", dtype={"stock": str})


def art_code_for(stock: str, year: int, source: str) -> str:
    f = CACHE / f"ann_{stock}.json"
    if not f.exists():
        return ""
    lst = json.loads(f.read_text(encoding="utf-8"))
    cand = [x for x in lst
            if f"{year}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")]
    if source == "full_ann":
        cand = [x for x in cand if "摘要" not in (x.get("title") or "")] or cand
    else:
        cand = [x for x in cand if "摘要" in (x.get("title") or "")] or cand
    return cand[0]["art_code"] if cand else ""


def table_source(path_hint: str) -> str:
    if path_hint == "narrative":
        return "narrative"
    if path_hint in ("recovered_full", "year_ordinal", "full_year_col"):
        return "consolidated_income_statement"
    if path_hint in ("recovered_narrative", "full_narrative"):
        return "narrative"
    if path_hint == "unresolved":
        return "unknown"
    return "summary_table"


ev_map = {(r.stock, int(r.year)): r for r in ev.itertuples(index=False)}
f10_map = {(r.stock, int(r.year)): r for r in f10.itertuples(index=False)}

rows = []
for r in led.itertuples(index=False):
    code, yr = r.stock, int(r.year)
    path = str(r.v12_reason) if pd.notna(r.v12_reason) else "unresolved"
    value = float(r.v12_value) if pd.notna(r.v12_value) else None
    ac = art_code_for(code, yr, r.source if isinstance(r.source, str) else "summary")

    e = ev_map.get((code, yr))
    f = f10_map.get((code, yr))

    # 维度1 数值证据
    if e is not None:
        if e.status == "unresolved_narrative_conflict":
            val_ev = "unresolved"
        elif e.status.startswith("verified"):
            val_ev = ("verified_original" if "原文" in e.status else "cross_checked")
        else:
            val_ev = "none"
    else:
        val_ev = "none" if value is not None else "none"

    # 维度2 F10 关系
    if f is None:
        f10_rel = "not_checked" if value is not None else "not_applicable"
    else:
        f10_rel = {"A": "match", "C": "restatement_suspected",
                   "F": "unavailable"}.get(f.cls, "conflict")

    # 维度3 披露时间（保守：仅有公告日期，未证首次披露）
    disc = "notice_date_only" if ac else "unknown"

    # 维度4 表格来源
    tsrc = table_source(path)

    # 维度5 研究资格
    if value is None:
        elig = "excluded"
    elif val_ev == "unresolved":
        elig = "excluded"
    elif e is not None and e.status == "verified_原文_疑似重述":
        elig = "conditional"
    elif e is not None and e.status == "verified_原文_无F10":
        elig = "conditional"
    elif e is not None and e.status.startswith("verified"):
        elig = "eligible"
    else:
        elig = "conditional"      # 候选但未做证据核验

    final_value = float(e.final_value) if (e is not None and pd.notna(e.final_value)) else value

    rows.append({
        "key": f"{code}_{yr}_annual_{ac or 'NA'}",
        "stock_code": code, "fiscal_year": yr, "report_type": "annual",
        "source_document": ac,
        "L1_parse_value": value, "L1_parse_path": path,
        "L1_source_page": r.source_page if pd.notna(r.source_page) else None,
        "L2_in_audit55": e is not None,
        "L2_status": e.status if e is not None else "",
        "L2_evidence": e.evidence if e is not None else "",
        "L3_final_value": final_value,
        "dim_value_evidence": val_ev,
        "dim_f10_relation": f10_rel,
        "dim_disclosure_time": disc,
        "dim_table_source": tsrc,
        "dim_eligibility": elig,
        "pit_eligible": False,          # 未证首次披露版本，一律不通过 PIT
        "pit_note": "仅知公告日，未核无后续更正版本",
    })

base = pd.DataFrame(rows)
base.to_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv",
            index=False, encoding="utf-8-sig")

# ---- 一致性审计 ----
checks = {}
checks["total_rows"] = len(base)
checks["unique_keys"] = base.key.is_unique
checks["with_value"] = int(base.L1_parse_value.notna().sum())
checks["audit55_mapped"] = int(base.L2_in_audit55.sum())
checks["audit55_all_traceable"] = bool(base.L2_in_audit55.sum() == len(ev))
c750 = base[(base.stock_code == "600750") & (base.fiscal_year == 2023)]
c753 = base[(base.stock_code == "600753") & (base.fiscal_year == 2023)]
checks["600750_uses_original"] = bool(
    len(c750) == 1 and abs(c750.L3_final_value.iloc[0] - 708291520.66) < 1)
checks["600753_uses_original"] = bool(
    len(c753) == 1 and abs(c753.L3_final_value.iloc[0] + 51495343.33) < 1)
k632 = base[(base.stock_code == "000632") & (base.fiscal_year == 2011)]
checks["000632_unresolved_not_verified"] = bool(
    len(k632) == 1 and k632.dim_value_evidence.iloc[0] == "unresolved"
    and k632.dim_eligibility.iloc[0] == "excluded")
checks["no_zero_filled"] = bool(not (base.L1_parse_value == 0).any())
checks["restatement_not_eligible"] = bool(
    (base[base.dim_f10_relation == "restatement_suspected"].dim_eligibility != "eligible").all())
checks["delisted_single_source_conditional"] = int(
    ((base.dim_f10_relation == "unavailable") & base.L1_parse_value.notna()).sum())
checks["eligibility_counts"] = base.dim_eligibility.value_counts().to_dict()
checks["value_evidence_counts"] = base.dim_value_evidence.value_counts().to_dict()
checks["f10_relation_counts"] = base.dim_f10_relation.value_counts().to_dict()
checks["pit_eligible_count"] = int(base.pit_eligible.sum())

(OUT / "baseline_audit.json").write_text(
    json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(checks, ensure_ascii=False, indent=2))
