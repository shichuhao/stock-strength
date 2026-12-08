"""补修 v2：叙述文字模式 + 单位换算；NaN 安全回归检查。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
SCALE = {"元": 1.0, "千元": 1e3, "万元": 1e4, "亿元": 1e8}

# 叙述式："归属于上市公司股东的净利润为1137.93万元" / "为-27.68亿元"
TEXT_PAT = re.compile(
    r"归属于上市公司股东的净利润[^。；]{0,12}?(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)")


def text_extract(pdf: Path):
    import pdfplumber
    with pdfplumber.open(pdf) as doc:
        for pi, page in enumerate(doc.pages[:25]):
            t = (page.extract_text() or "").replace(" ", "")
            m = TEXT_PAT.search(t)
            if m:
                raw = float(m.group(1).replace(",", ""))
                unit = m.group(2)
                return {"raw_value": raw, "raw_unit": unit, "scale": SCALE[unit],
                        "std_value": raw * SCALE[unit], "page": pi + 1,
                        "source": "narrative", "evidence": m.group(0)[:60]}
    return {}


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v8.csv", dtype={"symbol": str})
    targets = [("000632", 2011), ("600579", 2023)]
    log = []
    for sym, yr in targets:
        r = d[(d.symbol == sym) & (d.year == yr)].iloc[0]
        lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
        summ = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{yr}年年度报告" in (x.get("title") or "")
                and "摘要" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")]
        if not summ:
            log.append({"symbol": sym, "year": yr, "status": "no_abstract"})
            continue
        info = text_extract(PDFDIR / f"{summ[0]['art_code']}.pdf")
        rec = {"symbol": sym, "year": yr, "before": r.value}
        rec.update(info if info else {"status": "unresolved",
                                      "note": "叙述中未找到带单位数值"})
        log.append(rec)
    print(pd.DataFrame(log).to_string(index=False))

    d2 = d.copy()
    for rec in log:
        if "std_value" not in rec:
            continue
        m = (d2.symbol == rec["symbol"]) & (d2.year == rec["year"])
        d2.loc[m, "value"] = rec["std_value"]
        d2.loc[m, "status"] = "parsed"
        d2.loc[m, "unit_scale"] = rec["scale"]
        d2.loc[m, "parse_page"] = rec["page"]
        d2.loc[m, "parse_row"] = rec["evidence"]
        # 与参考值比较（当前库）
        ref = d2.loc[m, "reference_annual"].iloc[0]
        if pd.notna(ref) and float(ref) != 0:
            rel = abs(rec["std_value"] - float(ref)) / abs(float(ref))
            d2.loc[m, "rel_diff_annual"] = rel
            d2.loc[m, "correct_annual"] = bool(rel < 0.01)
    d2.to_csv(OUT / "proto_a_detail_v9.csv", index=False, encoding="utf-8-sig")

    # NaN 安全回归
    same = np.isclose(d.value.to_numpy(float), d2.value.to_numpy(float),
                      rtol=0, atol=0, equal_nan=True)
    st_same = (d.status.to_numpy(str) == d2.status.to_numpy(str))
    mask_target = np.array([(s, int(y)) in targets for s, y in zip(d.symbol, d.year)])
    changed = (~same | ~st_same) & ~mask_target
    print("\n回归：非目标记录变化数 =", int(changed.sum()))
    if changed.sum():
        idx = np.where(changed)[0][:5]
        print(d.iloc[idx][["symbol", "year", "value", "status"]].to_string(index=False))
    print("\n两条修复后:")
    print(d2[d2.symbol.isin(["000632", "600579"])][
        ["symbol", "year", "value", "reference_annual", "rel_diff_annual",
         "correct_annual", "parse_row"]].to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
