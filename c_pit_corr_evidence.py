"""步骤1-3 取证：000695 真实年报 / 600579 2023 合并利润表 / 4 条精确值复核."""
from __future__ import annotations

import hashlib
import re
from pathlib import Path

import pdfplumber
import requests

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
NUM = re.compile(r"-?[\d,]+\.\d{2}")


def fetch(art: str):
    p = PDF / f"{art}.pdf"
    if p.exists() and p.stat().st_size > 1000:
        return p
    for attempt in range(3):
        try:
            s = requests.Session()
            s.headers.update({"User-Agent": "Mozilla/5.0"})
            r = s.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=180)
            if r.content.startswith(b"%PDF"):
                p.write_bytes(r.content)
                return p
        except Exception as e:
            print("retry", attempt, str(e)[:50])
    return None


# 1) 000695 2023 real annual report
p = fetch("AN202403201627320526")
print("=== 000695 2023 annual exists:", p, p.stat().st_size if p else 0)
if p:
    print("sha256:", hashlib.sha256(p.read_bytes()).hexdigest())
    with pdfplumber.open(p) as doc:
        pages = len(doc.pages)
        hits = []
        for i, pg in enumerate(doc.pages):
            t = pg.extract_text() or ""
            for ln in t.split("\n"):
                if ("归属于上市公司股东的净利润" in ln or "归属于母公司" in ln) and NUM.search(ln):
                    hits.append((i + 1, ln.strip()[:120]))
        print("pages", pages, "hits", hits[:6])
        # value search target -18,109,027.64
        for i, pg in enumerate(doc.pages):
            if "-18,109,027.64" in (pg.extract_text() or ""):
                print("target value at p", i + 1)
                break

# 2) 600579 2023 归母 line
p2 = PDF / "AN202404261631442592.pdf"
print("\n=== 600579 2023 exists:", p2.exists())
if p2.exists():
    with pdfplumber.open(p2) as doc:
        for i, pg in enumerate(doc.pages):
            t = pg.extract_text() or ""
            if "合并利润表" in t:
                print("合并利润表 p", i + 1)
                for ln in t.split("\n"):
                    if "净利润" in ln and NUM.search(ln):
                        print("   ", ln.strip()[:110])
            if "归属于母公司" in t and "净利润" in t:
                for ln in t.split("\n"):
                    if "归属于母公司" in ln:
                        print(f"   [p{i+1}]", ln.strip()[:110])
