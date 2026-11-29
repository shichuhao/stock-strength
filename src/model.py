"""分钟级市场中性独立强弱模型（第一版）.

按 ChatGPT 分享对话的方案实现：
    r_i,t     = ln(P_i,t / P_i,t-1)
    r_m,t     = ln(I_t / I_t-1)
    eps_i,t   = r_i,t - beta_i,t * r_m,t        (beta 过去估计，无前视)
    Z_i,t     = clip(eps / sigma_120, -4, 4)
    S_i,t     = EMA(Z, halflife=5min)
    CAR_i,t   = 日内累积 eps（每个交易日开盘清零）

参数（第一版）:
    BETA_WINDOW=2400 有效分钟, BETA_MIN=600, VOL_WINDOW=120, VOL_MIN=30,
    STD_CLIP=4, EMA_HALFLIFE=5, 观察窗 5/30/60
"""
from __future__ import annotations

import numpy as np
import pandas as pd

BETA_WINDOW = 2400
BETA_MIN = 600
VOL_WINDOW = 120
VOL_MIN = 30
STD_CLIP = 4.0
EMA_HALFLIFE = 5
VALID_QUALITY = ("VALID",)


def _logret(close: pd.Series) -> pd.Series:
    """日内对数收益；跨日不连续处置 NaN，避免把隔夜跳空算进分钟收益。"""
    r = np.log(close / close.shift(1))
    cur_day = close.index.normalize().to_numpy()
    prev_day = np.concatenate([[cur_day[0]], cur_day[:-1]])
    r[cur_day != prev_day] = np.nan
    return r


def compute_signals(
    stock: pd.DataFrame,
    bench: pd.DataFrame,
    beta_window: int = BETA_WINDOW,
    beta_min: int = BETA_MIN,
    vol_window: int = VOL_WINDOW,
    vol_min: int = VOL_MIN,
) -> pd.DataFrame:
    if stock.empty or bench.empty:
        return pd.DataFrame()

    s = stock.set_index("timestamp").sort_index()
    b = bench.set_index("timestamp").sort_index()
    df = pd.DataFrame(index=s.index)
    df["close"] = s["close"]
    df["volume"] = s["volume"]
    df["quality"] = s["quality"]
    df["bench_close"] = b["close"].reindex(df.index)

    valid = df["quality"].isin(VALID_QUALITY) & df["bench_close"].notna() & df["close"].notna()
    df = df[valid].copy()
    if len(df) < beta_min + 10:
        return pd.DataFrame()

    df["r_i"] = _logret(df["close"])
    df["r_m"] = _logret(df["bench_close"])
    pair = df[["r_i", "r_m"]].dropna()

    # 滚动 Beta：用 t 之前的数据估计，shift(1) 杜绝前视
    cov = pair["r_i"].rolling(beta_window, min_periods=beta_min).cov(pair["r_m"])
    var = pair["r_m"].rolling(beta_window, min_periods=beta_min).var()
    beta = (cov / var.replace(0, np.nan)).shift(1)
    df["beta"] = beta.reindex(df.index)
    df["beta"] = df["beta"].ffill()
    df["beta"] = df["beta"].fillna(1.0)  # 冷启动用 beta=1

    df["eps"] = df["r_i"] - df["beta"] * df["r_m"]
    sig = df["eps"].rolling(vol_window, min_periods=vol_min).std().shift(1)
    df["sigma"] = sig.reindex(df.index).ffill()
    df["Z"] = (df["eps"] / df["sigma"].replace(0, np.nan)).clip(-STD_CLIP, STD_CLIP)
    df["Strength"] = df["Z"].ewm(halflife=EMA_HALFLIFE, adjust=False).mean()

    # CAR 按交易日归零
    day = df.index.normalize()
    df["CAR"] = df.groupby(day)["eps"].cumsum()

    for w in (5, 30, 60):
        df[f"strength_{w}m"] = df.groupby(day)["Strength"].transform(
            lambda x: x.rolling(w, min_periods=max(2, w // 3)).mean()
        )

    df["date"] = day
    df["symbol"] = stock["symbol"].iloc[0] if "symbol" in stock else ""
    return df.reset_index()


def rank_latest(signals: dict[str, pd.DataFrame]) -> pd.DataFrame:
    rows = []
    for sym, df in signals.items():
        if df.empty:
            continue
        last = df.iloc[-1]
        rows.append({
            "symbol": sym,
            "timestamp": last["timestamp"],
            "close": last["close"],
            "beta": last["beta"],
            "Strength": last["Strength"],
            "CAR": last["CAR"],
            "strength_5m": last["strength_5m"],
            "strength_30m": last["strength_30m"],
            "strength_60m": last["strength_60m"],
        })
    out = pd.DataFrame(rows)
    if out.empty:
        return out
    for col in ("Strength", "CAR", "strength_5m", "strength_30m", "strength_60m"):
        out[f"rank_{col}"] = out[col].rank(ascending=False, method="min").astype(int)
    out["composite"] = (
        out["rank_Strength"] + out["rank_CAR"] + out["rank_strength_30m"]
    ) / 3.0
    out = out.sort_values("composite").reset_index(drop=True)
    out.insert(0, "rank", range(1, len(out) + 1))
    return out
