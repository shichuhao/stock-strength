"""A3 汇总 + A2 抽检清单生成。

- 用 A1 结论修正错判：docs_agree=True 的"不匹配"应算解析正确（当前库为重述值）
- 计算修正后准确率与置信区间（Wilson）
- 生成 30 条分层抽检清单（供人工核对，含页码/表头/单位/值）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

d = pd.read_csv(OUT / "proto_a_detail_v8.csv", dtype={"symbol": str})
a1 = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})

# 把 A1 的判定合入
key = ["symbol", "year"]
a1_map = {(r.symbol, int(r.year)): r.verdict for r in a1.itertuples(index=False)}
d["a1_verdict"] = [a1_map.get((s, int(y))) for s, y in zip(d.symbol, d.year)]

parsed = d[d.status == "parsed"].copy()
parsed["correct_final"] = parsed.correct_annual.fillna(False)
# 互校确认解析正确 -> 改判为正确
mask_fix = parsed.a1_verdict.eq("consistent_parse_restated_ref")
parsed.loc[mask_fix, "correct_final"] = True

n_parsed = len(parsed)
n_correct = int(parsed.correct_final.sum())
n_confirmed_err = int(parsed.a1_verdict.eq("docs_differ").sum())
n_unresolved = int(parsed.a1_verdict.eq("cannot_compare").sum())


def wilson(k, n, z=1.96):
    if n == 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    ctr = (p + z * z / (2 * n)) / den
    hw = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, ctr - hw), min(1.0, ctr + hw))


lo, hi = wilson(n_correct, n_parsed)
lo_u, hi_u = wilson(n_correct + n_unresolved, n_parsed)  # 未决全对的上界

rows = []
for cat in ("delisted", "high_send", "ST", "normal"):
    s = parsed[parsed.category == cat]
    rows.append({"category": cat, "parsed": len(s),
                 "correct": int(s.correct_final.sum()),
                 "accuracy": round(float(s.correct_final.mean()), 4) if len(s) else None,
                 "confirmed_err": int(s.a1_verdict.eq("docs_differ").sum()),
                 "unresolved": int(s.a1_verdict.eq("cannot_compare").sum())})
tab = pd.DataFrame(rows)
tab.to_csv(OUT / "a3_by_category.csv", index=False, encoding="utf-8-sig")

# A2：30 条分层抽检
rng = np.random.default_rng(20261216)
parts = []
for cat, k in (("delisted", 8), ("high_send", 8), ("ST", 7), ("normal", 7)):
    s = parsed[parsed.category == cat]
    parts.append(s.sample(min(k, len(s)), random_state=int(rng.integers(1e6))))
audit = pd.concat(parts).head(30).copy()
audit["人工核对值"] = ""
audit["核对结论(正确/口径错/无法判断)"] = ""
audit["note"] = ""
cols = ["symbol", "category", "year", "notice_date", "value", "reference_annual",
        "a1_verdict", "unit_scale", "parse_page", "parse_header", "parse_row",
        "人工核对值", "核对结论(正确/口径错/无法判断)", "note"]
audit[[c for c in cols if c in audit.columns]].to_csv(
    OUT / "a2_audit_30.csv", index=False, encoding="utf-8-sig")

summary = {
    "parsed_total": n_parsed,
    "correct_after_reclass": n_correct,
    "accuracy_corrected": round(n_correct / n_parsed, 4),
    "wilson_ci": [round(lo, 4), round(hi, 4)],
    "upper_bound_if_unresolved_all_correct": round((n_correct + n_unresolved) / n_parsed, 4),
    "confirmed_errors": n_confirmed_err,
    "unresolved": n_unresolved,
    "note": ("correct_after_reclass 把 A1 双文档一致（当前库为重述值）的记录改判为正确；"
             "上限 = 未决记录全部正确的假设值，仍低于 95%"),
}
(OUT / "a3_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
print(tab.to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2))
print("抽检清单:", OUT / "a2_audit_30.csv", len(audit), "条")
