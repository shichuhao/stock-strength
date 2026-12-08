"""P0-fix v11：按"年份序位"对齐列，修正 off-by-one。

规则：
- 表头中年份单元格按出现顺序编号：[2018年, 2017年, ..., 2016年] -> 序位 0,1,2
- 目标年份的序位 = k
- 数据行中"数值单元格"（排除含 % 的）按顺序编号，取第 k 个
- 序位不可对齐 -> first_numeric + 标记 uncertain
"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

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
NARR = re.compile(r"归属于上市公司股东的净利润[^。；]{0,14}?(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)")
BAD_CTX = ("影响", "预计", "增加", "减少", "变动", "增幅", "降幅")


def num(s):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def extract(pdf: Path, year: int):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:30]
            for pi, page in enumerate(pages):
                text = page.extract_text() or ""
                if "归属于上市公司股东的净利润" not in text:
                    continue
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
                    flat = " ".join(" ".join(r) for r in rows)
                    if any(q in flat for q in QTR):
                        continue
                    # 年份序位表
                    years_seq = []
                    for r in rows:
                        for c in r:
                            mm = YEAR_RE.search(c)
                            if mm and len(c) <= 10:
                                years_seq.append(int(mm.group(1)))
                    if year not in years_seq:
                        continue
                    k = years_seq.index(year)
                    for r in rows:
                        for i, c in enumerate(r):
                            if "归属于上市公司股东的净利润" not in c or "扣除" in c:
                                continue
                            nums = []
                            for c2 in r[i + 1:]:
                                if "%" in c2:
                                    continue
                                v = num(c2)
                                if v is not None:
                                    nums.append(v)
                            if k < len(nums):
                                return {"value": nums[k] * scale, "page": pi + 1,
                                        "header": f"year_ordinal_{k}", "row": c,
                                        "reason": "year_ordinal", "unit": m.group(1) if m else "元"}
                            if nums:
                                return {"value": nums[0] * scale, "page": pi + 1,
                                        "header": "ordinal_fallback_0", "row": c,
                                        "reason": "year_ordinal_fallback",
                                        "unit": m.group(1) if m else "元"}
            for pi, page in enumerate(pages):
                t = (page.extract_text() or "").replace(" ", "")
                mm = NARR.search(t)
                if mm and not any(b in mm.group(0) for b in BAD_CTX):
                    return {"value": float(mm.group(1).replace(",", "")) * SCALE[mm.group(2)],
                            "page": pi + 1, "header": "narrative",
                            "row": "归属于上市公司股东的净利润", "reason": "narrative",
                            "unit": mm.group(2)}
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
        return {**row, "v11_value": None, "v11_reason": "no_pdf"}
    r = extract(pdf, int(row["year"]))
    return {**row, "v11_value": r.get("value"), "v11_page": r.get("page"),
            "v11_header": r.get("header"), "v11_row": r.get("row"),
            "v11_reason": r.get("reason")}


def main() -> int:
    led = pd.read_csv(OUT / "p0_final_ledger.csv", dtype={"stock": str})
    jobs = led.to_dict("records")
    print("重解析:", len(jobs), flush=True)
    res = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        for k, r in enumerate(ex.map(work, jobs), 1):
            res.append(r)
            if k % 40 == 0:
                print(f"  {k}/{len(jobs)}", flush=True)
    df = pd.DataFrame(res)
    df.to_csv(OUT / "p0_v11_ledger.csv", index=False, encoding="utf-8-sig")

    protect = {("002288", 2013): 46079587.57, ("002288", 2014): 6800912.83,
               ("000632", 2011): 11379300.0, ("600579", 2023): -2768000000.0,
               ("000752", 2020): 14052996.41, ("000752", 2021): -14372990.07}
    reg = []
    for (s, y), want in protect.items():
        got = df[(df.stock == s) & (df.year == y)].v11_value
        got = float(got.iloc[0]) if len(got) and pd.notna(got.iloc[0]) else None
        reg.append({"stock": s, "year": y, "expected": want, "got": got,
                    "ok": got is not None and abs(got - want) / max(abs(want), 1) < 0.01})
    print(pd.DataFrame(reg).to_string(index=False))
    print("v11 状态:", df.v11_reason.value_counts().to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
