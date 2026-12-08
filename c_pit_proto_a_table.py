"""C-A 解析原型 v5：表格优先解析（PDF 已缓存，快速重跑）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"

NUMFULL = re.compile(r"-?[\d,]+\.?\d*")


def cell_num(c: str):
    s = (c or "").replace("\n", "").replace(" ", "")
    if re.fullmatch(r"-?[\d,]+\.\d{2}", s):
        return float(s.replace(",", ""))
    return None


def parse_table(f: Path):
    try:
        import pdfplumber
        with pdfplumber.open(f) as pdf:
            for page in pdf.pages[:8]:
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if "归属于上市公司股东的净利润" in c:
                                for c2 in cells[i + 1:]:
                                    v = cell_num(c2)
                                    if v is not None:
                                        return v
    except Exception:
        return None
    return None


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail.csv", dtype={"symbol": str})
    d["art_code"] = d.get("art_code")
    fixed = 0
    for i, r in d.iterrows():
        if r.status != "parse_fail":
            continue
        # 由年份+股票定位 PDF：用缓存公告列表反查
        code = r.symbol
        f_ann = OUT / "cache" / f"ann_{code}.json"
        if not f_ann.exists():
            continue
        lst = json.loads(f_ann.read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        cand = [x for x in cand if "摘要" in (x.get("title") or "")] or cand
        if not cand:
            continue
        p = PDFDIR / f"{cand[0]['art_code']}.pdf"
        if not p.exists():
            continue
        v = parse_table(p)
        if v is None:
            continue
        d.at[i, "status"] = "parsed"
        d.at[i, "value"] = v
        ref = r.reference if pd.notna(r.reference) else None
        if ref:
            d.at[i, "rel_diff"] = abs(v - ref) / max(abs(ref), 1.0)
            d.at[i, "correct"] = bool(d.at[i, "rel_diff"] < 0.01)
        fixed += 1
    d.to_csv(OUT / "proto_a_detail_v5.csv", index=False, encoding="utf-8-sig")

    rows = []
    for cat in ("delisted", "high_send", "ST", "normal"):
        s = d[d.category == cat]
        p = s[s.status == "parsed"]
        ok = p[p.get("correct").eq(True)] if "correct" in p else p.iloc[0:0]
        gap = int(s.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum())
        rows.append({"category": cat, "years_expected": len(s),
                     "no_announcement_true": int(((s.status == "no_announcement")
                                                 & ~s.get("coverage_gap",
                                                          pd.Series(False, index=s.index))
                                                 .fillna(False)).sum()),
                     "coverage_gap": gap,
                     "no_content": int((s.status == "no_content").sum()),
                     "parse_fail": int((s.status == "parse_fail").sum()),
                     "parsed": len(p), "correct": len(ok),
                     "accuracy": float(len(ok) / len(p)) if len(p) else None,
                     "parsed_rate": float(len(p) / (len(s) - gap)) if (len(s) - gap) else None})
    summ = pd.DataFrame(rows)
    summ.to_csv(OUT / "proto_a_by_category_v5.csv", index=False, encoding="utf-8-sig")
    pa = d[d.status == "parsed"]
    oka = pa[pa.get("correct").eq(True)] if "correct" in pa else pa.iloc[0:0]
    gap_all = int(d.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum())
    summary = {
        "table_extraction_fixed": fixed,
        "counts": {"no_announcement_true": int((d.status == "no_announcement").sum()) - gap_all,
                   "coverage_gap": gap_all,
                   "no_content": int((d.status == "no_content").sum()),
                   "parse_fail": int((d.status == "parse_fail").sum()),
                   "parsed": int(len(pa))},
        "accuracy_overall": float(len(oka) / len(pa)) if len(pa) else None,
        "by_category": summ.to_dict("records"),
    }
    (OUT / "proto_a_summary_v5.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(summ.to_string(index=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
