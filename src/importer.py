"""通达信 .lc1 分钟线 importer.

格式（32 字节/bar，2026 新格式，价格是 float32）:
    <HHfffffII  = date, minute, open, high, low, close, amount, volume, reserved
    date   = (year - 2004) * 2048 + month * 100 + day
    minute = 结束时刻的分钟数（09:31=571, 11:30=690, 13:01=781, 15:00=900）

来源: 2026-10-23 实测破解记录（600519 日聚合 vs 通达信日线 ratio 1.0000）。
"""
from __future__ import annotations

import numpy as np
import pandas as pd

DTYPE = np.dtype([
    ("date_raw", "<u2"),
    ("minute", "<u2"),
    ("open", "<f4"),
    ("high", "<f4"),
    ("low", "<f4"),
    ("close", "<f4"),
    ("amount", "<f4"),
    ("volume", "<u4"),
    ("reserved", "<u4"),
])


def decode_date(raw: int) -> pd.Timestamp:
    year = 2004 + raw // 2048
    rest = raw % 2048
    month, day = divmod(rest, 100)
    return pd.Timestamp(year=year, month=month, day=day)


def read_lc1(path: str, symbol: str = "") -> pd.DataFrame:
    arr = np.fromfile(path, dtype=DTYPE)
    if arr.size == 0:
        raise ValueError(f"empty lc1: {path}")
    if arr.size % 1:
        pass

    dates = np.array([decode_date(int(d)) for d in arr["date_raw"]], dtype="datetime64[ns]")
    minutes = arr["minute"].astype(np.int64)
    ts = dates + minutes * np.timedelta64(1, "m")

    df = pd.DataFrame({
        "timestamp": ts,
        "symbol": symbol,
        "open": arr["open"].astype("float64"),
        "high": arr["high"].astype("float64"),
        "low": arr["low"].astype("float64"),
        "close": arr["close"].astype("float64"),
        "amount": arr["amount"].astype("float64"),
        "volume": arr["volume"].astype("float64"),
    })

    # 质量标记（对齐 ChatGPT 方案的 VALID/NO_TRADE/STALE/OUTLIER）
    quality = np.full(len(df), "VALID", dtype=object)
    quality[df["volume"].to_numpy() == 0] = "NO_TRADE"
    bad = (
        (df["close"] <= 0) | (df["high"] < df["low"])
        | ~np.isfinite(df["close"]) | ~np.isfinite(df["volume"])
    ).to_numpy()
    quality[bad] = "OUTLIER"
    df["quality"] = quality
    df["date"] = df["timestamp"].dt.normalize()

    df = df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp")
    return df.reset_index(drop=True)


def read_hf_parquet(path: str) -> pd.DataFrame:
    """读 HuggingFace 格式的个股 1min parquet（O 盘那份）。"""
    df = pd.read_parquet(path, columns=[
        "timestamp", "open", "high", "low", "close", "volume", "turnover",
    ])
    df = df.rename(columns={"turnover": "amount"})
    df["symbol"] = ""
    df["quality"] = np.where(df["volume"] > 0, "VALID", "NO_TRADE")
    df["date"] = df["timestamp"].dt.normalize()
    return df.drop_duplicates(subset=["timestamp"], keep="last").sort_values("timestamp").reset_index(drop=True)
