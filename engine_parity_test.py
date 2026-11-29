"""新旧引擎数学对照 V2.2（严格同参、同数据、1e-10）.

对应用户 V2.2 P0 清单，逐条落实：

1. 数据必须真正连续单 session —— 使用完整一个 session（09:31-11:30 或 13:01-15:00，
   各 120 根），绝不跨越 11:30 / 15:00 / 跨日。
2. 首根是预热 bar：它自身收益为 NaN（无前收），但提供真实 close 作为第二根的前收，
   因此「首根待比较收益」有真实前收。
3. 旧模型 quality 由 价格有效性 & 成交量有效性 决定，**不使用** res["valid"]。
   预热 bar 的收益是 NaN 但 quality=VALID —— 脚本用断言把这一点钉住。
4. 两引擎传入完全相同的 beta_window / beta_min / vol_window / vol_min。
5. 没有任何 +1 补偿。
6. 容差统一 1e-10，不放宽任何字段（Z / Strength / CAR 一视同仁）。
7. 逐字段记录 有效样本数 / 最大绝对误差 / 最大相对误差 / NaN 模式差异。

另外两节：
  A. 冻结参数一致性静态断言（两模块常量必须逐项相等）。
  B. 负对照：同一份数据跨 session 时，旧模型会算出 11:30->13:01 的伪 1 分钟收益，
     新引擎判为不可计算 —— 证明「对照必须用单 session」不是为了让测试好过。

输出 output/engine_parity_result_v22.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import model as OLD                                     # noqa: E402
from model import compute_signals as old_signals        # noqa: E402
from signal_engine_v2 import compute_signals_v2 as new_signals  # noqa: E402
from benchmark_builder_v22 import (                     # noqa: E402
    AM_START, AM_END, PM_START, PM_END, compute_minute_returns,
)

FIELDS = ["r_i", "r_m", "beta", "eps", "sigma", "Z", "Strength", "CAR"]
TOL = 1e-10
ROWS: list[dict] = []


def session_minutes(session: str) -> list[int]:
    if session == "AM":
        m = list(range(AM_START, AM_END + 1))
    elif session == "PM":
        m = list(range(PM_START, PM_END + 1))
    else:
        raise ValueError(session)
    assert len(m) == 120, len(m)
    return m


def make_session(session: str, seed: int = 2026):
    """单 session 连续 120 根；首根为预热 bar。"""
    mins = session_minutes(session)
    day = np.datetime64("2026-03-02")
    ts = np.array([day + np.timedelta64(m, "m") for m in mins], dtype="datetime64[ns]")

    rng = np.random.default_rng(seed)
    n = len(ts)
    sr = rng.normal(0, 0.0006, n)
    sr[0] = 0.0
    close = 50.0 * np.exp(np.cumsum(sr))
    br = rng.normal(0, 0.0005, n)
    br[0] = 0.0
    bp = 3000.0 * np.exp(np.cumsum(br))          # 基准价格路径（旧模型需要价格）
    vol = rng.integers(500, 5000, n).astype(float)

    # 基准 ew 与价格路径严格自洽：ew[t] = log(bp[t]/bp[t-1])，session 首根 NaN
    ew = np.full(n, np.nan)
    ew[1:] = np.log(bp[1:] / bp[:-1])
    ew = np.where(np.isfinite(ew), ew, np.nan)

    bench_new = pd.DataFrame({"timestamp": pd.to_datetime(ts), "ew_return": ew})
    bench_old = pd.DataFrame({"timestamp": pd.to_datetime(ts), "close": bp})
    return ts, close, vol, bench_new, bench_old


def check_param_identity() -> bool:
    """两模块的冻结常量必须逐项相等（证明「同参」不是靠传参凑的）。"""
    pairs = ["BETA_WINDOW", "BETA_MIN", "VOL_WINDOW", "VOL_MIN",
             "STD_CLIP", "EMA_HALFLIFE"]
    print("[A] 冻结参数一致性")
    ok = True
    for p in pairs:
        a, b = getattr(OLD, p), getattr(sys.modules["signal_engine_v2"], p)
        eq = (a == b)
        ok &= eq
        print(f"  {'✅' if eq else '❌'} {p:14s} model={a}  engine_v2={b}")
    print(f"  {'✅' if ok else '❌'} 两模块冻结常量完全一致\n")
    return ok


def run_case(session: str, bw: int, bm: int, vw: int, vm: int, seed: int = 2026):
    ts, close, vol, bench_new, bench_old = make_session(session, seed)

    # ---- 新引擎：完全默认推断路径，参数与旧模型逐项相同 ----
    new = new_signals(ts, close, vol, bench_new,
                      beta_window=bw, beta_min=bm, vol_window=vw, vol_min=vm)

    # ---- 旧模型：quality 由「价格 + 成交量」有效性决定 ----
    res = compute_minute_returns(
        ts, close, vol,
        (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32),
    )
    assert np.array_equal(res["ts"], ts), "v22 不应改动已排序无重复的时间轴"
    price_ok = np.isfinite(res["close"]) & (res["close"] > 0)
    vol_ok = res["vol"] > 0
    quality = np.where(price_ok & vol_ok, "VALID", "NO_TRADE")
    # 钉住第 3 条：预热 bar 的收益为 NaN，但 quality 仍是 VALID（不是用 res["valid"]）
    assert quality[0] == "VALID", "预热 bar 的 quality 应基于价格/成交量而非收益"
    assert not np.isfinite(res["r"][0]), "预热 bar 自身收益应为 NaN"

    stock = pd.DataFrame({
        "timestamp": pd.to_datetime(res["ts"]),
        "symbol": "PARITY",
        "close": res["close"],
        "volume": res["vol"],
        "quality": quality,
    })
    old = old_signals(stock, bench_old, beta_window=bw, beta_min=bm,
                      vol_window=vw, vol_min=vm)
    if new.empty or old.empty:
        raise RuntimeError(f"{session} 引擎返回空表 new={len(new)} old={len(old)}")

    a = new.set_index("timestamp")[FIELDS]
    b = old.set_index("timestamp")[FIELDS]
    common = a.index.intersection(b.index)
    a, b = a.loc[common], b.loc[common]

    # 覆盖率差异：只在一边出现的时点，必须双方都不可交易
    new_only = a.index.difference(b.index)  # 恒为空（交集后）
    old_only_ts = old.set_index("timestamp").index.difference(common)
    new_only_ts = new.set_index("timestamp").index.difference(common)
    cov_ok = True
    for label, side in (("old_only", old_only_ts), ("new_only", new_only_ts)):
        if len(side) == 0:
            continue
        src = old.set_index("timestamp") if label == "old_only" else new.set_index("timestamp")
        sub = src.loc[side]
        nontradable = sub[["r_i", "eps", "Z", "Strength", "CAR"]].isna().all(axis=1)
        cov_ok &= bool(nontradable.all())

    rows = []
    ok_all = len(common) > 0
    for f in FIELDS:
        x, y = a[f], b[f]
        both = x.notna() & y.notna()
        n_only_x = int((x.notna() & y.isna()).sum())
        n_only_y = int((x.isna() & y.notna()).sum())
        d = (x[both] - y[both]).abs()
        max_abs = float(d.max()) if len(d) else np.nan
        den = pd.concat([x[both].abs(), y[both].abs()], axis=1).max(axis=1)
        with np.errstate(divide="ignore", invalid="ignore"):
            rel = d / den.replace(0.0, np.nan)
        max_rel = float(rel.max()) if len(rel) and np.isfinite(rel).any() else 0.0
        passed = bool(both.sum() > 0 and n_only_x == 0 and n_only_y == 0
                      and np.isfinite(max_abs) and max_abs <= TOL)
        ok_all &= passed
        rows.append({
            "case": session, "params": f"{bw}/{bm}/{vw}/{vm}", "field": f,
            "n_common_ts": int(len(common)), "n_both": int(both.sum()),
            "n_only_new": n_only_x, "n_only_old": n_only_y,
            "max_abs_error": max_abs, "max_rel_error": max_rel,
            "tolerance": TOL, "passed": passed,
        })
        print(f"  {'✅' if passed else '❌'} {f:9s} n={int(both.sum()):3d}/{len(common):3d} "
              f"max|Δ|={max_abs:.3e}  max|Δ|/|x|={max_rel:.3e} "
              f"only_new={n_only_x} only_old={n_only_y}")

    ok_all &= cov_ok
    ROWS.extend(rows)
    print(f"  覆盖率差异: old_only={len(old_only_ts)} new_only={len(new_only_ts)} "
          f"{'（均为不可交易 bar，不影响信号）' if cov_ok else '❌ 存在可交易差异'}")
    if len(old_only_ts):
        sub = old.set_index("timestamp").loc[old_only_ts, FIELDS + ["close", "quality"]]
        for t, r in sub.iterrows():
            print(f"    旧模型独有时点 {t}: "
                  + " ".join(f"{k}={('NaN' if pd.isna(v) else (round(float(v), 6) if k != 'quality' else v))}"
                             for k, v in r.items()))
    return ok_all, rows


def negative_control() -> bool:
    """负对照：跨 session 数据上两引擎必然不同 —— 证明单 session 约束是必要的。"""
    print("\n[B] 负对照：跨午休数据（09:31-11:30 + 13:01-15:00，同一交易日）")
    am = list(range(AM_START, AM_END + 1))
    pm = list(range(PM_START, PM_END + 1))
    day = np.datetime64("2026-03-02")
    ts = np.array([day + np.timedelta64(m, "m") for m in am + pm], dtype="datetime64[ns]")
    rng = np.random.default_rng(7)
    n = len(ts)
    sr = rng.normal(0, 0.0006, n); sr[0] = 0
    close = 50.0 * np.exp(np.cumsum(sr))
    br = rng.normal(0, 0.0005, n); br[0] = 0
    bp = 3000.0 * np.exp(np.cumsum(br))
    vol = np.full(n, 1000.0)
    ew = np.full(n, np.nan); ew[1:] = np.log(bp[1:] / bp[:-1])
    # 跨 session 的基准收益在真实基准里也是 NaN，这里如实照做
    ew[len(am)] = np.nan

    res = compute_minute_returns(
        ts, close, vol,
        (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32),
    )
    new = new_signals(ts, close, vol,
                      pd.DataFrame({"timestamp": pd.to_datetime(ts), "ew_return": ew}),
                      beta_window=30, beta_min=10, vol_window=10, vol_min=5)
    stock = pd.DataFrame({
        "timestamp": pd.to_datetime(ts), "symbol": "NEG", "close": close,
        "volume": vol, "quality": "VALID",
    })
    old = old_signals(stock, pd.DataFrame({"timestamp": pd.to_datetime(ts), "close": bp}),
                      beta_window=30, beta_min=10, vol_window=10, vol_min=5)

    t_1301 = pd.Timestamp(ts[len(am)])
    old_r = old.loc[old.timestamp == t_1301, "r_i"]
    new_has = bool(t_1301 in set(pd.to_datetime(new["timestamp"])))
    old_val = float(old_r.iloc[0]) if len(old_r) else np.nan
    manual = float(np.log(close[len(am)] / close[len(am) - 1]))
    ok = bool(not new_has and np.isfinite(old_val) and abs(old_val - manual) < 1e-12)
    print(f"  {'✅' if ok else '❌'} 13:01 旧模型 r_i={old_val:.8f}"
          f"（=手工 log(P13:01/P11:30)={manual:.8f}）；新引擎是否产出该时点={new_has}")
    print("  → 旧冻结模型只排除跨日、不排除跨午休，故对照必须在单 session 内进行")
    return ok


def gap_control() -> bool:
    """负对照：删除中间一根后，新引擎不得跨缺口计算。"""
    print("\n[C] 负对照：中途缺失一根（13:01-15:00 内删除 14:00）")
    ts, close, vol, _, _ = make_session("PM")
    keep = np.array([str(t)[11:16] != "14:00" for t in ts])
    ts_g, cl_g, vo_g = ts[keep], close[keep], vol[keep]
    res = compute_minute_returns(
        ts_g, cl_g, vo_g,
        (ts_g.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32),
    )
    i1401 = int(np.nonzero(np.array([str(t)[11:16] == "14:01" for t in ts_g]))[0][0])
    ok = bool(not res["valid"][i1401])
    print(f"  {'✅' if ok else '❌'} 14:01 valid={bool(res['valid'][i1401])} "
          f"r={res['r'][i1401]}（应为 NaN/False，不把 13:59->14:01 当 1 分钟收益）")
    return ok


def main() -> int:
    print("=== 新旧引擎数学对照 V2.2（同参 / 单 session / tol=1e-10）===\n")
    ok_param = check_param_identity()

    cases = [
        ("AM", 60, 20, 30, 10, 2026),
        ("PM", 60, 20, 30, 10, 2027),
        ("AM", 90, 40, 45, 15, 2028),
        ("PM", 90, 40, 45, 15, 2029),
    ]
    ok_cases = True
    for sess, bw, bm, vw, vm, seed in cases:
        print(f"[对照] {sess} session, 参数 beta={bw}/{bm} vol={vw}/{vm}, seed={seed}")
        ok, _ = run_case(sess, bw, bm, vw, vm, seed)
        ok_cases &= ok
        print()

    ok_neg = negative_control()
    ok_gap = gap_control()

    df = pd.DataFrame(ROWS)
    p = ROOT / "output" / "engine_parity_result_v22.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")

    print("\n=== 汇总 ===")
    g = df.groupby("field").agg(n_both=("n_both", "min"),
                                max_abs=("max_abs_error", "max"),
                                max_rel=("max_rel_error", "max"))
    print(g.to_string(float_format=lambda x: f"{x:.3e}"))
    print(f"\n字段级 PASS: {int(df.passed.sum())}/{len(df)}")
    print(f"参数一致性: {'✅' if ok_param else '❌'} | 对照: {'✅' if ok_cases else '❌'} | "
          f"跨session负对照: {'✅' if ok_neg else '❌'} | 缺口负对照: {'✅' if ok_gap else '❌'}")

    all_ok = ok_param and ok_cases and ok_neg and ok_gap
    print(f"\nRESULT: {'PASS' if all_ok else 'FAIL'} -> {p}")
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
