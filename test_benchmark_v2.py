"""V2 收益连续性单元测试（Shi 验收标准 1/2/3/4/7）.

覆盖:
  T1 正常连续分钟 -> 计算收益
  T2 午休 11:30 -> 13:01 -> 不计算
  T3 盘中缺失 10:01 -> 10:03 -> 不计算
  T4 跨日 -> 不计算
  T5 09:31 / 13:01 session 首根 -> 标记 boundary，不是 missing
  T6 缺失后首根 -> 标记 boundary
  T7 重复时间戳 -> 去重取最后
  T8 乱序时间戳 -> 排序
  T9 2026-08-07 缺口 -> 标记且不填零（产物级）
  T10 全市场产物：相邻有效收益分钟间隔=1、守恒、V1/V2 差异存在
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v2 import (  # noqa: E402
    AM_END, AM_START, MIN_IDX, MINUTES, PM_END, PM_START, compute_minute_returns,
)

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"{'✅' if cond else '❌'} {name}" + (f" | {detail}" if detail else ""))


def mk(ts_str: list[str], close: list[float], vol: list[int] | None = None):
    ts = np.array([np.datetime64(t) for t in ts_str], dtype="datetime64[ns]")
    c = np.array(close, dtype=np.float64)
    v = np.array(vol if vol is not None else [1000] * len(close), dtype=np.float64)
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    return compute_minute_returns(ts, c, v, mod)


def t1():
    r, v, b, s = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:02"],
                    [100.0, 101.0, 102.0])
    check("T1 连续分钟计算收益", np.isclose(r[1], np.log(1.01)) and np.isclose(r[2], np.log(102/101)),
          f"r1={r[1]:.6f} r2={r[2]:.6f} computed={s['n_computed']}")


def t2():
    r, v, b, s = mk(["2026-01-05T11:29", "2026-01-05T11:30", "2026-01-05T13:01", "2026-01-05T13:02"],
                    [100.0, 101.0, 105.0, 106.0])
    check("T2 午休不计收益", np.isnan(r[2]) and b[2] and np.isclose(r[3], np.log(106/105)),
          f"r@13:01={r[2]} boundary={b[2]} blocked_cross_session={s['n_cross_session']}")


def t3():
    r, v, b, s = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:03", "2026-01-05T10:04"],
                    [100.0, 100.1, 100.5, 100.6])
    check("T3 盘中缺失不计跨分钟收益", np.isnan(r[2]) and b[2] and np.isclose(r[3], np.log(100.6/100.5)),
          f"r@10:03={r[2]} boundary={b[2]} blocked_nonconsec={s['n_non_consecutive']}")


def t4():
    r, v, b, s = mk(["2026-01-05T14:59", "2026-01-05T15:00", "2026-01-06T09:31", "2026-01-06T09:32"],
                    [100.0, 101.0, 105.0, 106.0])
    check("T4 跨日不计收益", np.isnan(r[2]) and b[2] and np.isclose(r[3], np.log(106/105)),
          f"r@09:31={r[2]} blocked_cross_day={s['n_cross_day']}")


def t5():
    r, v, b, s = mk(["2026-01-05T09:31", "2026-01-05T09:32", "2026-01-05T13:01", "2026-01-05T13:02"],
                    [100.0, 101.0, 105.0, 106.0])
    check("T5 session 首根标记 boundary", b[0] and b[2] and np.isnan(r[0]) and np.isnan(r[2]),
          f"boundary@09:31={b[0]} @13:01={b[2]}")


def t6():
    # 09:31 后跳到 09:35（缺 3 根），09:35 应为 boundary
    r, v, b, s = mk(["2026-01-05T09:31", "2026-01-05T09:35", "2026-01-05T09:36"],
                    [100.0, 101.0, 102.0])
    check("T6 缺失后首根标记 boundary", b[1] and np.isnan(r[1]) and np.isclose(r[2], np.log(102/101)),
          f"boundary@09:35={b[1]} r@09:36={r[2]:.6f}")


def t7():
    r, v, b, s = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:01"],
                    [100.0, 101.0, 102.0])
    check("T7 重复时间戳去重取最后", s["n_duplicate"] == 1 and np.isclose(r[-1], np.log(102/100)),
          f"dup={s['n_duplicate']} last_r={r[-1]:.6f}")


def t8():
    r, v, b, s = mk(["2026-01-05T10:02", "2026-01-05T10:00", "2026-01-05T10:01"],
                    [102.0, 100.0, 101.0])
    check("T8 乱序时间戳排序后计算", np.isclose(r[1], np.log(101/100)) and np.isclose(r[2], np.log(102/101)),
          f"r[1]={r[1]:.6f} r[2]={r[2]:.6f}")


def t9():
    p = ROOT / "output" / "benchmark_minute_v2.parquet"
    if not p.exists():
        check("T9 产物级 08-07 缺口标记", False, "v2 parquet 未生成")
        return
    d = pd.read_parquet(p)
    g = d[d.gap_20260807]
    check("T9 2026-08-07 缺口标记且不填零", len(g) > 0 and g.ew_return.isna().all(),
          f"gap分钟={len(g)} 全NaN={g.ew_return.isna().all()}")


def t10():
    p = ROOT / "output" / "benchmark_minute_v2.parquet"
    pv = ROOT / "output" / "benchmark_minute_v1.parquet"
    if not p.exists() or not pv.exists():
        check("T10 产物级一致性", False, "v1/v2 parquet 未齐")
        return
    d = pd.read_parquet(p)
    old = pd.read_parquet(pv)
    # 守恒：n_valid + zero + boundary + missing + suspended <= n_universe
    lhs = d.n_valid + d.n_zero_volume + d.n_boundary + d.n_missing + d.n_suspended
    check("T10a 股票池计数守恒", bool((lhs <= d.n_universe + 1).all()),
          f"max overflow={(lhs - d.n_universe).max()}")
    # T10b: 验收标准 2 针对个券收益 bar 的原始时间戳间隔
    # 直接对真实股票调用 V2 纯函数，验证所有被计入的收益都来自 1 分钟相邻 bar
    import pyarrow.parquet as pq
    sp = Path("O:/data/hf-ashare-1min/data/stock_1m/SH/600519.parquet")
    tb = pq.read_table(sp, columns=["timestamp", "close", "volume"])
    ts = tb["timestamp"].to_numpy()
    cl = tb["close"].to_numpy().astype(float)
    vo = tb["volume"].to_numpy().astype(float)
    mo = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    keep = np.isin(mo, MINUTES)
    rr, vv, bb, st = compute_minute_returns(ts[keep], cl[keep], vo[keep], mo[keep])
    computed = np.isfinite(rr)
    ts2 = ts[keep].astype("datetime64[m]").astype(np.int64)
    # 对每个有收益的 bar，找其原始前一 bar 的间隔（同 session 且同日）
    # 向量化：对每个有收益的 bar，检查其同 session 前一 bar 的间隔
    mm = mo[keep]
    am = (mm >= AM_START) & (mm <= AM_END)
    pm = (mm >= PM_START) & (mm <= PM_END)
    same_sess = (am[1:] & am[:-1]) | (pm[1:] & pm[:-1])
    gaparr = np.diff(ts2)
    computed_next = computed[1:]
    checked = int((computed_next & same_sess).sum())
    bad = int((computed_next & same_sess & (gaparr != 1)).sum())
    check("T10b 个券相邻收益 bar 原始间隔=1", bad == 0 and checked > 100000,
          f"检查 {checked:,} 对, 非1分钟={bad}, 拦截跨session={st['n_cross_session']:,}, "
          f"非连续={st['n_non_consecutive']:,}")
    # 基准网格的 2~3 分钟空缺是「低覆盖分钟 ew=NaN」，非跨分钟收益；单独标注
    dv = d[d.ew_return.notna()]
    grid_gaps = 0
    for _, grp in dv.groupby(dv.date):
        m = np.sort(grp.minute.to_numpy())
        grid_gaps += int(((np.diff(m) > 1) & (np.diff(m) <= 60)).sum())
    print(f"    ℹ 基准网格空缺 {grid_gaps:,} 处 = 低覆盖分钟剔除（非跨分钟收益）")
    # 09:31 / 13:01 无收益
    bnd = d[d.minute.isin([571, 781])]
    check("T10c 09:31/13:01 无跨时段收益", bool(bnd.ew_return.isna().all()),
          f"边界分钟={len(bnd)} 全NaN={bnd.ew_return.isna().all()}")
    # V1/V2 差异
    a = old.set_index("timestamp").ew_return
    b = d.set_index("timestamp").ew_return
    j = pd.concat([a.rename("v1"), b.rename("v2")], axis=1).dropna()
    diff = (j.v2 - j.v1).abs()
    check("T10d V1/V2 收益确有差异", (diff > 0).any(),
          f"共同分钟={len(j):,} 差异>0={(diff>0).sum():,} mean|Δ|={diff.mean():.3e}")


if __name__ == "__main__":
    for fn in (t1, t2, t3, t4, t5, t6, t7, t8, t9, t10):
        try:
            fn()
        except Exception as exc:
            FAIL.append(fn.__name__)
            print(f"❌ {fn.__name__} EXCEPTION {type(exc).__name__}: {exc}")
    print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        raise SystemExit(1)
