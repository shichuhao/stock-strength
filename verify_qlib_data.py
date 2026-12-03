"""验证 HF qlib_data 是否可用于复权与行业中性化（8 项检查）。

数据：O:/data/qlib_cn/ext/cn_data
输出：output/qlib_data_verify/{result.json, factor_changes.csv}
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
D = Path("O:/data/qlib_cn/ext/cn_data")
OUT = ROOT / "output" / "qlib_data_verify"
CAL = D / "calendars" / "day.txt"


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    vals = a[1:]
    n = min(len(vals), len(cal) - start)
    return pd.Series(vals[:n], index=pd.to_datetime(cal[start:start + n]))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    cal = pd.to_datetime([x.strip() for x in CAL.read_text().splitlines() if x.strip()])
    print(f"日历 {len(cal)} 天 {cal.min().date()} ~ {cal.max().date()}", flush=True)

    basic = pd.read_csv(D / "stock_basic.csv", dtype={"symbol": str})
    alltxt = pd.read_csv(D / "instruments" / "all.txt", sep="\t", header=None,
                         names=["code", "start", "end"])
    alltxt["end"] = pd.to_datetime(alltxt["end"])
    alltxt["start"] = pd.to_datetime(alltxt["start"])
    d_count = int((basic.list_status == "D").sum())
    ended = int((alltxt.end < pd.Timestamp("2026-09-30")).sum())

    # ---- 1/2/7 因子检查 ----
    samples = ["600519.SH", "000001.SZ", "600036.SH", "300750.SZ", "000005.SZ", "601318.SH"]
    fac_rows, jump_stats = [], []
    for code in samples:
        fp = D / "features" / code / "factor.day.bin"
        cp = D / "features" / code / "close.day.bin"
        if not fp.exists():
            fac_rows.append({"code": code, "exists": False})
            continue
        f = read_bin(fp, cal)
        c = read_bin(cp, cal) if cp.exists() else None
        uniq = int(f.round(6).nunique())
        ratio = (f / f.shift(1)).dropna()
        jumps = ratio[ratio.sub(1).abs() > 1e-6]
        jump_stats.append({"code": code, "n_days": int(len(f)), "n_unique_factor": uniq,
                           "n_jumps": int(len(jumps)),
                           "first_jump": str(jumps.index[0].date()) if len(jumps) else None,
                           "factor_first": float(f.iloc[0]), "factor_last": float(f.iloc[-1]),
                           "monotonic_nondecreasing": bool((ratio >= 1 - 1e-6).all())})
        if len(jumps):
            j = jumps.index[0]
            gap = float(c.loc[j] / c.shift(1).loc[j] - 1) if c is not None else np.nan
            fac_rows.append({"code": code, "exists": True, "first_jump": str(j.date()),
                             "factor_ratio": float(jumps.iloc[0]),
                             "raw_close_gap": gap})
        else:
            fac_rows.append({"code": code, "exists": True, "first_jump": None})

    # ---- 4/5 行业 ----
    ind_files = sorted((D / "industry").glob("*.txt"))
    rows = []
    for p in ind_files:
        df = pd.read_csv(p, sep="\t", header=None, names=["code", "start", "end"])
        df["industry"] = p.stem
        rows.append(df)
    ind = pd.concat(rows, ignore_index=True)
    ind["start"] = pd.to_datetime(ind["start"])
    ind["end"] = pd.to_datetime(ind["end"])
    # 同一股票在任一日期是否唯一行业
    dup = ind.groupby("code").size()
    multi = int((dup > 1).sum())
    names = json.loads((D / "industry_names.json").read_text(encoding="utf-8"))
    # 检查某日截面覆盖
    probe_days = ["2015-06-30", "2020-06-30", "2026-06-30"]
    cover = {}
    for d0 in probe_days:
        d0 = pd.Timestamp(d0)
        alive = (ind.start <= d0) & (ind.end >= d0)
        cover[d0.date().isoformat()] = int(ind.loc[alive, "code"].nunique())
    # 跨版本：SW2014 与 SW2021 的行业代码集合是否不同
    sw_versions = names.get("source", {}).get("sources", [])

    # ---- 6 AkShare 交叉 ----
    cross = []
    try:
        import akshare as ak
        for code, ak_sym in [("600519.SH", "sh600519"), ("000001.SZ", "sz000001"),
                             ("600036.SH", "sh600036")]:
            f = read_bin(D / "features" / code / "factor.day.bin", cal)
            q = (f / f.shift(1)).dropna()
            try:
                a = ak.stock_zh_a_daily(symbol=ak_sym, adjust="hfq-factor")
                a["date"] = pd.to_datetime(a["date"])
                col = [c for c in a.columns if "factor" in c.lower()][0]
                s = a.set_index("date")[col].astype(float)
                r = (s / s.shift(1)).dropna()
                j = q.index.intersection(r.index)
                same = int((np.abs(q.loc[j] - r.loc[j]) < 1e-6).sum())
                cross.append({"code": code, "overlap_days": int(len(j)),
                              "identical_ratio_days": same,
                              "match_pct": same / max(1, len(j))})
            except Exception as e:
                cross.append({"code": code, "error": str(e)[:120]})
    except Exception as e:
        cross.append({"error": f"akshare unavailable: {e}"})

    result = {
        "calendar": {"n": int(len(cal)), "start": str(cal.min().date()), "end": str(cal.max().date())},
        "universe": {"stock_basic": int(len(basic)), "D_in_basic": d_count,
                     "instruments_all": int(len(alltxt)), "ended_before_0930": ended},
        "factor": {"samples": fac_rows, "jumps": jump_stats},
        "industry": {"n_files": len(ind_files), "n_rows": int(len(ind)),
                     "stocks_with_multiple_rows": multi,
                     "coverage_by_date": cover,
                     "system": "申万一级 (801xxx.SI)", "versions": sw_versions},
        "akshare_cross": cross,
        "boundary": {"qlib_end": "2026-09-30", "our_minute_end": "2026-10-23",
                     "note": "需对齐到 09-30，不得外推"},
    }
    (OUT / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    pd.DataFrame(fac_rows).to_csv(OUT / "factor_changes.csv", index=False, encoding="utf-8-sig")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
