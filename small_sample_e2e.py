"""第三阶段小样本端到端验证：真实股票 + V2 基准，短窗口走通信号→标签.

不跑全量。输出: output/small_sample_e2e.csv + 控制台摘要
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import MINUTES  # noqa: E402
from preflight_check import forward_returns  # noqa: E402
from signal_label_adapter import adapt_stock, adapt_benchmark  # noqa: E402
from model import compute_signals  # noqa: E402

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
BENCH = ROOT / "output" / "benchmark_minute_v2.parquet"
WIN = (pd.Timestamp("2026-08-10"), pd.Timestamp("2026-08-21"))


def main() -> int:
    t0 = time.time()
    bench = pd.read_parquet(BENCH)
    bench = bench[(bench.timestamp >= WIN[0]) & (bench.timestamp <= WIN[1])]
    badapt = adapt_benchmark(bench)
    print(f"[bench] {len(bench)} rows, {bench.date.nunique()} days")

    rows = []
    for sym, ex in [("600519", "SH"), ("601318", "SH"), ("000858", "SZ"), ("002557", "SZ")]:
        parts_t, parts_c, parts_v = [], [], []
        for base in (HF / ex / f"{sym}.parquet", GAP / ex / f"{sym}.parquet"):
            if not base.exists():
                continue
            t = pq.read_table(base, columns=["timestamp", "close", "volume"])
            parts_t.append(t["timestamp"].to_numpy())
            parts_c.append(t["close"].to_numpy().astype(float))
            parts_v.append(t["volume"].to_numpy().astype(float))
        ts = np.concatenate(parts_t); cl = np.concatenate(parts_c); vo = np.concatenate(parts_v)
        keep = (ts >= np.datetime64(WIN[0])) & (ts <= np.datetime64(WIN[1]))
        ts, cl, vo = ts[keep], cl[keep], vo[keep]
        if len(ts) < 100:
            print(f"[skip] {sym}: too few bars")
            continue

        stock = adapt_stock(ts, cl, vo, symbol=sym)
        sig = compute_signals(stock, badapt)
        if sig.empty:
            print(f"[skip] {sym}: no signals")
            continue

        ew = dict(zip(pd.to_datetime(bench.timestamp), bench.ew_return))
        ew = {np.datetime64(k): (float(v) if pd.notna(v) else np.nan) for k, v in ew.items()}
        beta0 = float(sig.beta.iloc[-1])
        fwd = forward_returns(ts, cl, vo,
                              (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32),
                              ew, beta=beta0)
        fwd["timestamp"] = pd.to_datetime(fwd["timestamp"])

        j = sig[["timestamp", "Strength", "CAR", "beta"]].merge(fwd, on="timestamp", how="inner")
        j["symbol"] = sym
        rows.append(j)
        last = j.iloc[-1]
        print(f"[ok] {sym}: sig={len(sig)} merged={len(j)} "
              f"Strength={last.Strength:+.3f} beta={last.beta:.3f} "
              f"fwd5={last.adj_fwd_5m} fwd60={last.adj_fwd_60m}")

    if not rows:
        print("no data")
        return 1
    out = pd.concat(rows, ignore_index=True)
    p = ROOT / "output" / "small_sample_e2e.csv"
    out.to_csv(p, index=False, encoding="utf-8-sig")

    # 对齐与有效性核验
    assert (out.groupby("symbol").timestamp.apply(lambda s: s.is_monotonic_increasing)).all()
    for h in (5, 15, 30, 60):
        col = f"adj_fwd_{h}m"
        valid = out[col].notna()
        print(f"[label] {col}: {int(valid.sum())}/{len(out)} valid ({valid.mean()*100:.1f}%)")
    print(f"[write] {p} ({len(out)} rows), elapsed={time.time()-t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
