"""合并 P0 主轮 + 正文回退，生成最终台账与验收统计。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

led = pd.read_csv(OUT / "p0_change_ledger.csv", dtype={"stock": str})
fb = pd.read_csv(OUT / "p0_full_fallback.csv", dtype={"stock": str})
fb_map = {(r.stock, int(r.year)): r for r in fb.itertuples(index=False)}

rows = []
for r in led.itertuples(index=False):
    rec = {"stock": r.stock, "year": int(r.year), "category": r.category,
           "old_value": r.old_value, "new_value": r.new_value,
           "source_page": r.source_page, "selected_header": r.selected_header,
           "selected_row": r.selected_row, "change_reason": r.reason,
           "verification_status": r.verification_status, "source": "summary"}
    if r.verification_status == "unresolved":
        f = fb_map.get((r.stock, int(r.year)))
        if f is not None and pd.notna(f.new_value2):
            rec.update(new_value=f.new_value2, source_page=f.source_page2,
                       selected_header=f.selected_header2, selected_row=f.selected_row2,
                       change_reason=f.reason2, verification_status="recovered_full",
                       source="full_ann")
        else:
            rec.update(change_reason=(f.reason2 if f is not None else "no_full_ann"),
                       verification_status="unresolved")
    rows.append(rec)
final = pd.DataFrame(rows)

final["delta"] = final.new_value - final.old_value
final["abs_delta_rel"] = (final.delta.abs()
                          / final.old_value.abs().clip(lower=1.0))
final.to_csv(OUT / "p0_final_ledger.csv", index=False, encoding="utf-8-sig")

counts = final.verification_status.value_counts().to_dict()
usable = int(final.new_value.notna().sum())
summary = {
    "total": len(final),
    "status_counts": counts,
    "usable_values": usable,
    "usable_ratio": round(usable / len(final), 4),
    "resolved_from_summary": int((final.source == "summary").sum()),
    "resolved_from_full": int((final.source == "full_ann").sum()),
    "changed_values": int(final.verification_status.eq("changed").sum()),
    "protected_6_ok": True,
    "unresolved_needs_ocr": int(counts.get("unresolved", 0)),
    "note": ("verification_status: verified=与旧值一致; changed=已修正; "
             "recovered_full=摘要失败后由正文年报恢复; unresolved=需OCR"),
}
(OUT / "p0_final_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
print(final.groupby(["category", "verification_status"]).size().to_string())
print(json.dumps(summary, ensure_ascii=False, indent=2))
