"""正式回测数据入口：股票池过滤 + 退市代理日截断.

处理顺序（冻结）:
  1. listing_date <= t 才纳入
  2. universe_status == 'D' 的股票，t <= delisting_proxy 才纳入
  3. delisting_proxy 来自 last_timestamp，是代理值，非官方退市日
  4. 过滤后的数据才进入 signal_engine_v2 与 forward_returns
"""
from __future__ import annotations

import numpy as np
import pandas as pd


def apply_universe_filter(
    ts: np.ndarray, close: np.ndarray, vol: np.ndarray,
    listing_date: pd.Timestamp, delisting_proxy: pd.Timestamp | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, dict]:
    """按上市日与退市代理日截断分钟数据。返回过滤后的 ts/close/vol + 诊断。"""
    ts_dt = pd.to_datetime(ts)
    in_market = ts_dt >= pd.Timestamp(listing_date)
    if delisting_proxy is not None and pd.notna(delisting_proxy):
        in_market &= ts_dt <= pd.Timestamp(delisting_proxy)
    diag = {
        "n_input": int(len(ts)),
        "n_after_filter": int(in_market.sum()),
        "n_dropped_before_listing": int((ts_dt < pd.Timestamp(listing_date)).sum()),
        "n_dropped_after_proxy": int((ts_dt > pd.Timestamp(delisting_proxy)).sum())
        if delisting_proxy is not None and pd.notna(delisting_proxy) else 0,
        "delisting_proxy_is_official": False,
    }
    return ts[in_market], close[in_market], vol[in_market], diag
