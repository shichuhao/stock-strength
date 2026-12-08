"""baostock 财报字段与 PIT 能力探测。

关注：
- query_profit_data 是否给 pubDate（披露日）、statDate（报告期）
- 是否含归母净利润（还是仅净利润）
- 退市股（600005）能否查询
"""
from __future__ import annotations

import baostock as bs
import pandas as pd

lg = bs.login()
print("login:", lg.error_code, lg.error_msg)

CODES = [("sh.600519", "2023-12-31"), ("sh.600005", "2014-12-31"),
         ("sz.002288", "2013-12-31"), ("sz.000892", "2020-12-31")]

rows = []
for code, period in CODES:
    rs = bs.query_profit_data(code=code, year=int(period[:4]), quarter=4)
    if rs.error_code != "0":
        print(f"{code} {period}: ERR {rs.error_code} {rs.error_msg}")
        continue
    data = rs.get_data()
    if data.empty:
        print(f"{code} {period}: 空")
        continue
    print(f"\n=== {code} {period} ===")
    print("字段:", list(data.columns))
    print(data.to_string(index=False)[:900])
    rows.append(data.assign(code=code))

bs.logout()
