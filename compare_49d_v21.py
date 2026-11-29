"""49 天重叠窗口：全市场等权基准 vs 沪深300 对照 + LOO 评估（第二阶段）.

用途（经 Shi 批准）:
  - 2010~2026 长周期只做模型 B（等权基准）
  - A（沪深300）/ C（双基准）仅在 49 天窗口对照，不外推长期结论
  - 评估 Leave-One-Out 基准: r_m,-i = (sum_return - r_i) / (n_valid - 1)

输入:
  output/benchmark_minute_v2.parquet     （benchmark_builder.py 产出）
  F:/new_tdx/vipdoc/sh/minline/sh000300.lc1

输出:
  output/compare_49d_v2.csv              对照统计
  output/loo_evaluation_v2.csv           LOO 评估结果
  stdout                              摘要（写入 compare_49d.log）
"""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "src"))
from importer import read_lc1  # noqa: E402
from benchmark_builder_v21 import compute_minute_returns, MINUTES  # noqa: E402

OUT = ROOT / "output"
BENCH = OUT / "benchmark_minute_v2.parquet"
HS300 = Path("F:/new_tdx/vipdoc/sh/minline/sh000300.lc1")
WIN_START = pd.Timestamp("2026-08-10")
WIN_END = pd.Timestamp("2026-10-23 15:00")


def main() -> int:
    if not BENCH.exists():
        print(f"missing {BENCH}; run benchmark_builder.py first")
        return 1

    bm = pd.read_parquet(BENCH)
    bm = bm[(bm.timestamp >= WIN_START) & (bm.timestamp <= WIN_END)]
    h3 = read_lc1(str(HS300), symbol="000300")
    h3 = h3[(h3.timestamp >= WIN_START) & (h3.timestamp <= WIN_END)].copy()
    h3["r300"] = np.log(h3.close / h3.close.shift(1))
    h3.loc[h3.date != h3.date.shift(1), "r300"] = np.nan
    h3 = h3.set_index("timestamp")

    d = bm.set_index("timestamp").join(h3[["r300"]], how="inner")
    d = d[d.ew_return.notna() & d.r300.notna()]
    if d.empty:
        print("no overlap")
        return 1

    # --- 基准相关性 / 差异 ---
    corr = d.ew_return.corr(d.r300)
    ols_beta = np.polyfit(d.r300, d.ew_return, 1)[0]
    diff = d.ew_return - d.r300
    summary = pd.DataFrame([{
        "window": f"{WIN_START.date()} ~ {WIN_END.date()}",
        "n_minutes": len(d),
        "corr_ew_hs300": corr,
        "ew_vs_hs300_beta": ols_beta,
        "mean_ew": d.ew_return.mean(),
        "mean_hs300": d.r300.mean(),
        "mean_diff": diff.mean(),
        "std_diff": diff.std(),
        "max_abs_diff": diff.abs().max(),
        "ew_annualized_vol": d.ew_return.std() * np.sqrt(240 * 244),
        "hs300_annualized_vol": d.r300.std() * np.sqrt(240 * 244),
    }])
    summary.to_csv(OUT / "compare_49d_v21.csv", index=False, encoding="utf-8-sig")
    print("[49d 对照]")
    print(summary.T.to_string())

    # --- LOO 评估 ---
    # 对样本股票计算 r_m,-i 与 r_m 的差异分布
    rows = []
    sample = ["600519", "601318", "000858", "000001", "300454", "002557"]
    for sym in sample:
        ex = "SH" if sym.startswith("6") else "SZ"
        p = Path(f"O:/data/hf-ashare-1min-gap/{ex}/{sym}.parquet")
        if not p.exists():
            continue
        # R3: 用 V21 统一收益计算（1分钟 + 同session + 排序去重），
        # 保证个券 r_i 与基准 sum_return 使用完全相同的收益定义
        tb = pd.read_parquet(p, columns=["timestamp", "close", "volume"])
        ts = tb["timestamp"].to_numpy()
        cl = tb["close"].to_numpy().astype(float)
        vo = tb["volume"].to_numpy().astype(float)
        mod = (ts.astype("datetime64[m]").astype(np.int64) % (24 * 60)).astype(np.int32)
        keep = np.isin(mod, MINUTES)
        res = compute_minute_returns(ts[keep], cl[keep], vo[keep], mod[keep])
        ri = pd.Series(res["r"], index=pd.DatetimeIndex(res["ts"]), name="r_i")
        ri = ri[ri.notna()]
        # 只保留个券有效（valid=True）的收益，与基准 cnt 完全一致
        valid_ts = pd.DatetimeIndex(res["ts"][res["valid"]])
        ri = ri.loc[ri.index.intersection(valid_ts)]

        j = d[["ew_return", "sum_return", "n_valid"]].join(ri, how="inner")
        j = j[j.n_valid > 1]
        if j.empty:
            continue
        loo = (j.sum_return - j.r_i) / (j.n_valid - 1)
        delta = loo - j.ew_return
        rows.append({
            "symbol": sym,
            "n": len(j),
            "mean_n_valid": j.n_valid.mean(),
            "mean_abs_delta": delta.abs().mean(),
            "p99_abs_delta": delta.abs().quantile(0.99),
            "max_abs_delta": delta.abs().max(),
            "corr_loo_ew": loo.corr(j.ew_return),
            "method": "V21 compute_minute_returns (1min+same_session+dedup)",
        })
    loo_df = pd.DataFrame(rows)
    loo_df.to_csv(OUT / "loo_evaluation_v21.csv", index=False, encoding="utf-8-sig")
    print("\n[LOO 评估]")
    print(loo_df.to_string(index=False))
    if not loo_df.empty:
        print(f"\n结论: 等权基准含自身的影响量级 mean|Δ|={loo_df.mean_abs_delta.mean():.6f} "
              f"(约 {loo_df.mean_abs_delta.mean()/loo_df.mean_n_valid.mean():.4%} of 1/N), "
              f"corr(LOO, EW)={loo_df.corr_loo_ew.mean():.6f}")
        print("建议: 16 年回测使用 sum_return + n_valid 实时构造 LOO 基准（O(1) 成本），"
              "不必预生成全量 LOO 序列。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
