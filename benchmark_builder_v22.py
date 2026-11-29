"""全市场等权分钟基准构建器 V2（修复时间连续性与边界分类）.

V1 -> V2 修复（Shi 2026-11-24 验收阻断项）:
  V2 -> V2.2: R1 先排序再去重（含非相邻重复）+ 严格递增断言
  V2.2.1: 输出路径隔离 —— v22 产物写 v22 文件名，绝不覆盖 v21
  1. 收益计算必须满足「时间戳差恰好 1 分钟」且「同一交易时段」
     - 11:30 -> 13:01 跨午休不再算收益
     - 10:01 -> 10:03 跨缺失分钟不再算收益
     - 跨日自然不算
  2. 新增 n_boundary 分类：session 首根（09:31/13:01）与缺失后首根
     「收益不可计算的时段边界」与「unresolved 数据缺失」分开统计
  3. 排序 / 重复时间戳防护
  4. 输出文件名带 _v2，不覆盖 V1

口径（其余沿用 V1，经 Shi 批准）:
  SH+SZ（BJ 排除）；ST 全纳入；退市 D 状态 + last_timestamp 代理（非官方）
  240 根/日 = 09:31-11:30 + 13:01-15:00；HF 09:30 竞价 bar 丢弃
  零成交不计入等权；确认停牌从分母扣除；2026-08-07 10:22 起标记不补造
  LOO: sum_return + n_valid -> r_m,-i = (sum - r_i)/(n-1)

用法:
  python benchmark_builder_v22.py --workers 4
  python test_benchmark_v22.py        # 单元测试
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import time
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

HF = Path("O:/data/hf-ashare-1min")
GAP = Path("O:/data/hf-ashare-1min-gap")
META = HF / "metadata"
OUT = Path(__file__).resolve().parent / "output"

START = pd.Timestamp("2010-10-01")
END = pd.Timestamp("2026-10-23")

MINUTES = list(range(571, 691)) + list(range(781, 901))
MIN_IDX = {m: i for i, m in enumerate(MINUTES)}
N_MIN = len(MINUTES)
assert N_MIN == 240

# session 定义
AM_START, AM_END = 571, 690   # 09:31 - 11:30
PM_START, PM_END = 781, 900   # 13:01 - 15:00
MIN_COVERAGE = 0.50


def compute_minute_returns(
    ts: np.ndarray, close: np.ndarray, vol: np.ndarray, mod: np.ndarray,
) -> dict:
    """V2 核心：带时间连续性检查的分钟收益 + 三类标记.

    返回:
        r         收益数组（不可计算的分钟为 NaN）
        valid     r 可计算且 vol>0 且价格有效
        boundary  有 bar 但收益不可计算（session 首根 / 缺失后首根 / 价格无效）
        stats     诊断计数

    收益计算条件（全部满足）:
        same_day       同一交易日
        consecutive    时间戳差恰好 1 分钟
        same_session   同在上午段或同在下午段
    """
    n = len(ts)
    r = np.full(n, np.nan, dtype=np.float64)
    stats = {"n_input": n, "n_cross_day": 0, "n_non_consecutive": 0,
             "n_cross_session": 0, "n_duplicate": 0, "n_computed": 0}

    if n < 2:
        return {"ts": ts, "close": close, "vol": vol, "mod": mod, "r": r,
                "valid": np.zeros(n, bool), "boundary": np.ones(n, bool), "stats": stats}

    # V2.2 R1: 顺序修正 —— 先对完整数组排序，再识别重复（含非相邻重复），
    # 所有数组同步索引；最后断言严格递增。
    order = np.argsort(ts, kind="stable")   # stable: 同一 ts 保留原始先后顺序，最后取最后一笔
    ts, close, vol, mod = ts[order], close[order], vol[order], mod[order]
    ts_m = ts.astype("datetime64[m]").astype(np.int64)

    keep = np.r_[ts_m[1:] != ts_m[:-1], True]  # 每组重复的最后一笔
    stats["n_duplicate"] = int((~keep).sum())
    ts, close, vol, mod, ts_m = ts[keep], close[keep], vol[keep], mod[keep], ts_m[keep]

    diff = np.diff(ts_m)
    assert np.all(diff > 0), "timestamps must be strictly increasing after sort+dedup"
    stats["n_dropped"] = stats["n_duplicate"]

    n = len(ts)
    r = np.full(n, np.nan, dtype=np.float64)
    dates = ts.astype("datetime64[D]")

    same_day = dates[1:] == dates[:-1]
    consecutive = diff == 1
    am = (mod >= AM_START) & (mod <= AM_END)
    pm = (mod >= PM_START) & (mod <= PM_END)
    same_session = (am[1:] & am[:-1]) | (pm[1:] & pm[:-1])
    valid_pair = same_day & consecutive & same_session

    stats["n_cross_day"] = int((~same_day).sum())
    stats["n_cross_session"] = int((same_day & ~same_session).sum())
    stats["n_non_consecutive"] = int((same_day & same_session & ~consecutive).sum())

    idx = np.nonzero(valid_pair)[0]
    with np.errstate(divide="ignore", invalid="ignore"):
        rr = np.log(close[idx + 1] / close[idx])
    r[idx + 1] = rr
    stats["n_computed"] = int(np.isfinite(r).sum())

    valid = np.isfinite(r) & (vol > 0) & (close > 0) & (np.isfinite(close))
    zero = (~valid) & (vol == 0)
    # 有 bar（价格有效）但收益不可计算 => boundary；价格无效也归 boundary
    boundary = (~valid) & (~zero)
    # R1: 返回处理后的数组，保证与 r/valid/boundary 一一对应
    return {"ts": ts, "close": close, "vol": vol, "mod": mod,
            "r": r, "valid": valid, "boundary": boundary, "stats": stats}


def build_universe(meta_dir: Path) -> tuple[pd.DataFrame, dict]:
    cov = pd.read_csv(
        meta_dir / "coverage_by_instrument.csv", dtype={"symbol": str},
        usecols=["symbol", "exchange", "listing_date", "universe_status",
                 "last_timestamp", "records"],
    )
    cov = cov[cov.exchange.isin(["SH", "SZ"])].copy()
    cov["listing_date"] = pd.to_datetime(cov.listing_date, errors="coerce")
    cov["last_ts"] = pd.to_datetime(cov.last_timestamp, errors="coerce")
    cov["delisting_proxy"] = cov["last_ts"].where(cov.universe_status == "D")
    cov["delisting_date_source"] = np.where(cov.universe_status == "D", "last_timestamp", "")
    cov["delisting_date_is_official"] = False

    cal = pd.read_csv(meta_dir / "market_calendar.csv")
    cal["date"] = pd.to_datetime(cal.date)
    days = cal[(cal.is_trading_day) & (cal.date >= START) & (cal.date <= END)]["date"]
    days = pd.DatetimeIndex(days.sort_values())

    gap_dir = GAP / "SH" / "600519.parquet"
    if gap_dir.exists():
        g = pd.read_parquet(gap_dir, columns=["timestamp"])["timestamp"]
        extra = pd.DatetimeIndex(g.dt.normalize().unique()).union(days)
        extra = extra[(extra >= START) & (extra <= END)]
        if len(extra) > len(days):
            print(f"[calendar] HF {len(days)} days + gap {len(extra)-len(days)} days = {len(extra)}")
            days = extra.sort_values()

    lds = cov.listing_date.to_numpy(dtype="datetime64[ns]")
    dds = cov.delisting_proxy.to_numpy(dtype="datetime64[ns]")
    darr = days.to_numpy(dtype="datetime64[ns]")
    univ = ((lds[None, :] <= darr[:, None]) &
            (pd.isna(dds)[None, :] | (dds[None, :] >= darr[:, None]))).sum(axis=1).astype(np.int32)

    info = {
        "n_instruments": len(cov), "n_delisted": int((cov.universe_status == "D").sum()),
        "n_trading_days": len(days),
        "n_listed_sh": int((cov.exchange == "SH").sum()),
        "n_listed_sz": int((cov.exchange == "SZ").sum()),
        "universe_first": int(univ[0]), "universe_last": int(univ[-1]),
    }
    return pd.DataFrame({"date": days, "day_idx": np.arange(len(days)), "n_universe": univ}), \
        {"cov": cov, "days": days, "day_idx": {d: i for i, d in enumerate(days)}, **info}


def load_suspension(meta_dir: Path) -> dict:
    d = pd.read_csv(meta_dir / "no_bar_day_classification.csv", dtype={"symbol": str},
                    usecols=["symbol", "exchange", "date", "classification"])
    d = d[d.exchange.isin(["SH", "SZ"])]
    return {(r.symbol, str(r.date)[:10]): r.classification for r in d.itertuples(index=False)}


def process_stock(symbol: str, exchange: str, day_idx: dict, day_arr: np.ndarray,
                  sum_r: np.ndarray, cnt: np.ndarray, cnt_zero: np.ndarray,
                  cnt_boundary: np.ndarray,
                  sources: list[Path] | None = None) -> tuple[int, int, int, dict]:
    """处理单只股票。

    V2.2: 两源数据先合并再统一走 compute_minute_returns（排序+去重），
    不再分别计算后累加，避免跨源重复 timestamp 被计入两次。
    sources 为依赖注入点，供生产级测试传入临时 parquet。
    """
    files = sources if sources is not None else [
        HF / "data" / "stock_1m" / exchange / f"{symbol}.parquet",
        GAP / exchange / f"{symbol}.parquet",
    ]
    diag = {"n_cross_session": 0, "n_non_consecutive": 0, "n_duplicate": 0,
            "n_source_rows": 0, "n_dedup_rows": 0}

    parts_ts, parts_close, parts_vol = [], [], []
    for path in files:
        if not path.exists():
            continue
        t = pq.read_table(path, columns=["timestamp", "close", "volume"])
        parts_ts.append(t["timestamp"].to_numpy())
        parts_close.append(t["close"].to_numpy().astype(np.float64))
        parts_vol.append(t["volume"].to_numpy().astype(np.float64))
        del t
    if not parts_ts:
        return 0, 0, 0, diag

    ts = np.concatenate(parts_ts)
    close = np.concatenate(parts_close)
    vol = np.concatenate(parts_vol)
    diag["n_source_rows"] = int(len(ts))
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = np.isin(mod, MINUTES)
    ts, close, vol, mod = ts[keep], close[keep], vol[keep], mod[keep]
    if ts.size == 0:
        return 0, 0, 0, diag

    res = compute_minute_returns(ts, close, vol, mod)
    ts, close, vol, mod = res["ts"], res["close"], res["vol"], res["mod"]
    r, valid, boundary, st = res["r"], res["valid"], res["boundary"], res["stats"]
    diag["n_dedup_rows"] = int(len(ts))
    for k in diag:
        if k in st:
            diag[k] += st[k]

    dates = ts.astype("datetime64[D]")
    di_all = np.searchsorted(day_arr, dates)
    in_range = di_all < len(day_arr)
    di_all = np.where(in_range, di_all, -1)
    ok_day = in_range & (day_arr[np.minimum(di_all, len(day_arr) - 1)] == dates)
    mi_all = np.array([MIN_IDX.get(int(m), -1) for m in mod], dtype=np.int32)
    ok = ok_day & (mi_all >= 0)

    size = sum_r.size
    for mask, acc_array, weights in (
        (valid & ok, sum_r, r), (valid & ok, cnt, None),
        ((~valid) & (vol == 0) & ok, cnt_zero, None),
        (boundary & ok, cnt_boundary, None),
    ):
        if not mask.any():
            continue
        flat = di_all[mask] * N_MIN + mi_all[mask]
        add = np.bincount(flat, weights=weights[mask] if weights is not None else None,
                          minlength=size)
        acc_array.ravel()[:] += add.astype(acc_array.dtype)
    tot_valid = int((valid & ok).sum())
    tot_zero = int(((~valid) & (vol == 0) & ok).sum())
    tot_bnd = int((boundary & ok).sum())
    return tot_valid, tot_zero, tot_bnd, diag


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
    cb = np.zeros((n, N_MIN), dtype=np.int32)
    v, z, b, diag = process_stock(symbol, exchange, {}, _W["day_arr"], sr, ct, cz, cb)
    return sr, ct, cz, cb, v, z, b, diag


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=1)
    args = ap.parse_args()

    OUT.mkdir(exist_ok=True)
    t0 = time.time()
    universe_df, info = build_universe(META)
    days, day_idx = info["days"], info["day_idx"]
    day_arr = days.to_numpy(dtype="datetime64[D]")
    n_days = len(days)
    print(f"[universe] SH {info['n_listed_sh']} + SZ {info['n_listed_sz']} = "
          f"{info['n_instruments']}, D={info['n_delisted']}, days={n_days}", flush=True)

    susp = load_suspension(META)
    print(f"[suspension] classified stock-days={len(susp)}", flush=True)

    sum_r = np.zeros((n_days, N_MIN), dtype=np.float64)
    cnt = np.zeros((n_days, N_MIN), dtype=np.int32)
    cnt_zero = np.zeros((n_days, N_MIN), dtype=np.int32)
    cnt_boundary = np.zeros((n_days, N_MIN), dtype=np.int32)

    cov = info["cov"].sort_values(["exchange", "symbol"])
    targets = list(cov.itertuples(index=False))
    if args.limit:
        targets = targets[: args.limit]
    items = [(str(r.symbol).zfill(6), r.exchange) for r in targets]
    print(f"[process] {len(items)} stocks ...", flush=True)

    tv = tz = tb = 0
    diag_tot = {"n_cross_session": 0, "n_non_consecutive": 0, "n_duplicate": 0}
    nw = max(1, args.workers)
    if nw > 1:
        with mp.Pool(nw, initializer=_init_worker, initargs=(day_arr, n_days)) as pool:
            for i, (sr, ct, cz, cb, v, z, b, dg) in enumerate(
                    pool.imap_unordered(_worker_process, items, chunksize=16), 1):
                sum_r += sr; cnt += ct; cnt_zero += cz; cnt_boundary += cb
                tv += v; tz += z; tb += b
                for k in diag_tot:
                    diag_tot[k] += dg[k]
                if i % 500 == 0 or i == len(items):
                    print(f"  {i}/{len(items)} | valid={tv:,} zero={tz:,} boundary={tb:,} "
                          f"| {time.time()-t0:.0f}s", flush=True)
    else:
        for i, item in enumerate(items, 1):
            v, z, b, dg = process_stock(item[0], item[1], day_idx, day_arr,
                                        sum_r, cnt, cnt_zero, cnt_boundary)
            tv += v; tz += z; tb += b
            for k in diag_tot:
                diag_tot[k] += dg[k]
            if i % 500 == 0 or i == len(items):
                print(f"  {i}/{len(items)} | valid={tv:,} zero={tz:,} boundary={tb:,} "
                      f"| {time.time()-t0:.0f}s", flush=True)

    print(f"[continuity] blocked pairs: cross_session={diag_tot['n_cross_session']:,} "
          f"non_consecutive={diag_tot['n_non_consecutive']:,} "
          f"duplicate={diag_tot['n_duplicate']:,}", flush=True)

    n_susp = np.zeros((n_days, N_MIN), dtype=np.int32)
    for (sym, dstr), cls in susp.items():
        if cls != "confirmed_suspension":
            continue
        di = day_idx.get(pd.Timestamp(dstr), -1)
        if di >= 0:
            n_susp[di, :] = np.minimum(n_susp[di, :] + 1, universe_df.n_universe.iloc[di])

    n_univ = np.repeat(universe_df.n_universe.to_numpy()[:, None], N_MIN, axis=1)
    # V2: boundary 从缺失中分离；coverage 分母扣除 boundary
    n_missing = np.maximum(n_univ - n_susp - cnt - cnt_zero - cnt_boundary, 0)
    denom = np.maximum(n_univ - n_susp - cnt_boundary, 1)
    coverage = cnt / denom
    ew = np.where(cnt > 0, sum_r / np.maximum(cnt, 1), np.nan)
    ew[coverage < MIN_COVERAGE] = np.nan

    gap_day = day_idx.get(pd.Timestamp("2026-08-07"), -1)
    gap_flag = np.zeros((n_days, N_MIN), dtype=bool)
    if gap_day >= 0:
        gap_flag[gap_day, MIN_IDX[622]:] = True  # 10:22 起
        ew[gap_day, MIN_IDX[622]:] = np.nan

    minute_arr = np.array(MINUTES, dtype=np.int32)
    out = pd.DataFrame({
        "date": np.repeat(days.to_numpy(), N_MIN), "minute": np.tile(minute_arr, n_days),
        "n_universe": n_univ.ravel(), "n_suspended": n_susp.ravel(),
        "n_valid": cnt.ravel(), "n_zero_volume": cnt_zero.ravel(),
        "n_boundary": cnt_boundary.ravel(), "n_missing": n_missing.ravel(),
        "coverage": coverage.ravel(), "sum_return": sum_r.ravel(),
        "ew_return": ew.ravel(), "low_coverage": (coverage < MIN_COVERAGE).ravel(),
        "gap_20260807": gap_flag.ravel(),
    })
    out["timestamp"] = out.date + pd.to_timedelta(out.minute, unit="m")
    out = out[["timestamp", "date", "minute", "n_universe", "n_suspended", "n_valid",
               "n_zero_volume", "n_boundary", "n_missing", "coverage", "sum_return",
               "ew_return", "low_coverage", "gap_20260807"]]
    out = out[out.ew_return.notna() | out.low_coverage | out.gap_20260807].reset_index(drop=True)

    path = OUT / "benchmark_minute_v22.parquet"
    out.to_parquet(path, index=False, engine="pyarrow", compression="zstd")
    print(f"[write] {path} rows={len(out):,} size={path.stat().st_size/1e6:.1f}MB", flush=True)
    print(f"[stats] valid={tv:,} zero={tz:,} boundary={tb:,} ew_nonnull="
          f"{out.ew_return.notna().sum():,} coverage_mean={out.coverage.mean():.4f} "
          f"elapsed={time.time()-t0:.0f}s", flush=True)

    meta = {
        "version": "v2.2", "built_at": pd.Timestamp.now().isoformat(),
        "fixes": ["R1-v2.2: sort-then-dedup with strict increasing assertion (fixes non-adjacent duplicates)",
                  "R1: aligned arrays returned from pure function and used by production aggregation",
                  "minute return requires 1-min timestamp diff + same session",
                  "session/no-prev-close boundary separated from unresolved missing",
                  "duplicate/out-of-order timestamp guard"],
        "blocked_pairs": diag_tot,
        "source": "HF neigezhu/china-a-share-1min-ohlcv + hf-ashare-1min-gap",
        "market": "SH+SZ (BJ excluded)",
        "st_policy": "include all; ST impact <1% is UNVERIFIED assumption",
        "delisting": "D status + last_timestamp proxy; delisting_date_is_official=false",
        "session": "240 bars: 09:31-11:30, 13:01-15:00; HF 09:30 dropped",
        "gap_20260807": "afternoon missing from 10:22, marked not filled",
        "loo_formula": "r_m,-i = (sum_return - r_i) / (n_valid - 1)",
        "stocks_processed": len(targets), "valid_bars": tv, "zero_bars": tz,
        "boundary_bars": tb,
    }
    (OUT / "benchmark_builder_meta_v22.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
