"""把 000752 两条目视确认写入台账与准确率状态。"""
from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"

led = pd.read_csv(OUT / "a5_error_ledger.csv", dtype={"symbol": str})
fix = {
    ("000752", 2020): dict(true=14052996.41, ev="p3 主要会计数据表 2020年列，单位：元；扣非行为3,185,985.75（未混）"),
    ("000752", 2021): dict(true=-14372990.07, ev="p2 主要会计数据表 2021年列，单位：元；扣非行为-151,873.25（未混）"),
}
for i, r in led.iterrows():
    k = (r["股票"], int(r["报告期"]))
    if k in fix:
        led.at[i, "正确原文值"] = fix[k]["true"]
        led.at[i, "状态"] = "已修（目视核对）"
        led.at[i, "原文证据"] = fix[k]["ev"]
led.to_csv(OUT / "a5_error_ledger.csv", index=False, encoding="utf-8-sig")

parsed, base, confirmed = 193, 170, 6  # 002288x2 + 000632 + 600579 + 000752x2
summary = {"parsed": parsed, "a3_correct": base, "confirmed_fixes": confirmed,
           "correct_now": base + confirmed,
           "accuracy_confirmed": round((base + confirmed) / parsed, 4),
           "pending_ocr": ["002288 2016", "600385 2018", "002200 2017", "002200 2024"],
           "note": "000752 两条已目视确认（表头年份列、单位元、扣非独立行）"}
(OUT / "a6_accuracy_state.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                            encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
print(led[led["股票"] == "000752"][["报告期", "错误解析值", "正确原文值", "状态"]].to_string(index=False))
