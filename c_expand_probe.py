"""可行性探测（只读）：87 条 conditional/none 与 52 条 excluded 的 D4 原文可定位性。

只扫描年报前 30 页（主要会计数据/合并利润表所在区），不改任何数据。
输出 output/c_pit/expansion_probe.csv
"""
from __future__ import annotations

import re
from pathlib import Path

import pandas as pd
import pymupdf

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
b["stock_code"] = b["stock_code"].str.zfill(6)

NUM = re.compile(r"-?[\d,]+\.\d{2}")
LABEL_PAT = re.compile(r"归属于.{0,14}净利润")


def to_num(s: str):
    s = s.replace(",", "").replace("−", "-").replace("－", "-")
    try:
        return float(s)
    except Exception:
        return None


def probe(row):
    p = PDF / f"{row.source_document}.pdf"
    rec = dict(stock_code=row.stock_code, fiscal_year=int(row.fiscal_year),
               group=row.dim_eligibility, key=row.key, pdf=p.exists(),
               pages=0, label_lines=0, matched=False, best_line="", best_page=None,
               best_val=None, n_candidates=0)
    if not p.exists():
        return rec
    try:
        doc = pymupdf.open(p)
        rec["pages"] = min(doc.page_count, 120)
        l1 = row.L1_parse_value if pd.notna(row.L1_parse_value) else float("nan")
        for i in range(rec["pages"]):
            txt = doc[i].get_text() or ""
            lines = txt.split("\n")
            for j, ln in enumerate(lines):
                if not LABEL_PAT.search(ln):
                    continue
                win = lines[j:j + 3]
                nums = [to_num(x) for w in win for x in NUM.findall(w)]
                nums = [x for x in nums if x is not None]
                if not nums:
                    continue
                rec["label_lines"] += 1
                rec["n_candidates"] += len(nums)
                if pd.notna(l1) and any(abs(x - l1) <= max(0.01, abs(l1) * 1e-9) for x in nums):
                    rec["matched"] = True
                    rec["best_line"] = " | ".join(w.strip()[:80] for w in win if w.strip())[:200]
                    rec["best_page"] = i + 1
                    rec["best_val"] = nums[0]
                    doc.close()
                    return rec
                if not rec["best_line"]:
                    rec["best_line"] = " | ".join(w.strip()[:80] for w in win if w.strip())[:200]
                    rec["best_page"] = i + 1
                    rec["best_val"] = nums[0]
        doc.close()
    except Exception as e:  # noqa
        rec["best_line"] = f"ERR:{str(e)[:60]}"
    return rec


sub = b[b.dim_eligibility.isin(["conditional", "excluded"])].copy()
rows = [probe(r) for r in sub.itertuples(index=False)]
df = pd.DataFrame(rows)
df.to_csv(OUT / "expansion_probe.csv", index=False, encoding="utf-8-sig")

for g in ["conditional", "excluded"]:
    s = df[df.group == g]
    print(f"== {g}: n={len(s)} pdf={int(s.pdf.sum())} label_found={int((s.label_lines>0).sum())} "
          f"matched_L1={int(s.matched.sum())}")
print("conditional by: matched / label_found / pdf", 
      df[df.group == "conditional"].matched.sum(),
      (df[df.group == "conditional"].label_lines > 0).sum(),
      df[df.group == "conditional"].pdf.sum())
print("excluded by: matched / label_found / pdf",
      df[df.group == "excluded"].matched.sum(),
      (df[df.group == "excluded"].label_lines > 0).sum(),
      df[df.group == "excluded"].pdf.sum())
