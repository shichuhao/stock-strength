"""Q1 扫描 v2：逐页收集归母净利润标签候选、数值、单位与报表段位置。"""
import json
import re
from pathlib import Path

import fitz
import pandas as pd

Q1 = Path("output/c_pit/q1_download")
m = pd.read_csv(Q1 / "q1_master_423.csv", dtype={"stock_code": str})
av = m[m.pdf_available].copy()
NUM = re.compile(r"\(?-?[\d,]+\.\d{2}\)?")
LABEL = re.compile(r"归属于(?:上市公司股东|母公司所有者|母公司股东|本公司股东)的净利润")
UNIT = re.compile(r"单位\s*[:：]\s*(?:人民币)?\s*(亿元|万元|千元|元)")


def clean(s):
    return (s or "").replace("\u2212", "-").replace("\uff0d", "-").replace("\u2013", "-")


def vals_from_text(win):
    out = []
    for raw in NUM.findall(win):
        t = raw
        neg = t.startswith("(") and t.endswith(")") or t.startswith("（")
        t2 = t.strip("()（）").replace(",", "")
        try:
            v = float(t2)
        except Exception:
            continue
        if neg:
            v = -abs(v)
        out.append((raw, v))
    return out


recs = []
for k, r in enumerate(av.itertuples(), 1):
    doc = fitz.open(r.pdf_path)
    pages = []
    allc = []
    for pi in range(doc.page_count):
        txt = clean(doc[pi].get_text("text") or "")
        flat = re.sub(r"\s+", "", txt)
        um = UNIT.search(txt)
        unit = um.group(1) if um else "元"
        lines_raw = [x.strip() for x in txt.split("\n") if x.strip()]
        has_cons = ("合并利润表" in flat
                    and not any(w in flat for w in ("影响", "更正", "差错", "追溯")))
        flags = dict(page=pi + 1, has_cons=has_cons, has_main=("主要会计数据" in flat),
                     has_main2=("主要财务数据" in flat), unit=unit)
        lines = [x.strip() for x in txt.split("\n") if x.strip()]
        cand = []
        for i, ln in enumerate(lines):
            if "归属于" not in ln:
                continue
            lab = ln
            start = i + 1
            if "净利润" not in lab:
                found = False
                for d in (1, 2):
                    if i + d < len(lines) and "净利润" in lines[i + d]:
                        lab = ln + lines[i + d]
                        start = i + d + 1
                        found = True
                        break
                if not found:
                    continue
            if "扣除" in lab or not LABEL.search(lab):
                continue
            win = "\n".join(lines[start:start + 9])
            vals = vals_from_text(win)
            if not vals:
                continue
            cand.append(dict(page=pi + 1, label=lab[:180], unit=unit,
                             win=" | ".join(lines[i:i + 9])[:500],
                             raw=[v[0] for v in vals[:4]], vals=[v[1] for v in vals[:4]]))
        pages.append(flags)
        allc += cand
    recs.append(dict(stock_code=r.stock_code, fiscal_year=int(r.fiscal_year), title=r.title,
                     pages=doc.page_count, pages_meta=pages, candidates=allc))
    doc.close()
    if k % 25 == 0:
        print(k, flush=True)
with (Q1 / "q1_scan_v2.jsonl").open("w", encoding="utf-8") as f:
    for x in recs:
        f.write(json.dumps(x, ensure_ascii=False) + "\n")
print("saved", len(recs))
