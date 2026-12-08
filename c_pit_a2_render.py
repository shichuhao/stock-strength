"""A2 抽检：为 30 条记录裁剪"表头+归母行"区域，拼成 5 张图（每张 6 条）。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
AUD = OUT / "audit_a2"
AUD.mkdir(parents=True, exist_ok=True)


def crop_for(pdf: Path, year: int):
    """返回 (PIL 图, 页码) —— 截取含表头与归母行的区域。"""
    import fitz
    import pdfplumber
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:25]):
            words = page.extract_words()
            hits = [w for w in words if "归属于上市公司股东的净利润" in w["text"]]
            if not hits:
                # 可能被拆分，改为整页文本判断
                if "归属于上市公司股东的净利润" not in (page.extract_text() or ""):
                    continue
                y = page.height * 0.4
            else:
                y = hits[0]["top"]
            clip = fitz.Rect(0, max(0, y - 95), page.width, min(page.height, y + 45))
            d = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
            pix = d.load_page(pi).get_pixmap(dpi=170, clip=clip)
            img = Image.open(__import__("io").BytesIO(pix.tobytes("png")))
            d.close()
            return img, pi + 1
    return None, None


def main() -> int:
    aud = pd.read_csv(OUT / "a2_audit_30.csv", dtype={"symbol": str})
    items = []
    for r in aud.itertuples(index=False):
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        summ = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "摘要" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")]
        if not summ:
            continue
        pdf = PDFDIR / f"{summ[0]['art_code']}.pdf"
        if not pdf.exists():
            continue
        img, pg = crop_for(pdf, int(r.year))
        if img is None:
            continue
        items.append({"symbol": r.symbol, "year": int(r.year), "img": img,
                      "page": pg, "value": r.value})
    print("成功裁剪:", len(items))
    missing = [f"{r.symbol}{int(r.year)}" for r in aud.itertuples(index=False)
               if f"{r.symbol}" not in {it["symbol"] for it in items}]
    print("未裁剪:", missing)

    W = 1500
    for gi in range(0, len(items), 6):
        chunk = items[gi:gi + 6]
        imgs = [it["img"].resize((W - 20, int(it["img"].height * (W - 20) / it["img"].width)))
                for it in chunk]
        total_h = sum(im.height + 34 for im in imgs) + 10
        canvas = Image.new("RGB", (W, total_h), "white")
        dr = ImageDraw.Draw(canvas)
        y = 0
        for it, im in zip(chunk, imgs):
            dr.text((10, y + 8), f"{it['symbol']} {it['year']}年  (page {it['page']})",
                    fill="black")
            canvas.paste(im, (10, y + 30))
            y += im.height + 34
        path = AUD / f"grid_{gi//6 + 1}.png"
        canvas.save(path)
        print("保存", path, len(chunk), "条")
    pd.DataFrame([{k: v for k, v in it.items() if k != "img"} for it in items]).to_csv(
        OUT / "a2_render_index.csv", index=False, encoding="utf-8-sig")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
