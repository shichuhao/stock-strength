"""P5 抽验结果落表与统计。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
s = pd.read_csv(OUT / "p5_sample30.csv", dtype={"stock": str})

verdict = {
    ("600823", 2012): ("正确", 1366344450.52, "表头2012列"),
    ("002464", 2020): ("正确", -318219700.99, "表头2020列"),
    ("600385", 2011): ("正确", -18005274.77, "表头2011列"),
    ("002288", 2019): ("正确", 18502860.51, "表头2019列"),
    ("600385", 2016): ("正确", 2332995.37, "四季度合计"),
    ("002288", 2021): ("正确", 71886000.0, "叙述 7,188 万元"),
    ("002288", 2016): ("正确", -61934305.87, "表头2016列"),
    ("002288", 2012): ("正确", 43314370.57, "表头2012列"),
    ("300388", 2020): ("正确", 331491292.20, "表头2020列"),
    ("601699", 2015): ("存疑", 102018997.55, "季度合计 102.02M vs 解析 103.02M，差 0.98%"),
    ("601699", 2017): ("正确", 2782240108.70, "表头2017列"),
    ("601699", 2010): ("正确", 3436725799.98, "表头2010列"),
    ("002663", 2025): ("正确", -464786594.01, "表头2025列"),
    ("000507", 2016): ("正确", 104219214.75, "表头2016列"),
    ("000507", 2019): ("正确", 221974349.83, "表头2019列"),
    ("000632", 2011): ("正确", 11379300.0, "叙述 1137.93 万元"),
    ("000632", 2013): ("正确", 14062555.87, "表头2013列"),
    ("000632", 2020): ("正确", 47144733.64, "表头2020列"),
    ("000752", 2017): ("正确", 9523725.85, "表头2017列"),
    ("000752", 2012): ("正确", 22357207.70, "表头2012列"),
    ("600753", 2023): ("正确", -51495343.33, "叙述"),
    ("600750", 2023): ("正确", 708000000.0, "叙述 7.08 亿"),
    ("600750", 2015): ("无法判断", None, "裁剪未命中数据表"),
    ("000695", 2023): ("正确", -18109027.64, "表头2023列"),
    ("000695", 2017): ("正确", 9748373.31, "表头2017列"),
    ("002200", 2020): ("正确", -94341334.72, "表头2020列"),
    ("000695", 2013): ("正确", 3258072.45, "表头2013列"),
    ("603369", 2021): ("无法判断", None, "正文页未定位到数据表"),
    ("000752", 2025): ("无法判断", None, "正文页未定位到数据表"),
    ("600338", 2012): ("无法判断", None, "正文页未定位到数据表"),
}
rows = []
for r in s.itertuples(index=False):
    j, img, note = verdict.get((r.stock, int(r.year)), ("无法判断", None, ""))
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "value": r.v12_value, "image_value": img, "judgement": j, "note": note})
df = pd.DataFrame(rows)
df["stock"] = df.stock.astype(str).str.zfill(6)
df.to_csv(OUT / "p5_results.csv", index=False, encoding="utf-8-sig")

correct = int(df.judgement.eq("正确").sum())
doubt = int(df.judgement.eq("存疑").sum())
unres = int(df.judgement.eq("无法判断").sum())
judged = correct + doubt
p = correct / judged
z = 1.96
den = 1 + z * z / judged
ctr = (p + z * z / (2 * judged)) / den
hw = z * np.sqrt(p * (1 - p) / judged + z * z / (4 * judged ** 2)) / den
summary = {
    "sample": len(df), "correct": correct, "doubt": doubt, "unresolved": unres,
    "accuracy_judged": round(p, 4),
    "wilson_ci": [round(max(0, ctr - hw), 4), round(min(1, ctr + hw), 4)],
    "accuracy_all30": round(correct / len(df), 4),
    "by_category": {c: g.judgement.value_counts().to_dict() for c, g in df.groupby("category")},
    "note": "存疑计入分母（不算正确）；无法判断单列，未从分母中删除",
}
(OUT / "p5_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
print(df[["stock", "year", "value", "image_value", "judgement"]].to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2))
