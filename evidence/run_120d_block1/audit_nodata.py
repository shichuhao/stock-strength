"""NODATA 逐股审计（V2.8 试运行 Block 1）.

原则：**不重实现流水线**。原因码直接取自执行器 `backtest_runner._process_stock()` 的返回值；
`bars` / `valid_bars` / `sig_rows` / `sampled_rows` / `finite_beta` 是审计脚本的**辅助诊断量**，
不参与判定，也不会因为判定为 NODATA 而被清空。

两种用法：
  1) 在仓库根目录（有 output/formal_trial_block1）：
       python audit_nodata.py
  2) 从 evidence 副本复算（产物在 evidence/，原始分钟数据仍在本地磁盘）：
       python evidence/formal_trial_block1/audit_nodata.py \
           --repo . \
           --evidence-dir evidence/formal_trial_block1 \
           --hf-root O:/data/hf-ashare-1min/data/stock_1m \
           --gap-root O:/data/hf-ashare-1min-gap \
           --meta O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv \
           --benchmark output/benchmark_minute_v2.parquet

运行前提：本地存在 HF/GAP 分钟数据与 V2 基准 parquet（43.93 GB 原始数据不入 Git）。
只做"离库核对"（不重放计算）时，直接读 nodata_audit.csv 即可。
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent


def parse_args():
    ap = argparse.ArgumentParser(description="NODATA 逐股审计")
    ap.add_argument("--repo", default=str(ROOT), help="仓库根目录（含 backtest_runner.py）")
    ap.add_argument("--evidence-dir", default=None,
                    help="含 manifest/stock_beta/universe 的目录；默认 <repo>/output/formal_trial_block1")
    ap.add_argument("--hf-root", default=None)
    ap.add_argument("--gap-root", default=None)
    ap.add_argument("--meta", default=None)
    ap.add_argument("--benchmark", default=None)
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--block-index", type=int, default=0, help="要审计的块号（默认 0）")
    ap.add_argument("--out-csv", default=None)
    return ap.parse_args()


def _file(p: Path) -> tuple[bool, int]:
    return (p.exists(), p.stat().st_size if p.exists() else 0)


def audit_one(pack: dict) -> dict:
    import backtest_runner as R
    r = pack["row"]
    job = tuple(pack["job"])
    rec = dict(r)
    ex, sym = r["exchange"], r["symbol"]

    hf_ok, hf_sz = _file(R.HF / ex / f"{sym}.parquet")
    gap_ok, gap_sz = _file(R.GAP / ex / f"{sym}.parquet")
    rec.update(hf_exists=hf_ok, hf_bytes=hf_sz, gap_exists=gap_ok, gap_bytes=gap_sz)
    lt = r.get("last_timestamp")
    rec["last_ts_before_block"] = bool(lt is not None and
                                       pd.Timestamp(lt) < pd.Timestamp(pack["blk_start"]))

    tr: list = []
    o = R._prepared_bars(sym, ex, job[5], job[6], job[7], job[3], job[4], trace=tr)
    rec["tier_trace"] = json.dumps(tr)
    rec["tiers_tried"] = len(tr)
    rec["max_n_pre"] = max((n for _t, n in tr), default=0)

    if o is None:
        rec.update(bars=0, valid_bars=0, sig_rows=0, sampled_rows=0, finite_beta=0,
                   tier_used=-1, fine_reason="no_bars_at_all")
    else:
        res, ts2, cl2, vo2, info = o
        rec["bars"] = int(len(ts2))
        rec["valid_bars"] = int(np.asarray(res["valid"]).sum())
        rec["tier_used"] = int(info["tier"])
        rec["warm_full"] = bool(info["warm_full"])
        sig = R.compute_signals_v2(ts2, cl2, vo2, R._bench_df())
        rec["sig_rows"] = int(len(sig))

        t64 = ts2.astype("datetime64[ns]")
        in_blk = (t64 >= job[7]) & (t64 <= job[8])
        miv = R._MIN_IDX[np.clip((t64.astype("datetime64[m]").astype(np.int64) % (24 * 60)),
                                 0, 24 * 60)]
        bd = job[9].astype("int64")
        date_i = t64.astype("datetime64[D]").astype("int64")
        dp = np.searchsorted(bd, date_i)
        okd = dp < len(bd)
        okd[okd] = bd[dp[okd]] == date_i[okd]
        samp = in_blk & okd & (miv >= 0) & (miv % pack["step"] == 0)
        rec["sampled_rows"] = int(samp.sum())
        if rec["sig_rows"] and samp.any():
            beta = pd.Series(np.nan, index=pd.DatetimeIndex(pd.to_datetime(ts2)))
            sg = sig.set_index("timestamp")
            beta.loc[sg.index] = sg["beta"].to_numpy()
            bv = beta.to_numpy(np.float64)[np.nonzero(samp)[0]]
            rec["finite_beta"] = int(np.isfinite(bv).sum())
        else:
            rec["finite_beta"] = 0

        if rec["valid_bars"] == 0:
            rec["fine_reason"] = "bars_but_zero_valid_minutes"
        elif rec["sig_rows"] == 0:
            rec["fine_reason"] = "signals_empty"
        elif rec["sampled_rows"] == 0:
            rec["fine_reason"] = "no_sampled_bar_in_block"
        elif rec["finite_beta"] == 0:
            rec["fine_reason"] = "no_finite_beta_in_block"
        else:
            rec["fine_reason"] = "HAS_DATA"

    # 判定来源：执行器本身。辅助诊断量保留，不因 NODATA 判定而清空
    out = R._process_stock(job)
    if isinstance(out, tuple):
        rec["reason"] = out[3]
        rec["sidx_check"] = int(out[1])
    else:
        rec["reason"] = "UNEXPECTED_OK"
        rec["sidx_check"] = int(out.sidx)
    rec["reason_source"] = "backtest_runner._process_stock"
    return rec


def main() -> int:
    a = parse_args()
    repo = Path(a.repo).resolve()
    sys.path.insert(0, str(repo))
    import backtest_runner as R  # noqa: E402

    if a.hf_root:
        R.HF = Path(a.hf_root)
    if a.gap_root:
        R.GAP = Path(a.gap_root)
    if a.meta:
        R.META = Path(a.meta)
    if a.benchmark:
        R.BENCH = Path(a.benchmark)

    ev = Path(a.evidence_dir) if a.evidence_dir else repo / "output" / "formal_trial_block1"
    ev = ev.resolve()
    out_csv = Path(a.out_csv) if a.out_csv else ev / "nodata_audit.csv"
    print(f"repo     = {repo}\nevidence = {ev}\nHF={R.HF}\nGAP={R.GAP}\nbench={R.BENCH}")
    for p in (ev / "manifest.json", ev / "checkpoint.jsonl",
              ev / "blocks/stock_beta/block_00000.parquet", ev / "state/universe.parquet"):
        if not p.exists():
            raise SystemExit(f"缺文件：{p}")

    man = json.loads((ev / "manifest.json").read_text(encoding="utf-8"))
    ck_all = [json.loads(x) for x in (ev / "checkpoint.jsonl").read_text(encoding="utf-8")
              .splitlines() if x.strip()]
    BI = int(a.block_index)
    ck = next((c for c in ck_all if int(c["block"]) == BI), None)
    if ck is None:
        raise SystemExit(f"checkpoint 中没有 block {BI} 的记录（已有块："
                         f"{[c['block'] for c in ck_all]}）")
    fp = man["fingerprint"]
    snap = pd.read_parquet(ev / "state" / "universe.parquet")
    uni = R.load_universe()
    BI = int(a.block_index)
    sb = pd.read_parquet(ev / "blocks" / "stock_beta" / f"block_{BI:05d}.parquet",
                         columns=["sidx"])

    # ---- 逐行身份映射校验：只比 sidx 不够，必须 sidx+symbol+exchange 全部逐行相等 ----
    if len(uni) != len(snap):
        raise SystemExit(f"股票池长度不一致：load_universe()={len(uni)} vs 快照={len(snap)}")
    for col in ("sidx", "symbol", "exchange"):
        if col not in snap.columns:
            raise SystemExit(f"快照缺列 {col}，无法做身份校验")
        x = uni[col].astype(str).to_numpy()
        y = snap[col].astype(str).to_numpy()
        if not (x == y).all():
            bad = np.nonzero(x != y)[0][:5]
            raise SystemExit(f"{col} 逐行不一致，前几处索引 {bad.tolist()}："
                             f"{[(x[i], y[i]) for i in bad]}")
    print(f"身份映射校验通过：sidx / symbol / exchange 三者逐行相等（{len(uni)} 行）")

    have = set(int(x) for x in sb["sidx"])
    miss = uni[~uni["sidx"].isin(have)]
    print(f"股票池 {len(uni)} / 有效 {len(have)} / 无数据 {len(miss)} / checkpoint n_ok={ck['n_ok']}")
    assert len(have) == int(ck["n_ok"]) and len(have) + len(miss) == len(uni)

    cal = R.load_calendar()
    bts, bew = R.load_benchmark()
    step = int(fp["ic_step_min"])
    nslot = R.N_MIN // step
    # 多块 manifest：必须按 --block-index 切出该块的交易日窗口
    # （此前取全部交易日当窗口，导致重放窗口与运行期不一致）
    bd_len = int(fp["block_days"])
    blk = [pd.Timestamp(d) for d in man["trading_days"][BI * bd_len:(BI + 1) * bd_len]]
    gpos = int(np.searchsorted(cal, np.datetime64(blk[0].date(), "D")))
    win_los_ns = [np.datetime64(cal[0 if m == 0 else max(0, gpos - int(fp["pad_days"]) * m)], "ns")
                  for m in R.WARM_TIERS]
    hi = np.datetime64(blk[-1] + pd.Timedelta(hours=23, minutes=59), "ns")
    blk_lo = np.datetime64(blk[0], "ns")
    bdays = np.array([d.date() for d in blk], dtype="datetime64[D]")

    packs = []
    for r in miss.itertuples(index=False):
        job = (int(r.sidx), r.symbol, r.exchange,
               None if pd.isna(r.listing_date) else np.datetime64(r.listing_date, "ns"),
               None if pd.isna(r.delisting_proxy) else np.datetime64(r.delisting_proxy, "ns"),
               tuple(np.asarray(w).astype("datetime64[us]") for w in win_los_ns),
               hi.astype("datetime64[us]"), blk_lo, hi, bdays, nslot)
        packs.append({"row": {"symbol": r.symbol, "exchange": r.exchange,
                              "universe_status": (None if pd.isna(r.universe_status)
                                                  else str(r.universe_status)),
                              "listing_date": (None if pd.isna(r.listing_date)
                                               else str(pd.Timestamp(r.listing_date).date())),
                              "last_timestamp": (None if pd.isna(r.last_timestamp)
                                                 else str(r.last_timestamp)),
                              "delisting_proxy": (None if pd.isna(r.delisting_proxy)
                                                  else str(pd.Timestamp(r.delisting_proxy).date())),
                              "records": (int(r.records) if not pd.isna(r.records) else -1)},
                      "job": job, "blk_start": blk[0], "step": step, "nslot": nslot})

    ctx = mp.get_context("spawn")
    with ctx.Pool(processes=a.workers, initializer=R._init_worker,
                  initargs=(bts, bew, step)) as pool:
        rows = pool.map(audit_one, packs, chunksize=2)

    df = pd.DataFrame(rows).sort_values(["reason", "symbol"]).reset_index(drop=True)
    df.to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"\n写出 {out_csv}")

    print("\n=== 原因分布（直接调用执行器判定）===")
    print(df["reason"].value_counts().to_string())
    got = {k: int(v) for k, v in df["reason"].value_counts().items()}
    # 期望值取自本次运行的 run.log（不同块分布本就不同，不能硬编码）
    import re
    log_txt = (ev / "run.log").read_text(encoding="utf-8", errors="replace")
    hits = re.findall(r"无数据原因：([^\n]+)", log_txt)
    exp: dict[str, int] = {}
    if hits:
        picked = hits[BI] if BI < len(hits) else hits[-1]
        for kv in picked.split(","):
            k, _, v = kv.strip().partition("=")
            if k and v.strip().isdigit():
                exp[k] = int(v.strip())
    exp_total = int(ck["n_nodata"])
    ok = (got == exp) and len(df) == exp_total
    print(f"运行日志期望：{exp}（合计 {exp_total}）")
    print(f"复现一致：{ok}（重放 {len(df)} 只）")

    print("\n=== 细分原因 ===")
    print(df["fine_reason"].value_counts().to_string())
    print("\n=== 辅助诊断量（不得为空）===")
    for c in ("bars", "valid_bars", "sig_rows", "sampled_rows", "finite_beta"):
        print(f"  {c:14s} 非空 {int(df[c].notna().sum())}/{len(df)}")

    print("\n=== 按 universe_status ===")
    print(pd.crosstab(df["reason"], df["universe_status"].fillna("(空)")).to_string())
    print(f"\n全部 last_timestamp 早于块起点：{bool(df.last_ts_before_block.all())}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
