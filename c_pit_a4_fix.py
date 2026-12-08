"""A4 修复 v9：仅对 10 条确认错误做最小修复。

修复规则（通用但只作用于这 10 条）：
1) 按表头年份映射列：表头含 "2013年" 等 -> 取该列；无则退回首个数
2) 跳过"分季度"表（表头含 第一季度/第二季度…）
3) 单位识别（万元/千元/亿元）并归一
4) 无法定位表格 -> 保留 parse_fail 原因，交 OCR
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

UNIT_RE = re.compile(r"单位\s*[:：]\s*(?:人民币)?\s*(元|万元|千元|亿元)")
SCALE = {"元": 1.0, "千元": 1e3, "万元": 1e4, "亿元": 1e8}
NUM = re.compile(r"-?[\d,]+\.\d{2}")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度")


def num(s):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def extract_year_col(pdf: Path, year: int):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:25]):
                text = page.extract_text() or ""
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    flat = " ".join(" ".join(r) for r in rows)
                    if any(q in flat for q in QTR) and "年度" not in flat:
                        continue
                    # 表头年份列
                    col = None
                    for r in rows:
                        for j, c in enumerate(r):
                            if f"{year}年" in c or c.strip() == f"{year}":
                                col = j
                                break
                        if col is not None:
                            break
                    for r in rows:
                        for i, c in enumerate(r):
                            if "归属于上市公司股东的净利润" not in c or "扣除" in c:
                                continue
                            if col is not None and col < len(r):
                                v = num(r[col])
                                if v is None:
                                    for j in range(col + 1, len(r)):
                                        v = num(r[j])
                                        if v is not None:
                                            break
                                if v is not None:
                                    return v * scale, scale, pi + 1, "year_col", c
                            for c2 in r[i + 1:]:
                                v = num(c2)
                                if v is not None:
                                    return v * scale, scale, pi + 1, "first_numeric", c
        return None, None, None, "no_table", None
    except Exception as e:
        return None, None, None, f"err:{str(e)[:30]}", None


def main() -> int:
    a1 = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})
    err = a1[a1.verdict == "docs_differ"].copy()
    print("修复目标:", len(err))
    rows = []
    for _, r in err.iterrows():
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        summ = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "摘要" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")]
        pdf = PDFDIR / f"{summ[0]['art_code']}.pdf" if summ else None
        v, scale, page, src, label = (extract_year_col(pdf, int(r.year))
                                      if pdf and pdf.exists() else (None,) * 5)
        ref_full = r.full_value
        rec = {"symbol": r.symbol, "year": int(r.year), "old_value": r.parsed_abstract,
               "full_value": ref_full, "new_value": v, "unit_scale": scale,
               "page": page, "source": src, "row_label": label}
        if v is not None and pd.notna(ref_full) and float(ref_full) != 0:
            rec["rel_diff"] = abs(v - float(ref_full)) / max(abs(float(ref_full)), 1.0)
            rec["fixed"] = bool(rec["rel_diff"] < 0.01)
        else:
            rec["fixed"] = False
        rows.append(rec)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "a4_fix_attempt.csv", index=False, encoding="utf-8-sig")
    print(out[["symbol", "year", "old_value", "full_value", "new_value", "source",
               "fixed"]].to_string(index=False))
    print("\n修复成功:", int(out.fixed.sum()), "/", len(out))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
