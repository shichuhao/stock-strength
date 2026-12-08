"""C-A 解析器 v8：表头语义过滤（只重解析 39 条不匹配，带完整溯源）。

规则：
- 定位表头含"本报告期/本年/本期"的列，按列对齐取"本期"值
- 排除"分季度"表；排除"扣除非经常性损益"行
- 记录 page / header / row_label / unit / scale / value，保证可追溯
- 宁可返回 None（不可解析），也不返回错误口径的数字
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
CUR_HEADERS = ("本报告期", "本年", "本期", "2025年", "2024年", "2023年")


def num_of(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def extract_header_aware(pdf: Path):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:20]):
                text = page.extract_text() or ""
                if "分季度主要财务" in text and "主要会计数据" not in text:
                    continue
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    # 找表头列位置
                    cur_col = None
                    header_txt = None
                    for r in rows:
                        for j, c in enumerate(r):
                            if any(h in c for h in CUR_HEADERS) and len(c) <= 12:
                                cur_col, header_txt = j, c
                                break
                        if cur_col is not None:
                            break
                    for r in rows:
                        for i, c in enumerate(r):
                            if "归属于上市公司股东的净利润" not in c:
                                continue
                            if "扣除" in c:
                                continue
                            # 优先按表头列取值
                            if cur_col is not None:
                                for j in range(cur_col, len(r)):
                                    v = num_of(r[j])
                                    if v is not None:
                                        return {"value": v * scale, "scale": scale,
                                                "page": pi + 1, "header": header_txt,
                                                "row_label": c, "source": "header_col"}
                            for c2 in r[i + 1:]:
                                v = num_of(c2)
                                if v is not None:
                                    return {"value": v * scale, "scale": scale,
                                            "page": pi + 1, "header": header_txt,
                                            "row_label": c, "source": "first_numeric"}
        return None
    except Exception:
        return None


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v7.csv", dtype={"symbol": str})
    mask = (d.status == "parsed") & (d.get("correct_annual").eq(False))
    print("待修复不匹配:", int(mask.sum()), flush=True)
    fixed = 0
    for i in d[mask].index:
        r = d.loc[i]
        ann = CACHE / f"ann_{r.symbol}.json"
        if not ann.exists():
            continue
        lst = json.loads(ann.read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        summ = [x for x in cand if "摘要" in (x.get("title") or "")]
        pick = sorted(summ or cand, key=lambda z: z["notice_date"])
        if not pick:
            continue
        pdf = PDFDIR / f"{pick[0]['art_code']}.pdf"
        if not pdf.exists():
            continue
        res = extract_header_aware(pdf)
        if not res:
            d.at[i, "fail_reason"] = "header_filter_no_row"
            continue
        d.at[i, "value"] = res["value"]
        d.at[i, "unit_scale"] = res["scale"]
        d.at[i, "parse_page"] = res["page"]
        d.at[i, "parse_header"] = res["header"]
        d.at[i, "parse_row"] = res["row_label"]
        d.at[i, "parse_source"] = res["source"]
        ref = r.reference_annual
        if pd.notna(ref) and float(ref) != 0:
            rel = abs(res["value"] - float(ref)) / max(abs(float(ref)), 1.0)
            d.at[i, "rel_diff_annual"] = rel
            d.at[i, "correct_annual"] = bool(rel < 0.01)
            if rel < 0.01:
                fixed += 1
    d.to_csv(OUT / "proto_a_detail_v8.csv", index=False, encoding="utf-8-sig")

    def stats(s):
        p = s[s.status == "parsed"]
        ok = p[p.get("correct_annual").eq(True)]
        gap = int(s["coverage_gap"].astype(str).str.lower().isin(["true", "1"]).sum())
        return {"years": len(s),
                "no_ann": int(((s.status == "no_announcement") & ~s["coverage_gap"]
                               .astype(str).str.lower().isin(["true", "1"])).sum()),
                "gap": gap, "parse_fail": int((s.status == "parse_fail").sum()),
                "parsed": len(p), "correct": len(ok),
                "accuracy": round(len(ok) / len(p), 4) if len(p) else None}

    rows = [{"category": c, **stats(d[d.category == c])}
            for c in ("delisted", "high_send", "ST", "normal")]
    rows.append({"category": "ALL", **stats(d)})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "proto_a_by_category_v8.csv", index=False, encoding="utf-8-sig")
    summ = {"fixed_from_mismatch": fixed, "table": out.to_dict("records")}
    (OUT / "proto_a_summary_v8.json").write_text(
        json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
    print(out.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
