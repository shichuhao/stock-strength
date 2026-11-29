"""第三阶段信号引擎 V2.1（Shi 批准的新引擎路线）.

与冻结模型参数完全一致，仅修正收益口径与连续性处理：
  - 个券收益: 调用 benchmark_builder_v22.compute_minute_returns()
              （1min 间隔 + 同 session + 排序去重）
  - 基准收益: 直接取 benchmark_minute_v2.parquet 的 ew_return（v22 口径）
  - 无效分钟（午休边界/跨缺口/零成交/低覆盖）完全不进入计算
  - Beta / sigma 滚动窗口在「有效分钟序列」上计算，跨 session/跨日延续历史，
    不重置窗口 —— 与冻结 model.py 的定义一致
  - 所有窗口 shift(1)，严格无前视

冻结参数（与 src/model.py 一致）:
  BETA_WINDOW=2400, BETA_MIN=600, VOL_WINDOW=120, VOL_MIN=30,
  STD_CLIP=4, EMA_HALFLIFE=5, 观察窗 5/30/60, CAR 日内归零

V2.1: pair dropna 后 rolling，与冻结模型在干净数据上逐字段一致。
不修改 src/model.py。回测使用本引擎。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import compute_minute_returns  # noqa: E402

BETA_WINDOW = 2400
BETA_MIN = 600
VOL_WINDOW = 120
VOL_MIN = 30
STD_CLIP = 4.0
EMA_HALFLIFE = 5
OBS_WINDOWS = (5, 30, 60)


def compute_signals_v2(
    stock_ts: np.ndarray, stock_close: np.ndarray, stock_vol: np.ndarray,
    bench: pd.DataFrame,
    beta_window: int = BETA_WINDOW, beta_min: int = BETA_MIN,
    vol_window: int = VOL_WINDOW, vol_min: int = VOL_MIN,
) -> pd.DataFrame:
    """计算分钟级市场中性信号（v22 口径，跨段延续历史）.

    bench: 含 timestamp / ew_return 的 DataFrame（V2 基准 parquet 的子集）
    """
    b = bench.set_index(pd.to_datetime(bench["timestamp"]))["ew_return"]
    b = b[~b.index.duplicated(keep="last")].sort_index()

    # 个券收益：v22 纯函数（1min + 同session + 排序去重）
    mod = (stock_ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    res = compute_minute_returns(stock_ts, stock_close, stock_vol, mod)
    ts2 = pd.DatetimeIndex(res["ts"])
    r_i = pd.Series(res["r"], index=ts2)
    valid = pd.Series(res["valid"], index=ts2)

    # 对齐基准：只保留个券有效 且 基准 ew 有效的分钟
    r_m = b.reindex(ts2)
    ok = valid & r_m.notna() & np.isfinite(r_m)
    d = pd.DataFrame({"r_i": r_i, "r_m": r_m})[ok].sort_index()
    if len(d) < beta_min + 10:
        return pd.DataFrame()

    # 与冻结 model.py 一致：pair dropna 后才 rolling（首根 r_i=NaN 不占窗口位置）
    d = d.dropna(subset=["r_i", "r_m"]).copy()
    if len(d) < beta_min + 10:
        return pd.DataFrame()

    # Beta: 过去 beta_window 个有效分钟估计，shift(1) 杜绝前视
    cov = d["r_i"].rolling(beta_window, min_periods=beta_min).cov(d["r_m"])
    var = d["r_m"].rolling(beta_window, min_periods=beta_min).var()
    beta = (cov / var.replace(0, np.nan)).shift(1)
    beta = beta.ffill().fillna(1.0)  # 冷启动 beta=1（与冻结模型一致）

    d["beta"] = beta
    d["eps"] = d["r_i"] - d["beta"] * d["r_m"]

    # sigma: 过去 vol_window 个有效分钟，shift(1)
    sigma = d["eps"].rolling(vol_window, min_periods=vol_min).std().shift(1)
    d["sigma"] = sigma.ffill()
    d["Z"] = (d["eps"] / d["sigma"].replace(0, np.nan)).clip(-STD_CLIP, STD_CLIP)
    d["Strength"] = d["Z"].ewm(halflife=EMA_HALFLIFE, adjust=False).mean()

    day = d.index.normalize()
    d["CAR"] = d.groupby(day)["eps"].cumsum()
    for w in OBS_WINDOWS:
        d[f"strength_{w}m"] = d.groupby(day)["Strength"].transform(
            lambda x: x.rolling(w, min_periods=max(2, w // 3)).mean()
        )
    d["date"] = day
    return d.reset_index().rename(columns={"index": "timestamp"})
