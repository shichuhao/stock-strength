"""PIT 规则 v1 严格评估：D4 需数字出现在归母行邻近；C1 需全量公告正文覆盖标记。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
PDF = OUT / "pdf"
LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")


def ann_map(code):
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    return {x["art_code"]: x for x in lst}


def strict_value_check(art: str, value: float) -> tuple[bool, str]:
    """数字必须出现在归母标签行或紧邻 ±2 行内。"""
    p = PDF / f"{art}.pdf"
    if not p.exists():
        return False, "pdf_missing"
    targets = {f"{value:,.2f}", f"{value:.2f}", f"{abs(value):,.2f}", f"{abs(value):.2f}"}
    try:
        with pdfplumber.open(p) as doc:
            for pi, pg in enumerate(doc.pages[:60]):
                lines = (pg.extract_text() or "").split("\n")
                for i, ln in enumerate(lines):
                    if any(lb in ln for lb in LABELS):
                        window = " ".join(lines[max(0, i - 1): i + 2])
                        if any(t in window for t in targets):
                            return True, f"p{pi+1}:label_window"
        return False, "not_in_label_window"
    except Exception as e:
        return False, f"err:{str(e)[:30]}"


base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
ch = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
ch2 = pd.read_csv(OUT / "version_chain_2cases.csv", dtype={"stock_code": str})

rows = []
el = base[base.dim_eligibility == "eligible"]
for r in el.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    g = ch[(ch.stock_code == code) & (ch.fiscal_year == yr)].sort_values("version")
    first = g.iloc[0]
    am = ann_map(code)
    rec = am.get(first.source_art_code)
    d1 = bool(rec is not None and "已取消" not in (rec.get("title") or "")
              and "作废" not in (rec.get("title") or ""))
    d2 = bool(rec is not None and str(first.effective_from)[:10] == rec["notice_date"][:10])
    d3 = bool(len(g) >= 1 and g.record_status.iloc[0] != "unresolved")
    d4, why = strict_value_check(first.source_art_code, float(first.value))
    c1 = False   # 未做「目标年度之后全部公告正文」全量审计（只做了标题分类器+候选正文）
    c2 = d4
    if not d1 or rec is None:
        verdict, reason = "PIT_FAIL", "first_disclosure_invalid"
    elif not (d1 and d2 and d3 and d4 and c1 and c2):
        verdict = "PIT_PENDING"
        miss = [k for k, v in dict(D1=d1, D2=d2, D3=d3, D4=d4, C1=c1, C2=c2).items() if not v]
        reason = "missing:" + ",".join(miss)
    else:
        verdict, reason = "PIT_PASS", "all_ok"
    rows.append(dict(stock_code=code, fiscal_year=yr, versions=len(g),
                     D1=d1, D2=d2, D3=d3, D4=d4, C1=c1, C2=c2,
                     verdict=verdict, reason=reason, d4_check=why))

# 反例：两条 confirmed（其 C1 同样为 False：未做全量公告正文审计）
for code, yr in (("000752", 2017), ("600753", 2023)):
    g = ch2[(ch2.stock_code == code) & (ch2.fiscal_year == yr)].sort_values("version")
    first = g.iloc[0]
    am = ann_map(code)
    rec = am.get(first.source_art_code)
    d1 = bool(rec is not None and "已取消" not in (rec.get("title") or ""))
    d2 = bool(rec is not None and str(first.effective_from)[:10] == rec["notice_date"][:10])
    d4, why = strict_value_check(first.source_art_code, float(first.value))
    rows.append(dict(stock_code=code, fiscal_year=yr, versions=len(g),
                     D1=d1, D2=d2, D3=True, D4=d4, C1=False, C2=d4,
                     verdict="PIT_PENDING",
                     reason="missing:C1（未做全量公告正文审计）", d4_check=why))

df = pd.DataFrame(rows)
df["stock_code"] = df.stock_code.astype(str).str.zfill(6)
df.to_csv(OUT / "pit_rule_eval_36.csv", index=False, encoding="utf-8-sig")
print(df.verdict.value_counts().to_dict())
print(df.drop_duplicates("verdict")[["verdict", "reason"]].to_string(index=False))
print("\n维度分布:")
for c in ("D1", "D2", "D3", "D4", "C1", "C2"):
    print(f"  {c}: True={int(df[c].sum())}/{len(df)}")
print("\nD4 False 记录:")
print(df[~df.D4][["stock_code", "fiscal_year", "d4_check", "verdict"]].to_string(index=False))
