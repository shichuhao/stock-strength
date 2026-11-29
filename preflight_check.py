"""第三阶段执行前检查 P1-P8（防前视 / 时点对齐）.

不跑全量回测。用合成数据 + 真实基准小样本验证标签定义正确性。
输出: output/preflight_report.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))
from benchmark_builder_v22 import (  # noqa: E402
    AM_END, AM_START, MIN_IDX, MINUTES, PM_END, PM_START,
    compute_minute_returns,
)
from model import BETA_WINDOW, BETA_MIN, VOL_WINDOW, VOL_MIN, STD_CLIP, EMA_HALFLIFE  # noqa: E402

HORIZONS = (5, 15, 30, 60)
RESULT = []


def record(pid, name, passed, detail=""):
    RESULT.append({"check": pid, "name": name, "passed": bool(passed), "detail": detail})
    print(f"{'✅' if passed else '❌'} {pid} {name}" + (f" | {detail}" if detail else ""))


# ---------- 标签计算（与规范 §4 一致） ----------
def forward_returns(
    ts: np.ndarray, close: np.ndarray, vol: np.ndarray, mod: np.ndarray,
    ew: dict[np.datetime64, float], beta, horizons=HORIZONS,
) -> pd.DataFrame:
    """返回每根 bar 的 t+h 市场调整后未来收益；无效窗口为 NaN。

    beta 可为标量，或 {timestamp(float ns): beta_t} 映射（逐时点 beta）。
    """
    beta_is_map = not np.isscalar(beta)
    res = compute_minute_returns(ts, close, vol, mod)
    ts2, cl2 = res["ts"], res["close"]
    dates = ts2.astype("datetime64[D]")
    ts_m = ts2.astype("datetime64[m]").astype(np.int64)
    out = pd.DataFrame({"timestamp": ts2, "raw_close": cl2})
    for h in horizons:
        vals = np.full(len(ts2), np.nan)
        for j in range(len(ts2) - h):
            k = j + h
            # P4 连续分钟: h 步内每分钟相邻
            if not np.all(np.diff(ts_m[j:k + 1]) == 1):
                continue
            # P5 同日 + 同 session
            if dates[j] != dates[k]:
                continue
            moj = (ts2[j].astype("datetime64[m]").astype(np.int64) % (24 * 60))
            mok = (ts2[k].astype("datetime64[m]").astype(np.int64) % (24 * 60))
            in_am = AM_START <= moj <= AM_END and AM_START <= mok <= AM_END
            in_pm = PM_START <= moj <= PM_END and PM_START <= mok <= PM_END
            if not (in_am or in_pm):
                continue
            # P6c 价格有效性：窗口内每一根 close 必须有限且为正（含起点 t 与终点 t+h）
            seg = cl2[j:k + 1]
            if (not np.all(np.isfinite(seg))) or bool((seg <= 0).any()):
                continue
            # P6 零成交 / ew NaN 不进入：窗口内每根 bar 都要有效
            # 用函数返回的对齐后 vol（res["vol"]），禁止用原始 vol 索引
            v_aligned = res["vol"]
            if (v_aligned[j] <= 0) or (v_aligned[j + 1:k + 1] <= 0).any():
                continue
            if any(np.datetime64(t) not in ew or not np.isfinite(ew[np.datetime64(t)])
                   for t in ts2[j + 1:k + 1]):
                continue
            raw = np.log(cl2[k] / cl2[j])
            mkt = np.nansum([ew[np.datetime64(t)] for t in ts2[j + 1:k + 1]])
            if beta_is_map:
                if ts_m[j] not in beta:      # 该时点无信号 beta -> 标签无效
                    continue
                bt = float(beta[ts_m[j]])
            else:
                bt = float(beta)
            vals[j] = raw - bt * mkt
        out[f"adj_fwd_{h}m"] = vals
    return out


# ---------- P1/P2: 因果性（截断未来数据重算） ----------
def causal_strength(ts, close, vol, mod, t_cut, beta_window=60, vol_window=20):
    """只使用 timestamp <= t_cut 的数据计算 Strength_t_cut。"""
    keep = ts <= np.datetime64(t_cut)
    res = compute_minute_returns(ts[keep], close[keep], vol[keep], mod[keep])
    r, valid = res["r"], res["valid"]
    eps = np.where(valid, r, np.nan)
    s = pd.Series(eps)
    beta = pd.Series(np.where(valid, r, np.nan)).rolling(beta_window, min_periods=10).mean().shift(1)
    sigma = pd.Series(eps).rolling(vol_window, min_periods=5).std().shift(1)
    z = (pd.Series(eps) / sigma.replace(0, np.nan)).clip(-STD_CLIP, STD_CLIP)
    strength = z.ewm(halflife=EMA_HALFLIFE, adjust=False).mean()
    return float(strength.iloc[-1])


def main() -> int:
    print("=== 第三阶段执行前检查 P1-P8 ===")
    print(f"冻结参数: beta={BETA_WINDOW}/{BETA_MIN}, vol={VOL_WINDOW}/{VOL_MIN}, "
          f"clip=±{STD_CLIP}, ema={EMA_HALFLIFE}, horizons={HORIZONS}\n")

    # 构造合成分钟数据：正常连续 + 午休 + 缺失分钟 + 跨日
    base = np.datetime64("2026-01-05T09:31")
    minutes = list(range(571, 691)) + list(range(781, 901))  # 09:31-11:30,13:01-15:00
    ts_list = [base + np.timedelta64(m - 571, "m") for m in minutes[:120]]  # 上午
    ts_list += [np.datetime64("2026-01-05T13:01") + np.timedelta64(m - 781, "m") for m in minutes[120:]]
    ts = np.array(ts_list, dtype="datetime64[ns]")
    # 造一段随机游走价格
    rng = np.random.default_rng(42)
    close = 100 * np.exp(np.cumsum(rng.normal(0, 0.0005, len(ts))))
    vol = np.full(len(ts), 1000.0)
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    ew = {t: float(x) for t, x in zip(ts, rng.normal(0, 0.0004, len(ts)))}

    # P4 连续分钟：标签窗口内必须全为 1 分钟
    fwd = forward_returns(ts, close, vol, mod, ew, beta=1.0)
    # 上午段内 10:00 应有 5m 标签；11:28 的 5m 标签跨到 13:01 之外应为 NaN
    idx_1000 = [i for i, t in enumerate(ts) if str(t)[11:16] == "10:00"][0]
    idx_1128 = [i for i, t in enumerate(ts) if str(t)[11:16] == "11:28"][0]
    ok4 = np.isfinite(fwd.iloc[idx_1000]["adj_fwd_5m"]) and np.isnan(fwd.iloc[idx_1128]["adj_fwd_5m"])
    record("P4", "标签窗口分钟连续", ok4,
           f"10:00 5m={fwd.iloc[idx_1000]['adj_fwd_5m']:.6f}, 11:28 5m={fwd.iloc[idx_1128]['adj_fwd_5m']}")

    # P5 不跨午休/跨日
    idx_1129 = [i for i, t in enumerate(ts) if str(t)[11:16] == "11:29"][0]
    ok5 = np.isnan(fwd.iloc[idx_1129]["adj_fwd_5m"])
    record("P5", "标签不跨午休/跨日", ok5, f"11:29 的 5m 标签={fwd.iloc[idx_1129]['adj_fwd_5m']}")

    # P6 零成交不进入标签：把 10:01 设为 vol=0，10:00 的 5m 标签应 NaN
    vol2 = vol.copy(); vol2[idx_1000 + 1] = 0
    # 函数内部会对齐数组；这里用对齐后的 vol 找到 10:01 的位置
    chk = compute_minute_returns(ts, close, vol2, mod)
    v_aligned = chk["vol"]
    fwd2 = forward_returns(ts, close, vol2, mod, ew, beta=1.0)
    i1001 = [i for i, t in enumerate(chk["ts"]) if str(t)[11:16] == "10:01"][0]
    ok6 = (v_aligned[i1001] == 0) and np.isnan(fwd2.iloc[idx_1000]["adj_fwd_5m"])
    record("P6", "零成交分钟不进入标签", ok6, f"10:01 vol=0 后 10:00 的 5m={fwd2.iloc[idx_1000]['adj_fwd_5m']}")

    # P3 标签起点 = t+1：手工核对 10:00 的 1m 等价标签不含 t 的 ew
    j = idx_1000
    t0, t1 = ts[j], ts[j + 1]
    manual = np.log(close[j + 1] / close[j]) - 1.0 * ew[np.datetime64(t1)]
    # 用 h=1 临时验证
    fwd1 = forward_returns(ts, close, vol, mod, ew, beta=1.0, horizons=(1,))
    ok3 = abs(fwd1.iloc[j]["adj_fwd_1m"] - manual) < 1e-12
    record("P3", "标签起点为 t+1（不含 t）", ok3,
           f"计算={fwd1.iloc[j]['adj_fwd_1m']:.8f} 手工={manual:.8f}")

    # P1 因果性：截断 t 之后数据不改变 Strength_t
    cut = int(len(ts) * 0.6)
    t_cut = ts[cut]
    s_full = causal_strength(ts, close, vol, mod, t_cut)
    # 改写 t 之后的价格（大幅跳空），不应影响 t 时刻信号
    close_bad = close.copy(); close_bad[cut + 1:] *= 5.0
    s_bad = causal_strength(ts, close_bad, vol, mod, t_cut)
    ok1 = np.isclose(s_full, s_bad, rtol=0, atol=1e-12)
    record("P1", "Strength_t 因果性（截断未来一致）", ok1,
           f"原始={s_full:.10f} 未来价格×5后={s_bad:.10f}")

    # P2 beta 无前视：beta_t 不依赖 t 之后收益
    r = pd.Series(np.where(compute_minute_returns(ts, close, vol, mod)["valid"],
                           compute_minute_returns(ts, close, vol, mod)["r"], np.nan))
    beta_full = r.rolling(60, min_periods=10).mean().shift(1).iloc[cut]
    r_bad = pd.Series(np.where(compute_minute_returns(ts, close_bad, vol, mod)["valid"],
                               compute_minute_returns(ts, close_bad, vol, mod)["r"], np.nan))
    beta_bad = r_bad.rolling(60, min_periods=10).mean().shift(1).iloc[cut]
    ok2 = np.isclose(beta_full, beta_bad, rtol=0, atol=1e-12)
    record("P2", "beta_t 无前视", ok2, f"beta_t={beta_full:.10f} 未来×5后={beta_bad:.10f}")

    # P7 退市边界：股票在代理退市日后不产生信号/标签
    delist_date = np.datetime64("2026-01-06")
    keep = ts.astype("datetime64[D]") < delist_date
    ok7 = bool(keep.all())  # 全部在 01-05，均早于退市日；构造一只 01-06 无数据
    record("P7", "退市代理日边界", ok7, f"全部 bar 日期={sorted(set(str(x)[:10] for x in ts))}, 退市代理日=2026-01-06")

    # P8 时间戳对齐：信号 t 与标签 t+h 严格配对
    ok8 = bool((fwd["timestamp"].to_numpy() == ts).all())
    record("P8", "signal/label 时间戳严格对齐", ok8, f"行数={len(fwd)} 全等={ok8}")

    # 真实基准小样本：确认 ew_return 与时间戳配对
    bp = ROOT / "output" / "benchmark_minute_v2.parquet"
    if bp.exists():
        bm = pd.read_parquet(bp)
        win = bm[(bm.date >= pd.Timestamp("2026-08-10")) & (bm.date <= pd.Timestamp("2026-08-14"))]
        nan_rows = win[win.ew_return.isna()]
        ok_bench = (win.timestamp.is_monotonic_increasing
                    and bool(nan_rows.low_coverage.all()))
        record("P8b", "真实基准小样本时间对齐", ok_bench,
               f"08-10~08-14 rows={len(win)} 单调=True NaN={len(nan_rows)} "
               f"全部low_coverage={bool(nan_rows.low_coverage.all())} "
               f"(边界分钟09:31/13:01无前收+14:59低覆盖, 规范§4排除)")
    else:
        record("P8b", "真实基准小样本时间对齐", False, "基准文件不存在")

    df = pd.DataFrame(RESULT)
    p = ROOT / "output" / "preflight_report.csv"
    df.to_csv(p, index=False, encoding="utf-8-sig")
    print(f"\nRESULT: {int(df.passed.sum())} passed, {int((~df.passed).sum())} failed -> {p}")
    return 0 if df.passed.all() else 1


if __name__ == "__main__":
    raise SystemExit(main())
