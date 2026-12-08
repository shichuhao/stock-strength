"""F10 交叉审计：55 条核验记录 vs 东财 F10 利润表。

分类 A-F：
A 一致（<=0.1%）
B 单位/舍入（<=2% 且可用万元/亿元取整解释）
C 疑似重述/口径差（>2%，且原始路径为表格）
D 原始解析疑错（原值为叙述路径且与 F10 差>2%，需人工定性）
E 口径不同（原值更接近 NETPROFIT 而非 PARENT_NETPROFIT）
F 无法判断（F10 无数据 / 退市不支持）
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pandas as pd

OUT = Path(__file__).resolve().parent / "output" / "c_pit"
CACHE_F10 = OUT / "f10_cache"
CACHE_F10.mkdir(exist_ok=True)


def to_symbol(code: str) -> str:
    return ("SH" if code[0] == "6" else "SZ") + code


def fetch(code: str):
    f = CACHE_F10 / f"{code}.json"
    if f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        import akshare as ak
        df = ak.stock_profit_sheet_by_report_em(symbol=to_symbol(code))
        keep = [c for c in ("REPORT_DATE", "NOTICE_DATE", "REPORT_TYPE",
                            "PARENT_NETPROFIT", "NETPROFIT", "TOTAL_PROFIT")
                if c in df.columns]
        recs = df[keep].copy()
        recs["REPORT_DATE"] = recs["REPORT_DATE"].astype(str).str[:10]
        recs["NOTICE_DATE"] = recs["NOTICE_DATE"].astype(str).str[:10]
        payload = {"ok": True, "rows": recs.to_dict("records")}
    except Exception as e:
        payload = {"ok": False, "err": str(e)[:60]}
    f.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    time.sleep(0.6)
    return payload


def classify(ours, em, em_net, note_path):
    if em is None:
        return "F", "F10无数据"
    if ours is None:
        return "F", "原值缺失"
    rel = abs(ours - em) / max(abs(em), 1e-9)
    if rel <= 0.001:
        return "A", f"差{rel:.5%}"
    if em_net is not None and abs(ours - em_net) / max(abs(em_net), 1) < 0.001:
        return "E", "原值等于净利润(含少数股东)"
    # 万元/亿元取整解释
    for unit in (1e4, 1e8):
        if abs(ours - round(em / unit) * unit) / max(abs(em), 1) < 0.001:
            return "B", f"按{int(unit)}取整"
    if note_path == "narrative":
        return "D", f"叙述路径，差{rel:.3%}（需人工定性）"
    return "C", f"表格路径，差{rel:.3%}（疑似重述）"


def main() -> int:
    s = pd.read_csv(OUT / "reg_sample55.csv", dtype={"stock": str})
    led = pd.read_csv(OUT / "c_pit_final_ledger.csv", dtype={"stock": str})
    v12 = pd.read_csv(OUT / "v12_ledger.csv", dtype={"stock": str})[["stock", "year", "v12_value",
                                                                     "v12_reason"]]
    led = led.merge(v12, on=["stock", "year"], how="left")

    rows = []
    for r in s.itertuples(index=False):
        code, yr = r.stock, int(r.year)
        meta = led[(led.stock == code) & (led.year == yr)]
        ours = float(meta.v12_value.iloc[0]) if len(meta) and pd.notna(meta.v12_value.iloc[0]) else None
        path = str(meta.v12_reason.iloc[0]) if len(meta) else ""
        norm_path = "narrative" if "narrative" in path else "table"
        data = fetch(code)
        em = em_net = nd = None
        if data.get("ok"):
            for x in data["rows"]:
                if x["REPORT_DATE"] == f"{yr}-12-31":
                    em = x.get("PARENT_NETPROFIT")
                    em_net = x.get("NETPROFIT")
                    nd = x.get("NOTICE_DATE")
                    break
        cls, why = classify(ours, em, em_net, norm_path)
        rows.append({"stock": code, "year": yr, "category": r.category,
                     "orig_value": ours, "orig_path": norm_path,
                     "f10_parent_np": em, "f10_netprofit": em_net,
                     "f10_notice_date": nd, "cls": cls, "why": why})
        print(f"{code} {yr} [{cls}] ours={ours} f10={em} nd={nd} {why}", flush=True)

    df = pd.DataFrame(rows)
    df["stock"] = df.stock.astype(str).str.zfill(6)
    df.to_csv(OUT / "f10_crosscheck_55.csv", index=False, encoding="utf-8-sig")
    print("\n分类:", df.cls.value_counts().to_dict())
    print("叙述路径:", int(df.orig_path.eq("narrative").sum()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
