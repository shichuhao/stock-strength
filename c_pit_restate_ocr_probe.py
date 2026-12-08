"""验证两件事：
1) 不匹配是否由"财报追溯重述"造成（当前库值可在原文中找到，但不在本期列）
2) OCR 能否恢复扫描件文本
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"


def pdf_text(pdf: Path, pages=8):
    import fitz
    doc = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
    n = min(pages, doc.page_count)
    t = "\n".join(doc.load_page(i).get_text("text") for i in range(n))
    doc.close()
    return t


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v8.csv", dtype={"symbol": str})
    bad = d[(d.status == "parsed") & (d.correct_annual == False)].head(6)  # noqa: E712
    print("=== 重述假设检验 ===")
    for _, r in bad.iterrows():
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        pick = sorted([x for x in cand if "摘要" in x["title"]] or cand,
                      key=lambda z: z["notice_date"])[0]
        pdf = PDFDIR / f"{pick['art_code']}.pdf"
        if not pdf.exists():
            continue
        txt = pdf_text(pdf).replace(",", "").replace(" ", "")
        ref_str = f"{r.reference_annual:.2f}"
        # 去掉千分位后匹配整数部分
        ref_int = str(int(abs(r.reference_annual)))
        parsed_int = str(int(abs(r.value)))
        print(f"{r.symbol} {int(r.year)}: 当前库 {ref_int} 在原文中={'是' if ref_int in txt else '否'} | "
              f"解析值 {parsed_int} 在原文中={'是' if parsed_int in txt else '否'}")

    print("\n=== OCR 可行性 ===")
    fails = d[d.status == "parse_fail"].head(3)
    for _, r in fails.iterrows():
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        if not cand:
            continue
        pick = sorted([x for x in cand if "摘要" in x["title"]] or cand,
                      key=lambda z: z["notice_date"])[0]
        pdf = PDFDIR / f"{pick['art_code']}.pdf"
        if not pdf.exists():
            continue
        try:
            import fitz
            from rapidocr_onnxruntime import RapidOCR
            doc = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
            page = doc.load_page(0)
            pix = page.get_pixmap(dpi=150)
            img = pix.tobytes("png")
            doc.close()
            res, _ = RapidOCR()(img)
            txt = "".join(x[1] for x in res) if res else ""
            hit = any(k in txt for k in ("净利润", "营业收入", "主要会计"))
            print(f"{r.symbol} {int(r.year)}: OCR 字数 {len(txt)} | 命中关键词 {hit} | 片段 {txt[:40]}")
        except Exception as e:
            print(f"{r.symbol} {int(r.year)}: OCR 失败 {str(e)[:60]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
