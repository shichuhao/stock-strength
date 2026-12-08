"""第2步独立验证结果落表 + Wilson 区间。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

s = pd.read_csv(OUT / "p2_sample15.csv", dtype={"stock": str})
verdict = {
    ("000695", 2019): (None, "错误", "原文为 -13,329,548.16，解析成正数（符号错）"),
    ("600579", 2019): (-158420225.40, "正确", "表头2019列"),
    ("600579", 2023): (-2768000000.0, "正确", "叙述 -27.68亿"),
    ("600338", 2010): (-9273674.30, "正确", "表头2010列"),
    ("600338", 2025): (512000000.0, "正确", "叙述 5.12亿"),
    ("300388", 2016): (129818271.59, "正确", "表头2016列"),
    ("002663", 2021): (-635454550.33, "正确", "表头2021列"),
    ("601699", 2012): (2566515102.76, "正确", "表头2012列"),
    ("601699", 2023): (7921598466.91, "正确", "表头2023列"),
    ("600385", 2021): (-1278033.24, "正确", "表头2021列"),
    ("002288", 2017): (None, "无法判断", "裁剪命中会计差错更正段，未见数据表"),
    ("000752", 2020): (14052996.41, "正确", "表头2020列"),
    ("000632", 2015): (12162099.00, "正确", "表头2015列"),
    ("600385", 2020): (-9124520.55, "正确", "正文p5 表头2020列"),
    ("600678", 2018): (None, "无法判断", "正文页为子公司/分部说明，归母行未确认"),
}
rows = []
for r in s.itertuples(index=False):
    v, j, note = verdict.get((r.stock, int(r.year)), (None, "无法判断", ""))
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "value": r.value, "status": r.status, "image_value": v,
                 "judgement": j, "note": note})
df = pd.DataFrame(rows)
df["stock"] = df["stock"].astype(str).str.zfill(6)
df.to_csv(OUT / "p2_results.csv", index=False, encoding="utf-8-sig")

judged = df[df.judgement != "无法判断"]
k, n = int(judged.judgement.eq("正确").sum()), len(judged)
p = k / n
z = 1.96
den = 1 + z * z / n
ctr = (p + z * z / (2 * n)) / den
hw = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
summary = {
    "sample": len(df), "judged": n, "correct": k,
    "wrong": int(df.judgement.eq("错误").sum()),
    "unresolved": int(df.judgement.eq("无法判断").sum()),
    "accuracy_judged": round(p, 4),
    "wilson_ci": [round(max(0, ctr - hw), 4), round(min(1, ctr + hw), 4)],
    "accuracy_of_all15": round(k / len(df), 4),
    "by_category": {c: g.judgement.value_counts().to_dict() for c, g in df.groupby("category")},
    "note": "独立验证集（种子20261218，已排除P1样本）；无法判断不计为正确",
}
(OUT / "p2_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2,
                                                default=str), encoding="utf-8")
print(df[["stock", "year", "value", "image_value", "judgement"]].to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
