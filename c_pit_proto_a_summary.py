"""汇总 C-A 原型：区分"真无公告"与"公告列表被截断导致的覆盖缺口"。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
CACHE = OUT / "cache"

df = pd.read_csv(OUT / "proto_a_detail.csv", dtype={"symbol": str})
# 每只股票公告列表覆盖到的最早年份
earliest = {}
for f in CACHE.glob("ann_*.json"):
    code = f.stem.replace("ann_", "")
    lst = json.loads(f.read_text(encoding="utf-8"))
    if lst:
        earliest[code] = min(x["notice_date"][:4] for x in lst)
df["earliest_ann_year"] = df.symbol.map(earliest)
df["coverage_gap"] = (df.status == "no_announcement") & (
    df.year < df.earliest_ann_year.astype(float))

df.to_csv(OUT / "proto_a_detail.csv", index=False, encoding="utf-8-sig")

rows = []
for cat in ("delisted", "high_send", "ST", "normal"):
    d = df[df.category == cat]
    p = d[d.status == "parsed"].copy()
    ok = p[p.get("correct").eq(True)] if "correct" in p else p.iloc[0:0]
    rows.append({
        "category": cat,
        "years_expected": len(d),
        "no_announcement_true": int(((d.status == "no_announcement")
                                    & ~d.coverage_gap).sum()),
        "coverage_gap": int(d.coverage_gap.sum()),
        "no_content": int((d.status == "no_content").sum()),
        "parse_fail": int((d.status == "parse_fail").sum()),
        "parsed": len(p),
        "correct": len(ok),
        "accuracy": float(len(ok) / len(p)) if len(p) else None,
        "parsed_rate_of_available": float(len(p) / (len(d) - d.coverage_gap.sum()))
        if (len(d) - d.coverage_gap.sum()) else None,
    })
summ = pd.DataFrame(rows)
summ.to_csv(OUT / "proto_a_by_category.csv", index=False, encoding="utf-8-sig")

p_all = df[df.status == "parsed"]
ok_all = p_all[p_all.get("correct").eq(True)] if "correct" in p_all else p_all.iloc[0:0]
summary = {
    "years_expected_total": int(len(df)),
    "counts": {
        "no_announcement_true": int(((df.status == "no_announcement")
                                    & ~df.coverage_gap).sum()),
        "coverage_gap": int(df.coverage_gap.sum()),
        "no_content": int((df.status == "no_content").sum()),
        "parse_fail": int((df.status == "parse_fail").sum()),
        "parsed": int(len(p_all)),
    },
    "accuracy_overall": float(len(ok_all) / len(p_all)) if len(p_all) else None,
    "by_category": summ.to_dict("records"),
    "revision_observed": int(df.get("has_revision", pd.Series(dtype=bool))
                              .fillna(False).sum()),
}
(OUT / "proto_a_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
print(summ.to_string(index=False))
print(json.dumps({k: v for k, v in summary.items() if k != "by_category"},
                 ensure_ascii=False, indent=2))
