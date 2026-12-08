"""46 条 unresolved_missing 的失败原因分类（只诊断，不修复）。

信号：
- label_pages        : 含"归母净利润"字样的页数
- tables_total       : 该页表格数
- label_rows         : 表格中含目标行名的行数（0 = 表格未识别或行被拆开）
- header_year_rows   : 表头含目标年份"YYYY年"的行数
- qtr_mix            : 表格内同时出现"年"与"季度"
- text_label_no_table: 页文本有目标词，但该页表格里没有该行（顺序错乱/拆块）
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

LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润",
          "归属于母公司股东的净利润")
YEAR_RE = re.compile(r"(20\d{2})\s*年")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度", "分季度")


def pick(sym: str, year: int, prefer_full=False):
    f = CACHE / f"ann_{sym}.json"
    if not f.exists():
        return None
    lst = json.loads(f.read_text(encoding="utf-8"))
    cand = [x for x in lst
            if "年度报告" in (x.get("title") or "")
            and f"{year}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")]
    if prefer_full:
        cand = [x for x in cand if "摘要" not in (x.get("title") or "")] or cand
    else:
        cand = [x for x in cand if "摘要" in (x.get("title") or "")] or cand
    for x in cand:
        p = PDFDIR / f"{x['art_code']}.pdf"
        if p.exists():
            return p
    return None


def diagnose(pdf: Path, year: int):
    import pdfplumber
    sig = {"label_pages": 0, "tables_total": 0, "label_rows": 0,
           "header_year_rows": 0, "qtr_mix": 0, "page_of_label": None}
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:40]):
            text = page.extract_text() or ""
            has = any(lb in text for lb in LABELS)
            if has:
                sig["label_pages"] += 1
                if sig["page_of_label"] is None:
                    sig["page_of_label"] = pi + 1
            tabs = page.extract_tables()
            sig["tables_total"] += len(tabs)
            for tb in tabs:
                rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                flat = " ".join(" ".join(r) for r in rows)
                if any(lb in c for r in rows for c in r for lb in LABELS):
                    sig["label_rows"] += 1
                if f"{year}年" in flat:
                    sig["header_year_rows"] += 1
                if any(q in flat for q in QTR):
                    sig["qtr_mix"] += 1
    return sig


def classify(s):
    if s["label_pages"] == 0:
        return "E_no_label_text"          # 文本层根本没有该指标（图片/扫描混排）
    if s["label_rows"] == 0:
        return "D_text_no_table"          # 文字有，表格里没有该行（拆块/顺序错乱）
    if s["header_year_rows"] == 0:
        return "A_cross_page_header"      # 行找到但表头年份不在同表（跨页）
    if s["qtr_mix"]:
        return "B_multi_header"           # 年度与季度列混杂
    return "C_other"


def main() -> int:
    fin = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
    miss = fin[fin.status == "unresolved_missing"].copy()
    print("待分类:", len(miss))
    rows = []
    for r in miss.itertuples(index=False):
        pdf = pick(r.stock, int(r.year), prefer_full=(r.source == "full_ann"))
        if pdf is None:
            rows.append({"stock": r.stock, "year": int(r.year),
                         "category": r.category, "cls": "F_no_pdf"})
            continue
        try:
            s = diagnose(pdf, int(r.year))
        except Exception as e:
            rows.append({"stock": r.stock, "year": int(r.year),
                         "category": r.category, "cls": f"G_err:{str(e)[:20]}"})
            continue
        rows.append({"stock": r.stock, "year": int(r.year), "category": r.category,
                     "pdf": pdf.name, **s, "cls": classify(s)})
    df = pd.DataFrame(rows)
    df["stock"] = df.stock.astype(str).str.zfill(6)
    df.to_csv(OUT / "p4_failure_taxonomy.csv", index=False, encoding="utf-8-sig")
    print(df.cls.value_counts().to_string())
    print()
    print(df.groupby("cls").size().to_string())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
