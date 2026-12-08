"""渲染 10 条确认错误的目标页为 PNG，供人工（视觉）核对。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
IMGDIR = OUT / "audit_png"
IMGDIR.mkdir(parents=True, exist_ok=True)


def find_page(pdf: Path):
    import pdfplumber
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:25]):
            t = page.extract_text() or ""
            if "归属于上市公司股东的净利润" in t:
                return pi
    return 0


def main() -> int:
    a1 = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})
    err = a1[a1.verdict == "docs_differ"]
    rows = []
    for _, r in err.iterrows():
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
        try:
            import fitz
            pi = find_page(pdf)
            doc = fitz.open(stream=pdf.read_bytes(), filetype="pdf")
            pix = doc.load_page(pi).get_pixmap(dpi=130)
            out = IMGDIR / f"{r.symbol}_{int(r.year)}.png"
            pix.save(out)
            doc.close()
            rows.append({"symbol": r.symbol, "year": int(r.year), "page": pi + 1,
                         "png": str(out)})
        except Exception:
            continue
    pd.DataFrame(rows).to_csv(OUT / "a4_audit_pages.csv", index=False, encoding="utf-8-sig")
    print(pd.DataFrame(rows).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
