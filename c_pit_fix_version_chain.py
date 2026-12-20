"""P0：修复版本链 CSV（前导零 + 真实 art_code + 完整字段），并做一致性验证。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
p = OUT / "version_chain_2cases.csv"

# 从公告缓存取真实 art_code
def art_of(code: str, year: int, keyword: str, exclude_summary=False):
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    c = [x for x in lst
         if f"{year}年年度报告" in (x.get("title") or "")
         and keyword in (x.get("title") or "")
         and "英文" not in (x.get("title") or "")]
    if exclude_summary:
        c = [x for x in c if "摘要" not in (x.get("title") or "")]
    return c[0]["art_code"] if c else None

first_752 = art_of("000752", 2017, "摘要")
assert first_752 and first_752.endswith("581"), first_752

rows = [
    dict(stock_code="000752", fiscal_year=2017, version=1, effective_from="2018-04-26",
         value=9523725.85, source_art_code=first_752,
         source_type="annual_report_summary", change_reason="首次披露",
         previous_value=None, evidence="年报摘要归母9,523,725.85（已目视）"),
    dict(stock_code="000752", fiscal_year=2017, version=2, effective_from="2019-04-30",
         value=9523725.85, source_art_code="AN201904291324501177",
         source_type="accounting_error_correction", change_reason="仅调整其他应收款/应付款各28,722,418.50，不影响净利润",
         previous_value=9523725.85, evidence="公告正文表格"),
    dict(stock_code="000752", fiscal_year=2017, version=3, effective_from="2020-04-29",
         value=9523725.85, source_art_code="AN202004281378933032",
         source_type="accounting_error_correction", change_reason="调整2018预计负债/营业外支出，不涉及2017",
         previous_value=9523725.85, evidence="公告正文"),
    dict(stock_code="000752", fiscal_year=2017, version=4, effective_from="2024-04-27",
         value=9523725.85, source_art_code="AN202404271631462805",
         source_type="accounting_error_correction", change_reason="追溯范围2018-2022，不含2017",
         previous_value=9523725.85, evidence="公告正文"),
    dict(stock_code="000752", fiscal_year=2017, version=5, effective_from="2025-04-25",
         value=7678104.92, source_art_code="AN202504251661834478",
         source_type="accounting_error_correction", change_reason="追述调整2017归母-1,845,620.93",
         previous_value=9523725.85, evidence="公告正文：9,523,725.85-1,845,620.93=7,678,104.92"),
    dict(stock_code="600753", fiscal_year=2023, version=1, effective_from="2024-04-27",
         value=-51495343.33, source_art_code="AN202406111635972464",
         source_type="annual_report", change_reason="首次披露",
         previous_value=None, evidence="2023年报合并利润表p61（已目视）"),
    dict(stock_code="600753", fiscal_year=2023, version=2, effective_from="2026-04-11",
         value=-51359348.50, source_art_code="AN202604101821128539",
         source_type="accounting_error_correction", change_reason="追溯重述2021-2024，2023归母+135,994.83",
         previous_value=-51495343.33, evidence="更正公告正文表格"),
    dict(stock_code="600753", fiscal_year=2023, version=3, effective_from="2026-06-11",
         value=-51359348.50, source_art_code="AN202606101823426285",
         source_type="restated_statements", change_reason="更正后财务报表确认，数值未再变",
         previous_value=-51359348.50, evidence="112页权益变动表"),
    dict(stock_code="600753", fiscal_year=2023, version=4, effective_from="2026-09-12",
         value=-51359348.50, source_art_code="AN202609111829276259",
         source_type="accounting_error_correction", change_reason="仅更正2018年，不涉及2023",
         previous_value=-51359348.50, evidence="公告+更正后报表 AN202609111829276260"),
]
df = pd.DataFrame(rows)
df["stock_code"] = df["stock_code"].astype(str).str.zfill(6)
df.to_csv(p, index=False, encoding="utf-8-sig")

# ---- 验证 ----
v = pd.read_csv(p, dtype={"stock_code": "string"})
assert len(v) == 9, len(v)
assert set(v.stock_code) == {"000752", "600753"}, set(v.stock_code)
assert all(v.stock_code.str.match(r"^\d{6}$")), v.stock_code.tolist()
assert "xxx" not in " ".join(v.source_art_code.astype(str)), "仍有占位符"

known = {}
for code in ("000752", "600753"):
    known[code] = {x["art_code"] for x in json.loads(
        (CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))}
for r in v.itertuples(index=False):
    assert r.source_art_code in known[r.stock_code], (r.stock_code, r.source_art_code)

for code, g in v.groupby("stock_code"):
    g = g.sort_values("version")
    assert list(g.version) == list(range(1, len(g) + 1)), (code, g.version.tolist())
    assert list(g.effective_from) == sorted(g.effective_from.tolist()), code
    for _, row in g.iterrows():
        if pd.notna(row.previous_value) and row.value != row.previous_value:
            assert row.change_reason and row.evidence, (code, row.version)

b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv",
                dtype={"stock_code": "string"})
for code, year in (("000752", 2017), ("600753", 2023)):
    m = b[(b.stock_code == code) & (b.fiscal_year == year)]
    assert len(m) == 1 and m.version_chain_ref.iloc[0] == "output/c_pit/version_chain_2cases.csv"
    assert m.dim_f10_relation.iloc[0] == "restatement_confirmed"

print("验证全通过：9 条版本记录 / 2 只股票 / art_code 全部存在于公告缓存 / "
      "基线关联正确 / 日期递增 / 数值变化均有证据")
print(v[["stock_code", "fiscal_year", "version", "effective_from", "value", "source_art_code"]]
      .to_string(index=False))
