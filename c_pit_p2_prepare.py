"""P2-I/O：剩余 30 条 eligible 的公告预下载与完整性审计。

只做 I/O：不改 pit_eligible、不建版本链、不回归。
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"

# classifier
src = Path("c_pit_title_classifier.py").read_text(encoding="utf-8").split("# ---- 回归")[0]
ns = {"__file__": "c_pit_title_classifier.py"}
exec(src, ns)
classify = ns["classify"]

# 1) 样本：eligible 36 减去 pilot6（已建链）
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv",
                   dtype={"stock_code": str})
el = base[base.dim_eligibility == "eligible"].copy()
pilot = pd.read_csv(OUT / "p1_pilot6.csv", dtype={"stock_code": str})
pkeys = set(zip(pilot.stock_code, pilot.fiscal_year.astype(int)))
el["is_pilot"] = [ (s,int(y)) in pkeys for s,y in zip(el.stock_code, el.fiscal_year) ]
rem = el[~el.is_pilot].copy()
print("eligible:", len(el), "| pilot6:", len(pilot), "| 剩余:", len(rem))

# 2) 生成下载清单
def first_art(code, yr):
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    ann = [x for x in lst if f"{yr}年年度报告" in (x.get("title") or "")
           and "摘要" not in (x.get("title") or "") and "半年度" not in (x.get("title") or "")
           and "英文" not in (x.get("title") or "")]
    if not ann:
        return None
    return sorted(ann, key=lambda x: x["notice_date"])[0]

rows = []
for r in rem.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    fa = first_art(code, yr)
    if fa:
        rows.append(dict(stock_code=code, fiscal_year=yr, role="first_disclosure",
                         art_code=fa["art_code"], notice_date=fa["notice_date"][:10],
                         title=(fa.get("title") or "")[:60]))
    else:
        rows.append(dict(stock_code=code, fiscal_year=yr, role="first_disclosure",
                         art_code="", notice_date="", title="NOT_FOUND"))
    d0 = fa["notice_date"][:10] if fa else "9999-12-31"
    corr = []
    for x in lst:
        if x["notice_date"][:10] <= d0:
            continue
        c = classify(x.get("title") or "", yr)
        if c["label"].startswith("relevant"):
            corr.append(x)
    for x in corr:
        rows.append(dict(stock_code=code, fiscal_year=yr, role="correction_candidate",
                         art_code=x["art_code"], notice_date=x["notice_date"][:10],
                         title=(x.get("title") or "")[:60]))

dl = pd.DataFrame(rows)
dl["stock_code"] = dl.stock_code.astype(str).str.zfill(6)
dl["n_cand_per_record"] = dl[dl.role == "correction_candidate"].groupby(
    ["stock_code", "fiscal_year"]).art_code.transform("size")
dl["n_cand_per_record"] = dl.n_cand_per_record.fillna(0).astype(int)
# 高成本隔离（>10）
high = dl.groupby(["stock_code", "fiscal_year"]).apply(
    lambda g: (g.role == "correction_candidate").sum() > 10).rename("is_high_cost").reset_index()
dl = dl.merge(high, on=["stock_code", "fiscal_year"], how="left")
dl["download_action"] = dl.is_high_cost.map({True: "isolated_high_cost", False: "batch_download"})
dl.to_csv(OUT / "p2_download_list.csv", index=False, encoding="utf-8-sig")

print("\n下载清单行数:", len(dl), "| 唯一 art_code:",
      dl[dl.art_code != ""].art_code.nunique())
print("高成本记录:", int(high.is_high_cost.sum()), "| 公司:",
      high[high.is_high_cost].stock_code.tolist())
print("按 role:", dl.role.value_counts().to_dict())
print("待下载唯一 art_code:",
      dl[(dl.download_action == "batch_download") & (dl.art_code != "")].art_code.nunique())
