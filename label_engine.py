"""标签引擎（向量化）：与 preflight_check.forward_returns 严格等价.

为什么需要它
------------
`preflight_check.forward_returns()` 里每个 horizon 都是一个 O(n) 的纯 Python 循环：

    for j in range(len(ts2) - h): ...

单只股票 16 年约 93 万个分钟 bar，全市场 3.1e9 个 bar × 4 个 horizon
≈ 1.2e10 次 Python 迭代，等同于不可执行。本模块用滑动窗口 AND + 一次性
log 运算替代，语义逐条对齐，并由 test_label_equivalence.py 在真实数据上
（含缺口、含零成交、含退市股）逐字段证明一致。

语义（与 backtest_spec.md §4 完全一致）
--------------------------------------
对每个 t（下标 j）与 h ∈ {5,15,30,60}，令 k = j + h：

  有效当且仅当
    1. ts_m[j+1 .. k] 每一步间隔恰好 1 分钟，且每一步同交易日、同 session
    2. close[j .. k] 全部有限且 > 0
    3. vol[j .. k]   全部 > 0
    4. ew[j+1 .. k]  全部有限
    5. beta[j]       有限（该时点必须有信号，缺失不得用 1 兜底）

  adj_fwd_h[j] = ln(close[k] / close[j]) − beta[j] · Σ_{i=j+1..k} ew[i]
  否则 NaN。

关于求和顺序
------------
`Σ_{i=j+1..k} ew[i]` 用 `sliding_window_view(...).sum(axis=1)` 计算，
与参考实现里的 `np.sum([...])` 具有相同的元素顺序与相同的 pairwise 归约，
因此结果是逐位一致的（不是"容差内一致"）。test_label_equivalence.py 会打印
实测的最大绝对误差来证明这一点。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

HORIZONS = (5, 15, 30, 60)
AM_START, AM_END = 571, 690
PM_START, PM_END = 781, 900


def _roll_all_true(cond: np.ndarray, length: int) -> np.ndarray:
    """out[i] = all(cond[i-length+1 : i+1])；用前缀和实现，O(n)。"""
    n = len(cond)
    out = np.zeros(n, dtype=bool)
    if length <= 0 or length > n:
        return out
    c = np.concatenate(([0], np.cumsum(~cond, dtype=np.int64)))
    idx = np.arange(length - 1, n)
    out[idx] = (c[idx + 1] - c[idx + 1 - length]) == 0
    return out


def forward_returns_fast(
    ts: np.ndarray, close: np.ndarray, vol: np.ndarray, mod: np.ndarray,
    ew: np.ndarray, beta: np.ndarray, horizons=HORIZONS,
) -> pd.DataFrame:
    """向量化未来收益标签.

    ts/close/vol/mod 必须是 compute_minute_returns() 返回的**已对齐**数组。
    ew   : 与 ts 对齐的基准收益（缺失为 NaN）
    beta : 与 ts 对齐的逐时点 beta（无信号处为 NaN）

    返回 DataFrame: timestamp, raw_close, adj_fwd_{h}m ...
    """
    ts = np.asarray(ts)
    close = np.asarray(close, dtype=np.float64)
    vol = np.asarray(vol, dtype=np.float64)
    ew = np.asarray(ew, dtype=np.float64)
    beta = np.asarray(beta, dtype=np.float64)
    n = len(ts)
    if not (len(close) == len(vol) == len(ew) == len(beta) == n):
        raise ValueError("ts/close/vol/ew/beta 长度必须一致")

    out = pd.DataFrame({"timestamp": ts, "raw_close": close})
    if n < 2:
        for h in horizons:
            out[f"adj_fwd_{h}m"] = np.nan
        return out

    ts_m = ts.astype("datetime64[m]").astype(np.int64)
    dates = ts.astype("datetime64[D]")
    minute_of_day = ts_m % (24 * 60)
    am = (minute_of_day >= AM_START) & (minute_of_day <= AM_END)
    pm = (minute_of_day >= PM_START) & (minute_of_day <= PM_END)

    # 每一步（i-1 -> i）的连续性：1 分钟 + 同日 + 同 session
    step_ok = np.zeros(n, dtype=bool)
    if n > 1:
        step_ok[1:] = ((ts_m[1:] - ts_m[:-1]) == 1) & (dates[1:] == dates[:-1]) & (
            (am[1:] & am[:-1]) | (pm[1:] & pm[:-1]))

    price_ok = np.isfinite(close) & (close > 0)
    vol_ok = vol > 0
    ew_ok = np.isfinite(ew)
    ew_filled = np.where(ew_ok, ew, 0.0)

    for h in horizons:
        h = int(h)
        if n <= h:
            out[f"adj_fwd_{h}m"] = np.nan
            continue
        k = np.arange(h, n)
        j = k - h

        ok = (_roll_all_true(price_ok, h + 1)[k]      # close[j..k]
              & _roll_all_true(vol_ok, h + 1)[k]      # vol[j..k]
              & _roll_all_true(step_ok, h)[k]         # 每一步连续（隐含有同日同 session）
              & _roll_all_true(ew_ok, h)[k]           # ew[j+1..k]
              & np.isfinite(beta[j]))                 # beta_t 必须存在

        # Σ_{i=j+1..k} ew[i]：固定长度滑动窗口求和，元素顺序与 np.sum 一致
        w = np.lib.stride_tricks.sliding_window_view(ew_filled, h)   # w[s] = ew[s..s+h-1]
        mkt_all = w[j + 1].sum(axis=1)                                # 对应 j+1..j+h

        vals = np.full(n, np.nan)
        if ok.any():
            jj, kk = j[ok], k[ok]
            raw = np.log(close[kk] / close[jj])
            vals[jj] = raw - beta[jj] * mkt_all[ok]
        out[f"adj_fwd_{h}m"] = vals

    return out
