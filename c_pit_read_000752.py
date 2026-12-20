"""独立读取 000752 关键更正公告，提取涉及年度与金额。"""
from __future__ import annotations

from pathlib import Path

import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
KEYS = [
    ("2019-04-30 重大", "AN201904291324501177"),
    ("2020-04-29 重大", "AN202004281378933032"),
    ("2024-04-27 更正公告", "AN202404271631462805"),
    ("2024-04-27 更正后报表", "AN202404271631462815"),
    ("2025-04-25 更正公告", "AN202504251661834478"),
    ("2025-04-25 更正后报表", "AN202504251661834475"),
    ("2025-04-25 董事会说明", "AN202504251661832043"),
]

for label, art in KEYS:
    p = PDF / f"{art}.pdf"
    print(f"\n{'=' * 70}\n=== {label}  {art}  {p.stat().st_size if p.exists() else 0}B")
    if not p.exists():
        continue
    with pdfplumber.open(p) as doc:
        pages = doc.pages[:12]
        text = "\n".join(pg.extract_text() or "" for pg in pages)
    lines = text.split("\n")
    hits = [ln.strip() for ln in lines
            if any(k in ln for k in ("2012", "2016", "2017", "2018",
                                     "归属于上市公司股东的净利润",
                                     "归属于母公司", "净利润"))]
    for ln in hits[:28]:
        print("  ", ln[:130])
