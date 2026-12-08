"""P0 补充：unresolved 记录回退到正文年报解析。"""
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
QTR = ("第一季度", "第二季度", "第三季度", "第四季度", "分季度")
NARR = re.compile(r"归属于上市公司股东的净利润[^。；]{0,12}?(-?[\d,]+(?:\.\d+)?)\s*(亿元|万元|千元|元)")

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
        r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=120)
        if r.status_code == 200 and r.content.startswith(b"%PDF"):
            f.write_bytes(r.content)
            return f
    except Exception:
        return None
    return None


def extract(pdf: Path, year: int, maxpage=40):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            pages = doc.pages[:maxpage]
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
                    col, hdr = None, None
                    for r in rows:
                        for j, c in enumerate(r):
                            if f"{year}年" in c:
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
                                if v is not None:
                                    return {"value": v * scale, "page": pi + 1,
                                            "header": hdr, "row": c, "reason": "full_year_col"}
                            for c2 in r[i + 1:]:
                                v = num(c2)
                                if v is not None:
                                    return {"value": v * scale, "page": pi + 1,
                                            "header": hdr or "", "row": c,
                                            "reason": "full_first_numeric"}
            for pi, page in enumerate(pages):
                t = (page.extract_text() or "").replace(" ", "")
                mm = NARR.search(t)
                if mm:
                    return {"value": float(mm.group(1).replace(",", "")) * SCALE[mm.group(2)],
                            "page": pi + 1, "header": "narrative",
                            "row": "归属于上市公司股东的净利润", "reason": "full_narrative"}
        return {"value": None, "reason": "full_unresolved"}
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
        return {**row, "new_value2": None, "reason2": "no_full_ann"}
    pdf = ensure(full[0]["art_code"])
    if pdf is None:
        return {**row, "new_value2": None, "reason2": "full_pdf_fail"}
    r = extract(pdf, yr)
    return {**row, "new_value2": r.get("value"), "source_page2": r.get("page"),
            "selected_header2": r.get("header"), "selected_row2": r.get("row"),
            "reason2": r.get("reason")}


def main() -> int:
    led = pd.read_csv(OUT / "p0_change_ledger.csv", dtype={"stock": str})
    un = led[led.verification_status == "unresolved"].copy()
    print("待回退:", len(un), flush=True)
    rows = []
    with ThreadPoolExecutor(max_workers=3) as ex:
        for k, r in enumerate(ex.map(work, un.to_dict("records")), 1):
            rows.append(r)
            if k % 10 == 0:
                print(f"  {k}/{len(un)}", flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(OUT / "p0_full_fallback.csv", index=False, encoding="utf-8-sig")
    ok = df[df.new_value2.notna()]
    print("回退成功:", len(ok), "/", len(df))
    print(df.reason2.value_counts().to_dict())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
