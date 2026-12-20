"""写 D4 最终证据表（12 条）并更新 pit_rule_eval_36.csv。"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

# 10 条 D4 修复 + 2 条缺 PDF 的补查
rows = [
    ("002663", 2019, "AN202006141384860357", -1045864800.00, -1045864800.00, 28, "叙述 -104,586.48万元（精确）", "PASS"),
    ("603369", 2021, "AN202204151559439444", 2029127929.45, 2029127929.45, 5, "主要会计数据表", "PASS"),
    ("603369", 2023, "AN202404291631608134", 3136042999.78, 3136042999.78, 5, "主要会计数据表", "PASS"),
    ("600678", 2019, "AN202004171378155251", 39302096.56, 39302096.56, 5, "主要会计数据表", "PASS"),
    ("600750", 2023, "AN202403221627622547", 708291520.66, 708291520.66, 52, "合并利润表", "PASS"),
    ("600579", 2019, "AN202004231378504689", -158420225.40, -158420225.40, 33, "主要会计数据", "PASS"),
    ("600579", 2023, "AN202404261631442592", -2768281552.97, -2768281552.97, 85, "合并利润表 归母行", "PASS"),
    ("000695", 2023, "AN202403201627320526", -18109027.64, -18109027.64, 75, "合并利润表 归母行（来源已纠正）", "PASS"),
    ("600338", 2025, "AN202604221821461909", 512033436.59, 512033436.59, 6, "主要会计数据表", "PASS"),
    ("600753", 2023, "AN202406111635972464", -51495343.33, -51495343.33, 2, "年报 p2/p11/p13", "PASS"),
    ("601699", 2023, "AN202404181630576051", 7921598466.91, 7921598466.91, 153, "权益变动表 归母行", "PASS"),
    ("002200", 2020, "AN202104291488483350", -94341334.72, -94341334.72, 6, "主要会计数据表 年度列", "PASS"),
]
df = pd.DataFrame(rows, columns=["stock_code", "fiscal_year", "first_art", "chain_value",
                                 "original_exact_value", "page", "evidence_kind", "D4_verdict"])
df["stock_code"] = df.stock_code.str.zfill(6)
df["pdf_sha256"] = [hashlib.sha256((PDF / f"{a}.pdf").read_bytes()).hexdigest()
                    if (PDF / f"{a}.pdf").exists() else "" for a in df.first_art]
df.to_csv(OUT / "d4_recheck_12.csv", index=False, encoding="utf-8-sig")

e = pd.read_csv(OUT / "pit_rule_eval_36.csv", dtype={"stock_code": str})
for r in df.itertuples(index=False):
    m = (e.stock_code == r.stock_code) & (e.fiscal_year == r.fiscal_year)
    if m.any():
        e.loc[m, "D4"] = True
        e.loc[m, "C2"] = True
        e.loc[m, "d4_check"] = f"p{r.page} {r.evidence_kind}"
        e.loc[m, "reason"] = "missing:C1"
        e.loc[m, "verdict"] = "PIT_PENDING"
e.to_csv(OUT / "pit_rule_eval_36.csv", index=False, encoding="utf-8-sig")
print("D4 True:", int(e.D4.sum()), "/", len(e))
print("verdict:", e.verdict.value_counts().to_dict())
print("D4 未过:", e[~e.D4][["stock_code", "fiscal_year", "d4_check"]].to_string(index=False))
