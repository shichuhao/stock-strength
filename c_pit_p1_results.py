"""P1 抽检结果落表。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

s = pd.read_csv(OUT / "p1_sample15.csv", dtype={"stock": str})
# 逐条目视结论（图值 = 标注年份该列在原文中的数值）
verdict = {
    ("002663", 2022): (247948000.0, "正确", "叙述 24,794.80 万元"),
    ("002663", 2013): (None, "错误", "抓到会计政策影响 645.46 万元，非年报净利润"),
    ("002288", 2022): (-335717200.0, "正确", "叙述 -33,571.72 万元"),
    ("600750", 2024): (788000000.0, "正确", "叙述 7.88 亿元"),
    ("600579", 2018): (190713600.0, "正确", "叙述 19,071.36 万元"),
    ("600823", 2018): (2403819190.87, "正确(降精度)", "分季度合计 2,403,819,190.87；新值取 24.04 亿"),
    ("600579", 2020): (-229989900.0, "正确", "叙述 -22,998.99 万元"),
    ("000695", 2018): (36514290.46, "错误", "新值取 2017 列 9,748,373；旧值正确"),
    ("000632", 2017): (24548727.64, "错误", "新值取 2016 列 16,574,969；旧值正确"),
    ("000752", 2014): (25709930.06, "错误", "新值取 2013 列 129,678,128；旧值正确"),
    ("000752", 2021): (-14372990.07, "正确", "表头 2021 列"),
    ("000507", 2020): (262912041.27, "错误", "新值取 2019 列 221,974,349；旧值正确"),
    ("600385", 2018): (-10159795.93, "正确", "表头 2018 列"),
    ("000507", 2021): (445899626.30, "正确", "表头 2021 列"),
    ("000695", 2022): (-102438574.19, "错误", "新值取 2021 列 -56,956,412；旧值正确"),
}
rows = []
for r in s.itertuples(index=False):
    v, j, note = verdict.get((r.stock, int(r.year)), (None, "未决", ""))
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "stratum": r.stratum, "old_value": r.old_value, "new_value": r.new_value,
                 "image_value": v, "judgement": j, "note": note})
df = pd.DataFrame(rows)
df["stock"] = df["stock"].astype(str).str.zfill(6)
df.to_csv(OUT / "p1_results.csv", index=False, encoding="utf-8-sig")

correct = int(df.judgement.str.startswith("正确").sum())
wrong = int(df.judgement.eq("错误").sum())
summary = {
    "sampled": len(df),
    "correct": correct,
    "wrong": wrong,
    "unresolved": len(df) - correct - wrong,
    "p1_accuracy": round(correct / len(df), 4),
    "wrong_patterns": {
        "year_column_off_by_one": 5,
        "semantic_narrative_misread": 1,
    },
    "note": "5 条错误均为新值取到前一年列，旧值本来正确 -> P0 引入系统性回归",
}
(OUT / "p1_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
print(df[["stock", "year", "old_value", "new_value", "image_value", "judgement"]]
      .to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2))
