"""坐标重建 v3：四步算法（数值行 → 标签块 → 中心归属 → 语义校验）。

只跑 6 条机制验证，不批量、不写库。输出完整证据链。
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
# 语义白名单/黑名单
GOOD = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润",
        "归属于母公司股东的净利润")
BAD = ("扣除", "非经常性损益", "净资产", "营业利润", "利润总额", "营业收入",
       "每股收益", "现金流量")


def cluster(words, ratio=0.35, gap=5.0):
    ws = sorted(words, key=lambda w: (w["top"], w["x0"]))
    rows, cur = [], []
    for w in ws:
        if not cur:
            cur = [w]; continue
        top = min(x["top"] for x in cur); bot = max(x["bottom"] for x in cur)
        ov = min(bot, w["bottom"]) - max(top, w["top"])
        h = max(1.0, min(bot - top, w["bottom"] - w["top"]))
        if ov > ratio * h or (w["top"] - bot) < gap:
            cur.append(w)
        else:
            rows.append(cur); cur = [w]
    if cur:
        rows.append(cur)
    out = []
    for r in rows:
        r.sort(key=lambda w: w["x0"])
        out.append({"words": r, "top": min(w["top"] for w in r),
                    "bottom": max(w["bottom"] for w in r),
                    "text": "".join(w["text"] for w in r).replace(" ", "")})
    return out


def is_numeric_row(r):
    return sum(1 for w in r["words"] if NUM.fullmatch(w["text"])) >= 1


def label_blocks(rows):
    """按'非数值行连续段'切标签块；块的下边界 = 下一个数值行 top。"""
    blocks, cur = [], []
    for r in rows:
        if is_numeric_row(r):
            if cur:
                blocks.append({"rows": cur, "top": cur[0]["top"],
                               "bottom": cur[-1]["bottom"],
                               "text": "".join(x["text"] for x in cur)})
                cur = []
        else:
            cur.append(r)
    if cur:
        blocks.append({"rows": cur, "top": cur[0]["top"], "bottom": cur[-1]["bottom"],
                       "text": "".join(x["text"] for x in cur)})
    return blocks


def semantic_ok(text: str):
    if any(b in text for b in BAD):
        return False, "bad_keyword"
    if not any(g in text for g in GOOD) and not ("归属于" in text and "股东的净利润" in text):
        return False, "label_mismatch"
    return True, "ok"


def year_cols(rows):
    years, excl = [], []
    for r in rows:
        for w in r["words"]:
            m = YEAR.search(w["text"])
            if m and len(w["text"]) <= 8:
                years.append((int(m.group(1)), (w["x0"] + w["x1"]) / 2))
            if any(k in w["text"] for k in CHG + QTR):
                excl.append((w["x0"] + w["x1"]) / 2)
    return years, excl


def solve_page(rows, year: int):
    """返回 (verdict_dict) —— 含各阶段证据。"""
    years, excl = year_cols(rows)
    if not any(y == year for y, _ in years):
        return {"stage": "S1_year", "ok": False, "why": "no_year_header",
                "years": sorted({y for y, _ in years})}
    blocks = label_blocks(rows)
    numeric_rows = [r for r in rows if is_numeric_row(r)]
    if not numeric_rows:
        return {"stage": "S1_numeric", "ok": False, "why": "no_numeric_row"}
    for nr in numeric_rows:
        center = (nr["top"] + nr["bottom"]) / 2
        owners = [b for b in blocks
                  if b["top"] - 1 <= center <= b["bottom"] + 1
                  or min(abs(center - b["bottom"]), abs(center - b["top"])) < 10]
        if len(owners) != 1:
            continue
        blk = owners[0]
        frag = "".join(w["text"] for w in nr["words"] if not NUM.fullmatch(w["text"]))
        ok, why = semantic_ok(blk["text"] + frag)
        if not ok:
            continue
        nums = [w for w in nr["words"] if NUM.fullmatch(w["text"])]
        picked = None
        for w in nums:
            cx = (w["x0"] + w["x1"]) / 2
            if any(abs(cx - e) < 26 for e in excl):
                continue
            cand = min(years, key=lambda t: abs(cx - t[1]))
            if cand[0] == year and abs(cx - cand[1]) < 95:
                picked = w
                break
        if picked is None:
            continue
        v = float(picked["text"].replace(",", ""))
        left = [w for w in nr["words"] if w["x1"] <= picked["x0"] + 1]
        if left and left[-1]["text"].strip() in ("-", "－", "−", "("):
            v = -abs(v)
        return {"stage": "OK", "ok": True, "value": v,
                "label": blk["text"][:60],
                "block_y": [round(blk["top"], 1), round(blk["bottom"], 1)],
                "row_center": round(center, 1),
                "token": picked["text"], "token_x": round((picked["x0"] + picked["x1"]) / 2, 1),
                "n_years": len(years), "n_excl": len(excl)}
    return {"stage": "S4_semantic", "ok": False, "why": "no_safe_assignment",
            "n_blocks": len(blocks), "n_numeric_rows": len(numeric_rows)}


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
    tests = [("002663", 2012, "E1"), ("002288", 2011, "E1"),
             ("600823", 2021, "E2"), ("601699", 2022, "E2"),
             ("603369", 2019, "E4"), ("601699", 2020, "E4")]
    import pdfplumber
    out = []
    for sym, yr, kind in tests:
        pdf = pick_pdf(sym, yr)
        rec = {"stock": sym, "year": yr, "kind": kind}
        if pdf is None:
            out.append({**rec, "ok": False, "stage": "no_pdf"}); continue
        hit = None
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:30]):
                rows = cluster(page.extract_words())
                r = solve_page(rows, yr)
                if r.get("ok"):
                    r["page"] = pi + 1
                    hit = r
                    break
                rank = {"OK": 9, "S4_semantic": 3, "S1_numeric": 2, "S1_year": 1}
                if hit is None or rank.get(r.get("stage"), 0) > rank.get(hit.get("stage"), 0):
                    hit = {**r, "page": pi + 1}
        out.append({**rec, **(hit or {"ok": False, "stage": "not_found"})})
    df = pd.DataFrame(out)
    df.to_csv(OUT / "coord_v3_6.csv", index=False, encoding="utf-8-sig")
    print(df.to_string(index=False))
    print("\n命中:", int(df.ok.eq(True).sum()), "/", len(df))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
