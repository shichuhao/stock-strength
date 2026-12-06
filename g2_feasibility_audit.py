"""G2 启动前数据可行性审计（只读，不跑收益）。

核查：
1) 2010-2014 日线字段覆盖：open/close/factor/up_limit/down_limit/turnover
2) 固定 1,753 只在该窗口的样本构成与幸存者偏差暴露
3) 结论写入 output/g2_feasibility/，供讨论，不构成启动授权
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
META = Path("O:/data/hf-ashare-1min/metadata")
DP = ROOT / "output" / "daily_panel" / "parts"
OUT = ROOT / "output" / "g2_feasibility"
S, E = pd.Timestamp("2010-01-04"), pd.Timestamp("2014-12-31")


def rb(p: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(p, dtype="<f4")
    st = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - st)
    return pd.Series(v[:n], index=cal[st:st + n])


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    syms = json.loads((ROOT / "output" / "c_ic" / "sample_manifest.json").read_text())["symbols"]
    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= S) & (cal_full <= E)]
    print(f"窗口 {len(cal)} 交易日 {cal.min().date()}~{cal.max().date()}", flush=True)

    fields = {"open": "open.day.bin", "close": "close.day.bin", "factor": "factor.day.bin",
              "up_lim": "up_limit.day.bin", "down_lim": "down_limit.day.bin"}
    stats = {k: [0, 0] for k in fields}       # [finite, total] over stock-days with valid close
    turnover_ok, turnover_base = 0, 0
    stocks_with_data = 0
    per_stock = []
    for sym in syms:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        base = Q / "features" / f"{sym}.{ex}"
        if not (base / "close.day.bin").exists():
            continue
        c = rb(base / "close.day.bin", cal_full).reindex(cal)
        valid_close = np.isfinite(c) & (c > 0)
        if valid_close.sum() == 0:
            continue
        stocks_with_data += 1
        d = pd.read_parquet(DP / f"{sym}.parquet", columns=["date", "turnover"])
        d["date"] = pd.to_datetime(d["date"])
        t = d.set_index("date")["turnover"].reindex(cal)
        turnover_ok += int((valid_close & np.isfinite(t)).sum())
        turnover_base += int(valid_close.sum())
        rec = {"symbol": sym, "n_days_with_close": int(valid_close.sum())}
        for k, fn in fields.items():
            fp = base / fn
            s = rb(fp, cal_full).reindex(cal) if fp.exists() else pd.Series(np.nan, index=cal)
            n_ok = int((valid_close & np.isfinite(s)).sum())
            stats[k][0] += n_ok
            stats[k][1] += int(valid_close.sum())
            rec[f"{k}_coverage_pct"] = n_ok / max(1, valid_close.sum()) * 100
        per_stock.append(rec)

    cov = pd.read_csv(META / "coverage_by_instrument.csv", dtype={"symbol": str})
    cov["listing_date"] = pd.to_datetime(cov.listing_date, errors="coerce")
    cov["delisting_date"] = pd.to_datetime(cov.delisting_date, errors="coerce")
    cov = cov[cov.exchange.isin(["SH", "SZ"])]
    # 2010-2014 期间"本应存在"的股票：2014 年底前上市 且 2010 年初后未退市
    elig = cov[(cov.listing_date <= E) &
               ((cov.delisting_date.isna()) | (cov.delisting_date >= S))]
    elig_syms = set(elig.symbol)
    fixed = set(syms)
    # 固定样本中在窗口有数据的
    live = {r["symbol"] for r in per_stock if r["n_days_with_close"] > 0}
    d_status = cov[cov.symbol.isin(fixed)].universe_status.value_counts().to_dict()
    surv = {
        "eligible_universe_2010_2014": len(elig_syms),
        "fixed_sample_size": len(fixed),
        "fixed_sample_in_eligible": len(fixed & elig_syms),
        "fixed_sample_with_data_in_window": len(live),
        "fixed_sample_not_in_eligible": len(fixed - elig_syms),
        "fixed_sample_status": d_status,
        "coverage_of_eligible_by_fixed": len(fixed & elig_syms) / max(1, len(elig_syms)),
        "note": "固定名单来自 2026 视角的 universe；若早期退市股未被纳入，会产生幸存者偏差暴露",
    }
    out = {"window": [str(S.date()), str(E.date())], "n_days": int(len(cal)),
           "stocks_with_data": stocks_with_data,
           "field_coverage_pct": {k: v[0] / max(1, v[1]) * 100 for k, v in stats.items()},
           "turnover_coverage_pct": turnover_ok / max(1, turnover_base) * 100,
           "stock_days_with_close": turnover_base,
           "survivorship": surv}
    (OUT / "result.json").write_text(json.dumps(out, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    pd.DataFrame(per_stock).to_csv(OUT / "field_coverage_by_stock.csv", index=False,
                                   encoding="utf-8-sig")
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
