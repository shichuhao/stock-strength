"""坐标重建 v4：列优先（表头列 x 中心 + 标签行 y 区间双约束）。

步骤：
1) 列识别：优先竖线；无竖线则用数值 token 的 x 区间聚类
2) 表头：抽出 "YYYY年" 的 x 中心，排除 增减/季度 列
3) 标签行：左侧区域匹配归母净利润白名单，取该标签的 y 区间（可跨行）
4) 取值：y 区间内的数值 token，按 x 中心最接近目标年份列
5) 语义校验：白名单 + 黑名单（净资产/扣非/营业利润等）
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
CHG = ("增减", "同比", "变动")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度", "分季度")
GOOD = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润",
        "归属于母公司股东的净利润")
BAD = ("扣除", "非经常性损益", "净资产", "营业利润", "利润总额", "营业收入",
       "每股收益", "现金流量", "股东权益")


def vlines(page):
    """竖线 x 坐标（若存在）。"""
    xs = []
    for ln in page.lines:
        if abs(ln["x0"] - ln["x1"]) < 1.5:
            xs.append(round((ln["x0"] + ln["x1"]) / 2, 1))
    for rc in page.rects:
        if rc["width"] < 1.5:
            xs.append(round((rc["x0"] + rc["x1"]) / 2, 1))
    return sorted(set(xs))


def header_map(words, year):
    years, excl = [], []
    for w in words:
        m = YEAR.search(w["text"])
        if m and len(w["text"]) <= 8:
            years.append((int(m.group(1)), (w["x0"] + w["x1"]) / 2))
        if any(k in w["text"] for k in CHG + QTR):
            excl.append((w["x0"] + w["x1"]) / 2)
    hit = [xc for y, xc in years if y == year]
    return (hit[0] if hit else None), years, excl


def label_band(words, page_width):
    """左侧区域里归母净利润标签的 y 区间（允许跨两行）。"""
    left = [w for w in words if w["x0"] < page_width * 0.55]
    # 找含 "净利润" 的词；向前一行补 "归属于"
    cands = [w for w in left if "净利润" in w["text"]]
    for w in cands:
        band = [w]
        prev = [p for p in left if p["bottom"] <= w["top"] + 2
                and p["top"] > w["top"] - 26]
        if prev:
            band.append(max(prev, key=lambda p: p["top"]))
        text = "".join(sorted(band, key=lambda p: p["top"])[::-1][0]["text"]
                       for _ in range(1))
        txt = "".join(x["text"] for x in sorted(band, key=lambda p: p["top"]))
        # 逐词校验（合并两行文本）
        merged = "".join(p["text"] for p in sorted(band, key=lambda p: p["top"]))
        if any(g in merged for g in GOOD) or ("归属于" in merged and "净利润" in merged):
            if any(b in merged for b in BAD):
                return None, merged, "bad_keyword"
            top = min(p["top"] for p in band); bot = max(p["bottom"] for p in band)
            return (top, bot), merged, "ok"
    return None, "", "label_not_found"


def solve_page(page, year):
    words = page.extract_words()
    yc, years, excl = header_map(words, year)
    if yc is None:
        return {"stage": "S1_header", "ok": False,
                "why": "no_year_header", "years": sorted({y for y, _ in years})}
    band, label, why = label_band(words, page.width)
    if band is None:
        return {"stage": "S3_label", "ok": False, "why": why, "label": label}
    top, bot = band
    nums = [w for w in words if NUM.fullmatch(w["text"])
            and top - 4 <= (w["top"] + w["bottom"]) / 2 <= bot + 4]
    if not nums:
        return {"stage": "S4_value", "ok": False, "why": "no_numeric_in_band",
                "label": label, "band": [round(top, 1), round(bot, 1)]}
    # 排除增减/季度列
    pool = [w for w in nums
            if not any(abs((w["x0"] + w["x1"]) / 2 - e) < 24 for e in excl)]
    if not pool:
        return {"stage": "S4_value", "ok": False, "why": "all_excluded"}
    pick = min(pool, key=lambda w: abs((w["x0"] + w["x1"]) / 2 - yc))
    dx = abs((pick["x0"] + pick["x1"]) / 2 - yc)
    if dx > 110:
        return {"stage": "S4_value", "ok": False, "why": "column_too_far",
                "dx": round(dx, 1), "label": label}
    v = float(pick["text"].replace(",", ""))
    left = [w for w in words if w["x1"] <= pick["x0"] + 1
            and abs((w["top"] + w["bottom"]) / 2 - (pick["top"] + pick["bottom"]) / 2) < 8]
    if left and left[-1]["text"].strip() in ("-", "－", "−", "("):
        v = -abs(v)
    return {"stage": "OK", "ok": True, "value": v, "label": label[:50],
            "band": [round(top, 1), round(bot, 1)],
            "token": pick["text"], "dx": round(dx, 1),
            "n_years": len(years), "n_excl": len(excl)}


def pick_pdf(sym, year):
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


def main():
    tests = [("002663", 2012, "E1"), ("002288", 2011, "E1"),
             ("600823", 2021, "E2"), ("601699", 2022, "E2"),
             ("603369", 2019, "E4"), ("601699", 2020, "E4")]
    import pdfplumber
    out = []
    for sym, yr, kind in tests:
        pdf = pick_pdf(sym, yr)
        rec = {"stock": sym, "year": yr, "kind": kind}
        if not pdf:
            out.append({**rec, "ok": False, "stage": "no_pdf"}); continue
        best = None
        rank = {"OK": 9, "S4_value": 4, "S3_label": 3, "S1_header": 1}
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:30]):
                r = solve_page(page, yr)
                if best is None or rank.get(r.get("stage"), 0) > rank.get(best.get("stage"), 0):
                    best = {**r, "page": pi + 1}
                if r.get("ok"):
                    best = {**r, "page": pi + 1}
                    break
        out.append({**rec, **best})
    df = pd.DataFrame(out)
    df.to_csv(OUT / "coord_v4_6.csv", index=False, encoding="utf-8-sig")
    print(df.to_string(index=False))
    print("\n恢复:", int(df.ok.eq(True).sum()), "/", len(df))


if __name__ == "__main__":
    main()
