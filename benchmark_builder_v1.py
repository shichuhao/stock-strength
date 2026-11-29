"""全市场等权分钟基准构建器（第二阶段）.

口径（经 Shi 2026-11-24 批准）:
  - 市场 SH + SZ，排除 BJ
  - ST 全部纳入，不引外部 ST 源；「ST 影响 <1%」为未验证假设
  - 退市时点 = universe_status=='D' 的 last_timestamp 日期，标注非官方
  - 240 根/日: 09:31-11:30 + 13:01-15:00；HF 的 09:30 竞价 bar 丢弃
  - 收益 = 日内对数收益；跨日/无前收 = NaN（不填零）
  - 零成交 bar: volume==0 → 不计入等权（价格不可靠），单独计数
  - 确认停牌: no_bar_day_classification 标 confirmed_suspension → 不算缺失
  - 未解释无 bar: unresolved_no_bar → 计入缺失，不填零
  - LOO 支持: 输出 sum_return + count，可算 r_m,-i = (sum - r_i)/(n-1)

输入:
  O:/data/hf-ashare-1min/data/stock_1m/{SH,SZ}/*.parquet   主集
  O:/data/hf-ashare-1min-gap/{SH,SZ}/*.parquet             增量(240根)
  O:/data/hf-ashare-1min/metadata/*.csv                    元数据

输出:
  output/benchmark_minute.parquet

用法:
  python benchmark_builder.py --limit 20      # 小样本验证
  python benchmark_builder.py                 # 全量
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

HF = Path("O:/data/hf-ashare-1min")
GAP = Path("O:/data/hf-ashare-1min-gap")
META = HF / "metadata"
OUT = Path(__file__).resolve().parent / "output"

START = pd.Timestamp("2010-10-01")
END = pd.Timestamp("2026-10-23")

# 240 根口径：minute-of-day 571..690 (09:31-11:30) + 781..900 (13:01-15:00)
MINUTES = list(range(571, 691)) + list(range(781, 901))
MIN_IDX = {m: i for i, m in enumerate(MINUTES)}
N_MIN = len(MINUTES)
assert N_MIN == 240

MIN_COVERAGE = 0.50  # 有效股票占比低于此值标记 low_coverage


def build_universe(meta_dir: Path) -> tuple[pd.DataFrame, dict]:
    """历史时点股票池 + 退市代理日期。"""
    cov = pd.read_csv(
        meta_dir / "coverage_by_instrument.csv",
        dtype={"symbol": str},
        usecols=["symbol", "exchange", "listing_date", "universe_status",
                 "last_timestamp", "records"],
    )
    cov = cov[cov.exchange.isin(["SH", "SZ"])].copy()
    cov["listing_date"] = pd.to_datetime(cov.listing_date, errors="coerce")
    cov["last_ts"] = pd.to_datetime(cov.last_timestamp, errors="coerce")
    cov["delisting_proxy"] = cov["last_ts"].where(cov.universe_status == "D")
    cov["delisting_date_source"] = np.where(
        cov.universe_status == "D", "last_timestamp", ""
    )
    cov["delisting_date_is_official"] = False  # 全为代理，非官方

    cal = pd.read_csv(meta_dir / "market_calendar.csv")
    cal["date"] = pd.to_datetime(cal.date)
    days = cal[(cal.is_trading_day) & (cal.date >= START) & (cal.date <= END)]["date"]
    days = pd.DatetimeIndex(days.sort_values())

    # HF 主集日历止于 2026-08-07；从 gap 数据补齐 08-10~10-23 的交易日
    gap_dir = GAP / "SH" / "600519.parquet"
    if gap_dir.exists():
        g = pd.read_parquet(gap_dir, columns=["timestamp"])["timestamp"]
        extra = pd.DatetimeIndex(g.dt.normalize().unique()).union(days)
        extra = extra[(extra >= START) & (extra <= END)]
        if len(extra) > len(days):
            print(f"[calendar] HF {len(days)} days + gap {len(extra)-len(days)} days = {len(extra)}")
            days = extra.sort_values()
    day_idx = {d: i for i, d in enumerate(days)}

    # 每日在市股票数（向量化：N=5245, M=5468）
    lds = cov.listing_date.to_numpy(dtype="datetime64[ns]")
    dds = cov.delisting_proxy.to_numpy(dtype="datetime64[ns]")
    darr = days.to_numpy(dtype="datetime64[ns]")
    univ = ((lds[None, :] <= darr[:, None]) &
            (pd.isna(dds)[None, :] | (dds[None, :] >= darr[:, None]))).sum(axis=1).astype(np.int32)

    info = {
        "n_instruments": len(cov),
        "n_delisted": int((cov.universe_status == "D").sum()),
        "n_trading_days": len(days),
        "n_listed_sh": int((cov.exchange == "SH").sum()),
        "n_listed_sz": int((cov.exchange == "SZ").sum()),
        "universe_first": int(univ[0]),
        "universe_last": int(univ[-1]),
    }
    return pd.DataFrame({
        "date": days,
        "day_idx": np.arange(len(days)),
        "n_universe": univ,
    }), {"cov": cov, "days": days, "day_idx": day_idx, **info}


def load_suspension(meta_dir: Path) -> dict[tuple[str, str], str]:
    """(symbol, date) -> classification，仅保留 SH/SZ。"""
    p = meta_dir / "no_bar_day_classification.csv"
    d = pd.read_csv(
        p, dtype={"symbol": str},
        usecols=["symbol", "exchange", "date", "classification"],
    )
    d = d[d.exchange.isin(["SH", "SZ"])]
    return {(r.symbol, str(r.date)[:10]): r.classification for r in d.itertuples(index=False)}


def process_stock(
    symbol: str, exchange: str, day_idx: dict, day_arr: np.ndarray,
    sum_r: np.ndarray, cnt: np.ndarray, cnt_zero: np.ndarray,
) -> tuple[int, int]:
    """流式累加单只股票的分钟收益到全局缓冲区。返回 (有效bar, 零成交bar)。"""
    files = [
        HF / "data" / "stock_1m" / exchange / f"{symbol}.parquet",
        GAP / exchange / f"{symbol}.parquet",
    ]
    total_valid = total_zero = 0
    for path in files:
        if not path.exists():
            continue
        t = pq.read_table(path, columns=["timestamp", "close", "volume"])
        ts = t["timestamp"].to_numpy()
        close = t["close"].to_numpy()
        vol = t["volume"].to_numpy()
        del t

        # minute-of-day；HF 的 09:30(=570) 丢弃，统一 240 根
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        keep = np.isin(mod, MINUTES)
        ts, close, vol, mod = ts[keep], close[keep], vol[keep], mod[keep]
        if ts.size < 2:
            continue

        dates = ts.astype("datetime64[D]")
        # 跨日收益置 NaN：同日相邻才计算
        r = np.full(ts.size, np.nan, dtype=np.float64)
        same_day = dates[1:] == dates[:-1]
        idx = np.nonzero(same_day)[0]
        with np.errstate(divide="ignore", invalid="ignore"):
            rr = np.log(close[idx + 1] / close[idx])
        r[idx + 1] = rr

        valid_mask = np.isfinite(r) & (vol > 0) & (close > 0)
        zero_mask = (~valid_mask) & (vol == 0)

        # 向量化: datetime64[D] -> day index（searchsorted）
        di_all = np.searchsorted(day_arr, dates)
        in_range = (di_all < len(day_arr))
        di_all = np.where(in_range, di_all, -1)
        ok_day = in_range & (day_arr[np.minimum(di_all, len(day_arr) - 1)] == dates)
        mi_all = np.array([MIN_IDX.get(int(m), -1) for m in mod], dtype=np.int32)
        ok = ok_day & (mi_all >= 0)

        size = sum_r.size
        vm = valid_mask & ok
        if vm.any():
            flat = di_all[vm] * N_MIN + mi_all[vm]
            sum_r.ravel()[:] += np.bincount(flat, weights=r[vm], minlength=size)
            cnt.ravel()[:] += np.bincount(flat, minlength=size).astype(np.int32)
            total_valid += int(vm.sum())
        zm = zero_mask & ok
        if zm.any():
            flat = di_all[zm] * N_MIN + mi_all[zm]
            cnt_zero.ravel()[:] += np.bincount(flat, minlength=size).astype(np.int32)
            total_zero += int(zm.sum())
    return total_valid, total_zero


_W = {}


def _init_worker(day_arr: np.ndarray, n_days: int) -> None:
    _W["day_arr"] = day_arr
    _W["n_days"] = n_days


def _worker_process(item: tuple[str, str]):
    symbol, exchange = item
    n = _W["n_days"]
    sr = np.zeros((n, N_MIN), dtype=np.float64)
    ct = np.zeros((n, N_MIN), dtype=np.int32)
    cz = np.zeros((n, N_MIN), dtype=np.int32)
    v, z = process_stock(symbol, exchange, {}, _W["day_arr"], sr, ct, cz)
    return sr, ct, cz, v, z


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 只股票（验证用）")
    ap.add_argument("--workers", type=int, default=1)
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    t0 = time.time()
    universe_df, info = build_universe(META)
    days = info["days"]
    day_idx = info["day_idx"]
    day_arr = days.to_numpy(dtype="datetime64[D]")
    n_days = len(days)
    print(f"[universe] SH {info['n_listed_sh']} + SZ {info['n_listed_sz']} = "
          f"{info['n_instruments']} instruments, D={info['n_delisted']}, "
          f"days={n_days} ({days[0].date()} ~ {days[-1].date()})")
    print(f"[universe] in-market first={info['universe_first']}, last={info['universe_last']}")

    susp = load_suspension(META)
    print(f"[suspension] classified stock-days={len(susp)}")

    sum_r = np.zeros((n_days, N_MIN), dtype=np.float64)
    cnt = np.zeros((n_days, N_MIN), dtype=np.int32)
    cnt_zero = np.zeros((n_days, N_MIN), dtype=np.int32)

    cov = info["cov"].sort_values(["exchange", "symbol"])
    targets = list(cov.itertuples(index=False))
    if args.limit:
        targets = targets[: args.limit]
    print(f"[process] {len(targets)} stocks ...")

    tot_valid = tot_zero = 0
    items = [(str(r.symbol).zfill(6), r.exchange) for r in targets]
    nw = max(1, args.workers)
    if nw > 1:
        with mp.Pool(nw, initializer=_init_worker, initargs=(day_arr, n_days)) as pool:
            for i, (sr, ct, cz, v, z) in enumerate(
                    pool.imap_unordered(_worker_process, items, chunksize=16), 1):
                sum_r += sr
                cnt += ct
                cnt_zero += cz
                tot_valid += v
                tot_zero += z
                if i % 250 == 0 or i == len(items):
                    print(f"  {i}/{len(items)} | valid={tot_valid:,} zero={tot_zero:,} | {time.time()-t0:.0f}s", flush=True)
    else:
        for i, item in enumerate(items, 1):
            v, z = process_stock(item[0], item[1], day_idx, day_arr, sum_r, cnt, cnt_zero)
            tot_valid += v
            tot_zero += z
            if i % 250 == 0 or i == len(items):
                print(f"  {i}/{len(items)} | valid={tot_valid:,} zero={tot_zero:,} | {time.time()-t0:.0f}s", flush=True)

    # 确认停牌（股票-日）→ 从分母扣除，不计入缺失
    n_susp = np.zeros((n_days, N_MIN), dtype=np.int32)
    for (sym, dstr), cls in susp.items():
        if cls != "confirmed_suspension":
            continue
        d = pd.Timestamp(dstr)
        di = day_idx.get(d, -1)
        if di >= 0:
            n_susp[di, :] = np.minimum(n_susp[di, :] + 1, universe_df.n_universe.iloc[di])

    n_univ = np.repeat(universe_df.n_universe.to_numpy()[:, None], N_MIN, axis=1)
    n_missing = np.maximum(n_univ - n_susp - cnt - cnt_zero, 0)
    denom = np.maximum(n_univ - n_susp, 1)
    coverage = cnt / denom
    ew = np.where(cnt > 0, sum_r / np.maximum(cnt, 1), np.nan)
    ew[coverage < MIN_COVERAGE] = np.nan

    # 2026-08-07 午后缺口标记：HF 止于 10:21
    gap_day = day_idx.get(pd.Timestamp("2026-08-07"), -1)
    gap_flag = np.zeros((n_days, N_MIN), dtype=bool)
    if gap_day >= 0:
        gap_flag[gap_day, MIN_IDX[622]:] = True  # HF 止于 10:21，10:22 起缺失
        ew[gap_day, MIN_IDX[622]:] = np.nan

    # 组装长表
    minute_arr = np.array(MINUTES, dtype=np.int32)
    out = pd.DataFrame({
        "date": np.repeat(days.to_numpy(), N_MIN),
        "minute": np.tile(minute_arr, n_days),
        "n_universe": n_univ.ravel(),
        "n_suspended": n_susp.ravel(),
        "n_valid": cnt.ravel(),
        "n_zero_volume": cnt_zero.ravel(),
        "n_missing": n_missing.ravel(),
        "coverage": coverage.ravel(),
        "sum_return": sum_r.ravel(),
        "ew_return": ew.ravel(),
        "gap_20260807": gap_flag.ravel(),
    })
    out["timestamp"] = out.date + pd.to_timedelta(out.minute, unit="m")
    out["low_coverage"] = out.coverage < MIN_COVERAGE
    out = out[["timestamp", "date", "minute", "n_universe", "n_suspended", "n_valid",
               "n_zero_volume", "n_missing", "coverage", "sum_return", "ew_return",
               "low_coverage", "gap_20260807"]]
    out = out[out.ew_return.notna() | out.low_coverage | out.gap_20260807].reset_index(drop=True)

    path = OUT / "benchmark_minute.parquet"
    out.to_parquet(path, index=False, engine="pyarrow", compression="zstd")
    print(f"[write] {path} rows={len(out):,} size={path.stat().st_size/1e6:.1f}MB")
    print(f"[stats] valid_bars={tot_valid:,} zero_bars={tot_zero:,} "
          f"ew_nonnull={out.ew_return.notna().sum():,} "
          f"coverage_mean={out.coverage.mean():.4f} elapsed={time.time()-t0:.0f}s")

    meta = {
        "built_at": pd.Timestamp.now().isoformat(),
        "source": "HF neigezhu/china-a-share-1min-ohlcv + hf-ashare-1min-gap",
        "market": "SH+SZ (BJ excluded)",
        "st_policy": "include all; ST impact <1% is UNVERIFIED assumption",
        "delisting": "D status + last_timestamp proxy; delisting_date_is_official=false",
        "session": "240 bars: 09:31-11:30, 13:01-15:00; HF 09:30 dropped",
        "minute_convention": "end-of-minute label, consistent with lc1",
        "gap_20260807": "afternoon missing, marked not filled",
        "loo_formula": "r_m,-i = (sum_return - r_i) / (n_valid - 1)",
        "stocks_processed": len(targets),
        "valid_bars": tot_valid,
        "zero_bars": tot_zero,
    }
    (OUT / "benchmark_builder_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
