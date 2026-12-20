"""D4 修复诊断：逐条查看首次披露原文中的归母净利润行。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"
LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润",
          "归属于母公司股东的净利润", "归属于母公司股东的净利")

ch = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
ch2 = pd.read_csv(OUT / "version_chain_2cases.csv", dtype={"stock_code": str})
TARGETS = [("002663", 2019), ("603369", 2021), ("603369", 2023), ("600678", 2019),
           ("600750", 2023), ("600579", 2019), ("600579", 2023), ("000695", 2023),
           ("600338", 2025), ("600753", 2023), ("601699", 2023), ("002200", 2020)]

for code, yr in TARGETS:
    g = ch[(ch.stock_code == code) & (ch.fiscal_year == yr)]
    if g.empty:
        g = ch2[(ch2.stock_code == code) & (ch2.fiscal_year == yr)]
    first = g.sort_values("version").iloc[0]
    art = first.source_art_code
    p = PDF / f"{art}.pdf"
    print(f"\n{'='*70}\n=== {code} {yr} v1 value={first.value:,.2f} art={art} pdf={p.exists()}")
    if not p.exists():
        continue
    hits = []
    with pdfplumber.open(p) as doc:
        for pi, pg in enumerate(doc.pages[:50]):
            lines = (pg.extract_text() or "").split("\n")
            for i, ln in enumerate(lines):
                if any(lb in ln for lb in LABELS) and any(c.isdigit() for c in ln):
                    hits.append((pi + 1, ln.strip()[:120],
                                 lines[max(0,i-1):i+2]))
    for pg, ln, ctx in hits[:4]:
        print(f"  p{pg}: {ln}")
    if not hits:
        print("  (前50页无归母数值行)")
