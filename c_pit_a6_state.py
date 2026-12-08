"""更新台账：两条补修结果 + 当前确认准确率。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

led = pd.read_csv(OUT / "a5_error_ledger.csv", dtype={"symbol": str})

fixes = {
    ("000632", 2011): dict(true=11379300.0, new=11379300.0, type="单位（万元当元）",
                           way="叙述式原文 + '单位：万元' 换算 ×1e4", status="已修（原文证据）",
                           ev="p4：归属于上市公司股东的净利润为1137.93万元"),
    ("600579", 2023): dict(true=-2768000000.0, new=-2768000000.0,
                           type="分季度表（取到Q1）",
                           way="改取年度叙述数据（亿元）换算 ×1e8", status="已修（原文证据）",
                           ev="p10：归属于上市公司股东的净利润为-27.68亿元"),
}
for i, r in led.iterrows():
    k = (r["股票"], int(r["报告期"]))
    if k in fixes:
        f = fixes[k]
        led.at[i, "正确原文值"] = f["true"]
        led.at[i, "v9候选值"] = f["new"]
        led.at[i, "错误类型"] = f["type"]
        led.at[i, "修复方式"] = f["way"]
        led.at[i, "状态"] = f["status"]
        led.at[i, "原文证据"] = f["ev"]
led.to_csv(OUT / "a5_error_ledger.csv", index=False, encoding="utf-8-sig")

# 当前确认准确率：A3 的 170 + 已确认修复 4 条（002288×2 目视 + 000632 + 600579）
confirmed_fix = 4
parsed = 193
base = 170
acc = (base + confirmed_fix) / parsed
summary = {"parsed": parsed, "a3_correct": base,
           "confirmed_fixes": confirmed_fix,
           "correct_now": base + confirmed_fix,
           "accuracy_confirmed": round(acc, 4),
           "pending_visual": ["000752 2020", "000752 2021"],
           "pending_ocr": ["002288 2016", "600385 2018", "002200 2017", "002200 2024"],
           "note": "只计已目视确认或原文证据确凿的修复；000752 两条未计"}
(OUT / "a6_accuracy_state.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
print(led[["股票", "报告期", "错误解析值", "正确原文值", "错误类型", "状态"]].to_string(index=False))
print(json.dumps(summary, ensure_ascii=False, indent=2))
