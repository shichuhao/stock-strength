"""PIT 补证检索 v2：全局唯一公司 + 严格相关过滤 + 打印命中标题。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
CACHE = OUT / "cache"
SEED = 20261223
N = 10
KW = ("更正", "修订", "补充", "差错", "重新披露")
EXCL = ("问询函", "回复", "说明会", "意见", "摘要", "英文", "章程", "制度", "议事规则")

base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
el = base[base.dim_eligibility == "eligible"].merge(
    led[["stock", "year", "category"]],
    left_on=["stock_code", "fiscal_year"], right_on=["stock", "year"], how="left")

rng = np.random.default_rng(SEED)
picked, used = [], set()
quota = {"high_send": 4, "normal": 4, "ST": 2}
for cat, k in quota.items():
    pool = el[(el.category == cat) & (~el.stock_code.isin(used))]
    take = min(k, pool.stock_code.nunique())
    if take == 0:
        continue
    codes = rng.choice(pool.stock_code.unique(), size=take, replace=False)
    for c in codes:
        row = pool[pool.stock_code == c].sample(
            n=1, random_state=int(rng.integers(0, 10**6)))
        picked.append(row)
    used |= set(codes)
s = pd.concat(picked)
rest = el[~el.stock_code.isin(used)]
while len(s) < N and len(rest):
    c = rng.choice(rest.stock_code.unique())
    s = pd.concat([s, rest[rest.stock_code == c].sample(
        n=1, random_state=int(rng.integers(0, 10**6)))])
    used |= {c}
    rest = rest[~rest.stock_code.isin(used)]
s = s.head(N).reset_index(drop=True)
s.to_csv(OUT / "pit_probe_sample10.csv", index=False, encoding="utf-8-sig")
print("样本:", len(s), "| 不同公司:", s.stock_code.nunique())
print(s[["stock_code", "fiscal_year", "category", "L3_final_value"]].to_string(index=False))

rows = []
for r in s.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    dates = [x.get("notice_date", "") for x in lst]
    dmin, dmax = min(dates), max(dates)
    ann = [x for x in lst
           if f"{yr}年年度报告" in (x.get("title") or "")
           and "摘要" not in (x.get("title") or "")
           and "英文" not in (x.get("title") or "")]
    if not ann:
        rows.append({"stock": code, "year": yr, "category": r.category,
                     "label": "original_report_unmatched", "coverage": f"{dmin}~{dmax}"})
        continue
    first = sorted(ann, key=lambda x: x["notice_date"])[0]
    d0 = first["notice_date"][:10]
    win_end = f"{yr + 4}-12-31"
    def relevant(x):
        t = x.get("title") or ""
        if d0 < x["notice_date"][:10] > win_end:
            return False
        if not (d0 < x["notice_date"][:10] <= win_end):
            return False
        if any(e in t for e in EXCL):
            return False
        # 规则1：标题明确指向"目标年份的年报" + 更正/修订/补充
        if f"{yr}年年度报告" in t and any(k in t for k in KW):
            return True
        # 规则2：会计差错更正公告（可能追溯调整以前年度）
        if "会计差错" in t and ("更正" in t or "追溯" in t):
            return True
        return False
    hits = [x for x in lst if relevant(x)]
    loose = [x for x in lst
             if d0 < x["notice_date"][:10] <= win_end
             and any(k in (x.get("title") or "") for k in KW)
             and not any(e in (x.get("title") or "") for e in EXCL)]
    f10 = r.f10_value if "f10_value" in r._fields else None
    if hits:
        changed = (f10 is not None and pd.notna(f10)
                   and abs(float(r.L3_final_value) - float(f10)) > 1)
        label = ("correction_found_value_changed" if changed
                 else "correction_found_value_unchanged")
    else:
        label = ("no_correction_found_search_complete" if dmin <= d0
                 else "search_incomplete")
    rows.append({"stock": code, "year": yr, "category": r.category,
                 "first_report_date": d0, "label": label,
                 "n_hits": len(hits), "n_loose_kw": len(loose),
                 "hits": " | ".join(f"{x['notice_date'][:10]} {x['title'][:34]}" for x in hits[:4]),
                 "coverage": f"{dmin[:10]}~{dmax[:10]}", "ann_count": len(lst)})

df = pd.DataFrame(rows)
df.to_csv(OUT / "pit_probe_results10.csv", index=False, encoding="utf-8-sig")
print()
print(df.to_string(index=False))
print("\n标签:", df.label.value_counts().to_dict())
