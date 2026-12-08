"""P0：193 条批量重解析（年度列选择 + 季度表拦截 + 扣非排除 + unresolved）。

产出 A: p0_change_ledger.csv —— old/new/page/header/row/reason/verification
产出 B: p0_scan_provenance.csv —— 12 条扫描件的旧值来源审计
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"

UNIT_RE = re.compile(r"单位\s*[:：]\s*(?:人民币)?\s*(元|万元|千元|亿元)")
SCALE = {"元": 1.0, "千元": 1e3, "万元": 1e4, "亿元": 1e8}
NUM = re.compile(r"-?[\d,]+\.\d{2}")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度", "分季度")
CUR = ("本报告期", "本年", "本期")
NARR = re.compile(r"归属于上市公司股东的净利润[^。；]{0,12}?(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)")


def num(s):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def extract(pdf: Path, year: int):
    """返回 dict(value, page, header, row, reason) 或 unresolved。"""
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:25]
            for pi, page in enumerate(pages):
                text = page.extract_text() or ""
                if "归属于上市公司股东的净利润" not in text:
                    continue
                m = UNIT_RE.search(text)
                unit = m.group(1) if m else "元"
                scale = SCALE.get(unit, 1.0)
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    flat = " ".join(" ".join(r) for r in rows)
                    if any(q in flat for q in QTR):
                        continue  # 季度表
                    col, hdr = None, None
                    for r in rows:
                        for j, c in enumerate(r):
                            if f"{year}年" in c or any(h == c for h in CUR):
                                col, hdr = j, c
                                break
                        if col is not None:
                            break
                    for r in rows:
                        for i, c in enumerate(r):
                            if "归属于上市公司股东的净利润" not in c or "扣除" in c:
                                continue
                            if col is not None and col < len(r):
                                v = num(r[col])
                                if v is None:
                                    for j in range(col + 1, len(r)):
                                        v = num(r[j])
                                        if v is not None:
                                            break
                                if v is not None:
                                    return {"value": v * scale, "page": pi + 1,
                                            "header": hdr or "", "row": c,
                                            "reason": "year_column", "unit": unit}
                            for c2 in r[i + 1:]:
                                v = num(c2)
                                if v is not None:
                                    return {"value": v * scale, "page": pi + 1,
                                            "header": hdr or "", "row": c,
                                            "reason": "first_numeric", "unit": unit}
            # 叙述式回退
            for pi, page in enumerate(pages):
                t = (page.extract_text() or "").replace(" ", "")
                mm = NARR.search(t)
                if mm:
                    raw = float(mm.group(1).replace(",", ""))
                    u = mm.group(2)
                    return {"value": raw * SCALE[u], "page": pi + 1, "header": "narrative",
                            "row": "归属于上市公司股东的净利润", "reason": "narrative",
                            "unit": u}
        return {"value": None, "reason": "unresolved_no_pattern"}
    except Exception as e:
        return {"value": None, "reason": f"err:{str(e)[:30]}"}


def pick_pdf(sym: str, year: int):
    f = CACHE / f"ann_{sym}.json"
    if not f.exists():
        return None
    lst = json.loads(f.read_text(encoding="utf-8"))
    cand = [x for x in lst
            if "年度报告" in (x.get("title") or "")
            and f"{year}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")]
    summ = [x for x in cand if "摘要" in (x.get("title") or "")]
    for x in (summ or cand):
        p = PDFDIR / f"{x['art_code']}.pdf"
        if p.exists():
            return p
    return None


def work(row):
    sym, yr = row["symbol"], int(row["year"])
    pdf = pick_pdf(sym, yr)
    if pdf is None:
        return {**row, "new_value": None, "reason": "no_pdf"}
    r = extract(pdf, yr)
    return {**row, "new_value": r.get("value"), "source_page": r.get("page"),
            "selected_header": r.get("header"), "selected_row": r.get("row"),
            "reason": r.get("reason"), "unit": r.get("unit")}


def main() -> int:
    d = pd.read_csv(OUT / "proto_a_detail_v9.csv", dtype={"symbol": str})
    p = d[d.status == "parsed"].copy()
    jobs = [{"symbol": r.symbol, "year": int(r.year), "category": r.category,
             "old_value": r.value} for r in p.itertuples(index=False)]
    print("重解析:", len(jobs), flush=True)
    res = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for k, out in enumerate(ex.map(work, jobs), 1):
            res.append(out)
            if k % 40 == 0:
                print(f"  {k}/{len(jobs)}", flush=True)
    led = pd.DataFrame(res)
    led["stock"] = led.symbol.astype(str).str.zfill(6)

    def status(r):
        if pd.isna(r.new_value):
            return "unresolved"
        if pd.isna(r.old_value):
            return "newly_parsed"
        return "verified" if abs(r.new_value - r.old_value) < 1 else "changed"
    led["verification_status"] = led.apply(status, axis=1)
    led.to_csv(OUT / "p0_change_ledger.csv", index=False, encoding="utf-8-sig")

    # 回归保护集
    protect = {("002288", 2013): 46079587.57, ("002288", 2014): 6800912.83,
               ("000632", 2011): 11379300.0, ("600579", 2023): -2768000000.0,
               ("000752", 2020): 14052996.41, ("000752", 2021): -14372990.07}
    reg = []
    for (s, y), want in protect.items():
        got = led[(led.stock == s) & (led.year == y)].new_value
        got = float(got.iloc[0]) if len(got) and pd.notna(got.iloc[0]) else None
        ok = got is not None and abs(got - want) / max(abs(want), 1) < 0.01
        reg.append({"stock": s, "year": y, "expected": want, "got": got, "ok": ok})

    # 扫描件来源审计：摘要文本层无目标行的记录
    scan_rows = []
    for s, y in zip(led.stock, led.year):
        pdf = pick_pdf(s, int(y))
        if pdf is None:
            continue
        try:
            import pdfplumber
            with pdfplumber.open(pdf) as doc:
                has = any("归属于上市公司股东的净利润" in (pg.extract_text() or "")
                          for pg in doc.pages[:25])
        except Exception:
            has = False
        if not has:
            old = led[(led.stock == s) & (led.year == y)].old_value.iloc[0]
            scan_rows.append({"stock": s, "year": int(y), "old_value": old,
                              "summary_has_label": False,
                              "provenance": "unknown", "status": "unverified"})
    pd.DataFrame(scan_rows).to_csv(OUT / "p0_scan_provenance.csv",
                                   index=False, encoding="utf-8-sig")

    summary = {
        "total": len(led),
        "status_counts": led.verification_status.value_counts().to_dict(),
        "reason_counts": led.reason.value_counts().to_dict(),
        "regression_protect": {"all_ok": all(r["ok"] for r in reg), "detail": reg},
        "scan_records": len(scan_rows),
    }
    (OUT / "p0_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
    print(pd.DataFrame(reg).to_string(index=False))
    print(json.dumps({k: v for k, v in summary.items() if k != "regression_protect"},
                     ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
