"""打印合并利润表页内所有含"净利润"的行，定位真实行名。"""
from __future__ import annotations

import json
from pathlib import Path

import pdfplumber
import requests

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
PDF = OUT / "pdf"
CACHE = OUT / "cache"

for code, year, art in [("600750", 2023, None), ("600753", 2023, None)]:
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    cands = [x for x in lst
             if (x.get("title") or "").strip().endswith(f"{year}年年度报告")
             and "摘要" not in (x.get("title") or "")]
    if not cands:
        print(code, "无候选")
        continue
    x = cands[0]
    p = PDF / f"{x['art_code']}.pdf"
    if not p.exists() or p.stat().st_size < 20000:
        r = requests.get(f"https://pdf.dfcfw.com/pdf/H2_{x['art_code']}_1.pdf",
                         headers={"User-Agent": "Mozilla/5.0"}, timeout=300)
        print(code, "dl", r.status_code, len(r.content))
        if r.content.startswith(b"%PDF"):
            p.write_bytes(r.content)
    print(f"\n=== {code} {year} {x['title'][:40]} {p.stat().st_size//1024 if p.exists() else 0}KB")
    if not p.exists():
        continue
    with pdfplumber.open(p) as doc:
        for i, pg in enumerate(doc.pages):
            t = pg.extract_text() or ""
            if "合并利润表" not in t:
                continue
            print(f"-- p{i+1} 合并利润表 --")
            for line in t.split("\n"):
                if "净利润" in line:
                    print("   ", line.strip()[:110])
            break
