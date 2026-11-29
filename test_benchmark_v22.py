"""V2.2 生产级测试：T10-T14（Shi 指定）.

关键区别：T13/T14 真正调用 benchmark_builder_v22.process_stock()，
通过 sources 依赖注入让生产函数读取临时测试 parquet，不再复制汇总代码。
"""
from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import (  # noqa: E402
    MIN_IDX, MINUTES, N_MIN, compute_minute_returns, process_stock,
)

PASS, FAIL = [], []


def check(name, cond, detail=""):
    (PASS if cond else FAIL).append(name)
    print(f"{'✅' if cond else '❌'} {name}" + (f" | {detail}" if detail else ""))


def mk(ts_str, close, vol=None):
    ts = np.array([np.datetime64(t) for t in ts_str], dtype="datetime64[ns]")
    c = np.array(close, dtype=np.float64)
    v = np.array(vol if vol is not None else [1000] * len(close), dtype=np.float64)
    mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
    return ts, c, v, mod


def call(ts, c, v, mod):
    return compute_minute_returns(ts, c, v, mod)


# ---------- T10-T12: 纯函数异常输入 ----------
def t10():
    """乱序且重复不相邻: 10:02, 10:01(101), 10:00, 10:01(103)"""
    ts, c, v, mod = mk(
        ["2026-01-05T10:02", "2026-01-05T10:01", "2026-01-05T10:00", "2026-01-05T10:01"],
        [102, 101, 100, 103])
    r = call(ts, c, v, mod)
    tss = [str(x)[11:16] for x in r["ts"]]
    ok = (tss == ["10:00", "10:01", "10:02"] and r["close"].tolist() == [100.0, 103.0, 102.0]
          and r["stats"]["n_duplicate"] == 1
          and bool(np.all(np.diff(r["ts"].astype("datetime64[m]").astype(np.int64)) > 0)))
    check("T10 乱序+非相邻重复 -> 排序去重保留最后一笔", ok,
          f"ts={tss} close={r['close'].tolist()} dup={r['stats']['n_duplicate']} 严格递增={ok}")


def t11():
    ts, c, v, mod = mk(["2026-01-05T10:00", "2026-01-05T10:01"] * 1 +
                       ["2026-01-05T10:01", "2026-01-05T10:01"],
                       [100, 101, 102, 103])
    r = call(ts, c, v, mod)
    tss = [str(x)[11:16] for x in r["ts"]]
    ok = tss == ["10:00", "10:01"] and r["close"].tolist() == [100.0, 103.0] and r["stats"]["n_duplicate"] == 2
    check("T11 同一时间戳连续三次 -> 只留最后一笔", ok,
          f"ts={tss} close={r['close'].tolist()} dup={r['stats']['n_duplicate']}")


def t12():
    """重复带不同成交量：时间/价格/成交量必须同源"""
    ts, c, v, mod = mk(["2026-01-05T10:01", "2026-01-05T10:00", "2026-01-05T10:01"],
                       [101, 100, 103], [111, 222, 333])
    r = call(ts, c, v, mod)
    ok = (r["close"].tolist() == [100.0, 103.0]
          and r["vol"].tolist() == [222.0, 333.0]
          and abs(r["r"][1] - np.log(103/100)) < 1e-12)
    check("T12 重复记录三数组同源", ok,
          f"close={r['close'].tolist()} vol={r['vol'].tolist()} r={r['r'][1]:.6f}")


# ---------- T13/T14: 真正调用 process_stock ----------
def write_parquet(path: Path, ts_str, close, vol):
    ts = np.array([np.datetime64(t) for t in ts_str], dtype="datetime64[ns]")
    df = pd.DataFrame({"timestamp": ts, "close": np.array(close, float),
                       "volume": np.array(vol, float)})
    df.to_parquet(path, index=False, engine="pyarrow")


def make_buffers():
    days = np.array(["2026-01-05"], dtype="datetime64[D]")
    n = len(days) * N_MIN
    return days, np.zeros(n), np.zeros(n, np.int32), np.zeros(n, np.int32), np.zeros(n, np.int32)


def t13():
    """真实 process_stock()：乱序+非相邻重复，验证最终 date×minute 汇总"""
    days, sr, ct, cz, cb = make_buffers()
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "test.parquet"
        write_parquet(p,
            ["2026-01-05T10:02", "2026-01-05T10:01", "2026-01-05T10:00", "2026-01-05T10:01"],
            [102, 101, 100, 103], [10, 20, 30, 40])
        vv, zz, bb, diag = process_stock("TEST", "SH", {}, days, sr, ct, cz, cb, sources=[p])
    ok = (ct[MIN_IDX[601]] == 1 and abs(sr[MIN_IDX[601]] - np.log(103/100)) < 1e-12
          and ct[MIN_IDX[602]] == 1 and abs(sr[MIN_IDX[602]] - np.log(102/103)) < 1e-12
          and diag["n_duplicate"] == 1 and vv == 2)
    check("T13 真实 process_stock() 汇总落位正确", ok,
          f"10:01 r={sr[MIN_IDX[601]]:.6f}(期望{np.log(103/100):.6f}) "
          f"10:02 r={sr[MIN_IDX[602]]:.6f} dup={diag['n_duplicate']} valid={vv}")


def t14():
    """真实 process_stock()：两源各有权重不同的重叠 timestamp，应合并去重只计一次"""
    days, sr, ct, cz, cb = make_buffers()
    with tempfile.TemporaryDirectory() as td:
        p1 = Path(td) / "hf.parquet"
        p2 = Path(td) / "gap.parquet"
        write_parquet(p1, ["2026-01-05T10:00", "2026-01-05T10:01"], [100, 101], [1, 2])
        write_parquet(p2, ["2026-01-05T10:01", "2026-01-05T10:02"], [102, 103], [3, 4])
        vv, zz, bb, diag = process_stock("TEST", "SH", {}, days, sr, ct, cz, cb, sources=[p1, p2])
    ok = (diag["n_source_rows"] == 4 and diag["n_dedup_rows"] == 3
          and diag["n_duplicate"] == 1
          and ct[MIN_IDX[601]] == 1 and abs(sr[MIN_IDX[601]] - np.log(102/100)) < 1e-12
          and ct[MIN_IDX[602]] == 1 and vv == 2)
    check("T14 真实 process_stock() 双源合并去重不重复计入", ok,
          f"源行={diag['n_source_rows']} 去重后={diag['n_dedup_rows']} "
          f"10:01 r={sr[MIN_IDX[601]]:.6f}(GAP=102) cnt={ct[MIN_IDX[601]]}")


if __name__ == "__main__":
    for fn in (t10, t11, t12, t13, t14):
        try:
            fn()
        except Exception as exc:
            FAIL.append(fn.__name__)
            print(f"❌ {fn.__name__} EXCEPTION {type(exc).__name__}: {exc}")
    print(f"\nRESULT: {len(PASS)} passed, {len(FAIL)} failed")
    if FAIL:
        print("FAILED:", FAIL)
        raise SystemExit(1)
