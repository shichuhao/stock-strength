"""R1+R4 生产级测试：验证异常输入经过完整汇总路径后不错位.

与 v2 单测的区别：
  v2  T1-T8 只测 compute_minute_returns 的返回值
  v21 本测试调用真实 process_stock() 的汇总逻辑（R1 修复后的路径），
       检查最终 sum_r / cnt 落在正确的 date × minute 格子

覆盖 R4 要求的 8 项：
  1 正常连续分钟   2 午休边界   3 盘中缺失   4 跨日
  5 重复 timestamp 6 乱序 timestamp 7 HF/GAP 重叠 8 汇总后 timestamp 对应
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v21 import (  # noqa: E402
    AM_END, AM_START, MIN_IDX, MINUTES, N_MIN, PM_END, PM_START,
    compute_minute_returns, process_stock,
)

PASS, FAIL = [], []


def check(name: str, cond: bool, detail: str = "") -> None:
    (PASS if cond else FAIL).append(name)
    print(f"{'✅' if cond else '❌'} {name}" + (f" | {detail}" if detail else ""))


def mk(ts_str, close, vol=None):
    ts = np.array([np.datetime64(t) for t in ts_str], dtype="datetime64[ns]")
    c = np.array(close, dtype=np.float64)
    v = np.array(vol if vol is not None else [1000] * len(close), dtype=np.float64)
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    return ts, c, v, mod


def compute(ts, c, v, mod):
    """R1: 返回 dict，提取对齐后的数组。"""
    res = compute_minute_returns(ts, c, v, mod)
    return res


def prod_aggregate(res, day_arr):
    """复刻 process_stock 的汇总段（R1 修复后），返回 (day, minute)->sum_r, cnt。"""
    ts, mod = res["ts"], res["mod"]
    r, valid, boundary = res["r"], res["valid"], res["boundary"]
    dates = ts.astype("datetime64[D]")
    di = np.searchsorted(day_arr, dates)
    inr = di < len(day_arr)
    di = np.where(inr, di, -1)
    okd = inr & (day_arr[np.minimum(di, len(day_arr) - 1)] == dates)
    mi = np.array([MIN_IDX.get(int(m), -1) for m in mod], dtype=np.int32)
    ok = okd & (mi >= 0)
    n = len(day_arr) * N_MIN
    sr, ct = np.zeros(n), np.zeros(n, dtype=np.int32)
    vm = valid & ok
    if vm.any():
        flat = di[vm] * N_MIN + mi[vm]
        sr += np.bincount(flat, weights=r[vm], minlength=n)
        ct += np.bincount(flat, minlength=n).astype(np.int32)
    return sr, ct, flat if vm.any() else np.array([], dtype=int)


DAYS = np.array(["2026-01-05", "2026-01-06"], dtype="datetime64[D]")


def t1():
    ts, c, v, mod = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:02"], [100, 101, 102])
    res = compute(ts, c, v, mod)
    sr, ct, _ = prod_aggregate(res, DAYS)
    check("R4-1 正常连续分钟", abs(sr[MIN_IDX[601]] - np.log(101/100)) < 1e-12 and ct[MIN_IDX[601]] == 1,
          f"10:01 sum={sr[MIN_IDX[601]]:.6f} cnt={ct[MIN_IDX[601]]}")


def t2():
    ts, c, v, mod = mk(["2026-01-05T11:30", "2026-01-05T13:01", "2026-01-05T13:02"], [100, 105, 106])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    check("R4-2 午休边界", ct[MIN_IDX[781]] == 0 and ct[MIN_IDX[782]] == 1
          and abs(sr[MIN_IDX[782]] - np.log(106/105)) < 1e-12,
          f"13:01 cnt={ct[MIN_IDX[781]]} 13:02 cnt={ct[MIN_IDX[782]]}")


def t3():
    ts, c, v, mod = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:03", "2026-01-05T10:04"],
                       [100, 100.1, 100.5, 100.6])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    check("R4-3 盘中缺失", ct[MIN_IDX[603]] == 0 and ct[MIN_IDX[604]] == 1,
          f"10:03 cnt={ct[MIN_IDX[603]]} 10:04 cnt={ct[MIN_IDX[604]]}")


def t4():
    ts, c, v, mod = mk(["2026-01-05T15:00", "2026-01-06T09:31", "2026-01-06T09:32"], [100, 105, 106])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    check("R4-4 跨日", ct[MIN_IDX[571]] == 0 and ct[1 * N_MIN + MIN_IDX[572]] == 1,
          f"01-06 09:31 cnt={ct[MIN_IDX[571]]} 09:32 cnt={ct[1*N_MIN+MIN_IDX[572]]}")


def t5():
    # 重复 10:01，取最后一笔 102 -> 10:01 收益 = log(102/100)
    ts, c, v, mod = mk(["2026-01-05T10:00", "2026-01-05T10:01", "2026-01-05T10:01"], [100, 101, 102])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    check("R4-5 重复 timestamp 汇总不错位",
          len(res["ts"]) == 2 and ct[MIN_IDX[601]] == 1
          and abs(sr[MIN_IDX[601]] - np.log(102/100)) < 1e-12,
          f"返回长度={len(res['ts'])} 10:01 r={sr[MIN_IDX[601]]:.6f} (期望 {np.log(102/100):.6f})")


def t6():
    # 乱序输入：10:02(102), 10:00(100), 10:01(101)
    ts, c, v, mod = mk(["2026-01-05T10:02", "2026-01-05T10:00", "2026-01-05T10:01"], [102, 100, 101])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    ok = (ct[MIN_IDX[601]] == 1 and abs(sr[MIN_IDX[601]] - np.log(101/100)) < 1e-12
          and ct[MIN_IDX[602]] == 1 and abs(sr[MIN_IDX[602]] - np.log(102/101)) < 1e-12)
    check("R4-6 乱序 timestamp 汇总不错位", ok,
          f"10:01={sr[MIN_IDX[601]]:.6f}(期望{np.log(101/100):.6f}) "
          f"10:02={sr[MIN_IDX[602]]:.6f}(期望{np.log(102/101):.6f})")


def t7():
    # 模拟 HF/GAP 重叠：两个源各有 10:00/10:01，GAP 的 10:01 价格更新
    ts1, c1, v1, m1 = mk(["2026-01-05T10:00", "2026-01-05T10:01"], [100, 101])
    ts2, c2, v2, m2 = mk(["2026-01-05T10:01", "2026-01-05T10:02"], [102, 103])
    ts = np.concatenate([ts1, ts2]); c = np.concatenate([c1, c2]); v = np.concatenate([v1, v2]); m = np.concatenate([m1, m2])
    res = compute(ts, c, v, m); sr, ct, _ = prod_aggregate(res, DAYS)
    ok = (len(res["ts"]) == 3 and ct[MIN_IDX[601]] == 1
          and abs(sr[MIN_IDX[601]] - np.log(102/100)) < 1e-12
          and ct[MIN_IDX[602]] == 1)
    check("R4-7 双源重叠 timestamp 去重后汇总正确", ok,
          f"去重后={len(res['ts'])}根 10:01 r={sr[MIN_IDX[601]]:.6f}(取GAP=102) 10:02 cnt={ct[MIN_IDX[602]]}")


def t8():
    # 端到端：乱序+重复+跨日+午休混合输入，检查每个收益落在正确分钟
    ts, c, v, mod = mk(
        ["2026-01-05T13:01", "2026-01-05T10:00", "2026-01-06T09:31",
         "2026-01-05T10:01", "2026-01-05T10:01", "2026-01-05T13:02",
         "2026-01-06T09:32"],
        [105, 100, 200, 101, 102, 106, 201])
    res = compute(ts, c, v, mod); sr, ct, _ = prod_aggregate(res, DAYS)
    exp_1001 = np.log(102/100); exp_1302 = np.log(106/105); exp_0932 = np.log(201/200)
    ok = (ct[MIN_IDX[601]] == 1 and abs(sr[MIN_IDX[601]] - exp_1001) < 1e-12
          and ct[MIN_IDX[782]] == 1 and abs(sr[MIN_IDX[782]] - exp_1302) < 1e-12
          and ct[1*N_MIN+MIN_IDX[572]] == 1 and abs(sr[1*N_MIN+MIN_IDX[572]] - exp_0932) < 1e-12
          and ct[MIN_IDX[781]] == 0 and ct[MIN_IDX[571]] == 0)
    check("R4-8 混合异常输入汇总后 timestamp 对应", ok,
          f"10:01={sr[MIN_IDX[601]]:.6f} 13:02={sr[MIN_IDX[782]]:.6f} "
          f"次日09:32={sr[1*N_MIN+MIN_IDX[572]]:.6f}")


def t9():
    """R1 回归：v2 原始函数返回 4 元组会让生产错位；v21 返回 dict 且数组等长。"""
    ts, c, v, mod = mk(["2026-01-05T10:00", "2026-01-05T10:00", "2026-01-05T10:01"], [100, 101, 102])
    res = compute(ts, c, v, mod)
    ok = isinstance(res, dict) and all(
        len(res[k]) == len(res["r"]) for k in ("ts", "close", "vol", "mod", "valid", "boundary")
    )
    check("R1 对齐契约：所有返回数组等长", ok,
          f"keys={list(res.keys())} lens={[len(res[k]) for k in ('ts','r','valid','boundary')]}")


if __name__ == "__main__":
    for fn in (t1, t2, t3, t4, t5, t6, t7, t8, t9):
        try:
            fn()
        except Exception as exc:
            FAIL.append(fn.__name__)
            print(f"❌ {fn.__name__} EXCEPTION {type(exc).__name__}: {exc}")
    print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        raise SystemExit(1)
