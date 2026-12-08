"""A2 抽检 v2：更清晰的分块渲染（保留表头+归母行+扣非行；叙述页按句定位）。"""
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
AUD = OUT / "audit_a2"
AUD.mkdir(parents=True, exist_ok=True)

FONT = None
for cand in ("C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"):
    if Path(cand).exists():
        FONT = ImageFont.truetype(cand, 30)
        break


def crop_for(pdf: Path, year: int):
    import fitz
    import pdfplumber
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:25]):
            text = page.extract_text() or ""
            if "归属于上市公司股东的净利润" not in text:
                continue
            words = page.extract_words()
            ys = [w["top"] for w in words if "归属于上市公司股东的净利润" in w["text"]]
            if ys:
                y0 = max(0, ys[0] - 110)
                y1 = min(page.height, ys[0] + 70)
            else:
                y0, y1 = page.height * 0.25, page.height * 0.62
            d = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
            pix = d.load_page(pi).get_pixmap(dpi=165, clip=fitz.Rect(0, y0, page.width, y1))
            img = Image.open(io.BytesIO(pix.tobytes("png")))
            d.close()
            return img, pi + 1
    return None, None


def main() -> int:
    aud = pd.read_csv(OUT / "a2_audit_30.csv", dtype={"symbol": str})
    items, fails = [], []
    for r in aud.itertuples(index=False):
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        summ = [x for x in cand if "摘要" in (x.get("title") or "")] or cand
        if not summ:
            fails.append(f"{r.symbol}{int(r.year)}:no_ann")
            continue
        pdf = PDFDIR / f"{summ[0]['art_code']}.pdf"
        if not pdf.exists():
            fails.append(f"{r.symbol}{int(r.year)}:no_pdf")
            continue
        img, pg = crop_for(pdf, int(r.year))
        if img is None:
            fails.append(f"{r.symbol}{int(r.year)}:no_crop")
            continue
        items.append({"symbol": r.symbol, "year": int(r.year), "img": img,
                      "page": pg, "value": float(r.value) if pd.notna(r.value) else None})
    print("成功:", len(items), "失败:", fails)

    W, CAP = 1600, 44
    for gi in range(0, len(items), 5):
        chunk = items[gi:gi + 5]
        imgs = []
        for it in chunk:
            w = W - 24
            imgs.append(it["img"].resize((w, int(it["img"].height * w / it["img"].width))))
        H = sum(im.height + CAP for im in imgs) + 8
        canvas = Image.new("RGB", (W, H), "white")
        dr = ImageDraw.Draw(canvas)
        y = 0
        for it, im in zip(chunk, imgs):
            dr.rectangle([0, y, W, y + CAP - 2], fill="#eef3fa")
            dr.text((12, y + 6), f"{it['symbol']}  {it['year']}年   p{it['page']}",
                    fill="black", font=FONT)
            canvas.paste(im, (12, y + CAP))
            y += im.height + CAP
        path = AUD / f"v2_grid_{gi//5 + 1}.png"
        canvas.save(path)
        print("保存", path.name, len(chunk))
    pd.DataFrame([{k: v for k, v in it.items() if k != "img"} for it in items]).to_csv(
        OUT / "a2_render_index.csv", index=False, encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
