"""合并 v11 + 正文回退，生成最终可用集与四类状态。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

v = pd.read_csv(OUT / "p0_v11_ledger.csv", dtype={"stock": str})
f = pd.read_csv(OUT / "step1_full_fallback.csv", dtype={"stock": str})
fmap = {(r.stock, int(r.year)): r for r in f.itertuples(index=False)}

rows = []
for r in v.itertuples(index=False):
    rec = {"stock": r.stock, "year": int(r.year), "category": r.category,
           "value": r.v11_value if pd.notna(r.v11_value) else None,
           "source_page": r.v11_page, "selected_header": r.v11_header,
           "selected_row": r.v11_row, "source": "summary", "status": r.v11_reason}
    if rec["value"] is None:
        x = fmap.get((r.stock, int(r.year)))
        if x is not None and pd.notna(x.new_value):
            rec.update(value=x.new_value, source_page=x.source_page,
                       selected_header=x.selected_header, selected_row=x.selected_row,
                       source="full_ann", status=x.status)
        elif x is not None:
            rec.update(status=x.status, source="full_ann")
    rows.append(rec)
df = pd.DataFrame(rows)
df.to_csv(OUT / "c_pit_final_ledger.csv", index=False, encoding="utf-8-sig")

counts = df.status.value_counts().to_dict()
usable = int(df.value.notna().sum())
summary = {
    "total": len(df),
    "status_counts": counts,
    "usable": usable,
    "usable_ratio": round(usable / len(df), 4),
    "by_category": {c: {"total": int((df.category == c).sum()),
                        "usable": int(df[df.category == c].value.notna().sum())}
                    for c in ("delisted", "high_send", "ST", "normal")},
    "note": ("recovered_full/narrative=正文恢复；unresolved_scan=扫描件需OCR；"
             "unresolved_missing=文本有但未可靠命中"),
}
(OUT / "c_pit_final_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                              encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
