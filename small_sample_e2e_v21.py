"""小样本端到端 V2.1：基准收益严格按 timestamp 映射 + 独立手工对账.

修复 V2 的 P0：禁止 zip(stock_ts, bench.ew_return) 按位置配对。
本版：
  - bench_map = bench.set_index(timestamp)['ew_return']
  - 按 stock timestamp reindex，缺失保留 NaN，不填零
  - 手工对账独立用 bench_map.loc[ts] 查询，不复用标签函数内部映射
  - 增加「人为打乱基准行顺序」测试，结果必须逐位不变

输出 output/small_sample_e2e_v21.csv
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
from signal_engine_v2 import compute_signals_v2  # noqa: E402
from preflight_check import forward_returns  # noqa: E402

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
BENCH = ROOT / "output" / "benchmark_minute_v2.parquet"
WIN = (pd.Timestamp("2026-08-10"), pd.Timestamp("2026-08-21"))


def build_ew_map(bench_df: pd.DataFrame) -> pd.Series:
    """基准收益映射：timestamp -> ew_return，重复 timestamp 保留最后一笔。"""
    b = bench_df.copy()
    b["timestamp"] = pd.to_datetime(b["timestamp"])
    b = b.drop_duplicates("timestamp", keep="last").set_index("timestamp")["ew_return"]
    return b.sort_index()


def to_epoch_min_map(bmap: pd.Series, stock_ts: np.ndarray) -> tuple[dict, np.ndarray]:
    """按 timestamp reindex 到股票时间轴，返回 epoch分钟映射 与 对齐后的值。"""
    sidx = pd.DatetimeIndex(pd.to_datetime(stock_ts))
    vals = bmap.reindex(sidx).to_numpy(dtype=float)
    # forward_returns 契约: ew 的 key 为 np.datetime64（与 ts2 元素同类型）
    ew_map = {
        np.datetime64(t): (float(v) if np.isfinite(v) else np.nan)
        for t, v in zip(stock_ts, vals)
    }
    return ew_map, vals


def manual_check(ts: np.ndarray, cl: np.ndarray, bmap: pd.Series, row, h: int = 5):
    """独立手工对账：只依赖 bmap.loc[timestamp] 与原始 close，不复用标签函数内部映射。"""
    i0 = int(np.nonzero(ts == np.datetime64(row.timestamp))[0][0])
    i5 = i0 + h
    tm = ts.astype("datetime64[m]").astype(np.int64)
    contiguous = bool(np.all(np.diff(tm[i0:i5 + 1]) == 1))
    mkt = [float(bmap.loc[pd.Timestamp(ts[k])]) for k in range(i0 + 1, i5 + 1)]
    manual = float(np.log(cl[i5] / cl[i0]) - float(row.beta) * float(np.sum(mkt)))
    return manual, contiguous, mkt, i0


def main() -> int:
    t0 = time.time()
    bench_raw = pd.read_parquet(BENCH)
    bench_raw = bench_raw[(bench_raw.timestamp >= WIN[0]) & (bench_raw.timestamp <= WIN[1])]
    bmap = build_ew_map(bench_raw)
    print(f"[bench] rows={len(bench_raw)} unique_ts={len(bmap)} "
          f"dup_removed={len(bench_raw)-len(bmap)} nan_ew={int(bmap.isna().sum())}")

    out_rows, checks = [], []

    for sym, ex in [("600519", "SH"), ("601318", "SH"), ("000858", "SZ"), ("002557", "SZ")]:
        pts, pcl, pvo = [], [], []
        for base in (HF / ex / f"{sym}.parquet", GAP / ex / f"{sym}.parquet"):
            if not base.exists():
                continue
            t = pq.read_table(base, columns=["timestamp", "close", "volume"])
            pts.append(t["timestamp"].to_numpy())
            pcl.append(t["close"].to_numpy().astype(float))
            pvo.append(t["volume"].to_numpy().astype(float))
        ts = np.concatenate(pts); cl = np.concatenate(pcl); vo = np.concatenate(pvo)
        keep = (ts >= np.datetime64(WIN[0])) & (ts <= np.datetime64(WIN[1]))
        ts, cl, vo = ts[keep], cl[keep], vo[keep]

        sig = compute_signals_v2(ts, cl, vo, bench_raw, beta_window=60, beta_min=30,
                                 vol_window=20, vol_min=10)
        if sig.empty:
            continue
        beta_map = {
            int(np.datetime64(r.timestamp).astype("datetime64[m]").astype(np.int64)): float(r.beta)
            for r in sig.itertuples(index=False)
        }
        ew_map, aligned_vals = to_epoch_min_map(bmap, ts)
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        fwd = forward_returns(ts, cl, vo, mod, ew_map, beta=beta_map)

        sig["timestamp"] = pd.to_datetime(sig["timestamp"])
        fwd["timestamp"] = pd.to_datetime(fwd["timestamp"])
        j = sig.merge(fwd, on="timestamp", how="inner")
        j["symbol"] = sym
        out_rows.append(j)

        # 独立手工对账：按 timestamp 直接查 bmap（不复用 ew_map / 标签函数内部映射）
        valid5 = j[j.adj_fwd_5m.notna()]
        if len(valid5) == 0:
            checks.append((sym, False, "no valid 5m labels", "", "", np.nan, False))
            continue
        # V2.2 P1: 必须至少核一条 beta != 1 的记录（冷启动 beta=1 的对账没有检验力）
        cand = valid5[np.abs(valid5.beta - 1.0) > 1e-6]
        beta_ne_1 = len(cand) > 0
        row_sel = (cand.iloc[int(np.argmax(np.abs(cand.beta.to_numpy() - 1.0)))]
                   if beta_ne_1 else valid5.iloc[0])
        manual, contiguous, mkt_vals, i0 = manual_check(ts, cl, bmap, row_sel)
        ok = (abs(manual - row_sel.adj_fwd_5m) < 1e-10) and contiguous and beta_ne_1
        checks.append((sym, ok,
                       f"手工={manual:.10f} 函数={row_sel.adj_fwd_5m:.10f} "
                       f"beta_t={row_sel.beta:.6f} (beta≠1={beta_ne_1}) 连续={contiguous}",
                       f"mkt5={[round(float(x), 9) for x in mkt_vals]}",
                       f"t={str(row_sel.timestamp)} i0={i0}",
                       float(row_sel.beta), beta_ne_1))
        print(f"[ok] {sym}: sig={len(sig)} merged={len(j)} valid5={len(valid5)} "
              f"beta≠1 候选={len(cand)} | {checks[-1][2]}")

    out = pd.concat(out_rows, ignore_index=True)
    p = ROOT / "output" / "small_sample_e2e_v21.csv"
    out.to_csv(p, index=False, encoding="utf-8-sig")

    print("\n[手工对账 - 独立 timestamp 查询]")
    all_ok = True
    n_beta_ne1 = 0
    rows_chk = []
    for sym, ok, detail, mkt, tss, beta_v, ne1 in checks:
        print(f"  {'✅' if ok else '❌'} {sym}: {detail}")
        print(f"      市场收益(独立查询)={mkt} @ {tss}")
        n_beta_ne1 += int(ne1)
        all_ok &= ok
        rows_chk.append({"symbol": sym, "passed": ok, "beta_t": beta_v,
                         "beta_ne_1": ne1, "detail": detail, "ts": tss, "mkt5": mkt})
    ok_ne1 = n_beta_ne1 == len(checks) and all(c[6] for c in checks)
    print(f"  {'✅' if ok_ne1 else '❌'} 每个样本都核到 beta≠1 的记录 "
          f"({n_beta_ne1}/{len(checks)})")
    all_ok &= ok_ne1
    pd.DataFrame(rows_chk).to_csv(ROOT / "output" / "small_sample_e2e_v21_manual_checks.csv",
                                  index=False, encoding="utf-8-sig")

    # P0 专项：基准乱序测试 —— 打乱 bench 行顺序，按 timestamp 映射结果必须不变
    b_shuf = bench_raw.sample(frac=1.0, random_state=99).reset_index(drop=True)
    bmap_shuf = build_ew_map(b_shuf)
    # 用同一只股票的前 200 根验证
    sym0, ex0 = "600519", "SH"
    p0 = GAP / ex0 / f"{sym0}.parquet"
    t0s = pq.read_table(p0, columns=["timestamp", "close", "volume"])
    ts0 = t0s["timestamp"].to_numpy()[:200]
    _, v_orig = to_epoch_min_map(bmap, ts0)
    _, v_shuf = to_epoch_min_map(bmap_shuf, ts0)
    nan_pos_ok = bool((np.isnan(v_orig) == np.isnan(v_shuf)).all())
    fin = ~np.isnan(v_orig)
    max_diff = float(np.abs(v_orig[fin] - v_shuf[fin]).max()) if fin.any() else 0.0
    ok_shuf = nan_pos_ok and max_diff < 1e-15
    print(f"\n[P0 专项] 基准乱序后映射一致: {'✅' if ok_shuf else '❌'} "
          f"({len(v_orig)} 个 timestamp, NaN位置一致={nan_pos_ok}, 有限值最大差={max_diff:.2e})")
    all_ok &= ok_shuf

    print("\n[标签有效性]")
    for h in (5, 15, 30, 60):
        col = f"adj_fwd_{h}m"
        v = out[col].notna()
        print(f"  {col}: {int(v.sum())}/{len(out)} ({v.mean()*100:.1f}%)")

    assert (out.groupby("symbol").timestamp.apply(lambda s: s.is_monotonic_increasing)).all()
    print(f"\n[write] {p} ({len(out)} rows), elapsed={time.time()-t0:.1f}s")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
