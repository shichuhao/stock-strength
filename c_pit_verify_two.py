"""核验 600750/600753 2023 的合并利润表原文值（不覆盖任何记录）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pdfplumber
import requests

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
PDF = OUT / "pdf"
CACHE = OUT / "cache"
TARGETS = [("600750", 2023), ("600753", 2023)]


def get_pdf(code: str, year: int, prefer_full=True):
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    cands = [x for x in lst
             if f"{year}年年度报告" in (x.get("title") or "")
             and "英文" not in (x.get("title") or "")
             and "半年度" not in (x.get("title") or "")]
    cands.sort(key=lambda z: ("摘要" in z["title"]) if prefer_full else ("摘要" not in z["title"]))
    for x in cands:
        p = PDF / f"{x['art_code']}.pdf"
        if not p.exists():
            try:
                r = requests.get(f"https://pdf.dfcfw.com/pdf/H2_{x['art_code']}_1.pdf",
                                 headers={"User-Agent": "Mozilla/5.0"}, timeout=180)
                if r.content.startswith(b"%PDF"):
                    p.write_bytes(r.content)
            except Exception:
                continue
        if p.exists():
            return p, x
    return None, None


for code, year in TARGETS:
    pdf, meta = get_pdf(code, year)
    print(f"\n=== {code} {year} -> {pdf.name if pdf else 'NONE'}")
    if not pdf:
        continue
    hits = []
    with pdfplumber.open(pdf) as doc:
        for i, pg in enumerate(doc.pages):
            t = pg.extract_text() or ""
            if "合并利润表" not in t:
                continue
            for line in t.split("\n"):
                if "归属于母公司所有者的净利润" in line or "归属于母公司股东的净利润" in line:
                    hits.append((i + 1, line.strip()))
    for p, ln in hits[:5]:
        print(f"  p{p}: {ln[:120]}")
    if not hits:
        # 退而求其次：全文搜该行
        with pdfplumber.open(pdf) as doc:
            for i, pg in enumerate(doc.pages):
                for line in (pg.extract_text() or "").split("\n"):
                    if "归属于母公司所有者的净利润" in line:
                        print(f"  (无表头匹配) p{i+1}: {line.strip()[:120]}")
                        break
