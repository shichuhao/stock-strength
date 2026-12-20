"""000752 2016 单独处理：下载 16 条候选并扫描是否影响 2016。"""
from __future__ import annotations

import hashlib
import json
import re
import time
from pathlib import Path

import pandas as pd
import pdfplumber
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
dl = pd.read_csv(OUT / "p2_download_result.csv", dtype={"stock_code": str, "art_code": str})
g = dl[(dl.stock_code == "000752") & (dl.fiscal_year == 2016)].copy()
print("行数:", len(g), g.role.value_counts().to_dict())

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.6)))
S.headers.update({"User-Agent": "Mozilla/5.0 Windows Chrome/120"})

for i, r in enumerate(g.itertuples(index=False)):
    p = PDF / f"{r.art_code}.pdf"
    if not p.exists():
        try:
            resp = S.get(f"https://pdf.dfcfw.com/pdf/H2_{r.art_code}_1.pdf", timeout=120)
            if resp.content.startswith(b"%PDF"):
                p.write_bytes(resp.content)
        except Exception as e:
            print("FAIL", r.art_code, str(e)[:50])
        time.sleep(0.2)

NUM = re.compile(r"-?[\d,]+\.\d{2}")
YEARH = re.compile(r"(20\d{2})\s*年度")
LABEL = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")
print("\n候选标题:")
for r in g.itertuples(index=False):
    print(f"  {r.notice_date} {r.art_code} {r.title[:52]}")

# 扫描每条是否含 2016 归母影响
for r in g.itertuples(index=False):
    p = PDF / f"{r.art_code}.pdf"
    if not p.exists():
        print("no pdf", r.art_code); continue
    hit = []
    with pdfplumber.open(p) as doc:
        for pi, pg in enumerate(doc.pages[:45]):
            cur = None
            for ln in (pg.extract_text() or "").split("\n"):
                m = YEARH.search(ln)
                if m: cur = int(m.group(1))
                if any(lb in ln for lb in LABEL) and NUM.search(ln):
                    nums = NUM.findall(ln)
                    if cur == 2016:
                        hit.append(f"p{pi+1}:{ln.strip()[:90]}")
    if hit:
        print("\nHIT 2016:", r.art_code, r.title[:40]); [print("   ", h) for h in hit[:4]]
print("\n扫描完成")
