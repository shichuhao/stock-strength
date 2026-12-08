"""验证东财 F10 利润表：归母数值正确性 + 在市/ST/创业板覆盖。"""
from __future__ import annotations

import akshare as ak

CHECKS = [("SH600519", "2023-12-31", 74734000000.0, "茅台2023归母≈747.3亿"),
          ("SZ000695", "2019-12-31", 13329548.16, "自建已核验 000695 2019"),
          ("SZ000632", "2011-12-31", 11379300.0, "自建已核验 000632 2011"),
          ("SZ300388", "2020-12-31", 331491292.20, "P5 已核验 300388 2020")]

for sym, period, truth, note in CHECKS:
    try:
        df = ak.stock_profit_sheet_by_report_em(symbol=sym)
        sub = df[df["REPORT_DATE"].astype(str).str[:10] == period]
        if sub.empty:
            print(f"{sym} {period}: 无该期")
            continue
        r = sub.iloc[0]
        val = float(r.get("PARENT_NETPROFIT"))
        diff = abs(val - truth) / abs(truth)
        print(f"{sym} {period}: 归母={val:,.2f} 真值={truth:,.2f} 相对差={diff:.5%} "
              f"公告日={str(r.get('NOTICE_DATE'))[:10]}  ({note})")
    except Exception as e:
        print(f"{sym} {period}: ERR {str(e)[:60]}")
