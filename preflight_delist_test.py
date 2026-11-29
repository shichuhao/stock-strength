"""P7 真实验收 V2.2：退市代理日边界 + 基准收益按 timestamp 严格映射.

修复 V2.1 的 P0：
    旧代码  bench.ew_return.reindex(pd.to_datetime(fts)).fillna(0.0)
    —— bench.ew_return 是默认整数索引的 Series，按 DatetimeIndex reindex 后全为 NaN，
       再被填成 0，市场调整项被整体抹零，P7c 的「通过」没有证明力。

本版规则（对应用户 V2.2 P0 清单 1-5）：
    1. 基准收益一律先 set_index(timestamp) 建立时间索引
    2. 用 timestamp reindex 到过滤后的股票时间轴
    3. 禁止用整数索引 Series 对 DatetimeIndex reindex（脚本里断言索引类型）
    4. 禁止把 ew_return 的 NaN 填成 0；缺失保持 NaN，标签随之无效
    5. 独立手工核对至少一个有效的市场调整未来收益（直接 bmap.loc 查询，不复用标签内部映射）

额外（P1 交付）：
    P7d 退市边界标签语义 —— 窗口完全落在代理日之内 -> 有效；需要代理日之后数据的窗口 -> NaN
    P7e 零填充敏感性 —— 故意把 ew 全填 0，标签必须发生变化，证明本测试能抓到该类 bug
    并再次声明：last_timestamp 是代理值，不是官方退市日

输出 output/preflight_delist_result_v22.csv
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from data_entry import apply_universe_filter                       # noqa: E402
from signal_engine_v2 import compute_signals_v2                     # noqa: E402
from preflight_check import forward_returns                         # noqa: E402
from benchmark_builder_v22 import AM_START, AM_END, PM_START, PM_END  # noqa: E402

META = "O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv"
HORIZONS = (5, 15, 30, 60)
CHECKS: list[dict] = []


def rec(pid: str, name: str, passed: bool, detail: str = "") -> bool:
    CHECKS.append({"check": pid, "name": name, "passed": bool(passed), "detail": detail})
    print(f"{'✅' if passed else '❌'} {pid} {name}" + (f" | {detail}" if detail else ""))
    return bool(passed)


def session_tail(mod_proxy: int, n_max: int = 120) -> list[int]:
    """取包含 mod_proxy 的那个 session 中，末尾 n_max 根（到 mod_proxy 为止）的分钟号。"""
    if AM_START <= mod_proxy <= AM_END:
        lo = AM_START
    elif PM_START <= mod_proxy <= PM_END:
        lo = PM_START
    else:
        return []
    mins = list(range(lo, mod_proxy + 1))
    return mins[-n_max:]


def main() -> int:
    print("=== P7 退市代理日端到端过滤测试 V2.2 ===\n")
    cov = pd.read_csv(META, dtype={"symbol": str},
                      usecols=["symbol", "exchange", "listing_date",
                               "last_timestamp", "universe_status"])
    d = cov[(cov.universe_status == "D") & cov.exchange.isin(["SH", "SZ"])].copy()
    d["last_dt"] = pd.to_datetime(d.last_timestamp, errors="coerce")
    d = d[d["last_dt"].notna()].copy()
    # 只保留代理时刻能给出 >=90 根同 session 连续分钟的样本，保证边界测试有足够窗口
    d["n_sess"] = [len(session_tail(t.hour * 60 + t.minute)) for t in d["last_dt"]]
    d = d[d.n_sess >= 90].sort_values("last_dt")
    assert len(d) > 0, "无可用 D 状态样本"
    row = d.iloc[len(d) // 2]
    proxy = pd.Timestamp(row.last_dt)
    listing = pd.Timestamp(row.listing_date)
    print(f"[样本] {row.symbol} {row.exchange} listing={listing.date()} "
          f"proxy={proxy} (来源 last_timestamp, 非官方退市日)")

    # ---------- 构造数据：代理日之前一段真实 session + 代理日之后 60 根合成分钟 ----------
    mins = session_tail(proxy.hour * 60 + proxy.minute)
    day = proxy.normalize()
    ts_pre = np.array([day.to_datetime64() + np.timedelta64(m, "m") for m in mins],
                      dtype="datetime64[ns]")
    assert ts_pre[-1] == np.datetime64(proxy), "前置段必须以代理时刻收尾"
    ts_post = np.array([np.datetime64(proxy) + np.timedelta64(i, "m") for i in range(1, 61)],
                       dtype="datetime64[ns]")   # 合成，仅用于验证截断
    ts = np.concatenate([ts_pre, ts_post])

    rng = np.random.default_rng(11)
    sr = rng.normal(0, 0.0005, len(ts)); sr[0] = 0
    close = 20.0 * np.exp(np.cumsum(sr))
    vol = np.full(len(ts), 1000.0)

    # 基准：每个 timestamp 一个互不相同的 ew；行顺序打乱，并插入 8 根诱饵时间戳
    ew_true = rng.normal(0, 0.0003, len(ts))
    bench = pd.DataFrame({"timestamp": pd.to_datetime(ts), "ew_return": ew_true})
    decoy_ts = pd.to_datetime([np.datetime64("2019-01-02T09:31") + np.timedelta64(i, "D")
                               for i in range(8)])
    decoy = pd.DataFrame({"timestamp": decoy_ts,
                          "ew_return": rng.normal(0, 0.01, len(decoy_ts))})
    bench = pd.concat([decoy, bench], ignore_index=True).sample(
        frac=1.0, random_state=5).reset_index(drop=True)
    print(f"[基准] rows={len(bench)}（含 {len(decoy)} 根诱饵 + 行顺序已打乱）")

    # ---------- 1. 建立 timestamp 索引（规则 1、3）----------
    bmap = bench.drop_duplicates("timestamp", keep="last").set_index("timestamp")["ew_return"]
    bmap = bmap.sort_index()
    assert isinstance(bmap.index, pd.DatetimeIndex), "基准索引必须是 DatetimeIndex"

    # ---------- 2. 真实数据入口过滤 ----------
    fts, fcl, fvo, diag = apply_universe_filter(ts, close, vol, listing, proxy)
    ok_entry = rec("P7a", "入口截断代理日后数据",
                   diag["n_dropped_after_proxy"] == 60 and pd.to_datetime(fts).max() <= proxy,
                   f"输入 {diag['n_input']} 根 -> 过滤后 {diag['n_after_filter']} 根；"
                   f"丢弃代理日后 {diag['n_dropped_after_proxy']} 根；"
                   f"is_official={diag['delisting_proxy_is_official']}")

    # ---------- 3. 基准收益按 timestamp reindex（规则 2、4）----------
    sidx = pd.DatetimeIndex(pd.to_datetime(fts))
    aligned = bmap.reindex(sidx).to_numpy(dtype=float)      # 整数索引 Series 不可能 reindex 出值
    n_finite = int(np.isfinite(aligned).sum())
    ok_map = rec("P7b", "基准收益按 timestamp 对齐（无零填充）",
                 n_finite == len(fts) and n_finite > 0,
                 f"reindex {len(fts)} 个 timestamp，命中 {n_finite}，NaN={len(fts)-n_finite}；"
                 f"对齐后的 ew 首/末={aligned[0]:.6e}/{aligned[-1]:.6e}")
    # 断言：不是「全 NaN 再填零」的旧路径
    assert n_finite > 0, "reindex 结果全 NaN —— 索引类型不匹配（旧 bug）"
    assert not np.allclose(aligned, 0.0), "ew 对齐后被整体抹零"

    # 乱序 + 诱饵不变性（证明是 label 映射而非位置映射）
    bmap2 = bench.sort_index().drop_duplicates("timestamp", keep="last").set_index(
        "timestamp")["ew_return"].sort_index()
    a2 = bmap2.reindex(sidx).to_numpy(dtype=float)
    ok_stable = rec("P7b2", "基准乱序+诱饵后映射逐位不变",
                    np.array_equal(np.nan_to_num(aligned, nan=-9e9),
                                   np.nan_to_num(a2, nan=-9e9)),
                    f"max|Δ|={np.abs(np.nan_to_num(aligned) - np.nan_to_num(a2)).max():.1e}")

    # ew 映射（键为 np.datetime64，与 forward_returns 契约一致；NaN 保持 NaN）
    ew = {np.datetime64(t): float(v) for t, v in zip(fts, aligned)}

    # ---------- 4. 信号不越过代理日 ----------
    sig = compute_signals_v2(fts, fcl, fvo, bench, beta_window=30, beta_min=15,
                             vol_window=15, vol_min=8)
    assert not sig.empty, "无信号产出"
    sig_ts = pd.to_datetime(sig["timestamp"])
    ok_sig = rec("P7c", "信号不越过代理日", bool((sig_ts <= proxy).all()),
                 f"信号 {len(sig)} 条, 最晚 {sig_ts.max()}")

    # ---------- 5. 标签不越过代理日 ----------
    beta_map = {int(np.datetime64(r.timestamp).astype("datetime64[m]").astype(np.int64)): float(r.beta)
                for r in sig.itertuples(index=False)}
    mod = (fts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    fwd = forward_returns(fts, fcl, fvo, mod, ew, beta=beta_map)
    lab_ts = pd.to_datetime(fwd["timestamp"])
    cols = [f"adj_fwd_{h}m" for h in HORIZONS]
    ok_lab = rec("P7d", "标签不越过代理日",
                 bool((lab_ts <= proxy).all()),
                 f"标签 {len(fwd)} 条, 最晚 {lab_ts.max()}")

    # ---------- 6. 退市边界标签语义（P1）----------
    # 对每个 h：末尾 h 根需要代理日之后的数据 -> 必须 NaN；再往前一根窗口完整落在代理日之内 -> 必须有效
    n = len(fts)
    bnd_detail, ok_bnd = [], True
    for h in HORIZONS:
        col = fwd[f"adj_fwd_{h}m"].to_numpy()
        tail_all_nan = bool(np.isnan(col[n - h:]).all())
        jj = n - h - 1
        in_side = bool(np.isfinite(col[jj])) if jj >= 1 else None
        if not tail_all_nan or in_side is not True:
            ok_bnd = False
        bnd_detail.append(
            f"{h}m: 末{h}根全NaN={tail_all_nan}, 第{n-h}根(窗口完整)={col[jj]:.8f}"
        )
    ok_bnd = rec("P7e", "边界标签：窗口内完整→有效，越界→NaN", ok_bnd, " | ".join(bnd_detail))
    last5 = fwd[cols[0]].to_numpy()

    # ---------- 7. 独立手工核对一个市场调整未来收益（P0-5）----------
    j = None
    tsm = fts.astype("datetime64[m]").astype(np.int64)
    for cand in range(n - 6, 0, -1):
        if tsm[cand] in beta_map and np.isfinite(last5[cand]):
            j = cand
            break
    assert j is not None, "找不到可手工核对的 5m 标签"
    k = j + 5
    mkt_vals = [float(bmap.loc[pd.Timestamp(fts[i])]) for i in range(j + 1, k + 1)]  # 独立查询
    beta_j = beta_map[tsm[j]]
    manual = float(np.log(fcl[k] / fcl[j]) - beta_j * np.sum(mkt_vals))
    func = float(last5[j])
    ok_manual = rec("P7f", "独立手工核对市场调整未来收益",
                    abs(manual - func) < 1e-12,
                    f"t={pd.Timestamp(fts[j])} beta_t={beta_j:.6f} "
                    f"手工={manual:.12f} 函数={func:.12f} "
                    f"mkt5={[round(v, 9) for v in mkt_vals]}")

    # ---------- 8. 零填充敏感性（证明本测试能抓到旧 bug）----------
    ew_zero = {np.datetime64(t): 0.0 for t in fts}
    fwd_zero = forward_returns(fts, fcl, fvo, mod, ew_zero, beta=beta_map)
    z = fwd_zero[cols[0]].to_numpy()
    both = np.isfinite(z) & np.isfinite(last5)
    max_d = float(np.abs(z[both] - last5[both]).max()) if both.any() else 0.0
    # 零填充抹掉的正是市场调整项：正确 - 零填充 = -beta_t * Σew
    ident_d = float(abs((last5[j] - z[j]) + beta_j * np.sum(mkt_vals)))
    ok_zero = rec("P7g", "零填充敏感性：把 ew 填 0 会改变标签",
                  max_d > 1e-6 and ident_d < 1e-12,
                  f"零填充后与正确标签最大差={max_d:.3e}；"
                  f"|(正确-零填充) + beta_t*Σew|={ident_d:.2e}（应≈0，即差项恰为市场调整项）")

    ok = all([ok_entry, ok_map, ok_stable, ok_sig, ok_lab, ok_bnd, ok_manual, ok_zero])
    p = ROOT / "output" / "preflight_delist_result_v22.csv"
    pd.DataFrame([{
        "symbol": row.symbol, "exchange": row.exchange,
        "listing": str(listing.date()), "delisting_proxy": str(proxy),
        "proxy_source": "last_timestamp", "is_official": False,
        "n_session_bars": len(ts_pre), "n_after_proxy_dropped": diag["n_dropped_after_proxy"],
        "n_signals": len(sig), "max_signal_ts": str(sig_ts.max()),
        "n_labels": len(fwd), "max_label_ts": str(lab_ts.max()),
        "ew_mapped_finite": n_finite, "ew_zero_fill_delta": max_d,
        "manual_check_t": str(pd.Timestamp(fts[j])), "manual": manual, "func": func,
        "manual_abs_diff": abs(manual - func),
        "passed": ok,
    }]).to_csv(p, index=False, encoding="utf-8-sig")
    pd.DataFrame(CHECKS).to_csv(ROOT / "output" / "preflight_delist_checks_v22.csv",
                                index=False, encoding="utf-8-sig")
    print(f"\nRESULT: {'PASS' if ok else 'FAIL'} -> {p}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
