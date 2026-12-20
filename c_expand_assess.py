"""C 方向扩样路径可行性与成本评估（只读；不改任何资格字段/数据）。

输出：output/c_pit/expansion_assess.json
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
KW = ("更正", "修订", "差错", "追溯", "重新披露", "补充", "调整", "重述")

b = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
b["stock_code"] = b["stock_code"].str.zfill(6)
b["fiscal_year"] = b["fiscal_year"].astype(int)

ann = {f.stem.replace("ann_", ""): json.loads(f.read_text(encoding="utf-8"))
       for f in CACHE.glob("ann_*.json")}
art = {}
for lst in ann.values():
    for x in lst:
        art[x["art_code"]] = (x["notice_date"][:10], (x.get("title") or "").replace("\n", " "))

b["d0"] = b.source_document.map(lambda a: art.get(a, ("", ""))[0])
missing_d0 = int((b.d0 == "").sum())


def stats(df: pd.DataFrame, label: str) -> dict:
    arts = set()
    trunc = []
    n_after_sum = 0
    for r in df.itertuples():
        lst = ann.get(r.stock_code, [])
        mind = min((x["notice_date"][:10] for x in lst), default="9999")
        if r.d0 and r.d0 <= mind:
            trunc.append(f"{r.stock_code}_{r.fiscal_year}")
        after = [x for x in lst if x["notice_date"][:10] > r.d0]
        n_after_sum += len(after)
        arts |= {x["art_code"] for x in after}
    kw = {a for a in arts if any(k in art[a][1] for k in KW)}
    return dict(label=label, records=len(df), unique_after=len(arts), keyword=len(kw),
                sum_after=n_after_sum, trunc_risk=len(trunc), trunc_list=trunc[:20])


sets = {
    "eligible36": b[b.dim_eligibility == "eligible"],
    "cond87": b[(b.dim_eligibility == "conditional") & (b.dim_value_evidence == "none")],
    "cond18": b[(b.dim_eligibility == "conditional") & (b.dim_value_evidence != "none")],
    "excluded52": b[b.dim_eligibility == "excluded"],
    "all193": b,
}

out = {"missing_d0": missing_d0, "sets": {}, "ar_gap": {}}
for k, df in sets.items():
    out["sets"][k] = stats(df, k)

# 20 家公司缓存内的年报年份 vs baseline 年份
pat = re.compile(r"(\d{4})\s*年年度报告")
ar_years = {}
for code, lst in sorted(ann.items()):
    yrs = set()
    for x in lst:
        t = (x.get("title") or "").replace("\n", " ")
        if "年度报告" in t and "摘要" not in t and "取消" not in t and "英文" not in t:
            m = pat.search(t)
            if m:
                yrs.add(int(m.group(1)))
    ar_years[code] = sorted(yrs)
    have = set(b[b.stock_code == code].fiscal_year)
    miss = sorted(yrs - have)
    if miss:
        out["ar_gap"][code] = miss

out["ar_years_total"] = sum(len(v) for v in ar_years.values())
out["firms"] = {c: dict(n_ann=len(ann[c]), min_date=min(x["notice_date"][:10] for x in ann[c]),
                        ar_years=len(ar_years[c])) for c in sorted(ann)}

# 每类记录的 PDF 覆盖率
pdf_dir = OUT / "pdf"
out["pdf_exists"] = {}
for g in ["eligible", "conditional", "excluded"]:
    s = b[b.dim_eligibility == g]
    out["pdf_exists"][g] = dict(n=len(s), have=int(s.source_document.map(
        lambda d: (pdf_dir / f"{d}.pdf").exists()).sum()))

# 87 条 conditional/none 的子类型
c87 = sets["cond87"]
out["cond87_types"] = c87.L1_parse_path.value_counts().to_dict()
out["cond87_no_pdf"] = c87[c87.source_document.map(
    lambda d: not (pdf_dir / f"{d}.pdf").exists())][["stock_code", "fiscal_year"]].values.tolist()

# 与已有 C1 宇宙（38 条，15699 唯一）的增量重叠
old = pd.read_csv(OUT / "c1_universe_15699.csv", dtype={"art_code": str})
old_all = set(old.art_code)
old_kw = set(old[old.is_keyword].art_code)
out["incremental"] = {}
for k, df in sets.items():
    arts = set()
    for r in df.itertuples():
        lst = ann.get(r.stock_code, [])
        after = [x for x in lst if x["notice_date"][:10] > r.d0]
        arts |= {x["art_code"] for x in after}
    kw = {a for a in arts if any(kw_ in art[a][1] for kw_ in KW)}
    out["incremental"][k] = dict(
        arts=len(arts), new_arts=len(arts - old_all),
        kw=len(kw), new_kw=len(kw - old_kw),
        kw_already_downloaded=len(kw & old_kw),
    )

# 体积/耗时（实测基准）
out["measured"] = dict(
    c1_pdf_download_1335_s=714, c1_pdf_download_workers=8,
    c1_pdf_audit_1335_s=1106, c1_audit_workers=4,
    pdf_total=sum(1 for _ in pdf_dir.glob("*.pdf")),
    pdf_total_gb=round(sum(p.stat().st_size for p in pdf_dir.glob("*.pdf")) / 1e9, 2),
)

(OUT / "expansion_assess.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
print(json.dumps({k: v for k, v in out.items() if k != "firms"}, ensure_ascii=False, indent=1)[:4000])
