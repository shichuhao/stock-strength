"""对 4 条重定位页取目标行文本证据。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"
TARGETS = [("600750", 2015, 1), ("603369", 2021, 7), ("000752", 2025, 11),
           ("600338", 2012, 47)]

led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
v12 = pd.read_csv(OUT / "v12_ledger.csv", dtype={"stock": str})[["stock", "year", "v12_value"]]
led = led.merge(v12, on=["stock", "year"], how="left")

import pdfplumber

for sym, yr, page in TARGETS:
    row = led[(led.stock == sym) & (led.year == yr)].iloc[0]
    lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
    cands = [x for x in lst
             if f"{yr}年年度报告" in (x.get("title") or "")
             and "英文" not in (x.get("title") or "")]
    p = None
    for x in cands:
        q = PDF / f"{x['art_code']}.pdf"
        if q.exists():
            p = q
            break
    if p is None:
        print(sym, yr, "no pdf")
        continue
    with pdfplumber.open(p) as doc:
        t = doc.pages[page - 1].extract_text() or ""
    lines = [ln for ln in t.split("\n")
             if "归属于上市公司股东的净利润" in ln or "归属于母公司所有者的净利润" in ln]
    print(f"\n=== {sym} {yr} p{page} 解析值={row.v12_value:,.2f}")
    for ln in lines[:3]:
        print("   ", ln[:120])
