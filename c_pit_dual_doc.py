"""双文档互校：同一年报的"摘要"与"正文"分别解析，比较数值是否一致。

目的：绕开"当前数据库 = 重述后数值"的污染，独立评估解析可靠性。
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
NUM = re.compile(r"-?[\d,]+\.\d{2}")


def num(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def grab(pdf: Path):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for page in doc.pages[:20]:
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if "归属于上市公司股东的净利润" in c and "扣除" not in c:
                                for c2 in cells[i + 1:]:
                                    v = num(c2)
                                    if v is not None:
                                        return v
        return None
    except Exception:
        return None


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v8.csv", dtype={"symbol": str})
    bad = d[(d.status == "parsed") & (d.correct_annual == False)]  # noqa: E712
    rows, both, same = [], 0, 0
    for _, r in bad.iterrows():
        f = CACHE / f"ann_{r.symbol}.json"
        if not f.exists():
            continue
        lst = json.loads(f.read_text(encoding="utf-8"))
        cand = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")]
        summ = [x for x in cand if "摘要" in x["title"]]
        full = [x for x in cand if "摘要" not in x["title"]]
        if not summ or not full:
            continue
        v1 = grab(PDFDIR / f"{summ[0]['art_code']}.pdf")
        v2 = grab(PDFDIR / f"{full[0]['art_code']}.pdf")
        if v1 is None or v2 is None:
            continue
        both += 1
        eq = abs(v1 - v2) / max(abs(v1), 1) < 1e-6
        same += int(eq)
        rows.append({"symbol": r.symbol, "year": int(r.year), "abstract": v1,
                     "full": v2, "same": bool(eq)})
    out = pd.DataFrame(rows)
    out.to_csv(OUT / "dual_doc_check.csv", index=False, encoding="utf-8-sig")
    res = {"comparable": both, "same": same,
           "same_rate": round(same / both, 4) if both else None}
    (OUT / "dual_doc_check.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    if both:
        print(out.head(10).to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
