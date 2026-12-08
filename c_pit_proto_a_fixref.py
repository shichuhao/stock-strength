"""修正参考值：只取 12-31 报告期的归母净利润，再重算准确率。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
CACHE = OUT / "cache"


def fetch(code: str):
    f = CACHE / f"ak_annual_{code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    import akshare as ak
    try:
        d = ak.stock_financial_abstract(symbol=code)
        row = d[d["指标"].astype(str).str.contains("归母净利润", na=False)]
        out = {}
        if not row.empty:
            for k, v in row.iloc[0].items():
                ks = str(k)
                if re.fullmatch(r"20\d{2}1231", ks):
                    try:
                        out[ks[:4]] = float(v)
                    except Exception:
                        pass
    except Exception:
        out = {}
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v5.csv", dtype={"symbol": str})
    codes = sorted(d.symbol.unique())
    refs = {}
    with ThreadPoolExecutor(max_workers=6) as ex:
        for c, r in zip(codes, ex.map(fetch, codes)):
            refs[c] = r
    d["reference_annual"] = pd.to_numeric(
        pd.Series([refs.get(s, {}).get(str(int(y)))
                   for s, y in zip(d.symbol, d.year)]), errors="coerce")
    m = d.status == "parsed"
    d.loc[m, "rel_diff_annual"] = (
        (d.loc[m, "value"] - d.loc[m, "reference_annual"]).abs()
        / d.loc[m, "reference_annual"].abs().clip(lower=1.0))
    d.loc[m, "correct_annual"] = d.loc[m, "rel_diff_annual"] < 0.01
    d.to_csv(OUT / "proto_a_detail_v5.csv", index=False, encoding="utf-8-sig")

    rows = []
    for cat in ("delisted", "high_send", "ST", "normal"):
        s = d[d.category == cat]
        p = s[s.status == "parsed"]
        ok = p[p.correct_annual.eq(True)]
        gap = int(s.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum())
        rows.append({"category": cat, "years_expected": len(s),
                     "no_announcement_true": int(((s.status == "no_announcement")
                                                 & ~s.get("coverage_gap",
                                                          pd.Series(False, index=s.index))
                                                 .fillna(False)).sum()),
                     "coverage_gap": gap,
                     "parse_fail": int((s.status == "parse_fail").sum()),
                     "parsed": len(p), "correct": len(ok),
                     "accuracy": float(len(ok) / len(p)) if len(p) else None,
                     "parsed_rate": float(len(p) / (len(s) - gap)) if (len(s) - gap) else None})
    summ = pd.DataFrame(rows)
    summ.to_csv(OUT / "proto_a_final_by_category.csv", index=False, encoding="utf-8-sig")
    pa = d[d.status == "parsed"]
    oka = pa[pa.correct_annual.eq(True)]
    gap_all = int(d.get("coverage_gap", pd.Series(dtype=bool)).fillna(False).sum())
    summary = {
        "sample_n": int(d.symbol.nunique()),
        "years_expected_total": int(len(d)),
        "counts": {"no_announcement_true": int((d.status == "no_announcement").sum()) - gap_all,
                   "coverage_gap": gap_all,
                   "no_content": int((d.status == "no_content").sum()),
                   "parse_fail": int((d.status == "parse_fail").sum()),
                   "parsed": int(len(pa))},
        "accuracy_overall": float(len(oka) / len(pa)) if len(pa) else None,
        "by_category": summ.to_dict("records"),
        "note": ("参考值仅取 12-31 报告期（修正此前 Q1/Q3 覆盖年报的 bug）；"
                 "准确率为自动比对，非人工逐条核对"),
    }
    (OUT / "proto_a_final_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(summ.to_string(index=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "by_category"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
