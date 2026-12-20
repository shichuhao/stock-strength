"""在完整年报中定位精确归母净利润值（元）与页码。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber
import requests

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"
NUM = re.compile(r"-?[\d,]+\.\d{2}")
LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")

CASES = [("002663", 2019), ("603369", 2021), ("603369", 2023), ("600678", 2019),
         ("600579", 2023), ("000695", 2023), ("600338", 2025), ("600753", 2023)]


def full_annual(code, yr):
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    c = [x for x in lst
         if f"{yr}年年度报告" in (x.get("title") or "")
         and "摘要" not in (x.get("title") or "")
         and "已取消" not in (x.get("title") or "")
         and "半年度" not in (x.get("title") or "")
         and "英文" not in (x.get("title") or "")]
    if not c:
        return None
    return sorted(c, key=lambda z: z["notice_date"])[0]


for code, yr in CASES:
    a = full_annual(code, yr)
    if not a:
        print(f"\n=== {code} {yr}: 无完整年报公告")
        continue
    p = PDF / f"{a['art_code']}.pdf"
    if not p.exists():
        try:
            r = requests.get(f"https://pdf.dfcfw.com/pdf/H2_{a['art_code']}_1.pdf",
                             headers={"User-Agent": "Mozilla/5.0"}, timeout=120)
            if r.content.startswith(b"%PDF"):
                p.write_bytes(r.content)
        except Exception as e:
            print("dl fail", str(e)[:50])
    print(f"\n=== {code} {yr} full={a['art_code']} {a['notice_date'][:10]} exists={p.exists()}")
    if not p.exists():
        continue
    found = []
    with pdfplumber.open(p) as doc:
        for pi, pg in enumerate(doc.pages[:80]):
            lines = (pg.extract_text() or "").split("\n")
            for i, ln in enumerate(lines):
                if any(lb in ln for lb in LABELS) and NUM.search(ln):
                    found.append(f"p{pi+1}:{ln.strip()[:110]}")
    for f in found[:3]:
        print("   ", f)
    if not found:
        # 合并利润表页内搜
        with pdfplumber.open(p) as doc:
            for pi, pg in enumerate(doc.pages[:200]):
                t = pg.extract_text() or ""
                if "归属于母公司" in t and NUM.search(t):
                    for ln in t.split("\n"):
                        if "归属于母公司" in ln and NUM.search(ln):
                            print(f"   (全文搜) p{pi+1}:{ln.strip()[:110]}")
                    break
