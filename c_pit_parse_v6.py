"""C-A 解析器 v6：段落识别 + 单位识别 + 完整扫描 + 修订记录。

修复优先级（按 Shi）：
1) 表头识别：只取"主要会计数据"页，排除分季度表
2) 单位识别：识别"单位：万元/千元/元"并归一
3) 分页完整性：最多扫描 20 页寻找目标段落
4) 修订版本：记录该年度全部年报公告（含更正/修订），保留首次值
（OCR 暂不引入）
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


def num_of(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    m = NUM.fullmatch(s)
    return float(s.replace(",", "")) if m else None


def parse_pdf(f: Path, want_section: str = "主要会计数据"):
    """返回 (value, unit_scale, section_found, page_idx)。"""
    try:
        import pdfplumber
        with pdfplumber.open(f) as pdf:
            pages = pdf.pages[:20]
            for pi, page in enumerate(pages):
                txt = (page.extract_text() or "").replace(" ", "")
                if want_section not in txt or "分季度" in txt.split(want_section)[0][-40:]:
                    continue
                m = UNIT_RE.search((page.extract_text() or ""))
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if "归属于上市公司股东的净利润" in c:
                                for c2 in cells[i + 1:]:
                                    v = num_of(c2)
                                    if v is not None:
                                        return v * scale, scale, True, pi
        return None, None, False, None
    except Exception:
        return None, None, False, None


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v5.csv", dtype={"symbol": str})
    rows = []
    for r in d.itertuples(index=False):
        rec = {"symbol": r.symbol, "category": r.category, "year": r.year,
               "notice_date": r.notice_date, "coverage_gap": getattr(r, "coverage_gap", False)}
        if r.status == "no_announcement":
            rec["status"] = "no_announcement"
            rows.append(rec); continue
        # 定位 PDF
        f_ann = CACHE / f"ann_{r.symbol}.json"
        lst = json.loads(f_ann.read_text(encoding="utf-8")) if f_ann.exists() else []
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        n_versions = len(cand)
        summ = [x for x in cand if "摘要" in (x.get("title") or "")]
        cand_sorted = sorted(summ or cand, key=lambda z: z["notice_date"])
        if not cand_sorted:
            rec["status"] = r.status
            rows.append(rec); continue
        p = PDFDIR / f"{cand_sorted[0]['art_code']}.pdf"
        if not p.exists():
            rec["status"] = "no_content"
            rows.append(rec); continue
        v, scale, found, pi = parse_pdf(p)
        rec["n_versions"] = n_versions
        rec["unit_scale"] = scale
        rec["section_page"] = pi
        if v is None:
            rec["status"] = "parse_fail"
            rec["fail_reason"] = "section_not_found" if not found else "row_not_found"
            rows.append(rec); continue
        rec.update(status="parsed", value=v)
        ref = r.reference_annual
        if pd.notna(ref) and float(ref) != 0:
            rec["reference"] = float(ref)
            rec["rel_diff"] = abs(v - float(ref)) / max(abs(float(ref)), 1.0)
            rec["correct"] = bool(rec["rel_diff"] < 0.01)
        rows.append(rec)
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "proto_a_detail_v6.csv", index=False, encoding="utf-8-sig")

    def stats(s):
        p = s[s.status == "parsed"]
        ok = p[p.get("correct").eq(True)] if "correct" in p else p.iloc[0:0]
        gap = int(s.coverage_gap.fillna(False).sum()) if "coverage_gap" in s else 0
        return {"years_expected": len(s),
                "no_announcement_true": int(((s.status == "no_announcement")
                                             & ~s.coverage_gap.fillna(False)).sum())
                if "coverage_gap" in s else int((s.status == "no_announcement").sum()),
                "coverage_gap": gap,
                "no_content": int((s.status == "no_content").sum()),
                "parse_fail": int((s.status == "parse_fail").sum()),
                "parsed": len(p), "correct": len(ok),
                "accuracy": float(len(ok) / len(p)) if len(p) else None}

    by_cat = {c: stats(out[out.category == c])
              for c in ("delisted", "high_send", "ST", "normal")}
    total = stats(out)
    summ = {"denominators": {"years_expected": len(out),
                             "available_announcements": len(out) - total["no_announcement_true"]
                             - total["coverage_gap"]},
            "total": total, "by_category": by_cat,
            "revision_versions_gt1": int((out.get("n_versions", pd.Series(dtype=int)) > 1).sum())}
    (OUT / "proto_a_summary_v6.json").write_text(
        json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
    print(pd.DataFrame([{"category": k, **v} for k, v in by_cat.items()]).to_string(index=False))
    print(json.dumps({k: v for k, v in summ.items() if k != "by_category"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
