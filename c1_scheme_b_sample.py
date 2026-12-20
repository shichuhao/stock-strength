"""方案 B 第1步：固定公告宇宙清单（SHA-256）+ 生成 835 关键词集与 500 抽样。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

OUT = Path("output/c_pit")
CACHE = OUT / "cache"
PDF = OUT / "pdf"

base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})
ch = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
ch2 = pd.read_csv(OUT / "version_chain_2cases.csv", dtype={"stock_code": str})
elig = base[base.dim_eligibility == "eligible"][["stock_code", "fiscal_year"]]
two = pd.DataFrame([("000752", 2017), ("600753", 2023)], columns=["stock_code", "fiscal_year"])
targets = pd.concat([elig, two], ignore_index=True).drop_duplicates()
targets["stock_code"] = targets.stock_code.astype(str).str.zfill(6)

KW = ("更正", "修订", "差错", "追溯", "重新披露", "补充", "调整", "重述")

meta = {}
records_by_art = {}
for r in targets.itertuples(index=False):
    code, yr = r.stock_code, int(r.fiscal_year)
    g = ch[(ch.stock_code == code) & (ch.fiscal_year == yr)]
    if g.empty:
        g = ch2[(ch2.stock_code == code) & (ch2.fiscal_year == yr)]
    first = g.sort_values("version").iloc[0]
    d0 = str(first.effective_from)[:10]
    lst = json.loads((CACHE / f"ann_{code}.json").read_text(encoding="utf-8"))
    for x in lst:
        if x["notice_date"][:10] > d0:
            a = x["art_code"]
            meta.setdefault(a, {"art_code": a,
                                "notice_date": x["notice_date"][:10],
                                "title": (x.get("title") or "").replace("\n", " ")})
            records_by_art.setdefault(a, set()).add(f"{code}_{yr}")

uni = pd.DataFrame(list(meta.values()))
uni["is_keyword"] = uni.title.map(lambda t: any(k in t for k in KW))
uni["records"] = uni.art_code.map(lambda a: ";".join(sorted(records_by_art[a])))
uni = uni.sort_values(["notice_date", "art_code"]).reset_index(drop=True)
uni.to_csv(OUT / "c1_universe_15699.csv", index=False, encoding="utf-8-sig")
sha_all = hashlib.sha256((OUT / "c1_universe_15699.csv").read_bytes()).hexdigest()

kw = uni[uni.is_keyword].copy()
non = uni[~uni.is_keyword].copy()
print("宇宙:", len(uni), "| 关键词:", len(kw), "| 非关键词:", len(non))
print("universe sha256:", sha_all[:16], "…")

# 非关键词 500：按 (公司, 年份) 分层 —— 用系统抽样，按 stock；year 排序后等距取
non = non.sort_values(["notice_date", "art_code"]).reset_index(drop=True)
N = len(non)
n = 500
step = N / n
rng = np.random.default_rng(20261221)
start = rng.random() * step
idxs = [int(start + k * step) % N for k in range(n)]
idxs = sorted(set(idxs))
sample = non.iloc[idxs].copy()
sample["sample_type"] = "non_keyword"
kw["sample_type"] = "keyword_all"
print("抽样:", len(sample), "| 步长:", round(step, 2), "| 种子: 20261221")

# 记录抽样元数据
meta_out = {
    "universe_size": len(uni), "keyword": len(kw), "non_keyword": len(non),
    "sample_n": len(sample), "sampling": "systematic over notice_date-sorted non-keyword list",
    "seed": 20261221, "step": round(step, 4),
    "universe_csv_sha256": sha_all,
    "universe_csv": "output/c_pit/c1_universe_15699.csv",
}
(OUT / "c1_sampling.json").write_text(json.dumps(meta_out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")

# 合并待审清单（去重：若抽样非关键词与关键词不重叠，天然分开）
kw.to_csv(OUT / "c1_audit_keyword_835.csv", index=False, encoding="utf-8-sig")
sample.to_csv(OUT / "c1_audit_sample_500.csv", index=False, encoding="utf-8-sig")
allneed = pd.concat([kw, sample], ignore_index=True).drop_duplicates("art_code")
allneed.to_csv(OUT / "c1_audit_all_1335.csv", index=False, encoding="utf-8-sig")

have = {p.stem for p in PDF.glob("*.pdf")}
print("待审总数:", len(allneed), "| 已有PDF:", int(allneed.art_code.isin(have).sum()),
      "| 需下载:", int((~allneed.art_code.isin(have)).sum()))
print(json.dumps(meta_out, ensure_ascii=False, indent=2))
