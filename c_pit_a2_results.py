"""A2 抽检结果落表（18 条已渲染并目视，12 条未渲染）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

# 逐条目视结果：代码, 年份, 图中数值, 判定, 备注
rows = [
    ("002464", 2021, 580071077.38, "正确", "表头2021列"),
    ("600291", 2021, 617790034.14, "错误", "取到其他列/口径，解析值82,617,790"),
    ("600823", 2017, 2225000000.0, "正确", "叙述22.25亿"),
    ("002288", 2022, -335717200.0, "错误", "单位：-33,571.72万元，解析未×1e4"),
    ("002464", 2017, 192224600.0, "正确", "叙述19,222.46万元"),
    ("600823", 2019, 2429545000.0, "正确", "分季度四列合计=年度"),
    ("002288", 2014, 6800912.83, "错误(已修)", "取到2012列；v9已修为6,800,912.83"),
    ("601699", 2023, 7921598466.91, "正确", "表头2023列"),
    ("601699", 2010, 3436725799.98, "正确", "表头2010列"),
    ("002663", 2015, 199417000.0, "错误", "取到Q1=28,020,873；年度约1.99亿"),
    ("000632", 2021, 25530645.88, "正确", "表头2021列"),
    ("600753", 2023, -51495343.33, "正确", "叙述"),
    ("000752", 2016, 7974252.92, "正确", "表头2016列"),
    ("000752", 2017, 9523725.85, "错误", "取到2015列16,455,520.05"),
    ("000695", 2014, 3366674.89, "正确", "表头2014列"),
    ("600338", 2011, -47615818.16, "正确", "表头2011列"),
    ("600579", 2019, -158420225.40, "正确", "表头2019列"),
    ("600750", 2016, None, "未决", "裁剪未命中归母行"),
]
df = pd.DataFrame(rows, columns=["股票", "年份", "图中数值", "判定", "备注"])
df["股票"] = df["股票"].astype(str).str.zfill(6)
df.to_csv(OUT / "a2_audit_results.csv", index=False, encoding="utf-8-sig")

verifiable = df[df["判定"] != "未决"]
correct = int(verifiable["判定"].eq("正确").sum())
wrong = int(verifiable["判定"].eq("错误").sum())
wrong_fixed = int(verifiable["判定"].eq("错误(已修)").sum())
summary = {
    "sampled": 30, "rendered": 18, "not_rendered": 12,
    "verifiable": len(verifiable),
    "correct": correct,
    "wrong_new": wrong,
    "wrong_already_fixed": wrong_fixed,
    "audit_accuracy": round(correct / len(verifiable), 4),
    "audit_accuracy_excl_fixed": round(correct / (len(verifiable) - wrong_fixed), 4),
    "unresolved": int((df["判定"] == "未决").sum()),
    "error_patterns": {"wrong_column": 4, "unit": 1},
}
(OUT / "a2_audit_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
print(df.to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2))
