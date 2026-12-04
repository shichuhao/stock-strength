"""C / rev20 / rev60 的 IC 时间轴修复与复核（P0 修复版）。

修复项（对应 Shi 审查）：
1) 固定 1,753 只样本名单（output/c_ic/sample_manifest.json）
2) 以 **Qlib 完整交易日历** reindex 每只股票；缺失日保留 NaN，**绝不填零**
3) C 的滚动窗口在完整日历上计算，min_periods = ceil(0.8*L)，且要求当日信号存在
4) 前向收益在完整日历上 shift(-L)；要求 [t, t+L] 全部有价格，**不跨缺失寻找下一条**
5) 新增 T+1 可执行口径：入口 = t+1 开盘，出口 = t+L 收盘
6) 统一推断：IC 的 CI 与 p 全部来自同一移动块 bootstrap；BH 在 bootstrap p 上做
7) 增量 IC 的 CI 在同一 bootstrap 框架内计算

输出：output/c_ic_fixed/{result.json, daily_ic.csv, sample_manifest.json}
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
Q = Path("O:/data/qlib_cn/ext/cn_data")
SRC = ROOT / "output" / "c_ic"
OUT = ROOT / "output" / "c_ic_fixed"
START, END = pd.Timestamp("2015-01-01"), pd.Timestamp("2026-08-07")
LS = (20, 60)
REPS, BLOCK, SEED = 4000, 3, 20261205


def read_bin(path: Path, cal: np.ndarray) -> pd.Series:
    a = np.fromfile(path, dtype="<f4")
    start = int(a[0])
    v = a[1:]
    n = min(len(v), len(cal) - start)
    return pd.Series(v[:n], index=cal[start:start + n])


def boot_ci_p(x: np.ndarray, reps=REPS, block=BLOCK, seed=SEED):
    """移动块 bootstrap 的均值 CI 与双侧 p（同一分布）"""
    x = np.asarray(x, float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n < 8:
        return (np.nan, np.nan, np.nan)
    rng = np.random.default_rng(seed)
    nb = int(np.ceil(n / block))
    st = rng.integers(0, max(1, n - block + 1), size=(reps, nb))
    idx = st[:, :, None] + np.arange(block)[None, None, :]
    means = x[idx].reshape(reps, -1)[:, :n].mean(axis=1)
    lo, hi = float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975))
    p = 2 * min(float((means <= 0).mean()), float((means >= 0).mean()))
    return (lo, hi, max(1.0 / reps, min(1.0, p)))


def bh(ps):
    ps = np.asarray(ps, float)
    m = len(ps)
    order = np.argsort(ps)
    out = np.ones(m)
    prev = 1.0
    for rank in range(m - 1, -1, -1):
        i = order[rank]
        val = min(prev, ps[i] * m / (rank + 1))
        out[i] = val
        prev = val
    return out


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    man = json.loads((SRC / "sample_manifest.json").read_text(encoding="utf-8"))
    syms = man["symbols"]
    print(f"固定样本 {len(syms)} 只", flush=True)

    cal_full = pd.to_datetime([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                               if x.strip()])
    cal = cal_full[(cal_full >= START) & (cal_full <= END)]
    print(f"完整交易日历 {len(cal)} 日 {cal.min().date()} ~ {cal.max().date()}", flush=True)

    frames = []
    done = 0
    for sym in syms:
        p = SRC / "parts" / f"{sym}.parquet"
        if not p.exists():
            continue
        d = pd.read_parquet(p)
        d["date"] = pd.to_datetime(d["date"])
        # 完整日历 reindex（缺失保留 NaN）
        d = d.set_index("date").reindex(cal)
        code = f"{sym}.SH" if sym.startswith("6") or sym.startswith("9") else f"{sym}.SZ"
        for field, name in (("close.day.bin", "px"), ("open.day.bin", "op")):
            fp = Q / "features" / code / field
            if fp.exists():
                d[name] = read_bin(fp, cal_full).reindex(cal).to_numpy()
        d["symbol"] = sym
        frames.append(d.reset_index().rename(columns={"index": "date"}))
        done += 1
        if done % 400 == 0:
            print(f"  已装载 {done}/{len(syms)}", flush=True)
    df = pd.concat(frames, ignore_index=True).sort_values(["symbol", "date"])
    print(f"完整面板 {len(df):,} 行 = {df.symbol.nunique()} × {len(cal)}", flush=True)
    print(f"缺失 eps 的股票-日 {int(df.eps.isna().sum()):,}", flush=True)

    # ---- C：在完整日历上滚动；min_periods 容忍缺失；要求当日存在 ----
    gp = df.groupby("symbol", group_keys=False)
    for L in LS:
        mp = int(np.ceil(0.8 * L))
        s = gp["eps"]
        # groupby.rolling 返回 MultiIndex，需 drop 第一层才能对齐 df 的 RangeIndex
        df[f"C1_{L}"] = s.rolling(L, min_periods=mp).sum().reset_index(level=0, drop=True)
        df[f"C2_{L}"] = df[f"C1_{L}"] / s.rolling(L, min_periods=mp).std().reset_index(level=0, drop=True)
        for c in (f"C1_{L}", f"C2_{L}"):
            df.loc[df["eps"].isna(), c] = np.nan       # 当日无信号则不出信号

        # ---- 标签：严格 L 个交易日、不跨缺失 ----
        pxg = gp["px"]
        px_fwd = pxg.shift(-L)
        ok = np.ones(len(df), dtype=bool)
        for k in range(L + 1):
            ok &= pxg.shift(-k).notna().to_numpy()
        df[f"fwd_{L}"] = np.where(ok, px_fwd / df["px"] - 1, np.nan)

        # T+1 可执行：t+1 开盘入场，t+L 收盘出场；中间不得缺价
        op1 = gp["op"].shift(-1)
        ok_t1 = np.ones(len(df), dtype=bool)
        for k in range(0, L + 1):
            ok_t1 &= pxg.shift(-k).notna().to_numpy()
        ok_t1 &= op1.notna().to_numpy()
        df[f"fwd_t1_{L}"] = np.where(ok_t1, px_fwd / op1 - 1, np.nan)

        # 简单反转（同完整日历）
        rev_ok = np.ones(len(df), dtype=bool)
        for k in range(L + 1):
            rev_ok &= pxg.shift(k).notna().to_numpy()
        df[f"rev_{L}"] = np.where(rev_ok, -(df["px"] / pxg.shift(L) - 1), np.nan)

    def rho(a, b):
        m = np.isfinite(a) & np.isfinite(b)
        if m.sum() < 100:
            return np.nan
        return float(pd.Series(a[m]).corr(pd.Series(b[m]), method="spearman"))

    # 逐期 IC
    series: dict[str, list[float]] = {}
    dates: dict[str, list[pd.Timestamp]] = {}
    for L in LS:
        dts = cal[::L]
        keys = [f"C1_{L}", f"C2_{L}", f"rev_{L}"]
        for key in keys:
            series[key] = []
        series[f"C1_{L}_t1"] = []
        series[f"incr_{L}"] = []
        dates[str(L)] = []
        for d in dts:
            s = df[df.date == d]
            if len(s) < 100:
                continue
            dates[str(L)].append(d)
            for key in keys:
                col = f"fwd_{L}"
                v = rho(s[key].to_numpy(float), s[col].to_numpy(float))
                series[key].append(v)
            series[f"C1_{L}_t1"].append(
                rho(s[f"C1_{L}"].to_numpy(float), s[f"fwd_t1_{L}"].to_numpy(float)))
            # 正交化 C 对 rev
            t = s.dropna(subset=[f"C1_{L}", f"rev_{L}", f"fwd_{L}"])
            if len(t) > 100:
                x = t[f"rev_{L}"].to_numpy(float)
                y = t[f"C1_{L}"].to_numpy(float)
                X = np.column_stack([np.ones(len(x)), x])
                coef, *_ = np.linalg.lstsq(X, y, rcond=None)
                series[f"incr_{L}"].append(rho(y - X @ coef,
                                                t[f"fwd_{L}"].to_numpy(float)))

    # 推断 + BH（4 个主检验）
    res = {"window": [str(START.date()), str(END.date())],
           "n_stocks": int(df.symbol.nunique()), "n_calendar_days": int(len(cal)),
           "n_periods": {str(L): len(dates[str(L)]) for L in LS},
           "missing_stock_days": int(df.eps.isna().sum()),
           "tests": {}}
    main_keys = [f"C1_{L}" for L in LS] + [f"C2_{L}" for L in LS]
    ps = []
    for k, v in series.items():
        lo, hi, p = boot_ci_p(np.array(v))
        rec = {"n": int(np.isfinite(v).sum()), "mean": float(np.nanmean(v)),
               "ci_lo": lo, "ci_hi": hi, "p_boot": p}
        res["tests"][k] = rec
        if k in main_keys:
            ps.append(p)
    qs = bh(ps)
    for k, q in zip(main_keys, qs):
        res["tests"][k]["bh_q"] = float(q)

    (OUT / "result.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                     encoding="utf-8")
    # 各检验周期数不同（h20=139 / h60=45），补 NaN 到相同长度
    maxlen = max(len(v) for v in series.values())
    padded = {k: list(v) + [np.nan] * (maxlen - len(v)) for k, v in series.items()}
    pd.DataFrame(padded).to_csv(OUT / "daily_ic.csv", index=False, encoding="utf-8-sig")
    json.dump({"n": len(syms), "symbols": syms,
               "source": man.get("source"), "note": "fixed for IC retest"},
              (OUT / "sample_manifest.json").open("w"), indent=1)

    print("\n=== 修复后 IC（块 bootstrap CI + bootstrap p + BH）===")
    print(f"{'test':14s} {'n':>5s} {'IC':>8s} {'95%CI':>18s} {'p':>8s} {'q':>8s}")
    for k, v in res["tests"].items():
        q = v.get("bh_q", float("nan"))
        print(f"{k:14s} {v['n']:5d} {v['mean']:+8.4f} "
              f"[{v['ci_lo']:+.4f},{v['ci_hi']:+.4f}] {v['p_boot']:8.4f} {q:8.4f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
