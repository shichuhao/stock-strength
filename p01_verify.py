"""P0.1–P0.3：复权口径核实（只读验证，不改研究结果）。

P0.1 定义与方向：close 是否原始价、factor 是否累计乘数
P0.2 公式对账：close×factor 与 AkShare 独立后复权序列（adjust="hfq"）对账
P0.3 涨跌停量纲：up_limit/close、down_limit/close 的分布

测试集覆盖：现金分红、送转、配股、无公司行动对照
输出 output/p01_verify/
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
Q = Path("O:/data/qlib_cn/ext/cn_data")
OUT = ROOT / "output" / "p01_verify"
TESTS = {
    "600519": ("SH", "现金分红（21 次）"),
    "601398": ("SH", "现金分红（20 次）"),
    "002415": ("SZ", "送转（5 次约 2.0 倍）"),
    "002594": ("SZ", "送转（2025-07-29 3.04 倍）"),
    "600036": ("SH", "配股（2010 年大行配股）+ 分红"),
    "000526": ("SZ", "对照：factor 恒定"),
}


def rb(ts: str, name: str, cal: np.ndarray) -> pd.Series:
    p = Q / "features" / ts / name
    if not p.exists():
        return pd.Series(dtype=float)
    a = np.fromfile(p, dtype="<f4")
    s = int(a[0]); v = a[1:]; n = min(len(v), len(cal) - s)
    return pd.Series(v[:n], index=pd.to_datetime(cal[s:s + n]))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cal = np.array([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                    if x.strip()])
    import akshare as ak
    res = {"tests": {}}
    for sym, (ex, label) in TESTS.items():
        ts = f"{sym}.{ex}"
        close = rb(ts, "close.day.bin", cal)
        fac = rb(ts, "factor.day.bin", cal)
        up = rb(ts, "up_limit.day.bin", cal)
        dn = rb(ts, "down_limit.day.bin", cal)
        rec = {"label": label, "n_days": int(close.notna().sum()),
               "factor_first": float(fac.dropna().iloc[0]) if fac.notna().any() else None,
               "factor_last": float(fac.dropna().iloc[-1]) if fac.notna().any() else None,
               "factor_monotonic_nondecreasing": bool(
                   (fac.dropna().diff().dropna() >= -1e-9).all()) if fac.notna().any() else None,
               "factor_n_jumps_gt1p005": int(((fac / fac.shift(1)).dropna() > 1.005).sum())}
        # 涨跌停/收盘 比值分布（P0.3）
        ratio_up = (up / close).replace([np.inf, -np.inf], np.nan).dropna()
        ratio_dn = (dn / close).replace([np.inf, -np.inf], np.nan).dropna()
        rec["up_over_close"] = {"median": float(ratio_up.median()) if len(ratio_up) else None,
                                "p05": float(ratio_up.quantile(0.05)) if len(ratio_up) else None,
                                "p95": float(ratio_up.quantile(0.95)) if len(ratio_up) else None}
        rec["dn_over_close"] = {"median": float(ratio_dn.median()) if len(ratio_dn) else None,
                                "p05": float(ratio_dn.quantile(0.05)) if len(ratio_dn) else None,
                                "p95": float(ratio_dn.quantile(0.95)) if len(ratio_dn) else None}
        # P0.2：与 AkShare 独立复权序列对账
        try:
            a = ak.stock_zh_a_daily(symbol=f"{ex.lower()}{sym}", adjust="hfq")
            a["date"] = pd.to_datetime(a["date"])
            a = a.set_index("date").sort_index()
            adj_ak = a["close"].astype(float)
            j = close.index.intersection(adj_ak.index)
            if len(j) > 200:
                mine = (close * fac).reindex(j)
                theirs = adj_ak.reindex(j)
                # 归一化到共同首日
                m = mine / mine.iloc[0]
                t = theirs / theirs.iloc[0]
                rel = ((m - t).abs() / t.abs()).replace([np.inf, -np.inf], np.nan).dropna()
                rec["p02_vs_akshare_hfq"] = {
                    "n_overlap": int(len(j)),
                    "rel_diff_median": float(rel.median()),
                    "rel_diff_p95": float(rel.quantile(0.95)),
                    "rel_diff_max": float(rel.max()),
                    "end_ratio_mine": float(m.iloc[-1]),
                    "end_ratio_akshare": float(t.iloc[-1]),
                }
            # 同时验证 close 是否为原始价
            raw = ak.stock_zh_a_daily(symbol=f"{ex.lower()}{sym}", adjust="")
            raw["date"] = pd.to_datetime(raw["date"])
            raw = raw.set_index("date")["close"].astype(float)
            j2 = close.index.intersection(raw.index)
            if len(j2) > 200:
                d = (close.reindex(j2) / raw.reindex(j2) - 1).abs()
                rec["p01_close_vs_akshare_raw"] = {"n": int(len(j2)),
                                                   "rel_diff_median": float(d.median()),
                                                   "rel_diff_p95": float(d.quantile(0.95))}
        except Exception as e:
            rec["p02_error"] = str(e)[:120]
        res["tests"][sym] = rec
        print(f"{sym} {label}: " + json.dumps(rec.get("p02_vs_akshare_hfq", {}), ensure_ascii=False),
              flush=True)
    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
