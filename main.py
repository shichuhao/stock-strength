"""跑通第一版市场中性强弱模型：通达信 lc1 -> 信号 -> 排行榜.

用法:
  python main.py                       # 默认 watchlist + sh000300 基准
  python main.py --bench sh000001      # 换基准
  python main.py --source hf           # HF parquet（需 --bench-lc1 提供基准）
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from importer import read_lc1, read_hf_parquet  # noqa: E402
from model import compute_signals, rank_latest  # noqa: E402

TDX = Path("F:/new_tdx/vipdoc")
HF = Path("O:/data/hf-ashare-1min/data/stock_1m")


def lc1_path(market: str, code: str) -> Path:
    return TDX / market.lower() / "minline" / f"{market.lower()}{code}.lc1"


def bench_path(code: str) -> Path:
    market = "sh" if code.startswith(("000", "5", "6", "9")) else "sz"
    return TDX / market / "minline" / f"{market}{code}.lc1"


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bench", default="000300", help="基准指数代码（lc1），默认沪深300")
    ap.add_argument("--source", choices=["lc1", "hf"], default="lc1")
    args = ap.parse_args()

    watch = pd.read_csv(ROOT / "config" / "watchlist.csv", dtype={"symbol": str})
    out_dir = ROOT / "output"
    out_dir.mkdir(exist_ok=True)

    bench = read_lc1(str(bench_path(args.bench)), symbol=args.bench)
    print(f"[bench] {args.bench}: {len(bench)} bars, {bench.timestamp.min()} ~ {bench.timestamp.max()}, "
          f"days={bench.date.nunique()}")

    signals = {}
    for row in watch.itertuples(index=False):
        sym, market = str(row.symbol).zfill(6), row.market
        if args.source == "lc1":
            path = lc1_path(market, sym)
        else:
            path = HF / market / f"{sym}.parquet"
        if not path.exists():
            print(f"[skip] {sym}: no file {path}")
            continue
        try:
            df = read_lc1(str(path), symbol=sym) if args.source == "lc1" else read_hf_parquet(str(path))
            if args.source == "hf":
                # HF 无指数，需另配基准；此处仅支持与 lc1 重叠区间
                df = df[df["timestamp"] >= bench["timestamp"].min()]
            sig = compute_signals(df, bench)
            if sig.empty:
                print(f"[skip] {sym}: insufficient overlap")
                continue
            signals[sym] = sig
            last = sig.iloc[-1]
            print(f"[ok] {sym}: {len(sig)} bars, beta={last.beta:.3f}, "
                  f"S={last.Strength:+.3f}, CAR={last.CAR:+.4f}")
        except Exception as exc:
            print(f"[fail] {sym}: {type(exc).__name__}: {exc}")

    if not signals:
        print("no signals produced")
        return 1

    all_sig = pd.concat(signals.values(), ignore_index=True)
    cols = ["symbol", "timestamp", "close", "volume", "quality", "beta", "eps", "sigma",
            "Z", "Strength", "CAR", "strength_5m", "strength_30m", "strength_60m", "date"]
    all_sig[cols].to_csv(out_dir / "stock_signal.csv", index=False, encoding="utf-8-sig")

    ranking = rank_latest(signals)
    ranking.to_csv(out_dir / "ranking.csv", index=False, encoding="utf-8-sig")
    print("\n[ranking]")
    print(ranking[["rank", "symbol", "beta", "Strength", "CAR", "strength_30m", "composite"]].to_string(index=False))
    print(f"\nwrote {out_dir / 'stock_signal.csv'} ({len(all_sig)} rows), {out_dir / 'ranking.csv'}")

    # 复现性自检：重复导入同文件不产生重复记录
    sym0 = list(signals)[0]
    p = lc1_path("SH" if sym0.startswith("6") else "SZ", sym0)
    a = read_lc1(str(p), sym0)
    b = read_lc1(str(p), sym0)
    assert a["timestamp"].is_unique and a.equals(b), "reproducibility check failed"
    print(f"[verify] reimport {sym0} identical, timestamps unique")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
