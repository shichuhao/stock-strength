"""v12：负号修复（最小改动，不改选列逻辑）。

修复点：
1) unicode 负号归一：− (U+2212)、－ (U+FF0D)、–  -> '-'
2) 叙述式：负号可能与数字被空格/换行隔开，正则允许 "[-]?\s*" 且捕获符号
3) 表格：单元格为 "13,329,548.16" 但同行前一个单元格为 "-" 或文本含 "-"；
   支持会计括号表负：(13,329,548.16)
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
YEAR_RE = re.compile(r"(20\d{2})\s*年")
QTR = ("第一季度", "第二季度", "第三季度", "第四季度", "分季度")
LABELS = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润",
          "归属于母公司股东的净利润")
NARR = re.compile(r"(?:归属于上市公司股东的净利润|归属于母公司所有者的净利润|"
                  r"归属于母公司股东的净利润)([^。；]{0,14}?)([（(]?[-－−]?)\s*"
                  r"([\d,]+\.\d+)\s*(亿元|万元|千元|元)")
BAD = ("影响", "预计", "增加", "减少", "变动", "增幅", "降幅")


def norm(s: str) -> str:
    return (s or "").replace("\u2212", "-").replace("\uff0d", "-").replace("\u2013", "-")


def num(s):
    s = norm(s).replace("\n", "").replace(" ", "")
    m = re.fullmatch(r"[（(]?(-?[\d,]+\.\d{2})[)）]?", s)
    if not m:
        return None
    v = float(m.group(1).replace(",", ""))
    if s.startswith(("（", "(")) and s.endswith(("）", ")")):
        v = -abs(v)
    return v


def extract(pdf: Path, year: int):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:30]
            for pi, page in enumerate(pages):
                text = norm(page.extract_text() or "")
                if not any(lb in text for lb in LABELS):
                    continue
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    rows = [[norm(c).replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    flat = " ".join(" ".join(r) for r in rows)
                    if any(q in flat for q in QTR):
                        continue
                    years = []
                    for r in rows:
                        for c in r:
                            mm = YEAR_RE.search(c)
                            if mm and len(c) <= 10:
                                years.append(int(mm.group(1)))
                    if year not in years:
                        continue
                    k = years.index(year)
                    for r in rows:
                        for i, c in enumerate(r):
                            if not any(lb in c for lb in LABELS) or "扣除" in c:
                                continue
                            vals = []
                            for j in range(i + 1, len(r)):
                                cell = r[j]
                                if "%" in cell or cell in ("", "-", "—"):
                                    continue
                                v = num(cell)
                                if v is not None:
                                    # 前一个单元格若为单独的负号，则取负
                                    if j - 1 > i and r[j - 1] in ("-", "－", "−"):
                                        v = -abs(v)
                                    vals.append(v)
                            if k < len(vals):
                                return {"value": vals[k] * scale, "page": pi + 1,
                                        "header": f"year_ordinal_{k}", "row": c,
                                        "reason": "year_ordinal", "unit": m.group(1) if m else "元"}
            for pi, page in enumerate(pages):
                t = norm(page.extract_text() or "").replace(" ", "")
                for mm in NARR.finditer(t):
                    seg = mm.group(0)
                    if any(b in seg for b in BAD):
                        continue
                    sign = -1 if (mm.group(2) or "").strip() else 1
                    raw = float(mm.group(3).replace(",", ""))
                    return {"value": sign * raw * SCALE[mm.group(4)], "page": pi + 1,
                            "header": "narrative", "row": "归母净利润",
                            "reason": "narrative", "unit": mm.group(4)}
        return {"value": None, "reason": "unresolved"}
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
    for x in ([y for y in cand if "摘要" in (y.get("title") or "")] or cand):
        p = PDFDIR / f"{x['art_code']}.pdf"
        if p.exists():
            return p
    return None


def work(row):
    pdf = pick_pdf(row["stock"], int(row["year"]))
    if pdf is None:
        return {**row, "v12_value": row.get("value"), "v12_reason": "no_pdf"}
    if row.get("source") == "full_ann":
        # 正文来源：沿用原值，仅做符号归一确认
        return {**row, "v12_value": row.get("value"), "v12_reason": "kept_full"}
    r = extract(pdf, int(row["year"]))
    return {**row, "v12_value": r.get("value") if r.get("value") is not None else row.get("value"),
            "v12_reason": r.get("reason"), "v12_page": r.get("page"),
            "v12_header": r.get("header")}


def main() -> int:
    fin = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
    jobs = fin.to_dict("records")
    with ThreadPoolExecutor(max_workers=4) as ex:
        res = list(ex.map(work, jobs))
    df = pd.DataFrame(res)
    df["sign_changed"] = ((df.value.notna()) & (df.v12_value.notna())
                          & (df.value * df.v12_value < 0))
    df.to_csv(OUT / "v12_ledger.csv", index=False, encoding="utf-8-sig")

    protect = {("002288", 2013): 46079587.57, ("002288", 2014): 6800912.83,
               ("000632", 2011): 11379300.0, ("600579", 2023): -2768000000.0,
               ("000752", 2020): 14052996.41, ("000752", 2021): -14372990.07}
    reg = []
    for (s, y), want in protect.items():
        got = df[(df.stock == s) & (df.year == y)].v12_value
        got = float(got.iloc[0]) if len(got) and pd.notna(got.iloc[0]) else None
        reg.append({"stock": s, "year": y, "expected": want, "got": got,
                    "ok": got is not None and np.isclose(got, want, rtol=0.01)})
    print(pd.DataFrame(reg).to_string(index=False))
    print("符号被修正:", int(df.sign_changed.sum()))
    print(df[df.sign_changed][["stock", "year", "value", "v12_value", "v12_reason"]]
          .to_string(index=False))
    print("v12 原因分布:", df.v12_reason.value_counts().to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
