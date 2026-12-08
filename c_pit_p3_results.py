import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
s = pd.read_csv(OUT / "p3_sample15.csv", dtype={"stock": str})
judgement = {
    ("600579", 2017): ("正确", "四季度合计 -46,937,745.17"),
    ("000695", 2015): ("正确", "表头2015列 3,427,107.31"),
    ("000695", 2021): ("正确", "表头2021列 -56,956,412.77"),
    ("000695", 2020): ("正确", "表头2020列 -16,516,158.84"),
    ("600823", 2016): ("正确", "叙述 21.19 亿"),
    ("002288", 2020): ("正确", "表头2020列 21,468,923.47"),
    ("600823", 2019): ("正确", "四季度合计 2,429,545,264.83；新值 24.30 亿"),
    ("002464", 2014): ("正确", "表头2014列 -129,448,884.78"),
    ("002663", 2024): ("正确", "表头2024列 -470,423,100.82"),
    ("002663", 2019): ("正确", "正文p28 叙述 -104,586.48 万元"),
    ("603369", 2023): ("正确", "叙述 31.36 亿"),
    ("601699", 2011): ("正确", "表头2011列 3,835,932,001.52"),
    ("000632", 2021): ("正确", "表头2021列 25,530,645.88"),
    ("600678", 2019): ("正确", "叙述 3,930.21 万元"),
    ("000752", 2016): ("正确", "表头2016列 7,974,252.92"),
}
rows = []
for r in s.itertuples(index=False):
    j, note = judgement.get((r.stock, int(r.year)), ("无法判断", ""))
    rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                 "value": r.v12_value, "judgement": j, "note": note})
df = pd.DataFrame(rows)
df["stock"] = df.stock.astype(str).str.zfill(6)
df.to_csv(OUT / "p3_results.csv", index=False, encoding="utf-8-sig")

k = int(df.judgement.eq("正确").sum())
n = int((df.judgement != "无法判断").sum())
p = k / n
z = 1.96
den = 1 + z * z / n
ctr = (p + z * z / (2 * n)) / den
hw = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
summ = {"sample": len(df), "judged": n, "correct": k,
        "wrong": int(df.judgement.eq("错误").sum()),
        "unresolved": int(df.judgement.eq("无法判断").sum()),
        "accuracy": round(p, 4),
        "wilson_ci": [round(max(0, ctr - hw), 4), round(min(1, ctr + hw), 4)],
        "combined_p2_p3": {"correct": 13 + k, "judged": 13 + n}}
json.dump(summ, open(OUT / "p3_summary.json", "w", encoding="utf-8"),
          ensure_ascii=False, indent=2)
print(df[["stock", "year", "value", "judgement"]].to_string(index=False))
print(json.dumps(summ, ensure_ascii=False, indent=2))
