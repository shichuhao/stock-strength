"""第三阶段全量回测执行器 V2.8（分块流式 + 断点续跑 + 状态快照）.

V2.8 修复清单（对应 2026-11-29 第七轮审查意见）
------------------------------------------------
P0-1 状态回滚：每块写独立快照 `state/after_block_XXXXX.npz`，checkpoint 记录快照名；
     resume 只从**最后连续完成块**的快照恢复；不连续状态默认从第一个缺口起重算后续块
     （逐条日志），`--strict-contiguity` 则直接拒绝。状态/块文件一律 tmp + os.replace 原子替换。
P0-2 预热自适应：读取失败/样本过少不再直接 return，而是继续试更长窗口；
     档位为 pad×1 / ×3 / ×8 / **全历史**；末档仍不足时区分「上市历史本就不足」（合法冷启动，
     记录 warm_full=True）与「预热截断造成」（返回 ERR，拒绝该股）。verify 用完整日历构造四档，
     强制含薄股，逐股逐档输出有效分钟数与偏差。
P0-3 内存：分块计算秩相关与分组均值（不再一次性构造约 1.7 GB 的 float64 中间矩阵）；
     `estimate_peak_bytes()` 按实际分配顺序估算峰值；psutil 读取失败**拒绝运行**；
     运行期采样进程树峰值 RSS 并写入 checkpoint；`--stage memtest` 做默认规模真实测压。
P0-4 完整性：manifest 带运行指纹（含股票池/基准/引擎/标签文件哈希）；resume 必须指纹匹配；
     finalize 前强制校验块数、连续性、三类文件可读、日期无缺无重、无旧运行残留；
     `--max-blocks` 截断时不得 finalize；非 resume 且目录已有结果时拒绝启动（除非 --fresh）。

P1：`turnover_Strength` 更名 `bucket_migration_rate`（分组迁移率，不是组合换手率）；
     beta 直方图补 underflow/overflow，年度 n/均值/极端占比改用精确累加器；
     worker 异常分类计数 + 自动异常率门禁（>0.5% 终止该块）。

不修改 `signal_engine_v2.compute_signals_v2()`（已验收），也不优化其 groupby.transform(lambda)。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import threading
import time
import traceback
import uuid
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow.parquet as pq

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from benchmark_builder_v22 import MINUTES, compute_minute_returns          # noqa: E402
from signal_engine_v2 import (compute_signals_v2, BETA_WINDOW, VOL_WINDOW)  # noqa: E402
from label_engine import forward_returns_fast, HORIZONS                    # noqa: E402
from data_entry import apply_universe_filter                               # noqa: E402

HF = Path("O:/data/hf-ashare-1min/data/stock_1m")
GAP = Path("O:/data/hf-ashare-1min-gap")
META = Path("O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv")
BENCH = ROOT / "output" / "benchmark_minute_v2.parquet"

RUNNER_VERSION = "2.8"
N_MIN = 240
SCORES = ("Strength", "CAR", "strength_5m", "strength_30m", "strength_60m")
BETA_BINS, BETA_LO, BETA_HI = 1200, -6.0, 6.0
UNGUARDED_DAYS = 60
MIN_XS_STOCKS = 100
N_GROUPS = 5
ERR_RATE_MAX = 0.005          # worker 异常率门禁
RANK_CHUNK = 256              # 相关系数/分组均值的分块行数
WARM_TIERS = (1, 3, 8, 0)     # pad 倍数；0 = 全历史
TOL_BY_FIELD = {"beta": 1e-12, "eps": 1e-12, "sigma": 1e-12,
                "Z": 1e-9, "Strength": 1e-9, "CAR": 1e-9}
# 实测常数（memtest / 冒烟日志），用于内存预算
WORKER_RSS_EST = 220e6     # 实测：4 worker 树峰值 1.07 GB、6 worker 1.48 GB，扣主进程后 ≈205 MB/个
BASE_OVERHEAD = 300e6
# 余量与门槛：**只在 mem_budget() 一处定义**，memtest 与正式护栏共用，禁止各写一套
RESERVE_MAX, RESERVE_MIN, RESERVE_FRAC = 600e6, 150e6, 0.45
MEM_AVAIL_RATIO = 0.92
DATA_MANIFEST = ROOT / "output" / "source_data_manifest.json"
STALL_TIMEOUT = int(os.environ.get("BT_STALL_TIMEOUT", "180"))   # 有界等待；测试可缩短
WORKER_RSS_MAX_AGE_S = 7 * 86400      # worker RSS 实测值有效期
WORKER_RSS_FLOOR = 100e6              # 低于此值视为无效测量

_MIN_IDX = np.full(24 * 60 + 1, -1, dtype=np.int32)
for _i, _m in enumerate(MINUTES):
    _MIN_IDX[_m] = _i

_BENCH_DF: pd.DataFrame | None = None
RUNNER_SHA = [""]          # 本次进程实际执行的 runner 哈希，写进日志与产物
_G: dict = {}

NODATA, ERR = "NODATA", "ERR"


# ------------------------------------------------------------------ 原子写
def _atomic_parquet(df: pd.DataFrame, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    df.to_parquet(tmp, index=False)
    os.replace(tmp, path)


def _atomic_npz(path: Path, **arrays) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    # np.savez 会给不带 .npz 后缀的路径自动补后缀，临时名必须以 .npz 结尾
    tmp = path.with_name(f"{path.stem}.tmp{os.getpid()}.npz")
    np.savez_compressed(tmp, **arrays)
    os.replace(tmp, path)


def _atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".tmp{os.getpid()}")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def _append_jsonl(path: Path, obj: dict) -> None:
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(obj, ensure_ascii=False) + "\n")
        f.flush()
        os.fsync(f.fileno())


def _dep_versions() -> dict:
    import numpy, pandas, pyarrow, scipy, sys
    return {"python": f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}",
            "numpy": numpy.__version__, "pandas": pandas.__version__,
            "pyarrow": pyarrow.__version__, "scipy": scipy.__version__}


def build_source_manifest(log=None, accept_change: bool = False,
                          init_baseline: bool = False, strict: bool = False) -> dict:
    """原始分钟数据集的不可变清单：逐文件 (相对路径, 字节数, mtime_ns) 再取哈希。

    不对 GB 级数据算内容哈希（每次几十分钟），而是对"文件清单"取哈希 ——
    任何增删、改名、大小或时间戳变化都会改变清单，从而改变指纹。
    每次启动重建（约 1-3 秒），确保能识别数据被替换。
    """
    t0 = time.time()
    rows = []
    for tag, base in (("HF", HF), ("GAP", GAP)):
        if not base.exists():
            # 源数据根目录不存在是致命问题，不能记一条 <missing> 还"成功"生成清单
            raise RuntimeError(f"源数据目录不存在：{base}")
        for path in sorted(base.rglob("*.parquet")):
            st = path.stat()
            rows.append((tag, str(path.relative_to(base)).replace("\\", "/"),
                         int(st.st_size), int(st.st_mtime_ns)))
    h = hashlib.sha256()
    for r in rows:
        h.update(("%s|%s|%d|%d\n" % r).encode())
    man = {"n_files": len(rows),
           "n_hf": sum(1 for r in rows if r[0] == "HF"),
           "n_gap": sum(1 for r in rows if r[0] == "GAP"),
           "total_bytes": int(sum(max(r[2], 0) for r in rows)),
           "sha": h.hexdigest()[:16],
           "built_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "roots": {"HF": str(HF), "GAP": str(GAP)}}
    # ---- 与已审计基线比对：文件数变少、或 sha 变化，都必须显式确认 ----
    prev = None
    if DATA_MANIFEST.exists():
        try:
            prev = json.loads(DATA_MANIFEST.read_text(encoding="utf-8"))
            if not isinstance(prev, dict) or "sha" not in prev or "n_files" not in prev:
                raise ValueError("缺少 sha / n_files 字段")
        except Exception as e:
            # 基线损坏不能退化成"首次建立"，否则本该拒绝的变成重新授权
            raise RuntimeError(
                f"已审计的数据基线 {DATA_MANIFEST.name} 无法解析（{e}）。\n"
                f"这属于基线损坏，不是首次运行：请人工核对数据后删除该文件，"
                f"再用 --init-data-baseline 重建（--accept-data-change 不能替代此步骤）")
    elif strict and not init_baseline:
        raise RuntimeError(
            f"缺已审计的数据基线 {DATA_MANIFEST.name}，正式运行拒绝启动。\n"
            f"确认源数据无误后加 --init-data-baseline 建立基线")
    if prev:
        same_sha = prev.get("sha") == man["sha"]
        if not same_sha:
            detail = (f"文件数 {prev.get('n_files')}→{man['n_files']}"
                      f"（HF {prev.get('n_hf')}→{man['n_hf']} / GAP {prev.get('n_gap')}→{man['n_gap']}），"
                      f"sha {prev.get('sha')}→{man['sha']}")
            if not accept_change:
                raise RuntimeError(
                    f"原始分钟数据与已审计清单不一致：{detail}\n"
                    f"若确认这是预期的数据更新，请加 --accept-data-change 重跑"
                    f"（旧 checkpoint 会因 source_manifest_sha 变化而无法续跑）")
            if log:
                log(f"  ⚠ 数据清单变化（已用 --accept-data-change 确认）：{detail}")

    # 完整清单落盘（10,664 行，约 1.5 MB）。写失败必须抛出，不能静默
    _atomic_text(DATA_MANIFEST, json.dumps({**man, "files": rows}, ensure_ascii=False))
    if log:
        log(f"  数据清单：{man['n_files']} 个文件（HF {man['n_hf']} / GAP {man['n_gap']}），"
            f"{man['total_bytes']/1e9:.2f} GB，sha={man['sha']}，"
            f"完整清单已写入 {DATA_MANIFEST.name}，耗时 {time.time()-t0:.1f}s")
    return man


def _sha16(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()[:16]


# ------------------------------------------------------------------ 元数据
def load_universe() -> pd.DataFrame:
    cov = pd.read_csv(META, dtype={"symbol": str},
                      usecols=["symbol", "exchange", "listing_date",
                               "universe_status", "last_timestamp", "records"])
    cov = cov[cov.exchange.isin(["SH", "SZ"])].copy()
    cov["listing_date"] = pd.to_datetime(cov.listing_date, errors="coerce")
    last = pd.to_datetime(cov.last_timestamp, errors="coerce")
    cov["delisting_proxy"] = last.where(cov.universe_status == "D")
    cov = cov.sort_values(["symbol", "exchange"]).reset_index(drop=True)
    cov["sidx"] = np.arange(len(cov), dtype=np.int32)
    return cov


def universe_digest(cov: pd.DataFrame) -> str:
    h = hashlib.sha256()
    for r in cov.itertuples(index=False):
        h.update(f"{r.symbol}|{r.exchange}|{r.listing_date}|{r.delisting_proxy}\n".encode())
    return h.hexdigest()[:16]


def load_calendar() -> np.ndarray:
    b = pd.read_parquet(BENCH, columns=["date"])
    return np.sort(b["date"].unique()).astype("datetime64[D]")


def load_benchmark() -> tuple[np.ndarray, np.ndarray]:
    b = pd.read_parquet(BENCH, columns=["timestamp", "ew_return"])
    b = b.drop_duplicates("timestamp", keep="last").sort_values("timestamp")
    return (b["timestamp"].to_numpy(dtype="datetime64[ns]"),
            b["ew_return"].to_numpy(dtype=np.float64))


def fp_digest(fp: dict) -> str:
    return hashlib.sha256(json.dumps(fp, sort_keys=True, ensure_ascii=False)
                          .encode()).hexdigest()[:16]


def snapshot_meta(run_id: str, block: int, n_stocks: int, digest: str) -> str:
    return json.dumps({"run_id": run_id, "block": int(block), "n_stocks": int(n_stocks),
                       "fp_digest": digest, "runner_version": RUNNER_VERSION,
                       "written_at": time.strftime("%Y-%m-%d %H:%M:%S")},
                      ensure_ascii=False, sort_keys=True)


def load_snapshot(path: Path, run_id: str, block: int, n_stocks: int,
                  digest: str) -> np.ndarray:
    """恢复分组快照，并校验它确实属于本次运行。

    仅"文件存在"不够：快照可能来自别的 run_id、别的指纹、或股票数不同的运行。
    """
    with np.load(path) as z:
        if "meta" not in z.files:
            raise RuntimeError(f"{path.name} 缺 meta（V2.3 及更早的快照不可复用）：请 --fresh")
        meta = json.loads(str(z["meta"][0]))
        b = z["b"].copy()
    want = {"run_id": run_id, "block": int(block), "n_stocks": int(n_stocks),
            "fp_digest": digest}
    bad = {k: (meta.get(k), v) for k, v in want.items() if meta.get(k) != v}
    if bad:
        raise RuntimeError(f"{path.name} 与当前运行不匹配：{bad}；请 --fresh 或换输出目录")
    if b.shape != (n_stocks,):
        raise RuntimeError(f"{path.name} 分组长度 {b.shape} != 股票数 {n_stocks}")
    return b


def build_fingerprint(args, universe: pd.DataFrame, n_days: int, src_sha: str) -> dict:
    return {
        "runner_version": RUNNER_VERSION,
        "start": args.start, "end": args.end, "n_trading_days": int(n_days),
        "block_days": args.block_days, "pad_days": args.pad_days,
        "ic_step_min": args.ic_step_min, "n_stocks": int(len(universe)),
        "universe_sha": universe_digest(universe),
        "benchmark_sha": _sha16(BENCH),
        "engine_sha": _sha16(ROOT / "signal_engine_v2.py"),
        "label_sha": _sha16(ROOT / "label_engine.py"),
        "runner_sha": _sha16(Path(__file__).resolve()),
        "data_entry_sha": _sha16(ROOT / "data_entry.py"),
        "source_manifest_sha": src_sha,
        "deps": _dep_versions(),
        "min_xs_stocks": MIN_XS_STOCKS, "n_groups": N_GROUPS,
        "scores": list(SCORES), "horizons": list(HORIZONS),
    }


# -------------------------------------------------------------------- worker
def _init_worker(bench_ts: np.ndarray, bench_ew: np.ndarray, step: int) -> None:
    _G["bts"] = bench_ts
    _G["bew"] = bench_ew
    _G["step"] = int(step)


def _bench_df() -> pd.DataFrame:
    global _BENCH_DF
    if _BENCH_DF is None:
        _BENCH_DF = pd.DataFrame({"timestamp": pd.to_datetime(_G["bts"]),
                                  "ew_return": _G["bew"]})
    return _BENCH_DF


def _align_bench(ts: np.ndarray) -> np.ndarray:
    bts, bew = _G["bts"], _G["bew"]
    pos = np.searchsorted(bts, ts)
    out = np.full(len(ts), np.nan)
    ok = pos < len(bts)
    ok[ok] = bts[pos[ok]] == ts[ok]
    out[ok] = bew[pos[ok]]
    return out


@dataclass
class StockResult:
    sidx: int
    symbol: str
    grow: np.ndarray
    cols: dict
    beta_n: int
    beta_sum: float
    beta_sumsq: float
    beta_min: float
    beta_max: float
    beta_n_neg: int
    beta_n_gt2: int
    beta_n_gt3: int
    beta_p05: float
    beta_p50: float
    beta_p95: float
    hist: dict
    year_stats: dict
    n_bars: int
    n_pre_used: int = 0
    warm_tier: int = 0
    warm_full: bool = False


def _read_sources(symbol: str, exchange: str, lo, hi):
    lo = np.datetime64(lo).astype("datetime64[us]")
    hi = np.datetime64(hi).astype("datetime64[us]")
    parts = ([], [], [])
    for p in (HF / exchange / f"{symbol}.parquet", GAP / exchange / f"{symbol}.parquet"):
        if not p.exists():
            continue
        t = pq.read_table(p, columns=["timestamp", "close", "volume"],
                          filters=[("timestamp", ">=", lo), ("timestamp", "<=", hi)])
        if t.num_rows:
            parts[0].append(t["timestamp"].to_numpy().astype("datetime64[ns]"))
            parts[1].append(t["close"].to_numpy().astype(np.float64))
            parts[2].append(t["volume"].to_numpy().astype(np.float64))
        del t
    if not parts[0]:
        return None
    return (np.concatenate(parts[0]), np.concatenate(parts[1]), np.concatenate(parts[2]))


def _prepared_bars(symbol: str, exchange: str, win_los, win_hi, blk_lo,
                   listing_ns, proxy_ns, trace: list | None = None):
    """读取 -> 过滤 -> 连续性收益；预热不足时逐档向更早窗口退。

    返回 (res, ts2, cl2, vo2, info) 或 None（完全无数据）。
    info: {"n_pre","tier","warm_full","ok"}
      ok=False 仅当末档（全历史）仍不足 need_pre 且 warm_full=True（上市历史本就不足，
      属冻结模型的冷启动情形）。若末档仍不足但未覆盖全历史，是不可能的（末档即全历史）。
    """
    listing = pd.Timestamp(listing_ns) if listing_ns is not None else pd.Timestamp("1990-01-01")
    proxy = pd.Timestamp(proxy_ns) if proxy_ns is not None else None
    need_pre = BETA_WINDOW + VOL_WINDOW + 2
    last = None
    for tier, lo_try in enumerate(win_los):
        got = _read_sources(symbol, exchange, lo_try, win_hi)
        if got is None:
            if trace is not None:
                trace.append((tier, 0))
            continue                       # V2.3: 不再直接 return
        ts, cl, vo = got
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        keep = _MIN_IDX[np.clip(mod, 0, 24 * 60)] >= 0
        ts, cl, vo = ts[keep], cl[keep], vo[keep]
        if ts.size < 300:
            if trace is not None:
                trace.append((tier, 0))
            continue                       # V2.3: 样本太少继续试更长窗口
        ts, cl, vo, _diag = apply_universe_filter(ts, cl, vo, listing, proxy)
        if ts.size < 300:
            if trace is not None:
                trace.append((tier, 0))
            continue
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        res = compute_minute_returns(ts, cl, vo, mod)
        n_pre = int(np.isfinite(res["r"][res["ts"] < blk_lo]).sum())
        if trace is not None:
            trace.append((tier, n_pre))
        last = (res, res["ts"], res["close"], res["vol"], tier, n_pre)
        if n_pre >= need_pre:
            return (*last[:4], {"n_pre": n_pre, "tier": tier,
                                "warm_full": tier == len(win_los) - 1, "ok": True})
    if last is None:
        return None
    res, ts2, cl2, vo2, tier, n_pre = last
    warm_full = tier == len(win_los) - 1
    # 末档=全历史仍不足：该股上市以来有效分钟本就不足 2522，属合法冷启动
    return (*last[:4], {"n_pre": n_pre, "tier": tier, "warm_full": warm_full,
                        "ok": bool(warm_full)})


def _process_stock(job: tuple):
    (sidx, symbol, exchange, listing_ns, proxy_ns,
     win_los, win_hi, blk_lo, blk_hi, block_days_ns, nslot) = job
    # ---- 仅测试用故障注入（生产环境这两个环境变量为空，不产生任何影响）----
    if os.environ.get("BT_TEST_HANG") == symbol:
        while True:
            time.sleep(3600)
    if os.environ.get("BT_TEST_OSEXIT") == symbol:
        os._exit(7)
    try:
        out = _prepared_bars(symbol, exchange, win_los, win_hi, blk_lo,
                             listing_ns, proxy_ns)
        if out is None:
            return (NODATA, sidx, symbol, "no_bars")
        res, ts2, cl2, vo2, info = out
        if not info["ok"]:
            return (ERR, sidx, symbol, f"warmup_short(n_pre={info['n_pre']})")

        sig = compute_signals_v2(ts2, cl2, vo2, _bench_df())
        if sig.empty:
            return (NODATA, sidx, symbol, "signals_empty")

        ts_idx = pd.DatetimeIndex(pd.to_datetime(ts2))
        s = sig.set_index("timestamp")
        beta_arr = pd.Series(np.nan, index=ts_idx)
        beta_arr.loc[s.index] = s["beta"].to_numpy()
        beta_arr = beta_arr.to_numpy(dtype=np.float64)   # 无信号时点保持 NaN，不 ffill

        lab = forward_returns_fast(ts2, cl2, vo2, res["mod"], _align_bench(ts2), beta_arr)

        step = _G["step"]
        t64 = ts2.astype("datetime64[ns]")
        in_blk = (t64 >= blk_lo) & (t64 <= blk_hi)
        miv = _MIN_IDX[np.clip((t64.astype("datetime64[m]").astype(np.int64) % (24 * 60)),
                               0, 24 * 60)]
        slot = miv // step
        date_i = t64.astype("datetime64[D]").astype("int64")
        bd = block_days_ns.astype("int64")
        day_pos = np.searchsorted(bd, date_i)
        ok_day = day_pos < len(bd)
        ok_day[ok_day] = bd[day_pos[ok_day]] == date_i[ok_day]
        samp = in_blk & ok_day & (miv >= 0) & (miv % step == 0)
        if not samp.any():
            return (NODATA, sidx, symbol, "no_sampled_bar_in_block")

        sel = np.nonzero(samp)[0]
        grow = (day_pos[sel] * nslot + slot[sel]).astype(np.int32)
        sel_idx = ts_idx[sel]

        cols = {name: s[name].reindex(sel_idx).to_numpy(np.float32) for name in SCORES}
        lab_idx = lab.set_index("timestamp")
        for h in HORIZONS:
            cols[f"adj_fwd_{h}m"] = lab_idx[f"adj_fwd_{h}m"].reindex(sel_idx).to_numpy(np.float32)

        b_all = beta_arr[sel]
        fin = np.isfinite(b_all)
        bv = b_all[fin]
        if bv.size == 0:
            # 块内有 bar 但没有一个有效分钟（整段停牌/零成交）—— 属正常无数据，不是异常
            return (NODATA, sidx, symbol, "no_finite_beta_in_block")
        years = ts2[sel].astype("datetime64[Y]").astype("int64") + 1970
        yb = years[fin]
        edges = np.linspace(BETA_LO, BETA_HI, BETA_BINS + 1)
        hist, ystats = {}, {}
        for y in np.unique(yb):
            v = bv[yb == y]
            hh, _ = np.histogram(v, bins=edges)
            hist[int(y)] = hh.astype(np.int32)
            ystats[int(y)] = (int(v.size), float(v.sum()), float(np.square(v).sum()),
                              int((v < 0).sum()), int((np.abs(v) > 2).sum()),
                              int((np.abs(v) > 3).sum()),
                              int((v < BETA_LO).sum()), int((v > BETA_HI).sum()))

        return StockResult(
            sidx=int(sidx), symbol=symbol, grow=grow, cols=cols,
            beta_n=int(bv.size), beta_sum=float(bv.sum()),
            beta_sumsq=float(np.square(bv).sum()),
            beta_min=float(bv.min()), beta_max=float(bv.max()),
            beta_n_neg=int((bv < 0).sum()),
            beta_n_gt2=int((np.abs(bv) > 2).sum()),
            beta_n_gt3=int((np.abs(bv) > 3).sum()),
            beta_p05=float(np.percentile(bv, 5)),
            beta_p50=float(np.percentile(bv, 50)),
            beta_p95=float(np.percentile(bv, 95)),
            hist=hist, year_stats=ystats, n_bars=int(len(ts2)),
            n_pre_used=int(info["n_pre"]), warm_tier=int(info["tier"]),
            warm_full=bool(info["warm_full"]))
    except Exception:
        return (ERR, sidx, symbol,
                "exception:" + traceback.format_exc(limit=1).strip().split("\n")[-1][:120])


def accumulate_year_stats(yi: np.ndarray, yf: np.ndarray, tup) -> None:
    """逐股票年度统计累加：计数走 int64，beta 总和/平方和走 float64（不得截断）。"""
    yi[0] += int(tup[0]); yi[1] += int(tup[3]); yi[2] += int(tup[4]); yi[3] += int(tup[5])
    yi[4] += int(tup[6]); yi[5] += int(tup[7])
    yf[0] += float(tup[1])
    yf[1] += float(tup[2])


def _run_jobs_iter(jobs: list, bench_ts, bench_ew, step, workers: int):
    if int(workers) < 1:
        raise ValueError(f"workers 必须 >= 1（收到 {workers}）")
    # V2.8: workers=1 也必须走独立进程 + 看门狗，否则单进程卡死时主进程永久阻塞。
    import multiprocessing as mp
    from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
    from concurrent.futures import TimeoutError as FuturesTimeout
    ctx = mp.get_context("spawn")
    ex = ProcessPoolExecutor(max_workers=workers, mp_context=ctx,
                             initializer=_init_worker,
                             initargs=(bench_ts, bench_ew, step))
    pending = {ex.submit(_process_stock, j): j for j in jobs}
    got = 0

    def _kill():
        # 先抓进程引用：shutdown() 之后 _processes 会变成 None
        procs = list((getattr(ex, "_processes", None) or {}).values())
        try:
            ex.shutdown(wait=False, cancel_futures=True)
        except Exception:
            pass
        for proc in procs:
            try:
                if proc.is_alive():
                    proc.kill()          # 硬杀，确保不留 worker
            except Exception:
                pass

    try:
        while pending:
            # 主线程自己执行带超时的 wait：worker 卡死或 os._exit() 都能有界退出
            done, pending = wait(pending, timeout=STALL_TIMEOUT,
                                 return_when=FIRST_COMPLETED)
            if not done:
                _kill()
                raise RuntimeError(
                    f"worker 池连续 {STALL_TIMEOUT}s 无结果（已收到 {got}/{len(jobs)}），"
                    f"疑似子进程卡死或异常退出；本块作废，可用 --resume 重跑")
            for fut in done:
                try:
                    r = fut.result()
                except Exception as e:
                    r = (ERR, -1, "<pool>", f"pool_error:{type(e).__name__}:{e}")
                got += 1
                yield r
    finally:
        _kill()

def _run_jobs(jobs: list, bench_ts, bench_ew, step, workers: int) -> list:
    return list(_run_jobs_iter(jobs, bench_ts, bench_ew, step, workers))


# --------------------------------------------------------------- 内存预算
def estimate_peak_bytes(n_samp: int, n_stk: int) -> dict:
    """按 _block_stats 实际分配顺序估算主进程峰值（不是只算 W 矩阵）。"""
    cell = n_samp * n_stk
    parts = {
        "W_9col_f32": 9 * cell * 4,
        "score_ranks_5_f32": 5 * cell * 4,
        "label_rank_1_f32": cell * 4,
        "rank_chunk_f64": RANK_CHUNK * n_stk * 8 * 4,     # rankdata 输入copy+输出
        "chunk_temporaries_f64": RANK_CHUNK * n_stk * 8 * 7,
        "bucket_i8": cell,
        "base_overhead": BASE_OVERHEAD,
    }
    parts["total"] = float(sum(v for v in parts.values()))
    return parts


def rss_config_key(workers: int, block_days: int, ic_step: int, src_sha: str) -> dict:
    """worker RSS 测量必须与之绑定的配置指纹；任何一项不一致都不可复用。"""
    return {"workers": int(workers), "block_days": int(block_days),
            "ic_step_min": int(ic_step), "runner_sha": RUNNER_SHA[0] or _sha16(Path(__file__).resolve()),
            "source_manifest_sha": src_sha}


def _worker_rss_est(outdir: Path | None, workers: int, strict: bool,
                    log=None, expect: dict | None = None) -> tuple[float, str]:
    """取 worker RSS 实测值。strict=True 时任何无效情形都拒绝，不静默回退到常数。

    strict 触发条件：全量运行（--allow-full-run）或待处理交易日 > UNGUARDED_DAYS。
    返回值 (值, 来源说明)。失效原因：文件不存在 / 无法解析 / 数值不可信 /
    测量时的 workers 与本次不一致 / 超过有效期。
    """
    p = (outdir / "state" / "worker_rss.json") if outdir is not None else None
    reason = None
    if p is None or not p.exists():
        reason = f"缺实测文件 {p.name if p else 'worker_rss.json'}"
    else:
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            v = float(d["per_worker_rss"])
            w_meas = int(d.get("workers", -1))
            import math
            ts_raw = d.get("measured_at")
            meas_ts = None
            if isinstance(ts_raw, str):
                try:
                    meas_ts = time.mktime(time.strptime(ts_raw, "%Y-%m-%d %H:%M:%S"))
                except Exception:
                    meas_ts = None
            age = (time.time() - meas_ts) if meas_ts is not None else None
            exp = expect or {}
            mismatch = {}
            for k in ("block_days", "ic_step_min", "runner_sha", "source_manifest_sha"):
                if k in exp and exp[k] != d.get(k):
                    mismatch[k] = (d.get(k), exp[k])
            if not math.isfinite(v) or v <= 0:
                reason = f"实测值不可信：{v!r}（要求有限且 > 0）"
            elif not (v >= WORKER_RSS_FLOOR):
                reason = f"实测值 {v/1e6:.0f} MB 低于可信下限 {WORKER_RSS_FLOOR/1e6:.0f} MB"
            elif w_meas != int(workers):
                reason = f"实测时 workers={w_meas}，本次 workers={workers}，不匹配"
            elif meas_ts is None:
                reason = "缺可解析的 measured_at（不接受用文件 mtime 代替）"
            elif age < -60:
                reason = f"实测时间在未来（{age/3600:.1f} h 后），拒绝（防止改时间戳绕过有效期）"
            elif age > WORKER_RSS_MAX_AGE_S:
                reason = f"实测已过期 {age/86400:.1f} 天（上限 {WORKER_RSS_MAX_AGE_S/86400:.0f} 天）"
            elif mismatch:
                reason = f"实测配置与本次不一致：{mismatch}"
            else:
                return max(v, WORKER_RSS_EST), f"memtest 实测 {v/1e6:.0f} MB（{w_meas} worker，{age/3600:.1f} h 前）"
        except Exception as e:
            reason = f"实测文件无法解析：{e}"

    if strict:
        raise RuntimeError(
            f"worker RSS 实测不可用：{reason}。全量运行不允许回退到常数估算"
            f"（常数 {WORKER_RSS_EST/1e6:.0f} MB，实测约 282 MB，回退会低估内存）。\n"
            f"请先用同一 --out 与同一 --workers 跑 `--stage memtest`")
    if log:
        log(f"    ⚠ worker RSS {reason} → 本次非全量运行，暂用常数 "
            f"{WORKER_RSS_EST/1e6:.0f} MB（全量运行会被拒绝）")
    return WORKER_RSS_EST, f"常数 {WORKER_RSS_EST/1e6:.0f} MB（{reason}）"


def mem_budget(n_samp: int, n_stk: int, workers: int, avail: float,
               outdir: Path | None = None, strict: bool = False, log=None,
               expect: dict | None = None) -> dict:
    """内存预算的唯一实现：memtest 与正式护栏都调它，禁止各写一套。

    余量随规模标定（0.45 × 矩阵峰值，夹在 [RESERVE_MIN, RESERVE_MAX]）；
    门槛统一为 need <= MEM_AVAIL_RATIO × avail。
    """
    est = estimate_peak_bytes(n_samp, n_stk)
    reserve = min(RESERVE_MAX, max(RESERVE_MIN, RESERVE_FRAC * est["total"]))
    w_rss, w_src = _worker_rss_est(outdir, workers, strict, log, expect=expect)
    need = est["total"] + workers * w_rss + reserve
    limit = MEM_AVAIL_RATIO * avail
    return {"est": est, "reserve": reserve, "worker_rss": w_rss, "worker_src": w_src,
            "need": need, "avail": avail, "limit": limit,
            "min_avail": need / MEM_AVAIL_RATIO, "ok": bool(need <= limit)}


def _mem_guard(n_samp: int, n_stk: int, workers: int, log, outdir: Path | None = None,
               strict: bool = False, expect: dict | None = None) -> dict:
    try:
        import psutil
        avail = float(psutil.virtual_memory().available)
    except Exception as e:
        raise RuntimeError(f"psutil 不可用（{e}），无法确认内存余量，拒绝运行")
    b = mem_budget(n_samp, n_stk, workers, avail, outdir, strict=strict, log=log, expect=expect)
    est = b["est"]
    log(f"    内存预算: 主进程峰值 {est['total']/1e9:.2f} GB "
        f"(W {est['W_9col_f32']/1e9:.2f} + 分数秩 {est['score_ranks_5_f32']/1e9:.2f} "
        f"+ 标签秩 {est['label_rank_1_f32']/1e9:.2f} "
        f"+ 分块临时 {(est['rank_chunk_f64']+est['chunk_temporaries_f64'])/1e9:.2f}) + "
        f"workers {workers}×{b['worker_rss']/1e9:.2f}[{b['worker_src']}] "
        f"+ 余量 {b['reserve']/1e9:.2f} "
        f"= {b['need']/1e9:.2f} GB；可用 {avail/1e9:.2f} GB，"
        f"上限 {b['limit']/1e9:.2f} GB（{MEM_AVAIL_RATIO:.0%}）")
    if not b["ok"]:
        raise MemoryError(
            f"预计峰值 {b['need']/1e9:.2f} GB 超过可用 {avail/1e9:.2f} GB 的 "
            f"{MEM_AVAIL_RATIO:.0%}（需可用 ≥ {b['min_avail']/1e9:.2f} GB）；"
            f"请降低 --block-days（当前截面 {n_samp}×{n_stk}）、加大 --ic-step-min 或减少 --workers")
    return {"estimate_total": est["total"], "need": b["need"], "avail": avail,
            "min_avail": b["min_avail"], "worker_rss": b["worker_rss"]}


class RssSampler:
    """采样整个进程树（自身 + 子进程）的峰值 RSS。"""

    def __init__(self, interval: float = 0.5):
        self.interval = interval
        self.peak = 0
        self._stop = threading.Event()
        self._th = None

    def _run(self):
        import psutil
        me = psutil.Process()
        while not self._stop.wait(self.interval):
            try:
                tot = me.memory_info().rss
                for c in me.children(recursive=True):
                    try:
                        tot += c.memory_info().rss
                    except Exception:
                        pass
                self.peak = max(self.peak, tot)
            except Exception:
                pass

    def __enter__(self):
        self._th = threading.Thread(target=self._run, daemon=True)
        self._th.start()
        return self

    def __exit__(self, *a):
        self._stop.set()
        if self._th:
            self._th.join(timeout=2)


# ------------------------------------------------------------- 截面统计
def _rank_rows(a: np.ndarray, chunk: int = RANK_CHUNK) -> np.ndarray:
    """按行分块计算秩，直接写 float32 输出，避免整块 float64 中间矩阵。"""
    from scipy.stats import rankdata
    out = np.full(a.shape, np.nan, dtype=np.float32)
    for s in range(0, a.shape[0], chunk):
        blk = a[s:s + chunk]
        with np.errstate(invalid="ignore"):
            r = rankdata(blk, axis=1, nan_policy="omit")
        r = np.asarray(r, dtype=np.float32)
        r[~np.isfinite(blk)] = np.nan
        out[s:s + chunk] = r
    return out


def _row_corr_chunked(ra: np.ndarray, rb: np.ndarray, min_n: int,
                      chunk: int = RANK_CHUNK) -> tuple[np.ndarray, np.ndarray]:
    n = ra.shape[0]
    ic = np.full(n, np.nan)
    cnt = np.zeros(n, dtype=np.int32)
    for s in range(0, n, chunk):
        e = min(s + chunk, n)
        a = ra[s:e].astype(np.float64)
        b = rb[s:e].astype(np.float64)
        m = np.isfinite(a) & np.isfinite(b)
        c = m.sum(axis=1)
        cnt[s:e] = c
        a0 = np.where(m, a, 0.0)
        b0 = np.where(m, b, 0.0)
        with np.errstate(divide="ignore", invalid="ignore"):
            am = a0.sum(axis=1) / np.maximum(c, 1)
            bm = b0.sum(axis=1) / np.maximum(c, 1)
        ac = np.where(m, a0 - am[:, None], 0.0)
        bc = np.where(m, b0 - bm[:, None], 0.0)
        num = (ac * bc).sum(axis=1)
        den = np.sqrt(np.square(ac).sum(axis=1) * np.square(bc).sum(axis=1))
        with np.errstate(divide="ignore", invalid="ignore"):
            v = num / den
        v[(c < min_n) | ~(den > 0)] = np.nan
        ic[s:e] = v
        del a, b, m, a0, b0, am, bm, ac, bc, num, den, v
    return ic, cnt


def _group_means_chunked(L: np.ndarray, bucket: np.ndarray, n_groups: int,
                         chunk: int = RANK_CHUNK) -> dict:
    n = L.shape[0]
    out = {g: np.full(n, np.nan) for g in range(n_groups)}
    for s in range(0, n, chunk):
        e = min(s + chunk, n)
        lab = L[s:e].astype(np.float64)
        fin = np.isfinite(lab)
        b = bucket[s:e]
        for g in range(n_groups):
            m = (b == g) & fin
            c = m.sum(axis=1)
            v = np.where(m, lab, 0.0).sum(axis=1)
            with np.errstate(divide="ignore", invalid="ignore"):
                out[g][s:e] = np.where(c > 0, v / c, np.nan)
        del lab, fin, b
    return out


def _block_stats(W: dict, n_samp: int, nslot: int, block_days: np.ndarray):
    """返回 (每采样时点统计, 每日最后时点分组[n_days, n_stk])。

    峰值控制：分数秩 5 个 float32 常驻；标签秩逐个 horizon 计算后释放；
    相关系数与分组均值按行分块（RANK_CHUNK 行）。
    """
    n_stk = next(iter(W.values())).shape[1]
    day_of_row = np.arange(n_samp) // nslot
    slot_of_row = np.arange(n_samp) % nslot

    out = {"date": block_days[day_of_row],
           "minute_slot": slot_of_row,
           "n_valid": np.zeros(n_samp, dtype=np.int32)}

    score_rank = {k: _rank_rows(W[k]) for k in SCORES}

    sr = score_rank["Strength"]
    valid = np.isfinite(sr)
    cnt = valid.sum(axis=1)
    with np.errstate(invalid="ignore"):
        bucket = np.floor(sr / np.maximum(cnt, 1)[:, None] * N_GROUPS)
    bucket = np.clip(bucket, 0, N_GROUPS - 1)
    bucket[~valid] = -1
    bucket = bucket.astype(np.int8)

    for h in HORIZONS:
        lrank = _rank_rows(W[f"adj_fwd_{h}m"])
        for k in SCORES:
            ic, n = _row_corr_chunked(score_rank[k], lrank, MIN_XS_STOCKS)
            out[f"ic_{k}_h{h}"] = ic
            if k == "Strength" and h == HORIZONS[0]:
                out["n_valid"] = n
        gms = _group_means_chunked(W[f"adj_fwd_{h}m"], bucket, N_GROUPS)
        for g in range(N_GROUPS):
            out[f"gm_g{g}_h{h}"] = gms[g]
        del lrank, gms
    for k in SCORES:
        out[f"n_ok_{k}"] = out["n_valid"]

    last_row = np.array([np.max(np.nonzero(day_of_row == d)[0])
                         for d in range(len(block_days))])
    return pd.DataFrame(out), bucket[last_row]


# ------------------------------------------------------------------ 单块
def run_block(bi: int, block_days: np.ndarray, win_los_ns, universe: pd.DataFrame,
              bench_ts: np.ndarray, bench_ew: np.ndarray, ic_step: int, workers: int,
              outdir: Path, prev_buckets: np.ndarray | None, seen: dict,
              run_id: str, log, strict_mem: bool = False, mem_expect: dict | None = None):
    nslot = N_MIN // ic_step
    n_samp = len(block_days) * nslot
    n_stk = len(universe)

    blk_lo = np.datetime64(pd.Timestamp(block_days[0]), "ns")
    blk_hi = np.datetime64(pd.Timestamp(block_days[-1]) + pd.Timedelta(hours=23, minutes=59), "ns")
    win_los = tuple(np.asarray(w).astype("datetime64[us]") for w in win_los_ns)
    hi_us = blk_hi.astype("datetime64[us]")

    jobs = []
    for r in universe.itertuples(index=False):
        listing = None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns")
        proxy = None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns")
        jobs.append((int(r.sidx), r.symbol, r.exchange, listing, proxy,
                     win_los, hi_us, blk_lo, blk_hi, block_days.astype("datetime64[D]"), nslot))

    t0 = time.time()
    names = list(SCORES) + [f"adj_fwd_{h}m" for h in HORIZONS]
    mem = _mem_guard(n_samp, n_stk, workers, log, outdir, strict=strict_mem, expect=mem_expect)
    W = {name: np.full((n_samp, n_stk), np.nan, dtype=np.float32) for name in names}

    hist, ystats, yf_raw, rows, errs = {}, {}, {}, [], []
    seen_block: dict[int, np.ndarray] = {}
    n_ok = n_nodata = 0
    nodata_reasons: dict = {}
    peak_rss = 0
    with RssSampler(0.5) as rss:
        for r in _run_jobs_iter(jobs, bench_ts, bench_ew, ic_step, workers):
            if isinstance(r, tuple):
                if r[0] == NODATA:
                    n_nodata += 1
                    nodata_reasons[r[3]] = nodata_reasons.get(r[3], 0) + 1
                else:
                    errs.append({"block": bi, "symbol": r[2], "reason": r[3]})
                continue
            n_ok += 1
            for name in names:
                W[name][r.grow, r.sidx] = r.cols[name]
            rows.append({"block": bi, "symbol": r.symbol, "sidx": r.sidx, "n_bars": r.n_bars,
                         "n_pre_used": r.n_pre_used, "warm_tier": r.warm_tier,
                         "warm_full": r.warm_full,
                         "beta_n": r.beta_n, "beta_mean": r.beta_sum / r.beta_n,
                         "beta_std": float(np.sqrt(max(
                             r.beta_sumsq / r.beta_n - (r.beta_sum / r.beta_n) ** 2, 0.0))),
                         "beta_min": r.beta_min, "beta_max": r.beta_max,
                         "neg_ratio": r.beta_n_neg / r.beta_n,
                         "gt2_ratio": r.beta_n_gt2 / r.beta_n,
                         "gt3_ratio": r.beta_n_gt3 / r.beta_n,
                         "p05": r.beta_p05, "p50": r.beta_p50, "p95": r.beta_p95})
            for y in r.year_stats:
                seen_block.setdefault(y, np.zeros(n_stk, dtype=bool))[r.sidx] = True
            for y, hh in r.hist.items():
                if y not in hist:
                    hist[y] = np.zeros(BETA_BINS, dtype=np.int64)
                    ystats[y] = np.zeros(6, dtype=np.int64)   # n,nneg,ngt2,ngt3,nbelow,nabove
                    yf_raw[y] = {}                           # sidx -> (beta_sum, beta_sumsq)
                hist[y] += hh
                accumulate_year_stats(ystats[y], np.zeros(2), r.year_stats[y])
                # 浮点统计先按 sidx 存，循环结束后按固定顺序求和：
                # 否则 worker 完成顺序不同会让 beta 总和/平方和出现 ~1e-11 的差异
                yf_raw[y][int(r.sidx)] = (float(r.year_stats[y][1]),
                                          float(r.year_stats[y][2]))
                if y in seen:
                    seen[y][r.sidx] = True
        peak_rss = rss.peak

    err_rate = len(errs) / max(len(jobs), 1)
    if nodata_reasons:
        log(f"    无数据原因：" + ", ".join(f"{k}={v}" for k, v in
                                          sorted(nodata_reasons.items(), key=lambda x: -x[1])[:5]))
    log(f"    workers: 有效 {n_ok} / 无数据 {n_nodata} / 异常 {len(errs)} = {len(jobs)}；"
        f"异常率 {err_rate*100:.2f}%（门禁 {ERR_RATE_MAX*100:.1f}%）；耗时 {time.time()-t0:.1f}s；"
        f"进程树峰值 RSS {peak_rss/1e9:.2f} GB")
    if errs:
        _atomic_parquet(pd.DataFrame(errs),
                        outdir / "blocks" / "worker_errors" / f"block_{bi:05d}.parquet")
    if err_rate > ERR_RATE_MAX:
        raise RuntimeError(f"worker 异常率 {err_rate*100:.2f}% 超过门禁 "
                           f"{ERR_RATE_MAX*100:.1f}%，本块作废：{errs[:5]}")
    if n_ok == 0:
        raise RuntimeError("本块无任何有效股票")

    stats, day_bucket = _block_stats(W, n_samp, nslot, block_days)
    del W

    # 分组迁移率（bucket migration rate），**不是**组合换手率
    mig = np.full(len(block_days), np.nan)
    prev = prev_buckets
    for d in range(len(block_days)):
        cur = day_bucket[d]
        if prev is not None:
            m = (cur >= 0) & (prev >= 0)
            mig[d] = float((cur[m] != prev[m]).mean()) if m.any() else np.nan
        prev = cur
    stats["bucket_migration_rate"] = stats["date"].map(dict(zip(block_days, mig)))

    _atomic_parquet(stats, outdir / "blocks" / "ts_stats" / f"block_{bi:05d}.parquet")
    # 按 sidx 排序：imap_unordered 的到达顺序不确定，落盘必须确定化，否则无法逐行对照
    _atomic_parquet(pd.DataFrame(rows).sort_values("sidx").reset_index(drop=True),
                    outdir / "blocks" / "stock_beta" / f"block_{bi:05d}.parquet")
    # 按 sidx 升序做确定性浮点累加（与 worker 返回结果顺序无关）
    ystats_f = {}
    for y, per in yf_raw.items():
        keys = sorted(per)
        ystats_f[y] = np.array([sum(per[k][0] for k in keys),
                                sum(per[k][1] for k in keys)], dtype=np.float64)

    # block 级年度证据：证明"这个股票在这个块、这个年份"确实有 beta 样本。
    # 全局 seen.npz 是累计 OR，不能反推逐块映射。
    sb_ys = sorted(seen_block)
    _atomic_npz(outdir / "state" / "seen_block" / f"block_{bi:05d}.npz",
                years=np.array(sb_ys, np.int32),
                flags=np.stack([seen_block[y] for y in sb_ys]) if sb_ys
                else np.zeros((0, n_stk), bool))
    ys = sorted(hist)
    _atomic_npz(outdir / "blocks" / "beta_hist" / f"block_{bi:05d}.npz",
                years=np.array(ys, np.int32),
                hist=np.stack([hist[y] for y in ys]) if ys else np.zeros((0, BETA_BINS), np.int64),
                yint=np.stack([ystats[y] for y in ys]) if ys else np.zeros((0, 6), np.int64),
                yfloat=np.stack([ystats_f[y] for y in ys]) if ys else np.zeros((0, 2), np.float64),
                edges=np.linspace(BETA_LO, BETA_HI, BETA_BINS + 1),   # 自描述的真实边界
                run_id=np.array([run_id]))
    diag = {"n_ok": n_ok, "n_nodata": n_nodata, "n_err": len(errs),
            "err_rate": err_rate, "peak_rss": int(peak_rss),
            "mem_estimate": int(mem["estimate_total"]),
            "mem_need": int(mem["need"]), "mem_avail": int(mem["avail"])}
    return stats, day_bucket[-1], mig, diag


# ------------------------------------------------------------------ finalize
def _read_manifest(outdir: Path) -> dict:
    p = outdir / "manifest.json"
    if not p.exists():
        raise RuntimeError(f"缺 manifest.json：{p}")
    return json.loads(p.read_text(encoding="utf-8"))


def _read_checkpoint(outdir: Path) -> list[dict]:
    p = outdir / "checkpoint.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            out.append(json.loads(line))
    return out


def write_universe_snapshot(outdir: Path, universe: pd.DataFrame) -> None:
    df = pd.DataFrame({"sidx": universe["sidx"].astype(int),
                       "symbol": universe["symbol"].astype(str),
                       "exchange": universe["exchange"].astype(str)})
    _atomic_parquet(df, outdir / "state" / "universe.parquet")


def load_universe_map(outdir: Path) -> dict | None:
    p = outdir / "state" / "universe.parquet"
    if not p.exists():
        return None
    df = pd.read_parquet(p)
    return dict(zip(df["sidx"].astype(int), df["symbol"].astype(str)))


def verify_integrity(outdir: Path, manifest: dict, log) -> list[dict]:
    """finalize 前的强制完整性校验：三类文件全部实际读取并校验结构/网格/行数/run_id。

    任一项不过直接抛错，不生成任何正式 final 文件。
    """
    ck = _read_checkpoint(outdir)
    fp = manifest["fingerprint"]
    n_expect = manifest["n_blocks"]
    nslot = N_MIN // int(fp["ic_step_min"])
    if len(ck) != n_expect:
        raise RuntimeError(f"checkpoint 块数 {len(ck)} != manifest 预期 {n_expect}")
    if [c["block"] for c in ck] != list(range(n_expect)):
        raise RuntimeError("块号不连续")
    if any(c.get("run_id") != manifest["run_id"] for c in ck):
        bad = [c["block"] for c in ck if c.get("run_id") != manifest["run_id"]]
        raise RuntimeError(f"存在旧运行残留块（run_id 不匹配）：{bad[:5]}")

    exp_days = [pd.Timestamp(d) for d in manifest["trading_days"]]
    exp_set = set(exp_days)
    ic_cols = {f"ic_{k}_h{h}" for k in SCORES for h in HORIZONS}
    gm_cols = {f"gm_g{g}_h{h}" for g in range(N_GROUPS) for h in HORIZONS}
    sb_cols = {"block", "symbol", "sidx", "n_bars", "beta_n", "beta_mean", "beta_std"}
    # block 必须是必需列：缺失时集合差会报错，不存在"列没了反而放过"的路径
    seen_days: list[pd.Timestamp] = []
    n_rows_total = 0
    uni_map = load_universe_map(outdir)
    if uni_map is None:
        raise RuntimeError("缺 state/universe.parquet（股票池快照），无法校验 sidx↔symbol 映射；"
                           "请 --fresh 重跑该目录")

    for c in ck:
        b = c["block"]
        p_ts = outdir / "blocks" / "ts_stats" / f"block_{b:05d}.parquet"
        p_sb = outdir / "blocks" / "stock_beta" / f"block_{b:05d}.parquet"
        p_bh = outdir / "blocks" / "beta_hist" / f"block_{b:05d}.npz"
        for p in (p_ts, p_sb, p_bh):
            if not p.exists():
                raise RuntimeError(f"块 {b} 缺文件：{p.name}")

        # ---- ts_stats：全量读取 + 列 + 行数 + 网格 + 重复 ----
        ts = pd.read_parquet(p_ts)
        miss = (ic_cols | gm_cols | {"date", "minute_slot", "n_valid",
                                     "bucket_migration_rate"}) - set(ts.columns)
        if miss:
            raise RuntimeError(f"块 {b} ts_stats 缺列：{sorted(miss)[:6]}")
        lo, hi = pd.Timestamp(c["start"]), pd.Timestamp(c["end"])
        want_days = [d for d in exp_days if lo <= d <= hi]
        if not want_days:
            raise RuntimeError(f"块 {b} 在 manifest 日历中无对应交易日（{lo}~{hi}）")
        if len(ts) != int(c["n_ts"]):
            raise RuntimeError(f"块 {b} ts_stats 行数 {len(ts)} != checkpoint n_ts {c['n_ts']}")
        exp_rows = len(want_days) * nslot
        if len(ts) != exp_rows:
            raise RuntimeError(f"块 {b} ts_stats 行数 {len(ts)} != 网格 {len(want_days)}×{nslot}={exp_rows}")
        got_days = list(pd.to_datetime(ts["date"]).unique())
        if set(got_days) != set(want_days):
            raise RuntimeError(f"块 {b} 日期与 manifest 不符："
                               f"多 {sorted(set(got_days)-set(want_days))[:3]} "
                               f"缺 {sorted(set(want_days)-set(got_days))[:3]}")
        slots = set(int(x) for x in ts["minute_slot"].unique())
        if slots != set(range(nslot)):
            raise RuntimeError(f"块 {b} minute_slot 不完整：{len(slots)}/{nslot}")
        if int(ts.duplicated(subset=["date", "minute_slot"]).sum()) != 0:
            raise RuntimeError(f"块 {b} 存在重复 (date, minute_slot)")
        if int(ts["n_valid"].isna().sum()) == len(ts):
            raise RuntimeError(f"块 {b} n_valid 全为 NaN")

        # ---- stock_beta：实际读取 + 列 + 行数 ----
        sb = pd.read_parquet(p_sb)
        miss_sb = sb_cols - set(sb.columns)
        if miss_sb:
            raise RuntimeError(f"块 {b} stock_beta 缺列：{sorted(miss_sb)}")
        if len(sb) == 0:
            raise RuntimeError(f"块 {b} stock_beta 为空")
        if int(sb["sidx"].duplicated().sum()) != 0:
            raise RuntimeError(f"块 {b} stock_beta 存在重复 sidx")
        if not np.all(sb["block"].to_numpy() == b):
            raise RuntimeError(f"块 {b} stock_beta 的 block 列并非全等于 {b}："
                               f"{sorted(set(sb['block'].unique()))[:5]}")
        n_stk = int(fp["n_stocks"])
        sidx = sb["sidx"].to_numpy()
        if sidx.min() < 0 or sidx.max() >= n_stk:
            raise RuntimeError(f"块 {b} stock_beta 的 sidx 越界：[{sidx.min()}, {sidx.max()}] vs 股票池 [0,{n_stk})")
        if int(sb["symbol"].duplicated().sum()) != 0:
            raise RuntimeError(f"块 {b} stock_beta 出现重复 symbol")
        if uni_map is not None:
            mapped = sb["sidx"].map(uni_map)
            bad = sb[mapped.isna() | (mapped != sb["symbol"])]
            if len(bad):
                raise RuntimeError(f"块 {b} stock_beta 的 sidx↔symbol 与股票池快照不符："
                                   f"{bad[['sidx', 'symbol']].head(3).to_dict('records')}")
        # 覆盖必须可解释：有效 + 无数据 + 异常 == 股票池；有效数 == stock_beta 行数
        n_ok_c, n_nd, n_err_c = int(c["n_ok"]), int(c["n_nodata"]), int(c["n_err"])
        if n_ok_c + n_nd + n_err_c != n_stk:
            raise RuntimeError(f"块 {b} 股票覆盖不闭合：{n_ok_c}+{n_nd}+{n_err_c} != {n_stk}")
        if len(sb) != n_ok_c:
            raise RuntimeError(f"块 {b} stock_beta 行数 {len(sb)} != checkpoint n_ok {n_ok_c}")

        # ---- beta_hist：np.load 校验结构 + run_id ----
        with np.load(p_bh) as z:
            need = {"years", "hist", "yint", "yfloat", "edges", "run_id"}
            if not need.issubset(set(z.files)):
                raise RuntimeError(f"块 {b} beta_hist 缺数组：{sorted(need - set(z.files))}")
            bh_run = str(z["run_id"][0])
            years = z["years"]
            hist = z["hist"]
            yint = z["yint"]
            yfloat = z["yfloat"]
            edges = z["edges"]
        if bh_run != manifest["run_id"]:
            raise RuntimeError(f"块 {b} beta_hist run_id {bh_run} != {manifest['run_id']}")
        if hist.ndim != 2 or hist.shape[1] != BETA_BINS:
            raise RuntimeError(f"块 {b} beta_hist 形状异常 {hist.shape}")
        if yint.ndim != 2 or yint.shape[1] != 6:
            raise RuntimeError(f"块 {b} beta_hist yint 形状异常 {yint.shape}")
        if yfloat.ndim != 2 or yfloat.shape[1] != 2:
            raise RuntimeError(f"块 {b} beta_hist yfloat 形状异常 {yfloat.shape}")
        # 三个数组必须同长：否则 finalize 里的 zip() 会静默按最短截断，丢年度统计
        ny, nh, ns = int(len(years)), int(hist.shape[0]), int(yint.shape[0])
        if yfloat.shape[0] != ns:
            raise RuntimeError(f"块 {b} beta_hist yfloat 行数 {yfloat.shape[0]} != {ns}")
        if not (ny == nh == ns):
            raise RuntimeError(f"块 {b} beta_hist 行数不一致：years={ny} hist={nh} ystats={ns}")
        if len(np.unique(years)) != ny:
            raise RuntimeError(f"块 {b} beta_hist 存在重复年份")
        if not np.issubdtype(years.dtype, np.integer):
            raise RuntimeError(f"块 {b} beta_hist years 非整数类型：{years.dtype}")
        if not np.issubdtype(hist.dtype, np.integer):
            raise RuntimeError(f"块 {b} beta_hist hist 非整数类型：{hist.dtype}（计数不允许浮点）")
        if not np.issubdtype(yint.dtype, np.integer):
            raise RuntimeError(f"块 {b} beta_hist yint 非整数类型：{yint.dtype}")
        if not np.issubdtype(yfloat.dtype, np.floating):
            raise RuntimeError(f"块 {b} beta_hist yfloat 非浮点类型：{yfloat.dtype}")
        if not bool(np.isfinite(yfloat).all()):
            raise RuntimeError(f"块 {b} beta_hist yfloat 出现 NaN/Inf")
        if (yfloat[:, 1] < 0).any():
            raise RuntimeError(f"块 {b} beta_hist beta_sumsq 为负")
        if (hist < 0).any():
            raise RuntimeError(f"块 {b} beta_hist hist 出现负计数（可能互相抵消）")
        if (yint < 0).any():
            raise RuntimeError(f"块 {b} beta_hist yint 出现负计数")
        # 年份完整性：block 的交易日年份必须全部出现，否则三个数组一起丢年也能混过去
        want_years = {int(pd.Timestamp(d).year) for d in want_days}
        got_years = {int(y) for y in years}
        if got_years != want_years:
            raise RuntimeError(f"块 {b} beta_hist 年份集合不完整：缺 {sorted(want_years - got_years)} "
                               f"多 {sorted(got_years - want_years)}")
        # edges：长度、端点、严格递增
        if edges.shape != (BETA_BINS + 1,):
            raise RuntimeError(f"块 {b} beta_hist edges 长度 {edges.shape} != {BETA_BINS + 1}")
        if abs(float(edges[0]) - BETA_LO) > 1e-9 or abs(float(edges[-1]) - BETA_HI) > 1e-9:
            raise RuntimeError(f"块 {b} beta_hist edges 端点异常：[{edges[0]}, {edges[-1]}] "
                               f"应为 [{BETA_LO}, {BETA_HI}]")
        if not bool(np.all(np.diff(edges) > 0)):
            raise RuntimeError(f"块 {b} beta_hist edges 非严格递增")
        # 计数恒等式：直方图行和 + 低于下界 + 高于上界 == 该年样本数
        row_sum = hist.sum(axis=1).astype(np.int64)
        ident = row_sum + yint[:, 4].astype(np.int64) + yint[:, 5].astype(np.int64) \
            - yint[:, 0].astype(np.int64)
        if bool(np.any(ident != 0)):
            k = int(np.argmax(ident != 0))
            raise RuntimeError(f"块 {b} beta_hist 计数不闭合（行 {k}）：直方图和 "
                               f"{int(row_sum[k])} + 越界 {int(yint[k, 4]) + int(yint[k, 5])} "
                               f"!= n {int(yint[k, 0])}")

        seen_days.extend(got_days)
        n_rows_total += len(ts)

    sr = pd.Series(seen_days)
    dup = sr[sr.duplicated()].unique()
    if len(dup):
        raise RuntimeError(f"日期重复：{list(dup[:5])}")
    if set(seen_days) - exp_set:
        raise RuntimeError(f"出现 manifest 之外日期：{sorted(set(seen_days) - exp_set)[:5]}")
    if exp_set - set(seen_days):
        raise RuntimeError(f"日期缺失：{sorted(exp_set - set(seen_days))[:5]}")

    # ---- seen.npz：结构 / 年份 / 股票数 / 与 stock_beta 的映射 ----
    seen_p = outdir / "state" / "seen.npz"
    if not seen_p.exists():
        raise RuntimeError("缺 state/seen.npz（年度股票覆盖），无法证明 beta 诊断的分母")
    with np.load(seen_p) as z:
        if not {"years", "flags"}.issubset(set(z.files)):
            raise RuntimeError(f"seen.npz 缺数组：{sorted({'years', 'flags'} - set(z.files))}")
        s_years, s_flags = z["years"], z["flags"]
    if s_flags.ndim != 2 or s_flags.shape != (len(s_years), n_stk):
        raise RuntimeError(f"seen.npz flags 形状 {s_flags.shape} != ({len(s_years)}, {n_stk})")
    if not np.issubdtype(s_years.dtype, np.integer):
        raise RuntimeError(f"seen.npz years 非整数类型：{s_years.dtype}")
    if len(np.unique(s_years)) != len(s_years):
        raise RuntimeError("seen.npz 存在重复年份")
    run_years = {int(d.year) for d in exp_days}
    # 允许存在区间外的"空年份"（runner 会初始化 start_year-1 … end_year+1 且全 False），
    # 但区间外任何一年都不许有 True 标记 —— 否则说明混入了别的运行的数据
    for i, y in enumerate(s_years):
        yy = int(y)
        if yy not in run_years and bool(np.asarray(s_flags[i]).any()):
            raise RuntimeError(f"seen.npz 在运行区间之外的 {yy} 年仍有股票标记")
    # ---- 用 block 级证据校验映射；不能拿累计 OR 后的全局 seen 反推逐块 ----
    global_pos = {int(y): i for i, y in enumerate(s_years)}
    expected_seen: dict[int, np.ndarray] = {}
    for c in ck:
        b = c["block"]
        p_sblk = outdir / "state" / "seen_block" / f"block_{b:05d}.npz"
        if not p_sblk.exists():
            raise RuntimeError(f"块 {b} 缺 state/seen_block/block_{b:05d}.npz（块级年度证据）")
        with np.load(p_sblk) as z:
            b_years, b_flags = z["years"], z["flags"]
        if not np.issubdtype(b_years.dtype, np.integer) or not np.issubdtype(b_flags.dtype, np.bool_):
            raise RuntimeError(f"块 {b} seen_block 类型异常")
        if b_flags.ndim != 2 or b_flags.shape != (len(b_years), n_stk):
            raise RuntimeError(f"块 {b} seen_block flags 形状 {b_flags.shape} != "
                               f"({len(b_years)}, {n_stk})")
        if len(np.unique(b_years)) != len(b_years):
            raise RuntimeError(f"块 {b} seen_block 年份重复")
        # 块级 seen 的年份必须与该块 beta_hist 的年份完全一致
        with np.load(outdir / "blocks" / "beta_hist" / f"block_{b:05d}.npz") as z:
            hist_years = {int(y) for y in z["years"]}
        if hist_years != {int(y) for y in b_years}:
            raise RuntimeError(f"块 {b} seen_block 年份与 beta_hist 不一致："
                               f"{sorted(hist_years)} vs {sorted({int(y) for y in b_years})}")
        # 每块、每年至少有一只股票有样本
        for i, y in enumerate(b_years):
            if not bool(b_flags[i].any()):
                raise RuntimeError(f"块 {b} 的 {int(y)} 年 seen_block 全为 False")
        # 逐块累积 OR，稍后与全局 seen 做双向全等校验
        for i, y in enumerate(b_years):
            gy = int(y)
            if gy not in global_pos:
                raise RuntimeError(f"块 {b} 的年份 {gy} 不在全局 seen 中")
            expected_seen[gy] = expected_seen.get(gy, np.zeros(n_stk, dtype=bool)) | b_flags[i]
        # stock_beta 里的每只股票，必须在本块**至少某一年**有样本。
        # 注意：不能要求它在本块涉及的所有年份都为 True —— 跨年 block 中，
        # 一只股票完全可以只在前一年（或只在后一年）有有效 beta。
        sbx = pd.read_parquet(outdir / "blocks" / "stock_beta" / f"block_{b:05d}.parquet",
                              columns=["sidx"])
        idx = sbx["sidx"].to_numpy()
        any_year = b_flags.any(axis=0)
        miss = idx[~any_year[idx]]
        if len(miss):
            raise RuntimeError(f"块 {b} 的 stock_beta 中 {len(miss)} 只股票在块级 seen "
                               f"没有任何年度样本，例如 sidx={miss[:5].tolist()}")

    # 全局 seen 必须严格等于所有块级 seen 的 OR（双向；不能只查子集）
    for gy in set(global_pos) | set(expected_seen):
        g = s_flags[global_pos[gy]] if gy in global_pos else np.zeros(n_stk, dtype=bool)
        e = expected_seen.get(gy, np.zeros(n_stk, dtype=bool))
        extra = int((g & ~e).sum())
        missing = int((e & ~g).sum())
        if extra or missing:
            raise RuntimeError(f"全局 seen 与块级 OR 不一致（{gy} 年）："
                               f"多出 {extra} 只、缺失 {missing} 只")
    log(f"  全局 seen 与 {len(ck)} 个块级 OR 完全相等（双向校验通过）")

    for sub, ext in (("ts_stats", "parquet"), ("stock_beta", "parquet"), ("beta_hist", "npz")):
        have = {p.name for p in (outdir / "blocks" / sub).glob(f"*.{ext}")}
        want = {f"block_{b:05d}.{ext}" for b in range(n_expect)}
        if have - want:
            raise RuntimeError(f"blocks/{sub} 有多余文件（旧运行残留）：{sorted(have - want)[:5]}")
    log(f"  完整性校验通过：{n_expect} 块、{len(exp_set)} 交易日、{n_rows_total} 行，"
        f"三类文件全部实读、网格与 run_id 一致、无缺无重无残留")
    return ck


def _final_meta(dirpath: Path) -> dict | None:
    p = dirpath / "_final_meta.json"
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _final_belongs_to(dirpath: Path, manifest: dict) -> bool:
    """目录里的 _final_meta.json 是否属于当前 manifest（run_id + 指纹摘要）。"""
    m = _final_meta(dirpath)
    if not m:
        return False
    return (m.get("run_id") == manifest["run_id"]
            and m.get("fp_digest") == fp_digest(manifest["fingerprint"]))


def _check_tmp_identity(outdir: Path, manifest: dict) -> bool:
    """_final_tmp 在**创建时**就写入 _tmp_meta.json；身份不明时不允许自动清理。"""
    import shutil
    tmp = outdir / "_final_tmp"
    if not tmp.exists():
        return False
    p = tmp / "_tmp_meta.json"
    if not p.exists():
        raise RuntimeError(
            f"_final_tmp/ 缺少 _tmp_meta.json（身份无法确认），已保留目录，请人工检查：{tmp}")
    try:
        m = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:
        raise RuntimeError(f"_final_tmp/ 身份文件无法解析（{e}），已保留目录：{tmp}")
    if m.get("run_id") != manifest["run_id"] or \
       m.get("fp_digest") != fp_digest(manifest["fingerprint"]):
        raise RuntimeError(
            f"_final_tmp/ 身份与当前运行不符（run_id={m.get('run_id')}），已保留目录：{tmp}")
    shutil.rmtree(tmp)
    return True


def recover_final(outdir: Path, manifest: dict, log) -> bool:
    """收敛 final 目录状态。身份无法确认时**不删任何东西**，直接报错。

    规则：只有能核对 run_id 与指纹摘要的目录才允许自动清理或恢复；
    混淆/被替换/来路不明的 final 一律停下来交人工处理。
    """
    import shutil
    fin, prev, tmp = outdir / "final", outdir / "_final_prev", outdir / "_final_tmp"
    if fin.exists():
        if not _final_belongs_to(fin, manifest):
            raise RuntimeError(
                "final/ 存在但身份无法确认（缺 _final_meta.json，或 run_id / 指纹不符）。\n"
                f"当前 manifest run_id={manifest['run_id']}；已停止自动清理，请人工检查 "
                f"{fin}、{prev}、{tmp}")
        # final 本身合法，但**备份身份不符时不得自动清理** —— 可能是别的运行的残留或被人为替换
        if prev.exists() and not _final_belongs_to(prev, manifest):
            raise RuntimeError(
                "_final_prev/ 身份无法确认（run_id / 指纹与当前 manifest 不符），拒绝自动清理。",
                f"当前 run_id={manifest['run_id']}；请人工检查 {prev}")
        _check_tmp_identity(outdir, manifest)
        if prev.exists():
            shutil.rmtree(prev)
        return False
    if prev.exists():
        if not _final_belongs_to(prev, manifest):
            raise RuntimeError(
                f"_final_prev/ 存在但身份无法确认（run_id / 指纹不符），拒绝自动恢复。\n"
                f"当前 manifest run_id={manifest['run_id']}；请人工检查 {prev}、{tmp}")
        _check_tmp_identity(outdir, manifest)
        os.replace(prev, fin)
        log("  ⚠ 检测到上次 final 切换中断，已从 _final_prev 恢复旧 final/（身份已核验）")
        return True
    _check_tmp_identity(outdir, manifest)
    return False


def finalize(outdir: Path, log, fault: str = "none") -> None:
    """先校验 → 写临时目录 → 两阶段切换（旧目录可回滚）→ 才删除旧目录。"""
    import shutil
    manifest = _read_manifest(outdir)
    recover_final(outdir, manifest, log)
    ck = verify_integrity(outdir, manifest, log)

    _check_tmp_identity(outdir, manifest)     # 身份不明宁可报错，不静默删
    tmp = outdir / "_final_tmp"
    tmp.mkdir(parents=True)
    # 创建即写身份，不等全套文件完成
    _atomic_text(tmp / "_tmp_meta.json", json.dumps({
        "run_id": manifest["run_id"],
        "fp_digest": fp_digest(manifest["fingerprint"]),
        "runner_version": RUNNER_VERSION,
        "runner_sha": RUNNER_SHA[0] or _sha16(Path(__file__).resolve()),
    }, ensure_ascii=False, sort_keys=True, indent=2))

    parts = [pd.read_parquet(p) for p in
             sorted((outdir / "blocks" / "ts_stats").glob("*.parquet"))]
    ts = pd.concat(parts, ignore_index=True).sort_values(["date", "minute_slot"])

    ic_cols = [c for c in ts.columns if c.startswith("ic_")]
    gm_cols = [c for c in ts.columns if c.startswith("gm_g")]
    g = ts.groupby("date", sort=True)
    ic_daily = g[ic_cols].mean()
    ic_daily["n_ts"] = g.size()
    ic_daily["n_valid_mean"] = g["n_valid"].mean()
    ic_daily.to_csv(tmp / "ic_daily.csv", encoding="utf-8-sig")

    gr = g[gm_cols].mean()
    gr["bucket_migration_rate"] = g["bucket_migration_rate"].mean()
    gr.to_csv(tmp / "group_returns_daily.csv", encoding="utf-8-sig")
    pd.DataFrame({"date": ic_daily.index,
                  "bucket_migration_rate": gr["bucket_migration_rate"].to_numpy()}
                 ).to_csv(tmp / "migration_daily.csv", index=False, encoding="utf-8-sig")

    per_year_hist, per_year_stat = {}, {}
    for p in sorted((outdir / "blocks" / "beta_hist").glob("*.npz")):
        with np.load(p) as z:
            _y, _h, _s = z["years"], z["hist"], z["yint"]
            _f = z["yfloat"]
        for y, hh, st, fl in zip(_y, _h, _s, _f):
            y = int(y)
            per_year_hist[y] = per_year_hist.get(y, np.zeros(BETA_BINS, np.int64)) + hh
            if y not in per_year_stat:
                per_year_stat[y] = np.zeros(8, np.float64)
            out = per_year_stat[y]
            # yint:  [n, nneg, ngt2, ngt3, nbelow, nabove] -> 输出槽 [0,3,4,5,6,7]
            out[0] += st[0]
            out[3] += st[1]
            out[4] += st[2]
            out[5] += st[3]
            out[6] += st[4]
            out[7] += st[5]
            out[1] += fl[0]      # beta_sum   (float64, 不截断)
            out[2] += fl[1]      # beta_sumsq (float64, 不截断)
    sb = pd.concat([pd.read_parquet(p) for p in
                    sorted((outdir / "blocks" / "stock_beta").glob("*.parquet"))],
                   ignore_index=True)
    sb.to_csv(tmp / "beta_by_stock_block.csv", index=False, encoding="utf-8-sig")

    seen_p = outdir / "state" / "seen.npz"
    seen = {}
    if seen_p.exists():
        with np.load(seen_p) as z:
            seen = {int(y): z["flags"][i].copy() for i, y in enumerate(z["years"])}

    edges = np.linspace(BETA_LO, BETA_HI, BETA_BINS + 1)
    cen = (edges[:-1] + edges[1:]) / 2
    rows = []
    for y in sorted(per_year_stat):
        n, ssum, sq, nneg, ngt2, ngt3, nbelow, nabove = per_year_stat[y]
        n, nneg, ngt2, ngt3, nbelow, nabove = [int(v) for v in
                                               (n, nneg, ngt2, ngt3, nbelow, nabove)]
        if n == 0:
            continue
        mean = ssum / n
        std = float(np.sqrt(max(sq / n - mean ** 2, 0.0)))
        hh = per_year_hist[y].astype(np.float64)
        cdf = np.cumsum(hh) / max(hh.sum(), 1)

        def q(p):
            return float(cen[min(int(np.searchsorted(cdf, p)), len(cen) - 1)])

        rows.append({"year": y, "n_samples": n,
                     "n_stocks": int(np.asarray(seen.get(y, [])).sum()),
                     "mean": mean, "std": std,
                     "neg_ratio": nneg / n, "gt2_ratio": ngt2 / n, "gt3_ratio": ngt3 / n,
                     "n_below_lo": nbelow, "n_above_hi": nabove,
                     "below_lo_ratio": nbelow / n, "above_hi_ratio": nabove / n,
                     "p1": q(0.01), "p5": q(0.05), "p25": q(0.25), "p50": q(0.50),
                     "p75": q(0.75), "p95": q(0.95), "p99": q(0.99)})
    bd = pd.DataFrame(rows)
    bd.to_csv(tmp / "beta_diagnostics.csv", index=False, encoding="utf-8-sig")

    peaks = [c.get("peak_rss") for c in ck if c.get("peak_rss")]
    _summary(tmp, ic_daily, gr, bd, manifest, log)
    _atomic_text(tmp / "_final_meta.json", json.dumps({
        "run_id": manifest["run_id"],
        "fp_digest": fp_digest(manifest["fingerprint"]),
        "runner_version": RUNNER_VERSION,
        "runner_sha": RUNNER_SHA[0] or _sha16(Path(__file__).resolve()),
        "n_blocks": manifest["n_blocks"],
        "n_files": len([p for p in tmp.iterdir() if p.name != "_final_meta.json"]),
    }, ensure_ascii=False, sort_keys=True, indent=2))

    fin, prev = outdir / "final", outdir / "_final_prev"
    if prev.exists():
        shutil.rmtree(prev)
    moved_old = False
    try:
        if fin.exists():
            os.replace(fin, prev)          # 旧结果先改名保留，可回滚
            moved_old = True
        if fault == "final_swap":
            raise RuntimeError("故障注入：final_swap —— 旧目录已移走、新目录尚未就位时中断")
        os.replace(tmp, fin)
    except Exception:
        if not fin.exists() and prev.exists():
            os.replace(prev, fin)          # 回滚：旧 final 回到原位
            log("  ⚠ final 切换失败，已回滚到旧 final/（旧结果仍可用）")
        # tmp 可能带身份标记，交给下次 finalize 的 _check_tmp_identity 处理，不在此静默删
        raise
    else:
        if moved_old and prev.exists():
            if _final_belongs_to(prev, manifest):
                shutil.rmtree(prev)
            else:
                log("  ⚠ 旧备份 _final_prev/ 身份不符，保留未删（请人工检查）")
    log(f"  final/ 已切换完成（{len(list(fin.iterdir()))} 个文件）"
        f"{'，旧目录已清理' if moved_old else '（首次生成）'}")
    if peaks:
        log(f"  各块进程树峰值 RSS：max {max(peaks)/1e9:.2f} GB，"
            f"median {float(np.median(peaks))/1e9:.2f} GB")


def _summary(fin: Path, ic: pd.DataFrame, gr: pd.DataFrame, bd: pd.DataFrame,
             manifest: dict, log) -> None:
    fp = manifest["fingerprint"]
    lines = ["# 回测结果摘要", "",
             f"- run_id：`{manifest['run_id']}`",
             f"- 区间：{fp['start']} ~ {fp['end']}（{fp['n_trading_days']} 交易日）",
             f"- 分块：block={fp['block_days']} / pad={fp['pad_days']} / ic_step={fp['ic_step_min']} min",
             f"- 引擎 `{fp['engine_sha']}` / 标签 `{fp['label_sha']}` / 基准 `{fp['benchmark_sha']}`",
             ""]
    ic_cols = [c for c in ic.columns if c.startswith("ic_")]
    if ic_cols:
        lines += ["## IC 均值（按日聚合；每个截面间隔 "
                  f"{fp['ic_step_min']} 分钟，不等于每分钟截面）", "",
                  "| 字段 | 均值 | std | ICIR | 正IC占比 |", "|---|---|---|---|---|"]
        for c in ic_cols:
            s = ic[c].dropna()
            if len(s) < 2:
                continue
            icir = s.mean() / s.std() * np.sqrt(252) if s.std() > 0 else np.nan
            lines.append(f"| {c} | {s.mean():.4f} | {s.std():.4f} | {icir:.2f} | "
                         f"{(s > 0).mean()*100:.1f}% |")
    if not bd.empty:
        lines += ["", "## Beta 诊断（分年度；均值/极端占比来自精确累加器）", "",
                  "| 年 | 样本数 | 股票数 | 均值 | std | 负值占比 | \\|β\\|>2 | \\|β\\|>3 | 越界数 | P5 | P50 | P95 |",
                  "|---|---|---|---|---|---|---|---|---|---|---|---|"]
        for r in bd.itertuples():
            lines.append(f"| {r.year} | {r.n_samples} | {r.n_stocks} | {r.mean:.3f} | {r.std:.3f} | "
                         f"{r.neg_ratio*100:.1f}% | {r.gt2_ratio*100:.1f}% | "
                         f"{r.gt3_ratio*100:.1f}% | {r.n_below_lo + r.n_above_hi} | "
                         f"{r.p5:.3f} | {r.p50:.3f} | {r.p95:.3f} |")
    lines += ["", "## 必带风险声明", "",
              "1. 退市日期为 `last_timestamp` 代理值，非交易所官方退市日。",
              "2. 历史 ST 状态缺失，ST 全部纳入；影响范围未完整验证。",
              "3. 新引擎已修正旧模型跨午休/跨缺口问题；回测全程使用新引擎连续性规则。",
              "",
              "## 指标口径警告", "",
              "- `bucket_migration_rate` 是**相邻交易日分组变动比例**，不是组合换手率：",
              "  不含持仓权重，也不区分 G0→G1 与 G0→G4 的仓位差异，**不得**用它推算交易成本。",
              f"- IC 为每 {fp['ic_step_min']} 分钟一个截面的均值，不能与「每分钟截面 IC」直接比较。",
              "- beta 分位由 0.01 宽直方图给出；越界样本已单独计数，不参与分位数。"]
    _atomic_text(fin / "summary.md", "\n".join(lines))
    log(f"  写出 {fin/'summary.md'}")


# ------------------------------------------------------------- warmup verify
def verify_warmup(universe: pd.DataFrame, cal: np.ndarray, bench_ts, bench_ew,
                  block_days_n: int, pad_days_n: int, ic_step: int,
                  n_random: int, log, outdir: Path) -> bool:
    """四档预热（pad×1/×3/×8/全历史）对照全历史；起点由完整日历构造。

    旧版从只有 pad 长度的数组里取三档起点，实际全部落在同一天。本版修正，
    并强制把 metadata.records 最小的三只薄股纳入样本。
    """
    log("  预热档位验证（四档 vs 全历史；起点由完整日历构造）")
    mid = pd.Timestamp(cal[len(cal) // 2])
    cand = universe[universe.listing_date <= mid]
    need_pre = BETA_WINDOW + VOL_WINDOW + 2

    i0_ = len(cal) // 2
    blk_lo_ = np.datetime64(pd.Timestamp(cal[i0_]), "ns")
    hi_ = np.datetime64(pd.Timestamp(cal[min(i0_ + block_days_n, len(cal) - 1)])
                        + pd.Timedelta(hours=23, minutes=59), "ns")
    t1_ = np.datetime64(pd.Timestamp(cal[max(0, i0_ - pad_days_n)]), "us")

    # 自动挑选「会触发退档」的薄股：records 较小但非空，实测 1× pad 的有效分钟数是否 < need_pre
    pool = cand[cand.records >= 6000].nsmallest(40, "records")
    thin_hits = []
    for r in pool.itertuples(index=False):
        lst = None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns")
        prx = None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns")
        o = _prepared_bars(r.symbol, r.exchange, (t1_,), hi_, blk_lo_, lst, prx)
        if o is None:
            continue
        n1 = int(o[4]["n_pre"])
        if n1 < need_pre:
            thin_hits.append({"symbol": r.symbol, "exchange": r.exchange,
                              "listing_date": r.listing_date,
                              "delisting_proxy": r.delisting_proxy, "records": r.records,
                              "n_pre_t1": n1})
        if len(thin_hits) >= 5:
            break
    thin = pd.DataFrame(thin_hits)
    picks = (pd.concat([thin, cand.sample(n=min(n_random, len(cand)), random_state=0)])
             .drop_duplicates("symbol"))
    if len(thin):
        log(f"    退档探针（1× pad 有效分钟 < {need_pre}）：" +
            ", ".join(f"{t.symbol}({t.n_pre_t1})" for t in thin.itertuples()))
    else:
        log(f"    ⚠ 40 只候选薄股在 1× pad 内均 >= {need_pre} 有效分钟，未能压到退档路径")
    log(f"    样本：薄股 {len(thin)} 只 + 随机 {len(picks) - len(thin)} 只")

    i0 = len(cal) // 2
    block = cal[i0:i0 + block_days_n]
    blk_lo = np.datetime64(pd.Timestamp(block[0]), "ns")
    hi = np.datetime64(pd.Timestamp(block[-1]) + pd.Timedelta(hours=23, minutes=59), "ns")
    los_full = (np.datetime64(pd.Timestamp(cal[0]), "us"),)
    tiers = []
    for mult in WARM_TIERS:
        k = 0 if mult == 0 else max(0, i0 - pad_days_n * mult)
        tiers.append(np.datetime64(pd.Timestamp(cal[k]), "us"))
    log("    四档起点（pad 倍数 " + str(WARM_TIERS) + "）：" +
        ", ".join(str(np.datetime64(t, "D")) for t in tiers))

    _init_worker(bench_ts, bench_ew, ic_step)
    rows, ok_all = [], True
    for r in picks.itertuples(index=False):
        proxy = None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns")
        lst = None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns")

        def sig(los, trace=None):
            o = _prepared_bars(r.symbol, r.exchange, los, hi, blk_lo, lst, proxy, trace=trace)
            if o is None:
                return None, None
            _res, ts2_, cl2_, vo2_, info = o
            sg = compute_signals_v2(ts2_, cl2_, vo2_, _bench_df())
            if sg.empty:
                return None, info
            sg = sg[sg["timestamp"] >= pd.Timestamp(block[0])]
            return sg.set_index("timestamp")[["beta", "eps", "sigma", "Z",
                                              "Strength", "CAR"]], info

        tr = []
        _o = _prepared_bars(r.symbol, r.exchange, tuple(tiers), hi, blk_lo, lst, proxy, trace=tr)
        trace_str = "/".join(str(n) for _t, n in tr)
        tier_used_all = int(_o[4]["tier"]) if _o is not None else -1

        ref, ref_info = sig(los_full)
        if ref is None:
            log(f"    [跳过] {r.symbol}: 全历史无信号")
            continue
        n_total = ref_info["n_pre"]
        for ti, lo in enumerate(tiers):
            trace = []
            x, info = sig((lo,), trace)
            if x is None:
                rows.append({"symbol": r.symbol, "tier": ti, "ruler": int(WARM_TIERS[ti]),
                             "n_pre": 0, "n_pre_full": int(n_total), "n_prefix_bars": 0,
                             "tier_used": -1, "note": "no_signal", "passed": False})
                ok_all = False
                continue
            j = ref.join(x, how="inner", lsuffix="_full", rsuffix="_t")
            worst = {}
            for c in ("beta", "eps", "sigma", "Z", "Strength", "CAR"):
                a, b = j[f"{c}_full"], j[f"{c}_t"]
                both = a.notna() & b.notna()
                worst[c] = float((a[both] - b[both]).abs().max()) if both.any() else 0.0
            passed = all(worst[c] <= TOL_BY_FIELD[c] for c in worst)
            if ti == len(tiers) - 1:      # 全历史档与参考同源，必须严格一致
                passed = all(worst[c] <= 1e-15 for c in worst)
            ok_all &= passed
            rows.append({"symbol": r.symbol, "tier": ti, "ruler": int(WARM_TIERS[ti]),
                         "n_pre": int(info["n_pre"]), "n_pre_full": int(n_total),
                         "n_prefix_bars": int(len(x)),
                         "trace_n_pre": trace_str, "tier_used_all": tier_used_all,
                         **{f"maxd_{c}": worst[c] for c in worst},
                         "note": "" if passed else "exceeds_tol", "passed": bool(passed)})
            if not passed:
                log(f"    ❌ {r.symbol} tier{ti}(×{WARM_TIERS[ti]}): "
                    + " ".join(f"{c}={worst[c]:.2e}" for c in worst))
    df = pd.DataFrame(rows)
    _atomic_parquet(df, outdir / "state" / "verify_warmup.parquet")
    n_pass = int(df.passed.sum())
    log(f"  {'✅' if ok_all else '❌'} 预热验证：{n_pass}/{len(df)} 行通过；"
        f"明细 -> {outdir/'state'/'verify_warmup.parquet'}")
    return ok_all


def verify_escalation(cal: np.ndarray, bench_ts, bench_ew, block_days_n: int,
                      log, outdir: Path, symbols=("600519", "601318", "000858")) -> bool:
    """确定性压测退档路径：故意把第一档压到 3 个交易日（有效分钟远不足 2522），
    要求 _prepared_bars 自动退到更长的档位，且结果仍与全历史一致。

    真实数据下 40 天 pad 极少触发退档（说明默认参数足够），因此必须有这条合成压测。
    """
    log("  退档路径压测（第 1 档故意压到 3 个交易日）")
    _init_worker(bench_ts, bench_ew, 5)
    i0 = len(cal) // 2
    block = cal[i0:i0 + block_days_n]
    blk_lo = np.datetime64(pd.Timestamp(block[0]), "ns")
    hi = np.datetime64(pd.Timestamp(block[-1]) + pd.Timedelta(hours=23, minutes=59), "ns")
    los = (np.datetime64(pd.Timestamp(cal[max(0, i0 - 3)]), "us"),
           np.datetime64(pd.Timestamp(cal[max(0, i0 - 10)]), "us"),
           np.datetime64(pd.Timestamp(cal[max(0, i0 - 30)]), "us"),
           np.datetime64(pd.Timestamp(cal[0]), "us"))
    need_pre = BETA_WINDOW + VOL_WINDOW + 2
    rows, ok_all = [], True
    for sym in symbols:
        ex = "SH" if sym.startswith("6") else "SZ"
        tr = []
        o = _prepared_bars(sym, ex, los, hi, blk_lo, None, None, trace=tr)
        if o is None:
            rows.append({"symbol": sym, "note": "no_bars", "passed": False})
            ok_all = False
            continue
        _res, ts2, cl2, vo2, info = o
        sg = compute_signals_v2(ts2, cl2, vo2, _bench_df())
        sg_full = sg[sg["timestamp"] >= pd.Timestamp(block[0])].set_index("timestamp")

        of = _prepared_bars(sym, ex, (los[-1],), hi, blk_lo, None, None)
        _r2, t2, c2, v2, _inf2 = of
        sg2 = compute_signals_v2(t2, c2, v2, _bench_df())
        sg_ref = sg2[sg2["timestamp"] >= pd.Timestamp(block[0])].set_index("timestamp")

        j = sg_ref.join(sg_full, how="inner", lsuffix="_ref", rsuffix="_esc")
        worst = {}
        for c in ("beta", "eps", "sigma", "Z", "Strength", "CAR"):
            a, b = j[f"{c}_ref"], j[f"{c}_esc"]
            both = a.notna() & b.notna()
            worst[c] = float((a[both] - b[both]).abs().max()) if both.any() else 0.0
        # 参考(全历史) 与 退档结果其实是同一路径，这里比较的是「第1档 vs 全历史」的一致性
        escaped = int(info["tier"]) >= 1
        passed = escaped and all(worst[c] <= TOL_BY_FIELD[c] for c in worst)
        ok_all &= passed
        rows.append({"symbol": sym, "tier1_n_pre": tr[0][1] if tr else 0,
                     "tier_used": int(info["tier"]), "n_pre_used": int(info["n_pre"]),
                     "trace": "/".join(str(n) for _t, n in tr),
                     "escaped": escaped, **{f"maxd_{c}": worst[c] for c in worst},
                     "need_pre": need_pre, "passed": bool(passed)})
        log(f"    {'✅' if passed else '❌'} {sym}: 第1档有效 {tr[0][1] if tr else 0} < {need_pre} "
            f"→ 退到第 {info['tier']+1} 档（{info['n_pre']}）；与全历史 max|Δ| "
            f"{max(worst.values()):.2e}")
    _atomic_parquet(pd.DataFrame(rows), outdir / "state" / "verify_escalation.parquet")
    log(f"  {'✅' if ok_all else '❌'} 退档压测：{sum(1 for r in rows if r.get('passed'))}/{len(rows)} 通过")
    return ok_all


# ------------------------------------------------------------------ memtest
def _read_manifest_source_sha() -> str | None:
    if DATA_MANIFEST.exists():
        try:
            return json.loads(DATA_MANIFEST.read_text(encoding="utf-8")).get("sha")
        except Exception:
            return None
    return None


def _measure_worker_rss(universe, cal, bench_ts, bench_ew, block_days: int,
                        ic_step: int, workers: int, n_stocks: int, log) -> dict:
    """真实测量单 worker 峰值 RSS：跑一小段真实数据，取进程树峰值减去主进程基线。

    这是 WORKER_RSS_EST 的测量证据来源，归档到 state/worker_rss.json，
    正式护栏会优先采用该实测值（取 max(常数, 实测)）。
    """
    import psutil
    i0 = len(cal) // 2
    block = cal[i0:i0 + block_days]
    gpos = i0
    win_los_ns = [np.datetime64(pd.Timestamp(cal[0 if m == 0 else max(0, gpos - 40 * m)]), "us")
                  for m in WARM_TIERS]
    hi = np.datetime64(pd.Timestamp(block[-1]) + pd.Timedelta(hours=23, minutes=59), "ns")
    jobs = []
    for r in universe.head(min(n_stocks, len(universe))).itertuples(index=False):
        listing = None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns")
        proxy = None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns")
        jobs.append((int(r.sidx), r.symbol, r.exchange, listing, proxy, tuple(win_los_ns),
                     hi.astype("datetime64[us]"), np.datetime64(pd.Timestamp(block[0]), "ns"),
                     hi, block.astype("datetime64[D]"), N_MIN // ic_step))
    base = psutil.Process().memory_info().rss
    t0 = time.time()
    n = 0
    with RssSampler(0.3) as rs:
        for _r in _run_jobs_iter(jobs, bench_ts, bench_ew, ic_step, workers):
            n += 1
    tree, sec = rs.peak, time.time() - t0
    per = max((tree - base) / max(workers, 1), 0.0)
    out = {"per_worker_rss": per, "tree_peak_rss": tree, "main_baseline_rss": base,
           "workers": workers, "n_jobs": len(jobs), "n_results": n, "sec": round(sec, 2),
           "probe_block": f"{pd.Timestamp(block[0]).date()}~{pd.Timestamp(block[-1]).date()}",
           "measured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
           "block_days": block_days, "ic_step_min": ic_step,
           "runner_sha": RUNNER_SHA[0] or _sha16(Path(__file__).resolve()),
           "source_manifest_sha": (_read_manifest_source_sha() or "")}
    log(f"  worker RSS 实测：{len(jobs)} 只 / {workers} 进程，进程树峰值 {tree/1e9:.2f} GB，"
        f"主进程基线 {base/1e9:.2f} GB → 单 worker ≈ {per/1e6:.0f} MB（耗时 {sec:.1f}s）")
    return out


def memtest(outdir: Path, block_days: int, ic_step: int, n_stk: int, workers: int,
            log, universe=None, cal=None, bench_ts=None, bench_ew=None) -> int:
    """默认规模真实测压 + 与正式护栏**同一套**预算计算。

    两段：
      A. 合成矩阵（n_samp×n_stk×9）实跑 _block_stats -> 主进程峰值 RSS
      B. 真实数据小段 + workers 进程 -> 单 worker RSS（归档为证据）
    然后调用 mem_budget()（与 run_block 完全相同）给出唯一结论。
    """
    import psutil
    nslot = N_MIN // ic_step
    n_samp = block_days * nslot
    base = psutil.Process().memory_info().rss
    avail0 = psutil.virtual_memory().available
    log(f"  规模 {n_samp}×{n_stk}×9 float32；起始 RSS {base/1e9:.2f} GB / 可用 {avail0/1e9:.2f} GB")

    rng = np.random.default_rng(0)
    names = list(SCORES) + [f"adj_fwd_{h}m" for h in HORIZONS]
    with RssSampler(0.2) as rss:
        W = {n: rng.standard_normal((n_samp, n_stk), dtype=np.float32) for n in names}
        for n in names:
            W[n][rng.random((n_samp, n_stk)) < 0.15] = np.nan
        after_w = psutil.Process().memory_info().rss
        days = np.datetime64("2020-01-01") + np.arange(block_days).astype("timedelta64[D]")
        t0 = time.time()
        stats, _ = _block_stats(W, n_samp, nslot, days)
        dt = time.time() - t0
        peak = rss.peak
        del W, stats
    after = psutil.Process().memory_info().rss
    log(f"  A) 仅 W 分配后 RSS {after_w/1e9:.2f} GB；_block_stats {dt:.1f}s；"
        f"主进程峰值 {peak/1e9:.2f} GB")

    wrss = None
    if universe is not None and cal is not None:
        try:
            wrss = _measure_worker_rss(universe, cal, bench_ts, bench_ew, block_days,
                                       ic_step, workers, 240, log)
            _atomic_text(outdir / "state" / "worker_rss.json",
                         __import__("json").dumps(wrss, ensure_ascii=False, indent=2))
        except Exception as e:
            log(f"  ⚠ worker RSS 实测失败（{e}），退回常数 {WORKER_RSS_EST/1e6:.0f} MB")

    avail1 = psutil.virtual_memory().available
    b = mem_budget(n_samp, n_stk, workers, avail0, outdir, strict=False, log=log)
    log(f"  预算（与正式护栏同一函数）：主进程 {b['est']['total']/1e9:.2f} GB（实测 {peak/1e9:.2f}，"
        f"比值 {peak/max(b['est']['total'],1):.2f}）+ {workers}×{b['worker_rss']/1e6:.0f}MB "
        f"+ 余量 {b['reserve']/1e9:.2f} = {b['need']/1e9:.2f} GB；"
        f"上限 {b['limit']/1e9:.2f} GB（{MEM_AVAIL_RATIO:.0%} of {avail0/1e9:.2f}）")
    log(f"  需可用内存 ≥ {b['min_avail']/1e9:.2f} GB → "
        f"{'✅ 可运行' if b['ok'] else '❌ 不足'}")
    _atomic_text(outdir / "state" / "memtest.json", __import__("json").dumps(
        {"n_samp": n_samp, "n_stk": n_stk,
         "estimate_total": b["est"]["total"],
         "est_breakdown": {k: int(v) for k, v in b["est"].items() if k != "total"},
         "measured_main_peak_rss": peak, "rss_after_W": after_w, "rss_after": after,
         "avail_before": avail0, "avail_after": avail1,
         "workers": workers, "worker_rss": b["worker_rss"],
         "reserve": b["reserve"], "need": b["need"], "limit": b["limit"],
         "min_avail_required": b["min_avail"], "ok": b["ok"],
         "sec_block_stats": dt, "guard_function": "mem_budget()"},
        ensure_ascii=False, indent=2))
    return 0 if b["ok"] else 1


# ---------------------------------------------------------------------- CLI
def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="第三阶段全量回测执行器 V2.8")
    ap.add_argument("--start", default="2010-10-08")
    ap.add_argument("--end", default="2026-10-23")
    ap.add_argument("--block-days", type=int, default=60)
    ap.add_argument("--pad-days", type=int, default=40)
    ap.add_argument("--ic-step-min", type=int, default=5)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--out", default=str(ROOT / "output" / "backtest"))
    ap.add_argument("--stage", default="plan",
                    choices=["plan", "run", "finalize", "verify", "memtest",
                             "memguard", "all"])
    ap.add_argument("--resume", action="store_true")
    ap.add_argument("--fresh", action="store_true", help="清空派生结果后重跑")
    ap.add_argument("--strict-contiguity", action="store_true",
                    help="块号不连续时直接拒绝，而非自动作废后续块")
    ap.add_argument("--max-blocks", type=int, default=0)
    ap.add_argument("--limit-stocks", type=int, default=0)
    ap.add_argument("--allow-full-run", action="store_true")
    ap.add_argument("--init-data-baseline", action="store_true",
                    help="首次建立数据基线（缺基线时正式运行会拒绝）")
    ap.add_argument("--accept-data-change", action="store_true",
                    help="原始数据清单与已审计基线不一致时，显式确认继续")
    ap.add_argument("--fault-inject", default="none", choices=["none", "final_swap"],
                    help="故障注入（仅用于测试 final 切换的恢复能力）")
    args = ap.parse_args(argv)

    outdir = Path(args.out)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "blocks").mkdir(exist_ok=True)
    (outdir / "state").mkdir(exist_ok=True)
    logf = open(outdir / "run.log", "a", encoding="utf-8")

    def log(msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        print(line, flush=True)
        logf.write(line + "\n")
        logf.flush()

    if args.workers < 1:
        log(f"❌ workers 必须 >= 1（收到 {args.workers}）")
        return 2
    runner_sha_now = _sha16(Path(__file__).resolve())
    log(f"=== backtest_runner v{RUNNER_VERSION} sha={runner_sha_now} stage={args.stage} ===")
    RUNNER_SHA[0] = runner_sha_now
    cal = load_calendar()
    sel = cal[(cal >= np.datetime64(args.start)) & (cal <= np.datetime64(args.end))]
    universe = load_universe()
    if args.limit_stocks:
        universe = universe.head(args.limit_stocks).copy()
        universe["sidx"] = np.arange(len(universe), dtype=np.int32)

    blocks = [(i, min(i + args.block_days, len(sel))) for i in range(0, len(sel), args.block_days)]
    log(f"区间 {args.start}~{args.end}: {len(sel)} 交易日 -> {len(blocks)} 块 "
        f"(block={args.block_days}, pad={args.pad_days}, ic_step={args.ic_step_min}, "
        f"stocks={len(universe)}, workers={args.workers})")

    if args.stage in ("run", "all") and len(sel) > UNGUARDED_DAYS and not args.allow_full_run:
        log(f"❌ 待处理 {len(sel)} 交易日 > {UNGUARDED_DAYS}，需显式 --allow-full-run")
        return 2

    if args.stage == "memguard":
        # 只跑护栏判定（不做任何计算），用于与 memtest 的结论做端到端一致性对比
        n_samp = args.block_days * (N_MIN // args.ic_step_min)
        log(f"  memguard: 截面 {n_samp}×{len(universe)}，workers={args.workers}")
        try:
            r = _mem_guard(n_samp, len(universe), args.workers, log, outdir,
                           strict=(args.allow_full_run or len(sel) > UNGUARDED_DAYS),
                           expect=rss_config_key(args.workers, args.block_days,
                                                 args.ic_step_min,
                                                 _read_manifest_source_sha() or ""))
        except (MemoryError, RuntimeError) as e:
            log(f"❌ 护栏拒绝：{e}")
            return 1
        _atomic_text(outdir / "state" / "memguard.json", json.dumps(
            {"need": r["need"], "min_avail_required": r["min_avail"],
             "avail": r["avail"], "worker_rss": r["worker_rss"],
             "guard_function": "mem_budget()"}, ensure_ascii=False, indent=2))
        log(f"✅ 护栏通过（需可用 ≥{r['min_avail']/1e9:.2f} GB）")
        return 0

    if args.stage == "memtest":
        return memtest(outdir, args.block_days, args.ic_step_min, len(universe),
                       args.workers, log, universe=universe, cal=cal,
                       bench_ts=load_benchmark()[0], bench_ew=load_benchmark()[1])

    bench_ts, bench_ew = load_benchmark()
    src = build_source_manifest(log, accept_change=args.accept_data_change,
                                init_baseline=args.init_data_baseline,
                                strict=(args.allow_full_run or len(sel) > UNGUARDED_DAYS))
    fp = build_fingerprint(args, universe, len(sel), src["sha"])

    if args.stage == "verify":
        ok_w = verify_warmup(universe, cal, bench_ts, bench_ew, args.block_days,
                             args.pad_days, args.ic_step_min,
                             min(12, len(universe)), log, outdir)
        ok_e = verify_escalation(cal, bench_ts, bench_ew, args.block_days, log, outdir)
        return 0 if (ok_w and ok_e) else 1

    manifest_p = outdir / "manifest.json"
    ckpt = outdir / "checkpoint.jsonl"
    # 「已有结果」只认真正落地的进度：checkpoint 或块状态快照。
    # plan 阶段写的 manifest 不算，否则 plan -> run 会被自己的清单挡住。
    existing = ckpt.exists() or any((outdir / "state").glob("after_block_*.npz"))

    if args.stage == "plan":
        t0 = time.time()
        probe = blocks[len(blocks) // 2]
        i0 = probe[0]
        gpos = int(np.searchsorted(cal, sel[i0]))
        win_los_ns = [np.datetime64(pd.Timestamp(cal[0 if m == 0 else max(0, gpos - args.pad_days * m)]), "ns")
                      for m in WARM_TIERS]
        hi_ns = np.datetime64(pd.Timestamp(sel[probe[1] - 1]) + pd.Timedelta(hours=23, minutes=59), "ns")
        jobs = []
        for r in universe.head(min(20, len(universe))).itertuples(index=False):
            listing = None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns")
            proxy = None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns")
            jobs.append((int(r.sidx), r.symbol, r.exchange, listing, proxy,
                         tuple(np.asarray(w).astype("datetime64[us]") for w in win_los_ns),
                         hi_ns.astype("datetime64[us]"),
                         np.datetime64(pd.Timestamp(sel[i0]), "ns"), hi_ns,
                         sel[i0:probe[1]].astype("datetime64[D]"), N_MIN // args.ic_step_min))
        res = _run_jobs(jobs, bench_ts, bench_ew, args.ic_step_min, 1)
        okn = len([r for r in res if isinstance(r, StockResult)])
        per = (time.time() - t0) / max(len(jobs), 1)
        stock_blocks = len(blocks) * len(universe)
        total_h = stock_blocks * per / max(args.workers, 1) / 3600
        est = estimate_peak_bytes(args.block_days * (N_MIN // args.ic_step_min), len(universe))
        man = {"run_id": uuid.uuid4().hex[:12], "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "fingerprint": fp, "n_blocks": len(blocks),
               "trading_days": [str(pd.Timestamp(d).date()) for d in sel],
               "blocks": [{"block": b, "start": str(pd.Timestamp(sel[a]).date()),
                           "end": str(pd.Timestamp(sel[b2 - 1]).date()), "n_days": b2 - a}
                          for b, (a, b2) in enumerate(blocks)],
               "probe_valid": okn, "probe_stocks": len(jobs),
               "sec_per_stock_block": round(per, 4), "est_hours": round(total_h, 2),
               "mem_estimate_total": int(est["total"])}
        _atomic_text(manifest_p, json.dumps(man, ensure_ascii=False, indent=2))
        log(f"  探针: {okn}/{len(jobs)} 有效，{per*1000:.1f} ms/股票·块")
        log(f"  预估: {stock_blocks} 股票·块 / {args.workers} 进程 ≈ {total_h:.2f} 小时")
        log(f"  内存：估算主进程峰值 {est['total']/1e9:.2f} GB（需 memtest 实测确认）")
        log(f"  manifest -> {manifest_p}（run_id={man['run_id']}）")
        return 0

    if args.stage == "finalize":
        try:
            finalize(outdir, log, fault=args.fault_inject)
        except Exception:
            log(f"❌ finalize 失败\n{traceback.format_exc()}")
            return 1
        return 0

    # ---------------- run / all ----------------
    if existing and not args.resume:
        if args.fresh:
            for sub in ("blocks/ts_stats", "blocks/stock_beta", "blocks/beta_hist",
                        "blocks/worker_errors", "state", "final"):
                d = outdir / sub
                if d.exists():
                    for p in d.glob("*"):
                        if p.is_file():
                            p.unlink()
            for p in (ckpt, manifest_p):
                if p.exists():
                    p.unlink()
            log("  --fresh：已清空派生结果")
            existing = False
        else:
            log("❌ 输出目录已有 checkpoint/manifest 且未加 --resume：拒绝启动"
                "（--resume 续跑 / --fresh 重跑 / 换 --out）")
            return 3

    if args.resume:
        if not manifest_p.exists():
            log("❌ --resume 但缺 manifest.json，无法核对指纹")
            return 3
        man = json.loads(manifest_p.read_text(encoding="utf-8"))
        if man["fingerprint"] != fp:
            diff = {k: (man["fingerprint"].get(k), v) for k, v in fp.items()
                    if man["fingerprint"].get(k) != v}
            log(f"❌ 指纹不匹配，拒绝续跑：{diff}")
            return 3
        run_id = man["run_id"]
        log(f"  指纹核对通过，run_id={run_id}")
    else:
        run_id = uuid.uuid4().hex[:12]
        man = {"run_id": run_id, "created": time.strftime("%Y-%m-%d %H:%M:%S"),
               "fingerprint": fp, "n_blocks": len(blocks),
               "trading_days": [str(pd.Timestamp(d).date()) for d in sel],
               "blocks": [{"block": b, "start": str(pd.Timestamp(sel[a]).date()),
                           "end": str(pd.Timestamp(sel[b2 - 1]).date()), "n_days": b2 - a}
                          for b, (a, b2) in enumerate(blocks)]}
        _atomic_text(manifest_p, json.dumps(man, ensure_ascii=False, indent=2))
        log(f"  新建运行 run_id={run_id}")

    done = {}
    for c in _read_checkpoint(outdir):
        if c.get("run_id") == run_id:
            done[int(c["block"])] = c
    start_block = 0
    while start_block in done:
        start_block += 1
    stale = sorted(b for b in done if b >= start_block)
    if stale:
        if args.strict_contiguity:
            log(f"❌ 块号不连续：第一个缺口 = {start_block}，其后已完成块 {stale[:8]}…；"
                f"--strict-contiguity 下拒绝运行")
            return 4
        log(f"  ⚠ 块号不连续：第一个缺口 = {start_block}，作废其后已完成块 {stale}")
        for b in stale:
            for p in (outdir / "blocks" / "ts_stats" / f"block_{b:05d}.parquet",
                      outdir / "blocks" / "stock_beta" / f"block_{b:05d}.parquet",
                      outdir / "blocks" / "beta_hist" / f"block_{b:05d}.npz",
                      outdir / "blocks" / "worker_errors" / f"block_{b:05d}.parquet"):
                if p.exists():
                    p.unlink()
            done.pop(b, None)
        keep = [c for c in _read_checkpoint(outdir)
                if c.get("run_id") != run_id or int(c["block"]) < start_block]
        _atomic_text(ckpt, "".join(json.dumps(c, ensure_ascii=False) + "\n" for c in keep))
        log(f"  checkpoint 已截断到 {start_block} 块")

    write_universe_snapshot(outdir, universe)

    prev_buckets = None
    if start_block > 0:
        sp = outdir / "state" / f"after_block_{start_block-1:05d}.npz"
        if not sp.exists():
            log(f"❌ 缺状态快照 {sp.name}，无法从块 {start_block} 续跑（--fresh 或修复快照）")
            return 4
        try:
            prev_buckets = load_snapshot(sp, run_id, start_block - 1, len(universe),
                                         fp_digest(fp))
        except Exception as e:
            log(f"❌ 快照校验失败：{e}")
            return 4
        log(f"  从快照 {sp.name} 恢复分组状态 {prev_buckets.shape}（meta 与当前运行一致）")
    else:
        log("  从零开始（无前置分组状态）")

    seen_p = outdir / "state" / "seen.npz"
    seen = {}
    if start_block > 0 and seen_p.exists():
        with np.load(seen_p) as z:
            seen = {int(y): z["flags"][i].copy() for i, y in enumerate(z["years"])}
    for y in range(int(args.start[:4]) - 1, int(args.end[:4]) + 2):
        seen.setdefault(int(y), np.zeros(len(universe), dtype=bool))

    t_all = time.time()
    ran = 0
    truncated = False
    for bi, (i0, i1) in enumerate(blocks):
        if bi < start_block:
            continue
        if args.max_blocks and ran >= args.max_blocks:
            log(f"  达到 --max-blocks={args.max_blocks}，停止")
            truncated = True
            break
        bd = sel[i0:i1]
        gpos = int(np.searchsorted(cal, bd[0]))
        win_los_ns = [np.datetime64(pd.Timestamp(cal[0 if m == 0 else max(0, gpos - args.pad_days * m)]), "ns")
                      for m in WARM_TIERS]
        t0 = time.time()
        log(f"  [block {bi+1}/{len(blocks)}] {bd[0]}~{bd[-1]} ({len(bd)}d) "
            f"预热档位 {WARM_TIERS}")
        try:
            stats, last_bucket, mig, diag = run_block(
                bi, bd, win_los_ns, universe, bench_ts, bench_ew, args.ic_step_min,
                args.workers, outdir, prev_buckets, seen, run_id, log,
                strict_mem=(args.allow_full_run or len(sel) > UNGUARDED_DAYS),
                mem_expect=rss_config_key(args.workers, args.block_days,
                                          args.ic_step_min, src["sha"]))
        except Exception:
            log(f"  ❌ block {bi} 失败\n{traceback.format_exc()}")
            return 1
        prev_buckets = last_bucket
        _atomic_npz(outdir / "state" / f"after_block_{bi:05d}.npz", b=last_bucket,
                    meta=np.array([snapshot_meta(run_id, bi, len(universe), fp_digest(fp))]))
        ys = sorted(seen)
        _atomic_npz(seen_p, years=np.array(ys, np.int32),
                    flags=np.stack([seen[y] for y in ys]))
        rec = {"run_id": run_id, "block": bi, "start": str(bd[0]), "end": str(bd[-1]),
               "n_days": int(len(bd)), "n_ts": int(len(stats)),
               "sec": round(time.time() - t0, 2),
               "state_after": f"after_block_{bi:05d}.npz",
               "bucket_migration_mean": float(np.nanmean(mig)) if len(mig) else None,
               "n_ok": diag["n_ok"], "n_nodata": diag["n_nodata"],
               "n_err": diag["n_err"], "err_rate": diag["err_rate"],
               "peak_rss": diag["peak_rss"], "mem_need": diag["mem_need"]}
        _append_jsonl(ckpt, rec)
        log(f"    完成 {rec['sec']}s, 时点 {rec['n_ts']}, 迁移率均值 "
            f"{rec['bucket_migration_mean']}, 累计 {(time.time()-t_all)/60:.1f} min")
        ran += 1

    log(f"本次跑了 {ran} 块，总耗时 {(time.time()-t_all)/60:.1f} min")
    if args.stage == "all":
        if truncated:
            log("⚠ 因 --max-blocks 截断，跳过 finalize（不得对部分结果出正式汇总）")
            return 0
        try:
            finalize(outdir, log, fault=args.fault_inject)
        except Exception:
            log(f"❌ finalize 失败\n{traceback.format_exc()}")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
