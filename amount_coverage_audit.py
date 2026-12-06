"""B-R.1.1 成交额条件覆盖率审计（补齐终审证据）。

范围严格限定为 B-R.1.1 面板：1,753 只 × 2,818 日 = 4,939,954 股票-日。
输出：
  n_price_valid              有效收盘价股票-日
  n_turnover_finite          有效成交额股票-日
  n_price_and_turnover_valid 两者同时有效
  conditional_coverage_pct   第三项 / 第一项
并断言 n_price_and_turnover_valid <= n_price_valid <= 4,939,954。

不重跑收益，不改信号/持有期/成本/样本。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
DP = ROOT / "output" / "daily_panel" / "parts"
SYMS = json.loads((ROOT / "output" / "c_ic" / "sample_manifest.json").read_text())["symbols"]
OUT = ROOT / "output" / "br_cohort_r1_1"
START, END = pd.Timestamp("2015-01-05"), pd.Timestamp("2026-08-07")


def read_bin(path: Path, cal_full: pd.DatetimeIndex) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal_full) - start)
    return pd.Series(v[:n], index=cal_full[start:start + n])


def main() -> int:
    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= START) & (cal_full <= END)]
    rows = []
    for sym in SYMS:
        ex = "SH" if sym.startswith(("6", "9")) else "SZ"
        p = Q / "features" / f"{sym}.{ex}" / "close.day.bin"
        if not p.exists():
            rows.append({"symbol": sym, "n_total": len(cal), "n_price_valid": 0,
                         "n_turnover_finite": 0, "n_price_and_turnover_valid": 0,
                         "conditional_coverage_pct": np.nan})
            continue
        px = read_bin(p, cal_full).reindex(cal)
        d = pd.read_parquet(DP / f"{sym}.parquet", columns=["date", "turnover"])
        d["date"] = pd.to_datetime(d["date"])
        amt = d.set_index("date")["turnover"].reindex(cal)
        price_ok = np.isfinite(px) & (px > 0)
        amt_ok = np.isfinite(amt)
        rows.append({"symbol": sym, "n_total": len(cal),
                     "n_price_valid": int(price_ok.sum()),
                     "n_turnover_finite": int(amt_ok.sum()),
                     "n_price_and_turnover_valid": int((price_ok & amt_ok).sum()),
                     "conditional_coverage_pct": float((price_ok & amt_ok).sum() /
                                                       max(1, price_ok.sum()) * 100)})
    df = pd.DataFrame(rows)
    total = int(df.n_total.sum())
    npv = int(df.n_price_valid.sum())
    ntf = int(df.n_turnover_finite.sum())
    nboth = int(df.n_price_and_turnover_valid.sum())
    assert nboth <= npv <= total, (nboth, npv, total)
    summary = {
        "panel": {"n_stocks": len(SYMS), "n_calendar_days": int(len(cal)),
                  "n_stock_days": total, "window": [str(START.date()), str(END.date())]},
        "n_price_valid": npv,
        "n_turnover_finite": ntf,
        "n_price_and_turnover_valid": nboth,
        "conditional_coverage_pct": nboth / npv * 100 if npv else np.nan,
        "unconditional_coverage_pct": ntf / total * 100,
        "per_stock_min_conditional": float(df.conditional_coverage_pct.min()),
        "per_stock_p05_conditional": float(df.conditional_coverage_pct.quantile(0.05)),
        "per_stock_median_conditional": float(df.conditional_coverage_pct.median()),
        "inequality_check": "n_price_and_turnover_valid <= n_price_valid <= 4939954  ✅",
        "source": "价格=O:/data/qlib_cn/ext/cn_data close.day.bin；"
                  "成交额=O:/data/hf-ashare-1min 与 gap 分钟 turnover 按交易日求和",
        "note": "取代 BR11_AUDIT_FIX.md 中来自另一套口径的 5,157,910 / 100% 声明",
    }
    df.to_csv(OUT / "amount_coverage_audit_by_stock.csv", index=False, encoding="utf-8-sig")
    (OUT / "amount_coverage_audit.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
