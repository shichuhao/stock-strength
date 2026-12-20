"""纠错：000695 来源 + 5 条数值回填（保留旧值审计）。"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

chain = pd.read_csv(OUT / "p2_chains_36.csv", dtype={"stock_code": str})
base = pd.read_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", dtype={"stock_code": str})

audit = []


def sha(art):
    p = PDF / f"{art}.pdf"
    return hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else ""


# 1) 000695 2023 来源纠正
m = (chain.stock_code == "000695") & (chain.fiscal_year == 2023) & (chain.version == 1)
old = chain.loc[m].iloc[0]
audit.append(dict(stock_code="000695", fiscal_year=2023, field="first_disclosure_source",
                  old_value=str(old.source_art_code), new_value="AN202403201627320526",
                  reason="原art_code为《关于延期披露2023年年度报告的提示性公告》，非年报",
                  page=75, new_art="AN202403201627320526",
                  sha256=sha("AN202403201627320526"),
                  evidence="年报p75 合并利润表：归属于母公司股东的净利润 -18,109,027.64；p12叙述-1810.90万元"))
chain.loc[m, "source_art_code"] = "AN202403201627320526"
chain.loc[m, "effective_from"] = "2024-03-21"
chain.loc[m, "evidence"] = "年报 p75 合并利润表；归母 -18,109,027.64"

# 2) 5 条精确值回填
BACKFILL = {
    ("603369", 2021): (2029127929.45, 5, "主要会计数据表"),
    ("603369", 2023): (3136042999.78, 5, "主要会计数据表"),
    ("600678", 2019): (39302096.56, 5, "主要会计数据表"),
    ("600338", 2025): (512033436.59, 6, "主要会计数据表 / 权益变动表"),
    ("600579", 2023): (-2768281552.97, 85, "合并利润表 归属于母公司股东的净利润"),
}
for (code, yr), (newv, page, kind) in BACKFILL.items():
    mc = (chain.stock_code == code) & (chain.fiscal_year == yr) & (chain.version == 1)
    oldv = float(chain.loc[mc, "value"].iloc[0])
    art = str(chain.loc[mc, "source_art_code"].iloc[0])
    audit.append(dict(stock_code=code, fiscal_year=yr, field="first_disclosure_value",
                      old_value=f"{oldv:.2f}", new_value=f"{newv:.2f}",
                      reason="取整值→原文精确值回填", page=page, new_art=art,
                      sha256=sha(art), evidence=f"{kind} p{page}: {newv:,.2f}"))
    chain.loc[mc, "value"] = newv
    chain.loc[mc, "evidence"] = f"{kind} p{page}: {newv:,.2f}"
    # baseline L3 同步
    mb = (base.stock_code == code) & (base.fiscal_year == yr)
    base.loc[mb, "L3_final_value"] = newv

chain.to_csv(OUT / "p2_chains_36.csv", index=False, encoding="utf-8-sig")
base.to_csv(OUT / "C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv", index=False, encoding="utf-8-sig")
ad = pd.DataFrame(audit)
ad.to_csv(OUT / "pit_corrections_audit.csv", index=False, encoding="utf-8-sig")
print(ad[["stock_code", "fiscal_year", "field", "old_value", "new_value", "page"]].to_string(index=False))
print("\n审计行:", len(ad))
