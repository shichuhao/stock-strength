"""P1 版本链草稿 v2：只用已缓存 PDF，000752 复用已有复核结果。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"
NUM = re.compile(r"-?[\d,]+\.\d{2}")


def profit_lines(pdf: Path):
    out = []
    try:
        with pdfplumber.open(pdf) as doc:
            for pi, pg in enumerate(doc.pages[:20]):
                for ln in (pg.extract_text() or "").split("\n"):
                    s = ln.strip()
                    if ("归属于上市公司股东的净利润" in s or "归属于母公司所有者的净利润" in s
                            or "归属于母公司股东的净利润" in s):
                        nums = NUM.findall(s)
                        if nums:
                            out.append((pi + 1, s[:80], nums[:3]))
    except Exception:
        pass
    return out


pilot = pd.read_csv(OUT / "p1_pilot6.csv", dtype={"stock_code": str})
pilot = pilot[pilot.stock_code != "000752"]  # 已完整复核，复用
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
        rows.append(dict(stock_code=code, fiscal_year=yr, art_code="", notice_date="",
                         role="original_not_found", title="", evidence=""))
        continue
    ann.sort(key=lambda x: x["notice_date"])
    first = ann[0]
    d0 = first["notice_date"][:10]
    import importlib.util
    spec = importlib.util.spec_from_file_location("cls", "c_pit_title_classifier.py")
    clsmod = importlib.util.module_from_spec(spec)
    # 只加载 classify 所需定义，避免执行 main
    src = Path("c_pit_title_classifier.py").read_text(encoding="utf-8").split("# ---- 回归")[0]
    ns = {"__file__": "c_pit_title_classifier.py"}
    exec(src, ns)
    cand = [x for x in lst
            if x["notice_date"][:10] > d0
            and ns["classify"](x.get("title") or "", yr)["label"].startswith("relevant")]
    seen = set()
    for role, x in [("first_disclosure", first)] + [
            ("correction_candidate", z) for z in cand[:5]
            if z["art_code"] not in seen and not seen.add(z["art_code"])]:
        pdf = PDF / f"{x['art_code']}.pdf"
        lines = profit_lines(pdf) if pdf.exists() else []
        rows.append(dict(stock_code=code, fiscal_year=yr, art_code=x["art_code"],
                         notice_date=x["notice_date"][:10], role=role,
                         title=(x.get("title") or "")[:46],
                         evidence=" | ".join(f"p{p}:{s}/{n}" for p, s, n in lines[:2])))
df = pd.DataFrame(rows)
df["stock_code"] = df.stock_code.astype(str).str.zfill(6)
df.to_csv(OUT / "p1_pilot6_chain_draft.csv", index=False, encoding="utf-8-sig")
print("草稿:", len(df), "条 |", df.stock_code.nunique(), "家")
print(df[["stock_code", "fiscal_year", "notice_date", "role", "title", "evidence"]]
      .to_string(index=False, max_colwidth=40))
