"""C1 成本评估（只读）：统计 38 条记录的公告宇宙、已覆盖、缺口、共享与成本估算。"""
from __future__ import annotations

import json
import os
from pathlib import Path

import numpy as np
import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
CACHE = OUT / "cache"

base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
ch = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
ch2 = pd.read_csv(OUT / "version_chain_2cases.csv", dtype={"stock_code": str})

# 38 条目标记录：36 eligible + 2 confirmed
elig = base[base.dim_eligibility == "eligible"][["stock_code", "fiscal_year"]].copy()
two = pd.DataFrame([("000752", 2017), ("600753", 2023)], columns=["stock_code", "fiscal_year"])
targets = pd.concat([elig, two], ignore_index=True).drop_duplicates()
targets["stock_code"] = targets.stock_code.astype(str).str.zfill(6)
print("目标记录:", len(targets))

rows = []
universe = {}  # record -> set(art_code)
for r in targets.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    g = ch[(ch.stock_code == code) & (ch.fiscal_year == yr)]
    if g.empty:
        g = ch2[(ch2.stock_code == code) & (ch2.fiscal_year == yr)]
    if g.empty:
        continue
    first = g.sort_values("version").iloc[0]
    d0 = str(first.effective_from)[:10]
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    after = [x for x in lst if x["notice_date"][:10] > d0]
    arts = {x["art_code"] for x in after}
    universe[(code, yr)] = arts
    rows.append(dict(stock_code=code, fiscal_year=yr, first_date=d0,
                     n_announcements_total_image=len(lst), n_after=len(after),
                     n_unique_art=len(arts)))

cov = pd.DataFrame(rows)
print("\n每条记录后续公告数统计:")
print(cov.n_after.describe().round(1).to_dict())
print("合计（含跨记录重复）:", int(cov.n_after.sum()))

# 去重后的所有唯一公告
all_arts = set().union(*universe.values()) if universe else set()
print("唯一 art_code 数:", len(all_arts))

# 已有 PDF 覆盖
have = {p.stem for p in PDF.glob("*.pdf")}
covered = all_arts & have
missing = all_arts - have
print("已有 PDF 覆盖:", len(covered), "| 缺失:", len(missing))

# 重复共享度
from collections import Counter
cnt = Counter()
for s in universe.values():
    for a in s:
        cnt[a] += 1
multi = {a: n for a, n in cnt.items() if n > 1}
print("被多条记录共享的公告:", len(multi), "| 最多共享次数:", max(cnt.values()) if cnt else 0)

# 估算体积：用已有 PDF 的平均大小
sizes = [p.stat().st_size for p in PDF.glob("*.pdf")]
avg = float(np.mean(sizes)) if sizes else 0
print("现有 PDF 数:", len(sizes), "| 平均大小 KB:", round(avg / 1024, 1),
      "| 总 MB:", round(sum(sizes) / 1e6, 1))
est_mb = avg * len(missing) / 1e6
print("缺失 PDF 体积估算 MB:", round(est_mb, 1))

# 文本层可搜索比例（在已有 PDF 中抽样）
sample = list(PDF.glob("*.pdf"))[:80]
texty = 0
scanned = 0
for p in sample:
    try:
        with pdfplumber.open(p) as doc:
            t = sum(len(pg.extract_text() or "") for pg in doc.pages[:3])
        if t > 200:
            texty += 1
        else:
            scanned += 1
    except Exception:
        scanned += 1
print(f"\n抽样 {len(sample)} 份: 文本层可搜索 {texty} ({texty/max(1,len(sample)):.1%})、"
      f"疑似扫描/无文本 {scanned} ({scanned/max(1,len(sample)):.1%})")

# 汇总
COVER = pd.DataFrame([dict(stock_code=k[0], fiscal_year=k[1],
                           announcement_universe=len(v),
                           audited=len(v & have) if False else 0) for k, v in universe.items()])
universe_rows = []
for k, v in universe.items():
    universe_rows.append(dict(stock_code=k[0], fiscal_year=k[1],
                              announcement_universe=len(v),
                              covered=len(v & have),
                              missing=len(v - have),
                              coverage_ratio=round(len(v & have) / len(v), 4) if v else None))
u = pd.DataFrame(universe_rows)
u.to_csv(OUT / "c1_universe_assessment.csv", index=False, encoding="utf-8-sig")
print("\n按记录汇总:")
print(u.sort_values("announcement_universe", ascending=False).head(10).to_string(index=False))
print("\n合计核查: 唯一公告", len(all_arts), "已覆盖", len(covered), "缺失", len(missing))

summary = {
    "records": len(targets), "unique_announcements": len(all_arts),
    "covered": len(covered), "missing": len(missing),
    "shared_announcements": len(multi),
    "avg_pdf_kb": round(avg / 1024, 1),
    "est_missing_mb": round(est_mb, 1),
    "text_layer_ratio": round(texty / max(1, len(sample)), 3),
    "per_record_after_mean": round(float(cov.n_after.mean()), 1),
    "per_record_after_max": int(cov.n_after.max()),
}
(OUT / "c1_cost_summary.json").write_text(
    json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
