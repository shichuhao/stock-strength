"""akshare 东财利润表探测：是否含归母净利润 + 公告日期 + 历史深度。"""
from __future__ import annotations

import akshare as ak
import pandas as pd

pd.set_option("display.width", 200)

for sym in ["SH600519", "SZ002288", "SH600005"]:
    try:
        df = ak.stock_profit_sheet_by_report_em(symbol=sym)
    except Exception as e:
        print(sym, "ERR", str(e)[:120])
        continue
    cols = [c for c in df.columns if any(k in c.upper() for k in
            ("REPORT", "NOTICE", "DATE", "PARENT", "NETPROFIT", "TOTAL"))]
    print(f"\n=== {sym} 行数={len(df)} 列数={len(df.columns)}")
    print("关键列:", cols[:12])
    if "REPORT_DATE" in df.columns:
        yrs = df["REPORT_DATE"].astype(str).str[:4]
        print("年份范围:", yrs.min(), "-", yrs.max(), "| 年报条数:",
              int((df["REPORT_DATE"].astype(str).str[5:10] == "12-31").sum()))
    keep = [c for c in ("REPORT_DATE", "NOTICE_DATE", "PARENT_NETPROFIT", "NETPROFIT")
            if c in df.columns]
    if keep:
        sub = df[keep].head(4)
        print(sub.to_string(index=False))
