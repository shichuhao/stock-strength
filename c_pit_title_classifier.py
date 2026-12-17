"""PIT 公告标题分类器：两路径 + 三阶段，输出人工复核清单。

路径 A：目标年度年报的更正/修订/补充/重新披露
路径 B：会计差错更正（标题不含年度也要入围，正文再判断是否影响目标年度）
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
CACHE = OUT / "cache"

KW_A = ("更正", "修订", "补充", "重新披露", "更正后")
KW_B = ("会计差错", "前期差错", "差错更正", "追溯调整")
IRRELEVANT = ("财务顾问", "独立财务顾问", "股权激励", "激励计划", "限制性股票",
              "问询函", "回复", "说明会", "业绩说明", "关于召开", "章程",
              "制度", "议事规则", "募集资金", "审计报告", "会计事务所",
              "内部控制", "计提", "仲裁", "诉讼", "关联交易", "管理制度", "专项说明",
              "专项鉴证", "专项审核")

YEAR_ANY = re.compile(r"(20\d{2})\s*年")


def classify(title: str, target_year: int) -> dict:
    t = (title or "").replace(" ", "")
    years = {int(x) for x in YEAR_ANY.findall(t)}
    half = "半年度" in t or "中期" in t
    ann = ("年度报告" in t) or ("年报" in t and "半年报" not in t)
    yr_match = target_year in years and ann and not half

    # 文件类型先排除（顾问报告/制度/专项说明等）
    if any(k in t for k in IRRELEVANT):
        return {"stage": "3_irrelevant", "label": "excluded_irrelevant",
                "yr_match": yr_match, "half": half, "note": "非年报文件类型"}

    # 路径 B：会计差错更正（标题不一定带年份）
    if any(k in t for k in KW_B):
        return {"stage": "B_accounting_error", "label": "relevant_candidate_B",
                "yr_match": yr_match, "half": half,
                "note": "会计差错类，需正文确认是否涉及目标年度"}

    if half:
        return {"stage": "1_year_match", "label": "excluded_half_year",
                "yr_match": yr_match, "half": half, "note": "半年度/中期"}

    if ann and years and target_year not in years:
        return {"stage": "1_year_match", "label": "excluded_other_year",
                "yr_match": False, "half": half,
                "note": f"年报属年份{sorted(years)}≠{target_year}"}

    if ann and yr_match and any(k in t for k in KW_A):
        return {"stage": "2_type", "label": "relevant_candidate_A",
                "yr_match": True, "half": half, "note": "目标年度年报更正/修订"}

    if ann and yr_match:
        return {"stage": "2_type", "label": "excluded_no_change_kw",
                "yr_match": True, "half": half, "note": "年报公告但无更正/修订词"}

    return {"stage": "0_unmatched", "label": "excluded_unmatched",
            "yr_match": yr_match, "half": half, "note": "不属更正类"}


def scan(code: str, yr: int, rough_kw=True):
    """返回 candidate 列表（粗召回 → 分类）。"""
    f = CACHE / f"ann_{code}.json"
    if not f.exists():
        return []
    lst = json.loads(f.read_text(encoding="utf-8"))
    ann = [x for x in lst
           if f"{yr}年年度报告" in (x.get("title") or "")
           and "摘要" not in (x.get("title") or "")
           and "英文" not in (x.get("title") or "")]
    if not ann:
        return [{"stock": code, "year": yr, "title": "", "label": "original_report_unmatched"}]
    d0 = sorted(ann, key=lambda x: x["notice_date"])[0]["notice_date"][:10]
    out = []
    for x in lst:
        t = x.get("title") or ""
        if x["notice_date"][:10] <= d0:
            continue
        if not (any(k in t for k in KW_A + KW_B) or any(k in t for k in IRRELEVANT)):
            continue
        r = classify(t, yr)
        r.update(stock=code, year=yr, notice_date=x["notice_date"][:10], title=t)
        out.append(r)
    return out


# ---- 回归：10 条已核验样本 ----
s10 = pd.read_csv(OUT / "pit_probe_sample10.csv", dtype={"stock_code": str})
rows10 = []
for r in s10.itertuples(index=False):
    rows10 += scan(r.stock_code, int(r.fiscal_year))
df10 = pd.DataFrame(rows10)
df10.to_csv(OUT / "pit_cls_regression10.csv", index=False, encoding="utf-8-sig")

# 5 条已知误报应从 relevant 中排除
KNOWN_FP = ["2013年半年度报告更正", "2021年年度报告(更正后)", "中信建投证券",
            "上海荣正", "2022年年度报告全文(修订稿)"]
fp_ok = {}
for k in KNOWN_FP:
    sub = df10[df10.title.str.contains(re.escape(k), na=False)]
    if sub.empty:
        fp_ok[k] = "NOT_FOUND"
    else:
        fp_ok[k] = bool((~sub.label.str.startswith("relevant")).all())

print("10 条回归：")
print(df10.label.value_counts().to_string())
print("\n已知 5 误报排除:", fp_ok)
print("\n仍为 relevant_candidate 的:", int(df10.label.str.startswith("relevant").sum()))
print(df10[df10.label.str.startswith("relevant")][["stock", "year", "title", "label"]].to_string(index=False))

# ---- 37 条 eligible ----
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
el = base[base.dim_eligibility == "eligible"]
rows = []
for r in el.itertuples(index=False):
    rows += scan(r.stock_code, int(r.fiscal_year))
df37 = pd.DataFrame(rows)
df37.to_csv(OUT / "pit_cls_eligible37.csv", index=False, encoding="utf-8-sig")
print("\n37 条 eligible：公告条数", len(df37))
print(df37.label.value_counts().to_string())
rev = df37[df37.label.str.startswith("relevant") | df37.label.eq("original_report_unmatched")]
rev.to_csv(OUT / "pit_cls_eligible37_review.csv", index=False, encoding="utf-8-sig")
print("\n人工复核清单条数:", len(rev))
if len(rev):
    print(rev[["stock", "year", "notice_date", "title", "label"]].head(20).to_string(index=False))
