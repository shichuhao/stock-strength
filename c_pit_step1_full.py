"""第1步：75 条 unresolved -> 正文年报回退（沿用 v11 严格规则）。

四类状态：
- recovered_full       正文表格按年份序位命中
- recovered_narrative  正文叙述（含语义守卫）
- unresolved_scan      有 PDF 但无文本层（扫描件，需 OCR）
- unresolved_missing   无正文 PDF / 文本有但未命中
"""
from __future__ import annotations

import json
import re
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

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
                  r"归属于母公司股东的净利润)[^。；]{0,14}?"
                  r"(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)")
BAD = ("影响", "预计", "增加", "减少", "变动", "增幅", "降幅")

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.8),
                                pool_maxsize=6))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 Chrome/120 Safari/537.36"})


def num(s):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def ensure(art: str):
    f = PDFDIR / f"{art}.pdf"
    if f.exists() and f.stat().st_size > 20000:
        return f
    try:
        r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=180)
        if r.status_code == 200 and r.content.startswith(b"%PDF"):
            f.write_bytes(r.content)
            return f
    except Exception:
        return None
    return None


def has_text(pdf: Path) -> bool:
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pg in doc.pages[:6]:
                if len((pg.extract_text() or "")) > 200:
                    return True
    except Exception:
        return False
    return False


def extract(pdf: Path, year: int, maxpage=40):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:maxpage]
            for pi, page in enumerate(pages):
                text = page.extract_text() or ""
                if not any(lb in text for lb in LABELS):
                    continue
                m = UNIT_RE.search(text)
                scale = SCALE.get(m.group(1), 1.0) if m else 1.0
                for tb in page.extract_tables():
                    rows = [[(c or "").replace("\n", "").replace(" ", "") for c in r] for r in tb]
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
                            nums = [num(x) for x in r[i + 1:] if "%" not in x]
                            nums = [v for v in nums if v is not None]
                            if k < len(nums):
                                return {"value": nums[k] * scale, "page": pi + 1,
                                        "header": f"year_ordinal_{k}", "row": c,
                                        "reason": "recovered_full",
                                        "unit": m.group(1) if m else "元"}
            for pi, page in enumerate(pages):
                t = (page.extract_text() or "").replace(" ", "")
                mm = NARR.search(t)
                if mm and not any(b in mm.group(0) for b in BAD):
                    return {"value": float(mm.group(1).replace(",", "")) * SCALE[mm.group(2)],
                            "page": pi + 1, "header": "narrative", "row": "归母净利润",
                            "reason": "recovered_narrative", "unit": mm.group(2)}
        return {"value": None, "reason": "unresolved_missing"}
    except Exception as e:
        return {"value": None, "reason": f"err:{str(e)[:30]}"}


def work(row):
    sym, yr = row["stock"], int(row["year"])
    lst = json.loads((CACHE / f"ann_{sym}.json").read_text(encoding="utf-8"))
    full = [x for x in lst
            if "年度报告" in (x.get("title") or "")
            and f"{yr}年年度报告" in (x.get("title") or "")
            and "半年度" not in (x.get("title") or "")
            and "英文" not in (x.get("title") or "")
            and "摘要" not in (x.get("title") or "")]
    if not full:
        return {**row, "new_value": None, "status": "unresolved_missing",
                "note": "no_full_ann"}
    pdf = ensure(full[0]["art_code"])
    if pdf is None:
        return {**row, "new_value": None, "status": "unresolved_missing",
                "note": "pdf_download_fail"}
    if not has_text(pdf):
        return {**row, "new_value": None, "status": "unresolved_scan",
                "note": "no_text_layer"}
    r = extract(pdf, yr)
    return {**row, "new_value": r.get("value"), "source_page": r.get("page"),
            "selected_header": r.get("header"), "selected_row": r.get("row"),
            "unit": r.get("unit"), "status": r.get("reason")}


def main() -> int:
    led = pd.read_csv(OUT / "p0_v11_ledger.csv", dtype={"stock": str})
    un = led[led.v11_value.isna()].copy()
    print("待回退:", len(un), flush=True)
    rows = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for k, r in enumerate(ex.map(work, un.to_dict("records")), 1):
            rows.append(r)
            if k % 10 == 0:
                print(f"  {k}/{len(un)}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "step1_full_fallback.csv", index=False, encoding="utf-8-sig")
    print(df.status.value_counts().to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
