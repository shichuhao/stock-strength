"""回测信号适配层：不改 model.py，用 v22 收益口径构造干净输入.

关键：model.compute_signals 的 _logret 只排除跨日，不检查 1min/session。
本适配层把「非连续 / 无成交 / 价格无效」的 bar 标为 quality='NO_TRADE'，
使其被 model 的 VALID_QUALITY 过滤剔除，从而间接满足 v22 连续性口径。
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from benchmark_builder_v22 import MINUTES, compute_minute_returns  # noqa: E402
from model import compute_signals  # noqa: E402


def adapt_stock(ts: np.ndarray, close: np.ndarray, vol: np.ndarray,
                symbol: str = "") -> pd.DataFrame:
    """按 v22 口径标记 bar，输出 model.compute_signals 可直接消费的 DataFrame."""
    res = compute_minute_returns(ts, close, vol,
                                 (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32))
    ts2, cl2, v2 = res["ts"], res["close"], res["vol"]
    valid = res["valid"]
    # 收益可计算的分钟 -> VALID；其余分钟 -> NO_TRADE（被 model 过滤）
    quality = np.where(valid, "VALID", "NO_TRADE")
    return pd.DataFrame({
        "timestamp": pd.to_datetime(ts2),
        "symbol": symbol,
        "close": cl2,
        "volume": v2,
        "quality": quality,
    })


def adapt_benchmark(bench: pd.DataFrame) -> pd.DataFrame:
    """基准用 V2 parquet 的 ew_return：把价格序列构造成「收益一致」的伪收盘价.

    ⚠️ 本函数保留给历史版本对照；第三阶段回测改用 signal_engine_v2，
    直接消费 ew_return 不经伪价格。由于 model.compute_signals 从 bench.close 计算 r_m，
    我们用 exp(cumsum(ew_return)) 构造连续价格，保证 ln(P_t/P_t-1) == ew_return_t。
    低覆盖分钟 ew=NaN -> 价格为 NaN -> model 过滤该分钟。
    """
    b = bench.copy().sort_values("timestamp")
    r = b["ew_return"].fillna(0.0).to_numpy()
    # V2 的 ew_return 是个股【对数收益】的等权平均，伪价格必须用 exp(cumsum)
    # 才能满足 ln(P_t/P_{t-1}) == ew_return_t；用 cumprod(1+r) 会得到 ln(1+r) 口径偏差
    px = 1000.0 * np.exp(np.cumsum(r))
    px[b["ew_return"].isna().to_numpy()] = np.nan
    return pd.DataFrame({"timestamp": b["timestamp"], "close": px})
