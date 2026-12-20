"""写入两条已确认重述记录的完整版本链。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")

rows = [
    # 000752 2017
    {"stock_code": "000752", "fiscal_year": 2017, "version": 1,
     "effective_from": "2018-04-26", "value": 9523725.85,
     "status": "first_disclosure",
     "source": "2017年报摘要 主要会计数据表（已目视）",
     "evidence": "AN201804261635972xxx（摘要 art_code 见缓存）"},
    {"stock_code": "000752", "fiscal_year": 2017, "version": 2,
     "effective_from": "2019-04-30", "value": 9523725.85,
     "status": "no_change_balance_sheet_only",
     "source": "前期重大会计差错更正公告 AN201904291324501177",
     "evidence": "仅调整2017其他应收款/其他应付款各28,722,418.50，不影响净利润"},
    {"stock_code": "000752", "fiscal_year": 2017, "version": 3,
     "effective_from": "2020-04-29", "value": 9523725.85,
     "status": "no_change_2018_only",
     "source": "前期重大会计差错更正公告 AN202004281378933032",
     "evidence": "调整2018预计负债/营业外支出，不涉及2017净利润"},
    {"stock_code": "000752", "fiscal_year": 2017, "version": 4,
     "effective_from": "2024-04-27", "value": 9523725.85,
     "status": "no_change_out_of_scope",
     "source": "前期会计差错更正公告 AN202404271631462805",
     "evidence": "追溯范围2018-2022，不含2017"},
    {"stock_code": "000752", "fiscal_year": 2017, "version": 5,
     "effective_from": "2025-04-25", "value": 7678104.92,
     "status": "restated_final",
     "source": "前期会计差错更正公告 AN202504251661834478",
     "evidence": "2017归母 9,523,725.85 -1,845,620.93 = 7,678,104.92"},
    # 600753 2023
    {"stock_code": "600753", "fiscal_year": 2023, "version": 1,
     "effective_from": "2024-04-27", "value": -51495343.33,
     "status": "first_disclosure",
     "source": "2023年报合并利润表 p61（已目视）",
     "evidence": "AN202406111635972464.pdf p61"},
    {"stock_code": "600753", "fiscal_year": 2023, "version": 2,
     "effective_from": "2026-04-11", "value": -51359348.50,
     "status": "restated",
     "source": "前期会计差错更正及追溯调整公告 AN202604101821128539",
     "evidence": "2023归母 -51,495,343.33 +135,994.83 = -51,359,348.50"},
    {"stock_code": "600753", "fiscal_year": 2023, "version": 3,
     "effective_from": "2026-06-11", "value": -51359348.50,
     "status": "restated_statements_confirm",
     "source": "更正后财务报表和附注 AN202606101823426285 (112页)",
     "evidence": "权益变动表：本年归母 -51,359,348.50 / 14,362,901.81"},
    {"stock_code": "600753", "fiscal_year": 2023, "version": 4,
     "effective_from": "2026-09-12", "value": -51359348.50,
     "status": "no_change_2018_only",
     "source": "更正公告 AN202609111829276259 + 更正后报表 AN202609111829276260",
     "evidence": "全文仅更正2018年（虚增收入14.88亿），不涉及2023；此前 uncertain 已解除"},
]
df = pd.DataFrame(rows)
df.to_csv(OUT / "version_chain_2cases.csv", index=False, encoding="utf-8-sig")

# 基线加引用列
b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
b["version_chain_ref"] = ""
for i, r in enumerate(b.itertuples(index=False)):
    if (r.stock_code, int(r.fiscal_year)) in (("000752", 2017), ("600753", 2023)):
        b.at[i, "version_chain_ref"] = "output/c_pit/version_chain_2cases.csv"
b.to_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", index=False, encoding="utf-8-sig")
print(df.to_string(index=False))
