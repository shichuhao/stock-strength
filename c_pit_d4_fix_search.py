"""D4 修复：在首次披露 PDF 中搜精确/取整表示，并定位页码与上下文。"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

cases = [
    ("002663", 2019, "AN202006141384860357", -1045864800.00),
    ("603369", 2021, "AN202204151559439444", 2029000000.00),
    ("603369", 2023, "AN202404291631608134", 3136000000.00),
    ("600678", 2019, "AN202004171378155251", 39302100.00),
    ("600750", 2023, "AN202403221627622547", 708291520.66),
    ("600579", 2019, "AN202004231378504689", -158420225.40),
    ("600579", 2023, "AN202404261631442592", -2768000000.00),
    ("000695", 2023, "AN202403191627214390", -18109027.64),
    ("600338", 2025, "AN202604221821461909", 512000000.00),
    ("600753", 2023, "AN202406111635972464", -51495343.33),
]

rows = []
for code, yr, art, v in cases:
    p = PDF / f"{art}.pdf"
    rec = dict(stock_code=code, fiscal_year=yr, first_art=art, chain_value=v)
    if not p.exists():
        rec.update(status="pdf_missing"); rows.append(rec); continue
    variants = {
        "exact_yuan": f"{v:,.2f}",
        "exact_yuan_abs": f"{abs(v):,.2f}",
        "wan": f"{abs(v)/1e4:,.2f}",
        "yi": f"{abs(v)/1e8:.2f}",
    }
    found = {}
    with pdfplumber.open(p) as doc:
        for pi, pg in enumerate(doc.pages[:80]):
            t = pg.extract_text() or ""
            for k, s in variants.items():
                if s not in found and s in t:
                    found[k] = (pi + 1, s)
    rec.update({
        "found_exact": "exact_yuan" in found or "exact_yuan_abs" in found,
        "found_wan": "wan" in found, "found_yi": "yi" in found,
        "exact_loc": found.get("exact_yuan") or found.get("exact_yuan_abs"),
        "wan_loc": found.get("wan"), "yi_loc": found.get("yi"),
    })
    rec["status"] = ("exact_match" if rec["found_exact"] else
                     "rounded_only" if (rec["found_wan"] or rec["found_yi"]) else
                     "not_found")
    rows.append(rec)

df = pd.DataFrame(rows)
print(df[["stock_code", "fiscal_year", "chain_value", "status", "exact_loc",
          "wan_loc", "yi_loc"]].to_string(index=False))
