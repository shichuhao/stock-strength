"""证据分级台账：55 条最终状态（不覆盖任何历史值）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
df = pd.read_csv(OUT / "f10_crosscheck_55.csv", dtype={"stock": str})

# 原文核验结论（用户指定处理）
MANUAL = {
    ("600750", 2023): {"status": "verified_原文修正", "final_value": 708291520.66,
                       "evidence": "600750 2023 年报合并利润表 p88：归母 708,291,520.66；"
                                   "少数股东 58,372,126.24；净利润 766,663,646.90",
                       "f10_note": "F10 718,666,447.99 与原文不符"},
    ("600753", 2023): {"status": "verified_原文一致", "final_value": -51495343.33,
                       "evidence": "600753 2023 年报合并利润表 p61：归母 −51,495,343.33",
                       "f10_note": "F10 −51,359,348.50 与原文不符"},
    ("000632", 2011): {"status": "unresolved_narrative_conflict", "final_value": None,
                       "evidence": "董事会报告叙述 1137.93 万（11,379,300）vs F10 10,345,208.77；"
                                   "当年摘要无表格，无法定性",
                       "f10_note": "不判为正确"},
}

rows = []
for r in df.itertuples(index=False):
    k = (r.stock, int(r.year))
    m = MANUAL.get(k)
    if m:
        status, final, ev, fn = (m["status"], m["final_value"], m["evidence"], m["f10_note"])
    elif r.cls == "A":
        status, final, ev, fn = "verified_F10一致", r.orig_value, "", "A类一致"
    elif r.cls == "C":
        status, final, ev, fn = ("verified_原文_疑似重述", r.orig_value,
                                 "原文表格值已目视确认", "F10 为重述值，不可作 PIT")
    elif r.cls == "F":
        status, final, ev, fn = ("verified_原文_无F10", r.orig_value,
                                 "自建原文解析", "东财 F10 不支持退市股")
    else:
        status, final, ev, fn = ("pending", r.orig_value, "", r.why)
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "orig_value": r.orig_value, "final_value": final,
                 "f10_value": r.f10_parent_np, "cls": r.cls,
                 "status": status, "evidence": ev, "f10_note": fn})

out = pd.DataFrame(rows)
out.to_csv(OUT / "c_pit_evidence_status_55.csv", index=False, encoding="utf-8-sig")

counts = out.status.value_counts().to_dict()
verified = int(out.status.str.startswith("verified").sum())
summary = {
    "total": len(out),
    "status_counts": counts,
    "verified": verified,
    "unresolved": int((out.status == "unresolved_narrative_conflict").sum()),
    "pending": int((out.status == "pending").sum()),
    "note": "A 类=与F10一致；C 类=原文已确认但与F10不同(疑似重述)；F 类=退市股无F10；"
            "600750/600753 经原文合并利润表核验后归入 verified；000632 保留未决",
}
(OUT / "c_pit_evidence_status_55.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
print("\n状态明细：")
print(out[["stock", "year", "final_value", "cls", "status"]].to_string(index=False))
