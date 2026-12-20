"""P2 批量版本链：29 条 eligible（不含 pilot6 与隔离的 000752 2016）。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
PDF = OUT / "pdf"

NUM = re.compile(r"-?[\d,]+\.\d{2}")
YEARH = re.compile(r"(20\d{2})\s*年度")
LABEL = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")


def scan_pdf(art: str, target_year: int):
    """返回 (kind, old, new, evidence)；kind in changed/unchanged/unknown。"""
    p = PDF / f"{art}.pdf"
    if not p.exists():
        return "unknown", None, None, "pdf_missing"
    ev = []
    try:
        with pdfplumber.open(p) as doc:
            pages = doc.pages[:60]
            for pi, pg in enumerate(pages):
                lines = [ln.strip() for ln in (pg.extract_text() or "").split("\n")]
                # 当前页/最近标题年份
                cur_year = None
                for ln in lines:
                    m = YEARH.search(ln)
                    if m:
                        cur_year = int(m.group(1))
                    if any(lb in ln for lb in LABEL):
                        nums = NUM.findall(ln)
                        if len(nums) >= 2 and cur_year == target_year:
                            vals = [float(x.replace(",", "")) for x in nums[:3]]
                            return "changed", vals[0], vals[-1], f"p{pi+1}:{ln[:80]}"
                        elif nums and cur_year == target_year:
                            ev.append(f"p{pi+1}:{ln[:80]}")
                        elif nums:
                            ev.append(f"p{pi+1}:{ln[:60]}")
                # 明确说不影响
                if any(k in "".join(lines) for k in ("不影响", "不涉及", "未影响")):
                    ev.append(f"p{pi+1}:不影响表述")
    except Exception as e:
        return "unknown", None, None, f"err:{str(e)[:40]}"
    if ev:
        return "unchanged", None, None, " | ".join(ev[:2])
    return "unknown", None, None, "no_explicit_evidence"


# 29 条 = eligible − pilot6 − 000752 2016
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
dl = pd.read_csv(OUT / "p2_download_result.csv", dtype={"stock_code": str, "art_code": str})
pilot = pd.read_csv(OUT / "p1_pilot6.csv", dtype={"stock_code": str})
el = base[base.dim_eligibility == "eligible"].copy()
pid = set(zip(pilot.stock_code, pilot.fiscal_year.astype(int)))
el["is_pilot"] = [(s, int(y)) in pid for s, y in zip(el.stock_code, el.fiscal_year)]
rem = el[~el.is_pilot]
rem = rem[~((rem.stock_code == "000752") & (rem.fiscal_year == 2016))]
print("待建链记录:", len(rem))

rows = []
for r in rem.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    g = dl[(dl.stock_code == code) & (dl.fiscal_year == yr)]
    first = g[g.role == "first_disclosure"]
    cand = g[g.role == "correction_candidate"]
    first_art = first.art_code.iloc[0] if len(first) else ""
    first_date = first.notice_date.iloc[0] if len(first) else ""
    status = "no_restatement_found"
    prev = float(r.L3_final_value)
    rows.append(dict(stock_code=code, fiscal_year=yr, version=1,
                     effective_from=first_date, value=prev,
                     source_art_code=first_art, source_type="annual_report",
                     change_reason="首次披露", previous_value=None,
                     evidence="首次披露值", status="first"))
    v = 1
    bad = []
    for c in cand.itertuples(index=False):
        k, old, new, ev = scan_pdf(c.art_code, yr)
        if k == "changed" and new is not None and abs(new - prev) > 1:
            v += 1
            rows.append(dict(stock_code=code, fiscal_year=yr, version=v,
                             effective_from=c.notice_date, value=new,
                             source_art_code=c.art_code,
                             source_type="restatement",
                             change_reason=f"公告更正：{old}→{new}",
                             previous_value=prev, evidence=ev,
                             status="restated"))
            prev = new
            status = "restatement_found"
        elif k == "unknown":
            bad.append(c.art_code)
    if status == "no_restatement_found" and bad:
        status = "unresolved"
    for i in range(len(rows) - v, len(rows)):
        rows[i]["record_status"] = status

df = pd.DataFrame(rows)
df["stock_code"] = df.stock_code.astype(str).str.zfill(6)
df.to_csv(OUT / "p2_chains_29.csv", index=False, encoding="utf-8-sig")
print(df.record_status.value_counts().to_dict())
print("记录数:", df.groupby(["stock_code", "fiscal_year"]).ngroups)
print("restatement_found:", df[df.record_status == "restatement_found"][["stock_code", "fiscal_year"]].drop_duplicates().to_string(index=False))
print("unresolved:", df[df.record_status == "unresolved"][["stock_code", "fiscal_year"]].drop_duplicates().to_string(index=False))
