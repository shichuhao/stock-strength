"""坐标重建原型 v2：行组合并 + 年份列中心分配。

针对 E1/E2/E4 的机制：
- 行名被拆成两行（"归属于上市公司股东" / "的净利润（元）"），数值在第二行
- 数值与表头年份的 x 中心对齐，中间夹着"增减(%)"列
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
YEAR = re.compile(r"(20\d{2})\s*年")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度")
CHG = ("增减", "同比")


def cluster(words, ratio=0.35, gap=6.0):
    ws = sorted(words, key=lambda w: (w["top"], w["x0"]))
    rows, cur = [], []
    for w in ws:
        if not cur:
            cur = [w]; continue
        top = min(x["top"] for x in cur); bot = max(x["bottom"] for x in cur)
        ov = min(bot, w["bottom"]) - max(top, w["top"])
        h = max(1, min(bot - top, w["bottom"] - w["top"]))
        if ov > ratio * h or (w["top"] - bot) < gap:
            cur.append(w)
        else:
            rows.append(cur); cur = [w]
    if cur:
        rows.append(cur)
    for r in rows:
        r.sort(key=lambda w: w["x0"])
    return rows


def text_of(r):
    return "".join(w["text"] for w in r).replace(" ", "")


def year_cols(rows):
    """所有含 'YYYY年' 的 token -> [(year, center_x)]；并标记增减/季度列 x 中心。"""
    years, excl = [], []
    for r in rows:
        for w in r:
            m = YEAR.search(w["text"])
            if m and len(w["text"]) <= 8:
                years.append((int(m.group(1)), (w["x0"] + w["x1"]) / 2))
            if any(k in w["text"] for k in CHG + QTR):
                excl.append((w["x0"] + w["x1"]) / 2)
    return years, excl


def nearest_year(cx, years, excl):
    if any(abs(cx - e) < 26 for e in excl):
        return None
    if not years:
        return None
    y, xc = min(years, key=lambda t: abs(cx - t[1]))
    return y if abs(cx - xc) < 90 else None


def find_value(rows, year: int):
    years, excl = year_cols(rows)
    if not any(y == year for y, _ in years):
        return {"ok": False, "why": "no_year_header", "years": sorted({y for y, _ in years})}
    for i, r in enumerate(rows):
        t = text_of(r)
        if "净利润" not in t or "扣除" in t:
            continue
        prev_t = text_of(rows[i - 1]) if i > 0 else ""
        # 行名可能被拆：与上一行合并判断，但必须同时含"归属于"与"股东的净利润"或"母公司"
        merged = prev_t + t if ("归属于" in prev_t and "归属于" not in t) else t
        if "扣除" in merged:
            continue
        is_parent = ("归属于" in merged and ("股东的净利润" in merged or "母公司" in merged))
        if not is_parent:
            continue
        nums = [w for w in r if NUM.fullmatch(w["text"])]
        if not nums and i > 0:
            nums = [w for w in rows[i - 1] if NUM.fullmatch(w["text"])]
        picked = None
        for w in nums:
            cx = (w["x0"] + w["x1"]) / 2
            if nearest_year(cx, years, excl) == year:
                picked = w; break
        if picked is None:
            continue
        v = float(picked["text"].replace(",", ""))
        left = [w for w in r if w["x1"] <= picked["x0"] + 1]
        if left and left[-1]["text"].strip() in ("-", "－", "−", "("):
            v = -abs(v)
        return {"ok": True, "value": v, "label": merged[:60],
                "token": picked["text"], "x": round((picked["x0"] + picked["x1"]) / 2, 1),
                "year_cols": len(years), "excl_cols": len(excl)}
    return {"ok": False, "why": "no_label_row"}


def pick_pdf(sym: str, year: int):
    lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
    cand = [x for x in lst
            if "年度报告" in (x.get("title") or "")
            and f"{year}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")]
    for x in ([y for y in cand if "摘要" in (y.get("title") or "")] or cand):
        p = PDFDIR / f"{x['art_code']}.pdf"
        if p.exists():
            return p
    return None


def main() -> int:
    tests = [("002288", 2011, "E1"), ("002663", 2012, "E1"),
             ("600823", 2021, "E2"), ("601699", 2022, "E2"),
             ("603369", 2019, "E4"), ("601699", 2020, "E4")]
    import pdfplumber
    out = []
    for sym, yr, kind in tests:
        pdf = pick_pdf(sym, yr)
        rec = {"stock": sym, "year": yr, "kind": kind}
        if pdf is None:
            out.append({**rec, "ok": False, "why": "no_pdf"}); continue
        with pdfplumber.open(pdf) as doc:
            hit = None
            for pi, page in enumerate(doc.pages[:30]):
                rows = cluster(page.extract_words())
                r = find_value(rows, yr)
                if r.get("ok"):
                    r["page"] = pi + 1
                    hit = r
                    break
            out.append({**rec, **(hit or {"ok": False, "why": "not_found"})})
    df = pd.DataFrame(out)
    df.to_csv(OUT / "coord_proto6.csv", index=False, encoding="utf-8-sig")
    print(df.to_string(index=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
