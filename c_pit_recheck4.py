"""重裁 4 条未决记录：定位含目标行/合并利润表的页并渲染。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd
import requests
from PIL import Image, ImageDraw, ImageFont

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"
TARGETS = [("600750", 2015), ("603369", 2021), ("000752", 2025), ("600338", 2012)]

led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
v12 = pd.read_csv(OUT / "v12_ledger.csv", dtype={"stock": str})[["stock", "year", "v12_value"]]
led = led.merge(v12, on=["stock", "year"], how="left")

font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 30)
tiles = []
for sym, yr in TARGETS:
    row = led[(led.stock == sym) & (led.year == yr)].iloc[0]
    lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
    cands = [x for x in lst
             if f"{yr}年年度报告" in (x.get("title") or "")
             and "英文" not in (x.get("title") or "")]
    cands.sort(key=lambda z: "摘要" not in z["title"])
    found = None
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
        if not p.exists():
            continue
        import pdfplumber
        with pdfplumber.open(p) as doc:
            for i, pg in enumerate(doc.pages):
                t = pg.extract_text() or ""
                if ("归属于上市公司股东的净利润" in t
                        or ("归属于母公司所有者的净利润" in t and "合并利润表" in t)):
                    found = (p, i)
                    break
        if found:
            break
    if not found:
        print(f"{sym} {yr}: 未定位")
        continue
    import fitz
    p, page = found
    d = fitz.open(stream=p.read_bytes(), filetype="pdf")
    pix = d.load_page(page).get_pixmap(dpi=150)
    d.close()
    tiles.append((f"{sym} {yr} p{page+1} value={row.v12_value:.0f}",
                  Image.open(io.BytesIO(pix.tobytes("png")))))
    print(f"{sym} {yr} -> {p.name} p{page+1}")

if tiles:
    W = 1500
    H = sum(int(im.height * (W - 24) / im.width) + 44 for _, im in tiles) + 10
    canvas = Image.new("RGB", (W, H), "white")
    dr = ImageDraw.Draw(canvas)
    y = 0
    for cap, im in tiles:
        dr.rectangle([0, y, W, y + 40], fill="#eef3fa")
        dr.text((12, y + 6), cap, fill="black", font=font)
        im2 = im.resize((W - 24, int(im.height * (W - 24) / im.width)))
        canvas.paste(im2, (12, y + 42))
        y += im2.height + 44
    out = OUT / "audit_p5" / "p5_recheck4.png"
    canvas.save(out)
    print("saved", out)
