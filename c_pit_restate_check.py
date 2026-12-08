"""验证东财利润表是否为"重述后数值 + 原始公告日"。

方法：取 000632 2012 年报摘要中 2011 年列（上年数），与东财 2011-12-31 值比对。
"""
from __future__ import annotations

import json
from pathlib import Path

import pdfplumber

OUT = Path("output/c_pit")
lst = json.loads((OUT / "cache/ann_000632.json").read_text(encoding="utf-8"))
cand = [x for x in lst
        if "2012年年度报告" in (x.get("title") or "")
        and "摘要" in (x.get("title") or "")
        and "半年度" not in (x.get("title") or "")]
print("摘要:", cand[0]["title"][:40], cand[0]["notice_date"][:10])
pdf = OUT / "pdf" / f"{cand[0]['art_code']}.pdf"
with pdfplumber.open(pdf) as doc:
    for i, pg in enumerate(doc.pages[:10]):
        t = pg.extract_text() or ""
        for line in t.split("\n"):
            if "归属于上市公司股东的净利润" in line:
                print(f"p{i+1}: {line.strip()[:120]}")
