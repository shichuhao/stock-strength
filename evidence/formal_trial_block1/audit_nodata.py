"""NODATA 逐股审计（V2.8 试运行 Block 1）.

原则：**不重实现流水线**，直接调用执行器自身的 `_process_stock`，
拿它返回的原因码作为唯一事实来源；另用 `_prepared_bars(trace=...)` 取每档计数。
这样审计结论与运行期在构造上一致；若分布对不上，那就是真问题。

输入：output/formal_trial_block1/ 的产物（manifest / checkpoint / stock_beta / universe 快照）。
输出：output/formal_trial_block1/nodata_audit.csv + 控制台摘要。
"""
from __future__ import annotations

import json
import multiprocessing as mp
import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
import backtest_runner as R  # noqa: E402

OUT = ROOT / "output" / "formal_trial_block1"


def _file(p: Path) -> tuple[bool, int]:
    return (p.exists(), p.stat().st_size if p.exists() else 0)


def audit_one(pack: dict) -> dict:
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

    # 每档计数：与 _prepared_bars 内部同源；再用同一次调用拿到逐股数量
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
        # 采样与 beta 有限性（与 _process_stock 同规则）
        step = pack["step"]; nslot = pack["nslot"]
        t64 = ts2.astype("datetime64[ns]")
        in_blk = (t64 >= job[7]) & (t64 <= job[8])
        miv = R._MIN_IDX[np.clip((t64.astype("datetime64[m]").astype(np.int64) % (24 * 60)),
                                 0, 24 * 60)]
        bd = job[9].astype("int64")
        date_i = t64.astype("datetime64[D]").astype("int64")
        dp = np.searchsorted(bd, date_i)
        okd = dp < len(bd)
        okd[okd] = bd[dp[okd]] == date_i[okd]
        samp = in_blk & okd & (miv >= 0) & (miv % step == 0)
        rec["sampled_rows"] = int(samp.sum())
        if rec["sig_rows"]:
            beta = pd.Series(np.nan, index=pd.DatetimeIndex(pd.to_datetime(ts2)))
            sg = sig.set_index("timestamp")
            beta.loc[sg.index] = sg["beta"].to_numpy()
            bv = beta.to_numpy(np.float64)[np.nonzero(samp)[0]] if samp.any() else np.array([])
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

    # 唯一事实来源：执行器自己的判定
    out = R._process_stock(job)
    if isinstance(out, tuple):
        rec["reason"] = out[3]
        rec["sidx_check"] = int(out[1])
        rec["sampled_rows"] = ""
        rec["finite_beta"] = ""
    else:
        rec["reason"] = "UNEXPECTED_OK"
        rec["sidx_check"] = int(out.sidx)
        rec["sampled_rows"] = int(out.grow.size)
        rec["finite_beta"] = int(out.beta_n)
    return rec


def main() -> int:
    man = json.loads((OUT / "manifest.json").read_text(encoding="utf-8"))
    ck = [json.loads(x) for x in (OUT / "checkpoint.jsonl").read_text(encoding="utf-8").splitlines()
          if x.strip()][0]
    fp = man["fingerprint"]
    snap = pd.read_parquet(OUT / "state" / "universe.parquet")
    uni = R.load_universe()
    assert len(uni) == len(snap) and (uni["sidx"].to_numpy() == snap["sidx"].to_numpy()).all()
    sb = pd.read_parquet(OUT / "blocks" / "stock_beta" / "block_00000.parquet", columns=["sidx"])

    have = set(int(x) for x in sb["sidx"])
    miss = uni[~uni["sidx"].isin(have)]
    print(f"股票池 {len(uni)} / 有效 {len(have)} / 无数据 {len(miss)} / checkpoint n_ok={ck['n_ok']}")
    assert len(have) == int(ck["n_ok"]) and len(have) + len(miss) == len(uni)

    cal = R.load_calendar()
    bts, bew = R.load_benchmark()
    step = int(fp["ic_step_min"])
    nslot = R.N_MIN // step
    blk = [pd.Timestamp(d) for d in man["trading_days"]]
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
                      "job": job, "blk_start": blk[0],
                      "step": step, "nslot": nslot})

    ctx = mp.get_context("spawn")
    with ctx.Pool(processes=4, initializer=R._init_worker, initargs=(bts, bew, step)) as pool:
        rows = pool.map(audit_one, packs, chunksize=4)

    df = pd.DataFrame(rows).sort_values(["reason", "symbol"]).reset_index(drop=True)
    df.to_csv(OUT / "nodata_audit.csv", index=False, encoding="utf-8-sig")

    print("\n=== 原因分布（直接调用执行器判定）===")
    print(df["reason"].value_counts().to_string())
    exp = {"no_sampled_bar_in_block": 259, "signals_empty": 6, "no_bars": 4}
    got = {k: int(v) for k, v in df["reason"].value_counts().items()}
    ok = (got == exp) and len(df) == 269
    print(f"运行期日志：{exp}")
    print(f"复现一致：{ok}（重放 {len(df)} 只）")

    print("\n=== 按 universe_status 分组 ===")
    print(pd.crosstab(df["reason"], df["universe_status"].fillna("(空)")).to_string())
    print("\n=== 数据是否在块起点前结束 ===")
    print(pd.crosstab(df["reason"], df["last_ts_before_block"]).to_string())

    non_d = df[df["universe_status"] != "D"]
    print(f"\n=== 非 D 状态无数据：{len(non_d)} 只 ===")
    cols = ["symbol", "exchange", "listing_date", "last_timestamp", "records",
            "hf_exists", "gap_exists", "max_n_pre", "last_ts_before_block", "reason"]
    if len(non_d):
        print(non_d[cols].to_string(index=False))

    print("\n=== 结论 ===")
    print(f"无数据 {len(df)} 只中：D 状态 {int((df.universe_status=='D').sum())} 只、"
          f"非 D {len(non_d)} 只；块起点前数据已结束 {int(df.last_ts_before_block.sum())} 只")
    print(f"hf 文件缺失 {int((~df.hf_exists).sum())} 只；存在 GAP 文件 {int(df.gap_exists.sum())} 只")
    unexpected = df[df["reason"] == "UNEXPECTED_OK"]
    print(f"重放异常（本应无数据却算出结果）：{len(unexpected)} 只")
    return 0 if ok and len(unexpected) == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
