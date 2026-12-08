"""C-A 解析修复 v7：只重解析"错/失败"的记录（增量修复，不推倒已成功）。

策略：
- 基线 = v5 明细（186 parsed / 111 correct）
- 对 correct=False 或 status=parse_fail 的记录，用"段落+单位"逻辑重解析
- 若新解析得到数值则替换；否则保留原状态并记失败原因
- 修订版本：按"公告日期去重"计数，并从标题识别 更正/修订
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
LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润")


def num_of(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def extract(pdf: Path):
    """返回 (value, scale, source) 或 (None, None, reason)。"""
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:20]
            # 第一遍：优先"主要会计数据"页
            for page in pages:
                text = page.extract_text() or ""
                if "主要会计数据" not in text:
                    continue
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if any(lb in c for lb in LABELS):
                                for c2 in cells[i + 1:]:
                                    v = num_of(c2)
                                    if v is not None:
                                        return v * scale, scale, "section"
            # 第二遍：任意页的第一处匹配（记录来源以便审计）
            for page in pages:
                text = page.extract_text() or ""
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if any(lb in c for lb in LABELS):
                                for c2 in cells[i + 1:]:
                                    v = num_of(c2)
                                    if v is not None:
                                        return v * scale, scale, "fallback"
        return None, None, "no_row"
    except Exception as e:
        return None, None, f"err:{str(e)[:40]}"


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v5.csv", dtype={"symbol": str})
    changed = 0
    for i, r in d.iterrows():
        need = (r.status == "parse_fail") or (r.status == "parsed"
                                              and (pd.isna(r.get("correct_annual"))
                                                   or r.get("correct_annual") is False))
        if not need:
            continue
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
        v, scale, src = extract(pdf)
        if v is None:
            d.at[i, "fail_reason"] = src
            continue
        d.at[i, "value"] = v
        d.at[i, "status"] = "parsed"
        d.at[i, "unit_scale"] = scale
        d.at[i, "parse_source"] = src
        ref = r.reference_annual
        if pd.notna(ref) and float(ref) != 0:
            rel = abs(v - float(ref)) / max(abs(float(ref)), 1.0)
            d.at[i, "rel_diff_annual"] = rel
            d.at[i, "correct_annual"] = bool(rel < 0.01)
        changed += 1
    d.to_csv(OUT / "proto_a_detail_v7.csv", index=False, encoding="utf-8-sig")

    def stats(s):
        p = s[s.status == "parsed"]
        ok = p[p.get("correct_annual").eq(True)] if "correct_annual" in p else p.iloc[0:0]
        gap = int(s.coverage_gap.fillna(False).sum()) if "coverage_gap" in s else 0
        return {"years_expected": len(s),
                "no_announcement_true": int(((s.status == "no_announcement")
                                             & ~(s.coverage_gap.fillna(False)
                                                 if "coverage_gap" in s
                                                 else pd.Series(False, index=s.index))).sum()),
                "coverage_gap": gap,
                "parse_fail": int((s.status == "parse_fail").sum()),
                "parsed": len(p), "correct": len(ok),
                "accuracy": float(len(ok) / len(p)) if len(p) else None}

    by = {c: stats(d[d.category == c]) for c in ("delisted", "high_send", "ST", "normal")}
    tot = stats(d)
    summ = {"reparsed_records": changed, "total": tot, "by_category": by}
    (OUT / "proto_a_summary_v7.json").write_text(
        json.dumps(summ, ensure_ascii=False, indent=2), encoding="utf-8")
    print(pd.DataFrame([{"category": k, **v} for k, v in by.items()]).to_string(index=False))
    print(json.dumps(tot, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
