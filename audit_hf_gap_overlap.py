"""R2: 全量审计 HF 主集与 GAP 增量在同一股票上的 timestamp 重叠。

输出: output/hf_gap_overlap.csv（每只股票的重叠统计）
不修改任何基准产物。
"""
from __future__ import annotations

import multiprocessing as mp
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
OUT = Path(__file__).resolve().parent / "output"
META = Path("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv")


def check_one(item: tuple[str, str]) -> dict:
    sym, ex = item
    a, b = HF / ex / f"{sym}.parquet", GAP / ex / f"{sym}.parquet"
    if not b.exists():
        return {"symbol": sym, "exchange": ex, "gap_exists": False}
    ta = pq.read_table(a, columns=["timestamp"])["timestamp"].to_numpy() if a.exists() else np.array([], dtype="datetime64[ns]")
    tb = pq.read_table(b, columns=["timestamp"])["timestamp"].to_numpy()
    inter = np.intersect1d(ta, tb)
    return {
        "symbol": sym, "exchange": ex, "gap_exists": True,
        "hf_rows": len(ta), "gap_rows": len(tb),
        "overlap_rows": len(inter),
        "hf_first": str(ta.min())[:10] if len(ta) else "",
        "hf_last": str(ta.max())[:10] if len(ta) else "",
        "gap_first": str(tb.min())[:10] if len(tb) else "",
        "gap_last": str(tb.max())[:10] if len(tb) else "",
        "overlap_first": str(inter.min())[:19] if len(inter) else "",
        "overlap_last": str(inter.max())[:19] if len(inter) else "",
    }


def main() -> int:
    t0 = time.time()
    cov = pd.read_csv(META, dtype={"symbol": str}, usecols=["symbol", "exchange"])
    cov = cov[cov.exchange.isin(["SH", "SZ"])]
    items = [(str(r.symbol).zfill(6), r.exchange) for r in cov.itertuples(index=False)]
    print(f"[R2] checking {len(items)} stocks ...", flush=True)
    rows = []
    with mp.Pool(4) as pool:
        for i, res in enumerate(pool.imap_unordered(check_one, items, chunksize=32), 1):
            rows.append(res)
            if i % 1000 == 0:
                print(f"  {i}/{len(items)} | {time.time()-t0:.0f}s", flush=True)
    df = pd.DataFrame(rows)
    p = OUT / "hf_gap_overlap.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    has = df[df.overlap_rows.fillna(0) > 0]
    print(f"\n[R2 RESULT] gap文件存在 {df.gap_exists.sum()} 只")
    print(f"有重叠的股票数: {len(has)}, 重叠记录总数: {int(has.overlap_rows.sum()):,}")
    if len(has):
        print(has.head(10).to_string(index=False))
    else:
        print("✅ HF 与 GAP 无 timestamp 重叠（零重复计入风险）")
    print(f"wrote {p} ({time.time()-t0:.0f}s)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
