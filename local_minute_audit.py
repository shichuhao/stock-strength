"""本地分钟数据审计：HF / GAP / TDX 三源的重合、差异与覆盖率。

三源实况（已初查）：
  HF  : O:/data/hf-ashare-1min/data/stock_1m   2010-01-04 ~ 2026-08-07
  GAP : O:/data/hf-ashare-1min-gap             2026-08-10 ~ 2026-10-23（49 日）
  TDX : O:/data/tdx-lc1-gap                    2026-08-10 ~ 2026-10-23（49 日，240 根/日）

关键风险：TDX 命名空间与 HF 不同——TDX `SH/000001` 是上证指数，`SZ/000001` 才是平安银行。
本审计用 HF 的 universe（symbol, exchange）做映射，并对价格量级做一致性过滤，排除指数/基金混入。

输出：output/local_minute_audit/{summary.json, coverage.csv, diff_by_symbol.csv}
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
TDX = Path("O:/data/tdx-lc1-gap")
META = Path("O:/data/hf-ashare-1min/metadata")
OUT = ROOT / "output" / "local_minute_audit"
SAMPLE_N = 300
SEED = 20261203


def inventory() -> dict:
    def _count(d: Path) -> dict:
        out = {}
        for ex in ("SH", "SZ", "BJ"):
            p = d / ex
            out[ex] = len(list(p.glob("*.parquet"))) if p.exists() else 0
        return out

    return {
        "hf_files": _count(HF), "gap_files": _count(GAP), "tdx_files": _count(TDX),
        "hf_span": ["2010-01-04", "2026-08-07"],
        "gap_span": ["2026-08-10", "2026-10-23"],
        "tdx_span": ["2026-08-10", "2026-10-23"],
    }


def _one_gap_tdx(item):
    """同一 symbol 分别读 GAP 与 TDX，按时间戳对齐比较。"""
    sym, ex = item
    pg, pt = GAP / ex / f"{sym}.parquet", TDX / ex / f"{sym}.parquet"
    if not pg.exists() or not pt.exists():
        return None
    g = pd.read_parquet(pg)
    t = pd.read_parquet(pt)
    gcol = "timestamp" if "timestamp" in g.columns else "datetime"
    tcol = "datetime" if "datetime" in t.columns else "timestamp"
    g = g.rename(columns={gcol: "ts"})[["ts", "close", "volume"]]
    t = t.rename(columns={tcol: "ts"})[["ts", "close", "volume"]]
    g["ts"] = pd.to_datetime(g["ts"])
    t["ts"] = pd.to_datetime(t["ts"])
    m = g.merge(t, on="ts", suffixes=("_gap", "_tdx"), how="inner")
    if len(m) < 100:
        return None
    # 价格量级一致性（排除指数/基金被错配到股票代码上）
    lvl = float(m["close_gap"].median())
    lvl_t = float(m["close_tdx"].median())
    if lvl <= 0 or abs(np.log(lvl_t / lvl)) > 0.2:
        return {"symbol": sym, "exchange": ex, "matched": int(len(m)), "excluded": "price_level",
                "close_med_gap": lvl, "close_med_tdx": lvl_t}
    dc = (m["close_tdx"] - m["close_gap"]).abs() / m["close_gap"].replace(0, np.nan)
    dv = (m["volume_tdx"] - m["volume_gap"]) / m["volume_gap"].replace(0, np.nan)
    return {"symbol": sym, "exchange": ex, "matched": int(len(m)),
            "close_eq_pct": float((m["close_tdx"] == m["close_gap"]).mean()),
            "close_reldiff_med": float(np.nanmedian(dc)),
            "close_reldiff_p95": float(np.nanquantile(dc.dropna(), 0.95)) if dc.notna().any() else np.nan,
            "close_reldiff_max": float(np.nanmax(dc)) if dc.notna().any() else np.nan,
            "vol_ratio_med": float(np.nanmedian(m["volume_tdx"] / m["volume_gap"].replace(0, np.nan))),
            "vol_eq_pct": float((m["volume_tdx"] == m["volume_gap"]).mean()),
            "excluded": None}


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    inv = inventory()
    print(json.dumps(inv, ensure_ascii=False, indent=1), flush=True)

    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    uni = cov[["symbol", "exchange"]].drop_duplicates()

    def _set(d: Path):
        s = set()
        for ex in ("SH", "SZ", "BJ"):
            p = d / ex
            if p.exists():
                for f in p.glob("*.parquet"):
                    s.add((f.stem, ex))
        return s

    hf_s, gap_s, tdx_s = _set(HF), _set(GAP), _set(TDX)
    both = sorted(gap_s & tdx_s)
    print(f"HF {len(hf_s)} | GAP {len(gap_s)} | TDX {len(tdx_s)} | GAP∩TDX {len(both)}", flush=True)

    rng = np.random.default_rng(SEED)
    # 只在 HF universe 内抽样，避免 TDX 里的指数/基金混入
    cand = [x for x in both if x in set(map(tuple, uni.to_numpy()))]
    pick = [cand[i] for i in np.sort(rng.choice(len(cand), size=min(SAMPLE_N, len(cand)),
                                                replace=False))]
    print(f"抽样比对 {len(pick)} 只（HF universe ∩ GAP ∩ TDX）", flush=True)

    from multiprocessing import Pool
    with Pool(processes=8) as pool:
        rows = [r for r in pool.map(_one_gap_tdx, pick, chunksize=4) if r]

    df = pd.DataFrame(rows)
    df.to_csv(OUT / "diff_by_symbol.csv", index=False, encoding="utf-8-sig")
    ok = df[df.excluded.isna()]
    excluded = df[df.excluded.notna()]

    # 覆盖表
    dates_gap = set()
    for ex in ("SH", "SZ"):
        p = GAP / ex
        if p.exists():
            for f in list(p.glob("*.parquet"))[:20]:
                d = pd.read_parquet(f)
                col = "timestamp" if "timestamp" in d.columns else "datetime"
                dates_gap |= set(pd.to_datetime(d[col]).dt.date.unique())
    cov_rows = []
    for (sym, ex) in sorted(both)[:5000]:
        cov_rows.append({"symbol": sym, "exchange": ex,
                         "in_hf": (sym, ex) in hf_s, "in_gap": True, "in_tdx": True,
                         "in_universe": (sym, ex) in set(map(tuple, uni.to_numpy()))})
    pd.DataFrame(cov_rows).to_csv(OUT / "coverage.csv", index=False, encoding="utf-8-sig")

    summary = {
        "inventory": inv,
        "symbol_sets": {"hf": len(hf_s), "gap": len(gap_s), "tdx": len(tdx_s),
                        "gap_and_tdx": len(both),
                        "gap_not_tdx": len(gap_s - tdx_s), "tdx_not_gap": len(tdx_s - gap_s),
                        "tdx_not_hf": len(tdx_s - hf_s)},
        "overlap_window": ["2026-08-10", "2026-10-23"],
        "compared": {"n_requested": len(pick), "n_compared": int(len(ok)),
                     "n_excluded_price_level": int(len(excluded))},
        "diff": {
            "close_exact_match_pct_median": float(ok.close_eq_pct.median()) if len(ok) else None,
            "close_reldiff_med_median": float(ok.close_reldiff_med.median()) if len(ok) else None,
            "close_reldiff_p95_median": float(ok.close_reldiff_p95.median()) if len(ok) else None,
            "close_reldiff_p95_p90": float(ok.close_reldiff_p95.quantile(0.9)) if len(ok) else None,
            "vol_ratio_med_median": float(ok.vol_ratio_med.median()) if len(ok) else None,
            "vol_exact_match_pct_median": float(ok.vol_eq_pct.median()) if len(ok) else None,
            "symbols_close_match_gt99pct": int((ok.close_eq_pct > 0.99).sum()) if len(ok) else 0,
            "symbols_close_match_lt90pct": int((ok.close_eq_pct < 0.90).sum()) if len(ok) else 0,
        },
        "excluded_examples": excluded.head(10).to_dict("records") if len(excluded) else [],
        "notes": [
            "TDX 命名空间与 HF 不同：TDX SH/000001 为上证指数，SZ/000001 才是平安银行",
            "HF 与 GAP 时间不重叠（08-07 与 08-10 之间为周末），无法直接比价",
            "GAP 与 TDX 在 2026-08-10~10-23 完全重叠，是唯一可逐值比对的两源",
        ],
    }
    (OUT / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(summary["diff"], ensure_ascii=False, indent=1))
    print(json.dumps(summary["symbol_sets"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
