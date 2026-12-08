"""第一步：55 条已核验记录的样本结构审计（不拟合任何模型）。

输出：公司数、年份数、每公司记录数分布、集中度、类别分布、分层样本量。
"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")

parts = []
for f, keep in (("p2_results.csv", "正确"), ("p3_results.csv", "正确"),
                ("p5_results.csv", "正确")):
    d = pd.read_csv(OUT / f, dtype={"stock": str})
    d = d[d.judgement == keep][["stock", "year", "category"]].copy()
    d["batch"] = f.replace("_results.csv", "")
    parts.append(d)
v = pd.concat(parts, ignore_index=True)
v["stock"] = v.stock.astype(str).str.zfill(6)
v = v.drop_duplicates(subset=["stock", "year"]).sort_values(["stock", "year"])
v.to_csv(OUT / "reg_sample55.csv", index=False, encoding="utf-8-sig")

n = len(v)
companies = v.stock.nunique()
years = v.year.nunique()
per_company = v.groupby("stock").size()
per_year = v.groupby("year").size()
cat = v.category.value_counts()

report = {
    "records": n,
    "companies": companies,
    "years_covered": years,
    "year_min": int(v.year.min()),
    "year_max": int(v.year.max()),
    "records_per_company": {"mean": round(per_company.mean(), 2),
                            "median": float(per_company.median()),
                            "max": int(per_company.max()),
                            "distribution": per_company.value_counts()
                            .sort_index().to_dict()},
    "companies_with_ge2": int((per_company >= 2).sum()),
    "top_company_share": round(per_company.max() / n, 3),
    "top3_company_share": round(per_company.sort_values(ascending=False)
                                .head(3).sum() / n, 3),
    "per_year": per_year.sort_index().to_dict(),
    "top_year_share": round(per_year.max() / n, 3),
    "category": cat.to_dict(),
    "category_share": (cat / n).round(3).to_dict(),
    "batches": v.batch.value_counts().to_dict(),
}
(OUT / "reg_structure_audit.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

print(json.dumps(report, ensure_ascii=False, indent=2))
print("\n每公司记录数：")
print(per_company.value_counts().sort_index().to_string())
print("\n年度分布：")
print(per_year.sort_index().to_string())
