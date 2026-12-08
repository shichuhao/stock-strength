"""P1 渲染：15 条抽样渲染为 3 张图（每张 5 条），保留表头与归母行。"""
from __future__ import annotations

import io
import json
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
AUD = OUT / "audit_p1"
AUD.mkdir(parents=True, exist_ok=True)

FONT = None
for c in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
    if Path(c).exists():
        FONT = ImageFont.truetype(c, 30)
        break


def crop_for(pdf: Path, year: int):
    import fitz
    import pdfplumber
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:30]):
            text = page.extract_text() or ""
            if "归属于上市公司股东的净利润" not in text:
                continue
            words = page.extract_words()
            ys = [w["top"] for w in words if "归属于上市公司股东的净利润" in w["text"]]
            y0 = max(0, (ys[0] if ys else page.height * 0.35) - 120)
            y1 = min(page.height, (ys[0] if ys else page.height * 0.35) + 80)
            d = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
            pix = d.load_page(pi).get_pixmap(dpi=165, clip=fitz.Rect(0, y0, page.width, y1))
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            d.close()
            return img, pi + 1
    return None, None


def pick_pdf(sym: str, year: int):
    lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
    cand = [x for x in lst
            if "年度报告" in (x.get("title") or "")
            and f"{year}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")]
    for x in ([y for y in cand if "摘要" in (y.get("title") or "")] or cand):
        p = PDFDIR / f"{x['art_code']}.pdf"
        if p.exists():
            return p
    return None


def main() -> int:
    s = pd.read_csv(OUT / "p1_sample15.csv", dtype={"stock": str})
    items, fails = [], []
    for r in s.itertuples(index=False):
        pdf = pick_pdf(r.stock, int(r.year))
        if pdf is None:
            fails.append(f"{r.stock}{int(r.year)}:no_pdf")
            continue
        img, pg = crop_for(pdf, int(r.year))
        if img is None:
            fails.append(f"{r.stock}{int(r.year)}:no_crop")
            continue
        items.append({"stock": r.stock, "year": int(r.year), "img": img, "page": pg,
                      "old": float(r.old_value), "new": float(r.new_value),
                      "stratum": r.stratum})
    print("渲染成功:", len(items), "失败:", fails)
    W, CAP = 1600, 44
    for gi in range(0, len(items), 5):
        chunk = items[gi:gi + 5]
        imgs = [it["img"].resize((W - 24, int(it["img"].height * (W - 24) / it["img"].width)))
                for it in chunk]
        H = sum(im.height + CAP for im in imgs) + 8
        canvas = Image.new("RGB", (W, H), "white")
        dr = ImageDraw.Draw(canvas)
        y = 0
        for k, (it, im) in enumerate(zip(chunk, imgs), 1):
            dr.rectangle([0, y, W, y + CAP - 2], fill="#eef3fa")
            dr.text((12, y + 6), f"#{gi + k}  {it['stock']}  {it['year']}年  p{it['page']}",
                    fill="black", font=FONT)
            canvas.paste(im, (12, y + CAP))
            y += im.height + CAP
        path = AUD / f"p1_grid_{gi//5 + 1}.png"
        canvas.save(path)
        print("保存", path.name, len(chunk))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
