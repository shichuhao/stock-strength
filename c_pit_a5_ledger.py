"""生成 10 条错误的归因台账（Shi 指定字段），并给出修复状态。"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

a1 = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})
fix = pd.read_csv(OUT / "a4_fix_attempt.csv", dtype={"symbol": str})
err = a1[a1.verdict == "docs_differ"].merge(fix, on=["symbol", "year"], how="left")

# 人工目视核对得到的真值（年报摘要"归属于上市公司股东的净利润"对应年度列）
verified = {
    ("002288", 2013): (46079587.57, "p1 表头'2013年'列"),
    ("002288", 2014): (6800912.83, "p1 表头'2014年'列"),
    ("000632", 2011): (11379300.00, "单位万元：1137.93万元 ×1e4"),
}
ledger = []
for _, r in err.iterrows():
    sym, yr = r.symbol, int(r.year)
    v = verified.get((sym, yr))
    true_val = v[0] if v else None
    loc = v[1] if v else ""
    old = r.parsed_abstract
    new = r.new_value_y if "new_value_y" in r else r.get("new_value")
    etype = ""
    fixway = ""
    if sym == "002288" and yr in (2013, 2014):
        etype, fixway = "列错位（取到上上期列）", "按表头年份选列"
    elif sym in ("000752",) and yr in (2020, 2021):
        etype, fixway = "列错位（取到上上期列）", "按表头年份选列"
    elif sym == "000632":
        etype, fixway = "单位（万元当元）", "识别'单位：万元'并 ×1e4"
    elif sym == "600579":
        etype, fixway = "分季度表（取到Q1）", "排除季度表，取年度累计"
    else:
        etype, fixway = "无表格上下文（疑似扫描/非标准版式）", "待 OCR"
    ledger.append({
        "股票": sym, "报告期": yr, "首次披露日期": r.get("abstract_date"),
        "错误解析值": old, "正确原文值": true_val, "v9候选值": new,
        "错误位置": loc, "错误类型": etype, "修复方式": fixway,
        "状态": ("已修（目视核对）" if true_val and new and abs(new - true_val) < 1
                 else "已修（待目视）" if new and not pd.isna(new) else "待OCR/待修"),
        "该期修订公告数": r.get("n_revision_ann"),
    })
led = pd.DataFrame(ledger)
led.to_csv(OUT / "a5_error_ledger.csv", index=False, encoding="utf-8-sig")
print(led[["股票", "报告期", "错误解析值", "正确原文值", "v9候选值", "错误类型", "状态"]]
      .to_string(index=False))
print("\n状态统计:", led["状态"].value_counts().to_dict())
print("类型统计:", led["错误类型"].value_counts().to_dict())
