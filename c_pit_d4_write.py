"""写 D4 修复结果（10 条）与审计。"""
from __future__ import annotations

import hashlib
from pathlib import Path

import pandas as pd

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

rows = [
    # stock, year, art(first disclosure), chain value, original exact value, page, kind, verdict
    ("002663", 2019, "AN202006141384860357", -1045864800.00, -1045864800.00, 28,
     "narrative_万元（-104,586.48万元，精确）", "PASS"),
    ("603369", 2021, "AN202204151559439444", 2029000000.00, 2029127929.45, 5,
     "主要会计数据表（元）", "PASS"),
    ("603369", 2023, "AN202404291631608134", 3136000000.00, 3136042999.78, 5,
     "主要会计数据表（元）", "PASS"),
    ("600678", 2019, "AN202004171378155251", 39302100.00, 39302096.56, 5,
     "主要会计数据表（元）", "PASS"),
    ("600750", 2023, "AN202403221627622547", 708291520.66, 708291520.66, 52,
     "合并利润表（元）", "PASS"),
    ("600579", 2019, "AN202004231378504689", -158420225.40, -158420225.40, 33,
     "主要会计数据/正文（元）", "PASS"),
    ("600579", 2023, "AN202404261631442592", -2768000000.00, None, None,
     "仅亿元取整（-27.68亿元）；精确归母未定位", "PENDING"),
    ("000695", 2023, "AN202403191627214390", -18109027.64, None, None,
     "**错误文件**：该 art_code 是《关于延期披露2023年年度报告的提示性公告》，"
     "真实年报为 2024-03-21 AN202403201627320526；PDF 未下载", "FAIL"),
    ("600338", 2025, "AN202604221821461909", 512000000.00, 512033436.59, 6,
     "主要会计数据表/权益变动（元）", "PASS"),
    ("600753", 2023, "AN202406111635972464", -51495343.33, -51495343.33, 2,
     "年报 p2/p11/p13（元）", "PASS"),
]

rows = [(r[0].zfill(6), *r[1:]) for r in rows]
df = pd.DataFrame(rows, columns=["stock_code", "fiscal_year", "first_art",
                                 "chain_value", "original_exact_value", "page",
                                 "evidence_kind", "D4_verdict"])
df["pdf_sha256"] = [hashlib.sha256((PDF / f"{a}.pdf").read_bytes()).hexdigest()
                    if (PDF / f"{a}.pdf").exists() else "" for a in df.first_art]
df["diff_vs_chain"] = (df.original_exact_value - df.chain_value).round(2)
df["note"] = ""
df.loc[df.D4_verdict == "PASS", "note"] = "精确值可在原文定位；链值若为取整（diff≠0）记录精度差"
df.loc[df.D4_verdict == "FAIL", "note"] = "首次披露文件不是年报，需要更正来源"
df.loc[df.D4_verdict == "PENDING", "note"] = "仅有亿元取整，未定位精确归母"
df.to_csv(OUT / "d4_recheck_10.csv", index=False, encoding="utf-8-sig")
print(df[["stock_code", "fiscal_year", "chain_value", "original_exact_value",
          "diff_vs_chain", "D4_verdict"]].to_string(index=False))
print("\n判定:", df.D4_verdict.value_counts().to_dict())
