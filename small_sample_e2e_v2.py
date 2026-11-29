"""小样本端到端 V2：真实引擎 + 逐时点 beta 标签 + 手工对账.

不跑全量。输出 output/small_sample_e2e_v2.csv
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
from benchmark_builder_v22 import compute_minute_returns  # noqa: E402
from signal_engine_v2 import compute_signals_v2  # noqa: E402
from preflight_check import forward_returns  # noqa: E402

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
BENCH = ROOT / "output" / "benchmark_minute_v2.parquet"
WIN = (pd.Timestamp("2026-08-10"), pd.Timestamp("2026-08-21"))


def main() -> int:
    t0 = time.time()
    bench = pd.read_parquet(BENCH)
    bench = bench[(bench.timestamp >= WIN[0]) & (bench.timestamp <= WIN[1])]
    out_rows = []
    checks = []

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

        # 新引擎：v22 收益口径 + 跨段延续历史（小样本用短窗口 warmup）
        sig = compute_signals_v2(ts, cl, vo, bench, beta_window=60, beta_min=30,
                                 vol_window=20, vol_min=10)
        if sig.empty:
            continue

        # 逐时点 beta 映射（分钟整数 -> beta_t）
        beta_map = {
            int(np.datetime64(r.timestamp).astype("datetime64[m]").astype(np.int64)): float(r.beta)
            for r in sig.itertuples(index=False)
        }
        ew = {np.datetime64(t): (float(v) if pd.notna(v) else np.nan)
              for t, v in zip(ts, np.concatenate([
                  bench.ew_return.to_numpy(), np.full(len(ts) - len(bench), np.nan)
              ])[:len(ts)])}
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        fwd = forward_returns(ts, cl, vo, mod, ew, beta=beta_map)

        sig["timestamp"] = pd.to_datetime(sig["timestamp"])
        fwd["timestamp"] = pd.to_datetime(fwd["timestamp"])
        j = sig.merge(fwd, on="timestamp", how="inner")
        j["symbol"] = sym
        out_rows.append(j)

        # 手工对账：取一个 h=5 有效标签，用 beta_t 重算
        valid5 = j[j.adj_fwd_5m.notna()]
        if len(valid5) == 0:
            checks.append((sym, False, "no valid 5m labels"))
            continue
        r0 = valid5.iloc[0]
        t0n = np.datetime64(r0.timestamp)
        # 找 t+5
        idxs = [i for i, t in enumerate(ts) if t == t0n]
        if not idxs:
            checks.append((sym, False, "timestamp not in raw"))
            continue
        i0 = idxs[0]
        i5 = i0 + 5
        manual = np.log(cl[i5] / cl[i0]) - r0.beta * sum(ew[ts[k]] for k in range(i0 + 1, i5 + 1))
        ok = abs(manual - r0.adj_fwd_5m) < 1e-10
        checks.append((sym, ok, f"手工={manual:.8f} 函数={r0.adj_fwd_5m:.8f} beta_t={r0.beta:.4f}"))
        print(f"[ok] {sym}: sig={len(sig)} merged={len(j)} valid5={len(valid5)} | {checks[-1][2]}")

    out = pd.concat(out_rows, ignore_index=True)
    p = ROOT / "output" / "small_sample_e2e_v2.csv"
    out.to_csv(p, index=False, encoding="utf-8-sig")

    print("\n[手工对账]")
    all_ok = True
    for sym, ok, detail in checks:
        print(f"  {'✅' if ok else '❌'} {sym}: {detail}")
        all_ok &= ok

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
