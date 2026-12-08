"""用完整年报（最大 PDF）提取合并利润表归母净利润行。"""
from __future__ import annotations

import json
from pathlib import Path

import pdfplumber
import requests

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
PDF = OUT / "pdf"
CACHE = OUT / "cache"

for code, year in [("600750", 2023), ("600753", 2023)]:
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    cands = [x for x in lst
             if f"{year}年年度报告" in (x.get("title") or "")
             and "英文" not in (x.get("title") or "")
             and "摘要" not in (x.get("title") or "")]
    if not cands:
        print(code, "无完整年报")
        continue
    x = cands[0]
    p = PDF / f"{x['art_code']}.pdf"
    if not p.exists() or p.stat().st_size < 20000:
        r = requests.get(f"https://pdf.dfcfw.com/pdf/H2_{x['art_code']}_1.pdf",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=300)
        print(code, "download", r.status_code, r.content[:4], len(r.content))
        if r.content.startswith(b"%PDF"):
            p.write_bytes(r.content)
    print(f"\n=== {code} {year} {x['title'][:40]} {p.stat().st_size//1024 if p.exists() else 0}KB")
    if not p.exists():
        continue
    try:
        with pdfplumber.open(p) as doc:
            found = False
            for i, pg in enumerate(doc.pages):
                t = pg.extract_text() or ""
                if "合并利润表" not in t:
                    continue
                for line in t.split("\n"):
                    if "归属于母公司所有者的净利润" in line or "归属于母公司股东的净利润" in line:
                        print(f"  p{i+1}: {line.strip()[:120]}")
                        found = True
            if not found:
                print("  未在合并利润表页找到该行")
    except Exception as e:
        print("  ERR", str(e)[:80])
