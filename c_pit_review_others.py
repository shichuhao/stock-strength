"""剩余 7 家候选：去重 -> 下载 PDF -> 提取涉及年度与归母净利润行。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
d = pd.read_csv(OUT / "pit_cls_eligible37.csv", dtype={"stock": str})
r = d[d.label.str.startswith("relevant") & (d.stock != "000752")].copy()

# 去重：同一公告对不同目标年度只算一次
years = r.groupby(["stock", "notice_date", "title"])["year"].apply(
    lambda s: ",".join(map(str, sorted(set(s))))).rename("applies_to_years")
u = r.drop_duplicates(["stock", "notice_date", "title"]).merge(
    years.reset_index(), on=["stock", "notice_date", "title"])
u["notice_date"] = u["notice_date"].astype(str).str[:10]

lst_cache = {c: json.loads((OUT / f"cache/ann_{c}.json").read_text(encoding="utf-8"))
             for c in u.stock.unique()}
u["art_code"] = [next((x["art_code"] for x in lst_cache[s]
                       if (x.get("title") or "") == t and x["notice_date"][:10] == dt), "")
                 for s, dt, t in zip(u.stock, u.notice_date, u.title)]

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.6)))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"})

u["pdf_path"] = ""
u["人工结论"] = ""
u["备注"] = ""
for i, row in enumerate(u.itertuples(index=False), 1):
    p = PDF / f"{row.art_code}.pdf"
    if not p.exists() or p.stat().st_size < 1000:
        try:
            resp = S.get(f"https://pdf.dfcfw.com/pdf/H2_{row.art_code}_1.pdf", timeout=180)
            if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                p.write_bytes(resp.content)
        except Exception:
            pass
    u.at[i - 1, "pdf_path"] = str(p) if p.exists() else ""

cols = ["stock", "year", "applies_to_years", "notice_date", "title", "label",
        "art_code", "pdf_path", "人工结论", "备注"]
u[cols].to_csv(OUT / "review_others.csv", index=False, encoding="utf-8-sig")
print("去重后:", len(u), "| 公司:", u.stock.nunique(), "| PDF成功:",
      int((u.pdf_path != "").sum()))

import pdfplumber
for row in u.itertuples(index=False):
    p = Path(row.pdf_path) if row.pdf_path else None
    print(f"\n=== {row.stock} target={row.year} {row.notice_date} {row.title[:42]}")
    if not p or not p.exists():
        print("  NO PDF"); continue
    with pdfplumber.open(p) as doc:
        t = "\n".join(pg.extract_text() or "" for pg in doc.pages[:40])
    yrs = [y for y in (row.applies_to_years or "").split(",") if y]
    lines = [ln.strip() for ln in t.split("\n")
             if any(y in ln for y in yrs) or "归属于母公司" in ln or "归属于上市公司股东的净利润" in ln]
    for ln in lines[:10]:
        print("   ", ln[:110])
