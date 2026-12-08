"""10 条确认错误的逐条归因：输出表格上下文（页码/表头/行/数值列）。"""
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


def num(s):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def dump(pdf: Path, limit=3):
    """返回所有含目标行的表格上下文。"""
    hits = []
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:25]):
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    for ri, r in enumerate(rows):
                        for i, c in enumerate(r):
                            if "归属于上市公司股东的净利润" in c and "扣除" not in c:
                                heads = rows[max(0, ri - 2):ri]
                                hits.append({"page": pi + 1, "header": heads,
                                             "row": r[:6], "label_col": i})
    except Exception:
        pass
    return hits[:limit]


def main() -> int:
    a1 = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})
    err = a1[a1.verdict == "docs_differ"]
    print("确认错误:", len(err))
    rows = []
    for _, r in err.iterrows():
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        summ = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "摘要" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")][:1]
        ctx = dump(PDFDIR / f"{summ[0]['art_code']}.pdf") if summ else []
        rows.append({"symbol": r.symbol, "year": int(r.year),
                     "parsed_abstract": r.parsed_abstract, "full_value": r.full_value,
                     "abstract_date": r.get("abstract_date"),
                     "n_revision": r.n_revision_ann,
                     "context": json.dumps(ctx, ensure_ascii=False)[:600]})
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "a4_errors_context.csv", index=False, encoding="utf-8-sig")
    for _, r in df.iterrows():
        print(f"\n{r.symbol} {r.year}: parsed={r.parsed_abstract} full={r.full_value} "
              f"rev={r.n_revision}")
        print("  ", r.context[:300])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
