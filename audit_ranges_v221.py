"""R2 V2.2: 基于 parquet footer statistics 生成 5468 只股票完整时间范围清单.

不逐条读行情，只读每个文件的 footer（毫秒级），留下可审计的全量证据。
输出: output/hf_gap_ranges_full.csv + stdout 审计结论
"""
from __future__ import annotations

import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
META = Path("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv")
OUT = Path(__file__).resolve().parent / "output"


def range_from_footer(path: Path) -> tuple[pd.Timestamp, pd.Timestamp, int]:
    """只读 parquet footer 拿 timestamp min/max 与行数。"""
    f = pq.ParquetFile(path)
    lo, hi = None, None
    for rg_i in range(f.metadata.num_row_groups):
        rg = f.metadata.row_group(rg_i)
        for ci in range(rg.num_columns):
            col = rg.column(ci)
            if col.path_in_schema == "timestamp" and col.statistics and col.statistics.has_min_max:
                a, b = pd.Timestamp(col.statistics.min), pd.Timestamp(col.statistics.max)
                lo = a if lo is None else min(lo, a)
                hi = b if hi is None else max(hi, b)
    return lo, hi, f.metadata.num_rows


def main() -> int:
    t0 = time.time()
    cov = pd.read_csv(META, dtype={"symbol": str},
                      usecols=["symbol", "exchange", "listing_date", "universe_status"])
    cov = cov[cov.exchange.isin(["SH", "SZ"])].copy()
    rows = []
    for r in cov.itertuples(index=False):
        sym = str(r.symbol).zfill(6)
        ex = r.exchange
        pa, pb = HF / ex / f"{sym}.parquet", GAP / ex / f"{sym}.parquet"
        rec = {"symbol": sym, "exchange": ex, "universe_status": r.universe_status,
               "hf_exists": pa.exists(), "gap_exists": pb.exists()}
        if pa.exists():
            lo, hi, n = range_from_footer(pa)
            rec.update(hf_first=str(lo) if lo else "", hf_last=str(hi) if hi else "", hf_rows=n)
        if pb.exists():
            lo, hi, n = range_from_footer(pb)
            rec.update(gap_first=str(lo) if lo else "", gap_last=str(hi) if hi else "", gap_rows=n)
        rows.append(rec)
    df = pd.DataFrame(rows)

    def ts(x): return pd.to_datetime(x, errors="coerce")
    hf_lo, hf_hi = ts(df.hf_first).min(), ts(df.hf_last).max()
    gap_lo, gap_hi = ts(df.gap_first).min(), ts(df.gap_last).max()
    both = df.hf_exists & df.gap_exists
    # V2.2.1: 缺任一来源时 ranges_overlap = 无法判断（空值），不是 False
    df["ranges_overlap"] = np.where(
        both, ts(df.hf_last) >= ts(df.gap_first), np.nan
    )
    df["gap_missing_class"] = np.where(
        df.gap_exists, "",
        np.where(df.universe_status == "D", "delisted_proxy", "STILL_LISTED_no_gap")
    )
    intersect = both & (df.ranges_overlap.astype(object) == True)

    print(f"[R2.2.1] 全量股票数={len(df)} (SH={int((df.exchange=='SH').sum())}, "
          f"SZ={int((df.exchange=='SZ').sum())})")
    print(f"[R2.2.1] HF 文件 {int(df.hf_exists.sum())} 个, GAP 文件 {int(df.gap_exists.sum())} 个, "
          f"两者都有 {int(both.sum())} 个")
    miss = df[~df.gap_exists]
    print(f"[R2.2.1] 缺 HF 文件 {int((~df.hf_exists).sum())} 只, 缺 GAP 文件 {len(miss)} 只")
    print(f"[R2.2.1] 缺GAP分类: D(退市代理)={int((miss.universe_status=='D').sum())}, "
          f"L(仍标记上市)={int((miss.universe_status=='L').sum())}")
    lmiss = miss[miss.universe_status == "L"]
    print("[R2.2.1] 14 只 L 状态缺 GAP 股票（需单独披露）:")
    for rr in lmiss.itertuples(index=False):
        print(f"   {rr.symbol} {rr.exchange} HF末={rr.hf_last}")
    print(f"[R2.2.1] HF 全局范围: {hf_lo} ~ {hf_hi}")
    print(f"[R2.2.1] GAP 全局范围: {gap_lo} ~ {gap_hi}")
    print(f"[R2.2.1] 全局区间相交? {hf_hi >= gap_lo}")
    print(f"[R2.2.1] 逐股票区间相交数: {int(intersect.sum())} / {int(both.sum())}")
    print(f"[R2.2.1] 无法判断(缺来源): {int(df.ranges_overlap.isna().sum())}")
    # 完整性：所有存在的文件都应有 timestamp min/max
    bad = df[(df.hf_exists & df.hf_first.isna()) | (df.gap_exists & df.gap_first.isna())]
    print(f"[R2.2.1] footer 缺 min/max 的文件数: {len(bad)}")
    p = OUT / "hf_gap_ranges_full_v221.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    lm = OUT / "gap_missing_still_listed.csv"
    lmiss.to_csv(lm, index=False, encoding="utf-8-sig")
    print(f"[R2.2.1] wrote {p} ({len(df)} rows), {lm} ({len(lmiss)} rows), "
          f"elapsed={time.time()-t0:.1f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
