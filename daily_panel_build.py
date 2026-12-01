"""阶段 1：日频面板构建 + 覆盖率审计（16 年全历史）。

审计要求（按 Shi）：
- 全市场每日有效股票数
- 每只股票首末有效交易日
- 个股缺失交易日比例
- 退市股票的历史覆盖率
- HF / GAP 来源标记及切换日期

输出：
  output/daily_panel/parts/{symbol}.parquet   逐股日频（date, close, turnover, source）
  output/daily_panel/coverage_by_stock.csv    逐股覆盖率
  output/daily_panel/breadth_by_day.csv       逐日有效股票数
  output/daily_panel/summary.json             汇总与已知缺陷
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
META = Path("O:/data/hf-ashare-1min/metadata")
OUT = ROOT / "output" / "daily_panel"
PARTS = OUT / "parts"
HF_LAST = pd.Timestamp("2026-08-07")      # HF 与 GAP 的分界（GAP 从 08-10 开始）


def _one(item: tuple[str, str]) -> dict | None:
    sym, ex = item
    frames = []
    src = []
    p_hf = HF / ex / f"{sym}.parquet"
    if p_hf.exists():
        d = pd.read_parquet(p_hf, columns=["timestamp", "close", "turnover"])
        d["date"] = pd.to_datetime(d["timestamp"]).dt.normalize()
        g = d.groupby("date").agg(close=("close", "last"), turnover=("turnover", "sum"))
        frames.append(g)
        src.append(("HF", len(g)))
    p_gap = GAP / ex / f"{sym}.parquet"
    if p_gap.exists():
        d = pd.read_parquet(p_gap, columns=["timestamp", "close", "turnover"])
        d["date"] = pd.to_datetime(d["timestamp"]).dt.normalize()
        g = d.groupby("date").agg(close=("close", "last"), turnover=("turnover", "sum"))
        frames.append(g)
        src.append(("GAP", len(g)))
    if not frames:
        return None
    df = pd.concat(frames).sort_index()
    df = df[~df.index.duplicated(keep="last")]
    # 来源标记：<= HF_LAST 视为 HF，其余视为 GAP（覆盖期不重叠，可精确打标）
    df["source"] = np.where(df.index <= HF_LAST, "HF", "GAP")
    df.index.name = "date"
    df = df.reset_index()
    df["symbol"] = sym
    df.to_parquet(PARTS / f"{sym}.parquet", index=False)
    hf_days = int((df.source == "HF").sum())
    gap_days = int((df.source == "GAP").sum())
    return {"symbol": sym, "exchange": ex, "first": str(df.date.min().date()),
            "last": str(df.date.max().date()), "n_days": int(len(df)),
            "hf_days": hf_days, "gap_days": gap_days,
            "dates": df.date.to_numpy(dtype="datetime64[D]")}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    PARTS.mkdir(parents=True, exist_ok=True)
    for p in PARTS.glob("*.parquet"):
        p.unlink()

    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    cal = pd.read_csv(META / "market_calendar.csv", parse_dates=["date"])
    trade = cal[(cal.is_trading_day) & (cal.within_published_span)]["date"].to_numpy("datetime64[D]")
    print(f"股票池 {len(cov)} | 交易日历 {len(trade)} 天（{trade.min()} ~ {trade.max()}）", flush=True)

    items = list(zip(cov.symbol, cov.exchange))
    from multiprocessing import Pool
    with Pool(processes=8) as pool:
        res = [r for r in pool.imap_unordered(_one, items, chunksize=8) if r]

    print(f"有数据的股票 {len(res)}/{len(items)}", flush=True)

    # 逐日宽度
    idx = {d: i for i, d in enumerate(trade)}
    counts = np.zeros(len(trade), dtype=np.int32)
    for r in res:
        pos = np.array([idx[d] for d in r["dates"] if d in idx], dtype=np.int64)
        counts[pos] += 1
    breadth = pd.DataFrame({"date": trade, "n_valid": counts})
    breadth.to_csv(OUT / "breadth_by_day.csv", index=False)

    # 逐股覆盖
    rows = []
    cov_idx = cov.set_index("symbol")
    for r in res:
        c = cov_idx.loc[r["symbol"]]
        exp = int(c.expected_trading_days) if pd.notna(c.expected_trading_days) else 0
        obs = int(r["n_days"])
        rows.append({**{k: r[k] for k in ("symbol", "exchange", "first", "last", "n_days",
                                          "hf_days", "gap_days")},
                     "universe_status": c.universe_status,
                     "listing_date": c.listing_date,
                     "delisting_date": c.delisting_date,
                     "expected_days": exp, "missing_days": max(0, exp - obs),
                     "missing_pct": (max(0, exp - obs) / exp) if exp else np.nan,
                     "coverage_status": c.coverage_status,
                     "confirmed_suspension_days": c.confirmed_suspension_days,
                     "unresolved_no_bar_days": c.unresolved_no_bar_days})
    cs = pd.DataFrame(rows)
    cs.to_csv(OUT / "coverage_by_stock.csv", index=False, encoding="utf-8-sig")

    d_stocks = cs[cs.universe_status == "D"]
    summary = {
        "n_instruments_meta": int(len(cov)),
        "n_instruments_with_data": int(len(cs)),
        "n_missing_entirely": int(len(cov) - len(cs)),
        "calendar_days": int(len(trade)),
        "calendar_range": [str(trade.min()), str(trade.max())],
        "breadth": {"min": int(counts.min()), "median": float(np.median(counts)),
                    "max": int(counts.max()),
                    "last_day": int(counts[-1]),
                    "first_day": int(counts[0])},
        "source_split": {"hf_total_days": int(cs.hf_days.sum()),
                         "gap_total_days": int(cs.gap_days.sum()),
                         "gap_start": "2026-08-10", "hf_end": "2026-08-07"},
        "delisted": {"n": int(len(d_stocks)),
                     "mean_coverage_pct": float((1 - d_stocks.missing_pct).mean() * 100
                                                if len(d_stocks) else float("nan")),
                     "median_missing_pct": float(d_stocks.missing_pct.median()
                                                 if len(d_stocks) else float("nan"))},
        "missing_pct_dist": {q: float(cs.missing_pct.quantile(q / 100))
                             for q in (50, 75, 90, 95, 99)},
        "known_defects": [
            "价格未复权（source_provenance.price_adjustment = none），长周期日频因子受分红/送转影响",
            "无行业分类字段 -> 行业中性化无法执行",
            "HF(<=2026-08-07) 与 GAP(>=2026-08-10) 时间不重叠，源差异与市场状态完全混淆",
            "turnover 单位为 CNY（元），volume 单位为股",
        ],
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
