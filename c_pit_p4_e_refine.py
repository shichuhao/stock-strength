"""细化 E 类：E1 换行拆词 / E2 阅读顺序错乱 / E3 真无文本。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
t = pd.read_csv(OUT / "p4_failure_taxonomy.csv", dtype={"stock": str})
e = t[t.cls == "E_no_label_text"].copy()

import pdfplumber

rows = []
for r in e.itertuples(index=False):
    p = OUT / "pdf" / r.pdf
    try:
        with pdfplumber.open(p) as doc:
            raw = "".join((pg.extract_text() or "") for pg in doc.pages[:30])
        norm = raw.replace("\n", "").replace(" ", "")
        if "归属于上市公司股东的净利润" in norm or "归属于母公司所有者的净利润" in norm:
            cls = "E1_linebreak_split"
        elif "股东的净利润" in norm and "归属于上市" in norm:
            cls = "E2_text_order_scrambled"
        elif "净利润" not in norm:
            cls = "E3_no_text_at_all"
        else:
            cls = "E4_other_text"
    except Exception:
        cls = "EX_error"
    rows.append({**r._asdict(), "cls2": cls})

df = pd.DataFrame(rows)
df.to_csv(OUT / "p4_e_refined.csv", index=False, encoding="utf-8-sig")
print(df.cls2.value_counts().to_string())
print()
print(df[["stock", "year", "cls2"]].to_string(index=False))
