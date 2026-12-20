"""P1：为 6 条试点构建版本链草稿（首次年报 + 更正候选 + 原文归母行）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.6)))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/120"})

NUM = re.compile(r"-?[\d,]+\.\d{2}")


def ensure_pdf(art: str) -> Path | None:
    p = PDF / f"{art}.pdf"
    if not p.exists() or p.stat().st_size < 1000:
        try:
            r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=180)
            if r.status_code == 200 and r.content.startswith(b"%PDF"):
                p.write_bytes(r.content)
        except Exception:
            return None
    return p if p.exists() and p.stat().st_size > 1000 else None


def profit_lines(pdf: Path, year: int):
    """返回该 PDF 中可能与目标年度相关的归母净利润行。"""
    out = []
    try:
        with pdfplumber.open(pdf) as doc:
            for pi, pg in enumerate(doc.pages[:60]):
                t = pg.extract_text() or ""
                for ln in t.split("\n"):
                    s = ln.strip()
                    if ("归属于上市公司股东的净利润" in s or "归属于母公司所有者的净利润" in s
                            or "归属于母公司股东的净利润" in s):
                        nums = NUM.findall(s)
                        if nums:
                            out.append((pi + 1, s[:100], nums[:4]))
    except Exception:
        pass
    return out


pilot = pd.read_csv(OUT / "p1_pilot6.csv", dtype={"stock_code": str})
rows = []
for r in pilot.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    ann = [x for x in lst
           if f"{yr}年年度报告" in (x.get("title") or "")
           and "摘要" not in (x.get("title") or "")
           and "半年度" not in (x.get("title") or "")
           and "英文" not in (x.get("title") or "")]
    if not ann:
        rows.append({"stock_code": code, "fiscal_year": yr, "art_code": "",
                     "notice_date": "", "role": "original_not_found", "value": None,
                     "evidence": ""})
        continue
    ann.sort(key=lambda x: x["notice_date"])
    first = ann[0]
    d0 = first["notice_date"][:10]
    rel = [x for x in lst if x["notice_date"][:10] > d0
           and ("更正" in (x.get("title") or "") or "修订" in (x.get("title") or "")
                or "差错" in (x.get("title") or "") or "追溯" in (x.get("title") or ""))]
    rel = [x for x in rel if not any(k in (x.get("title") or "")
                                     for k in ("财务顾问", "股权激励", "管理制度",
                                               "问询函", "回复", "说明会", "章程"))]
    for role, x in [("first_disclosure", first)] + [("correction_candidate", z) for z in rel]:
        pdf = ensure_pdf(x["art_code"])
        lines = profit_lines(pdf, yr) if pdf else []
        rows.append({"stock_code": code, "fiscal_year": yr,
                     "art_code": x["art_code"], "notice_date": x["notice_date"][:10],
                     "role": role, "title": (x.get("title") or "")[:50],
                     "value": None,
                     "evidence": " | ".join(f"p{p}:{s}/{n}" for p, s, n in lines[:3])})

df = pd.DataFrame(rows)
df["stock_code"] = df.stock_code.astype(str).str.zfill(6)
df.to_csv(OUT / "p1_pilot6_chain_draft.csv", index=False, encoding="utf-8-sig")
print("版本链草稿:", len(df), "条 | 公司:", df.stock_code.nunique())
print(df[["stock_code", "fiscal_year", "notice_date", "role", "title", "evidence"]]
      .to_string(index=False, max_colwidth=44))
