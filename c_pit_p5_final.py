"""P5 最终裁定：601699 2015 存疑解除、603369 2021 由季度合计确认。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
r = pd.read_csv(OUT / "p5_results.csv", dtype={"stock": str})

upd = {
    ("601699", 2015): ("正确", 103019497.45,
                       "合并利润表 p43 = 103,019,497.45；此前把 Q2 误读为 41,290,499.91"),
    ("603369", 2021): ("正确", 2029127929.45,
                       "四季度合计 2,029,127,929.45；解析 2,029,000,000（叙述亿元取整）"),
}
for (s, y), (j, img, note) in upd.items():
    m = (r.stock == s) & (r.year == y)
    r.loc[m, "judgement"] = j
    r.loc[m, "image_value"] = img
    r.loc[m, "note"] = note
r.to_csv(OUT / "p5_results.csv", index=False, encoding="utf-8-sig")

c = int(r.judgement.eq("正确").sum())
d = int(r.judgement.eq("存疑").sum())
u = int(r.judgement.eq("无法判断").sum())
judged = c + d
p = c / judged
z = 1.96
den = 1 + z * z / judged
ctr = (p + z * z / (2 * judged)) / den
hw = z * np.sqrt(p * (1 - p) / judged + z * z / (4 * judged ** 2)) / den
summ = {"sample": len(r), "correct": c, "doubt": d, "unresolved": u,
        "accuracy_judged": round(p, 4),
        "wilson_ci": [round(max(0, ctr - hw), 4), round(min(1, ctr + hw), 4)],
        "accuracy_all30": round(c / len(r), 4),
        "unresolved_list": r[r.judgement == "无法判断"][["stock", "year"]]
        .apply(lambda x: f"{x.stock} {x.year}", axis=1).tolist(),
        "cumulative": {"correct": 13 + 15 + c, "judged": 13 + 15 + judged}}
(OUT / "p5_summary.json").write_text(json.dumps(summ, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
print(json.dumps(summ, ensure_ascii=False, indent=2))
