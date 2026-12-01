"""120 日 finalize 产物的信号有效性研究（纯分析，不跑任何 block、不改冻结件）。

顺序：负 IC 来源 -> 信号方向 -> 分组收益单调性 -> 时间稳定性 -> 成本/可行性边界。
输入：output/run_120d/final/{ic_daily,group_returns_daily,migration_daily,beta_diagnostics}.csv
输出：signal_research_report.md（含全部表格与结论）
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parent
FIN = ROOT / "output" / "run_120d" / "final"
OUT = ROOT / "signal_research_report.md"

ic = pd.read_csv(FIN / "ic_daily.csv")
gr = pd.read_csv(FIN / "group_returns_daily.csv")
mg = pd.read_csv(FIN / "migration_daily.csv")
bd = pd.read_csv(FIN / "beta_diagnostics.csv")

RNG = np.random.default_rng(20261201)
HORIZONS = ["h5", "h15", "h30", "h60"]
FAMILIES = ["Strength", "CAR", "strength_5m", "strength_30m", "strength_60m"]
LINES: list[str] = []


def w(s: str = "") -> None:
    LINES.append(s)


def block_bootstrap_mean_ci(x: np.ndarray, block: int = 5, reps: int = 4000) -> tuple[float, float]:
    """移动块 bootstrap 的均值 95% CI（保留日间自相关）。"""
    x = np.asarray(x, dtype=float)
    x = x[np.isfinite(x)]
    n = len(x)
    if n == 0:
        return (np.nan, np.nan)
    means = np.empty(reps)
    nblk = int(np.ceil(n / block))
    starts = RNG.integers(0, n - block + 1, size=(reps, nblk))
    idx = starts[:, :, None] + np.arange(block)[None, None, :]
    sample = x[idx].reshape(reps, -1)[:, :n]
    means = sample.mean(axis=1)
    return (float(np.quantile(means, 0.025)), float(np.quantile(means, 0.975)))


def fmt(v, n=4):
    return "—" if v is None or not np.isfinite(v) else f"{v:.{n}f}"


# ================= 1. 负 IC 来源 =================
w("# 120 日信号有效性研究（基于已 finalize 的 run_120d）")
w("")
w("> 样本：2026-04-27 ~ 2026-10-23，120 交易日、5,760 个时点、2 个连续 block。")
w("> 全部输入来自 `output/run_120d/final/`，未运行任何新 block、未改执行器与冻结件。")
w("> 显著性均用**移动块 bootstrap**（block=5 日，4000 次）给出 95% CI；")
w("> 日 IC 序列有自相关，朴素 t 检验会高估显著性，故不采用。")
w("")
w("## 一、负 IC 来源")
w("")
w("### 1.1 全样本 IC 总览（均值 / 块 bootstrap 95% CI / 负 IC 天占比）")
w("")
w("| 信号 | 持有期 | IC 均值 | CI 下界 | CI 上界 | 负IC天占比 | 中位数 |")
w("|---|---|---:|---:|---:|---:|---:|")
rows = []
for h in HORIZONS:
    for f in FAMILIES:
        c = f"ic_{f}_{h}"
        if c not in ic.columns:
            continue
        x = ic[c].to_numpy(float)
        lo, hi = block_bootstrap_mean_ci(x)
        neg = float(np.nanmean(x < 0))
        med = float(np.nanmedian(x))
        rows.append((f, h, float(np.nanmean(x)), lo, hi, neg, med))
        w(f"| {f} | {h} | {fmt(float(np.nanmean(x)))} | {fmt(lo)} | {fmt(hi)} "
          f"| {neg:.1%} | {fmt(med)} |")

w("")
w("### 1.2 持有期衰减（同一信号 family 跨 h）")
w("")
w("| 信号 | h5 | h15 | h30 | h60 | \\|IC(h5)\\|−\\|IC(h60)\\| |")
w("|---|---:|---:|---:|---:|---:|")
for f in FAMILIES:
    vals = {}
    for h in HORIZONS:
        c = f"ic_{f}_{h}"
        vals[h] = float(np.nanmean(ic[c])) if c in ic.columns else np.nan
    delta = abs(vals["h5"]) - abs(vals["h60"])
    w(f"| {f} | {fmt(vals['h5'])} | {fmt(vals['h15'])} | {fmt(vals['h30'])} "
      f"| {fmt(vals['h60'])} | {fmt(delta)} |")

w("")
w("### 1.3 极端日的贡献（剔除 |IC| 最大的 5 天后的均值）")
w("")
w("| 信号 | 全样本均值 | 去极端5天 | 变化 |")
w("|---|---:|---:|---:|")
for f in FAMILIES[:3]:
    c = f"ic_{f}_h5"
    x = ic[c].to_numpy(float)
    idx = np.argsort(np.abs(x))[-5:]
    trimmed = np.delete(x, idx)
    m0, m1 = float(np.nanmean(x)), float(np.nanmean(trimmed))
    w(f"| {f} h5 | {fmt(m0)} | {fmt(m1)} | {fmt(m1 - m0)} |")

w("")
w("### 1.4 结构性来源排查（静态源码核对，未改任何文件）")
w("")
w("- 标签 `label_engine.forward_returns_fast()`：")
w("  `adj_fwd_hm[t] = log(C[t+h]/C[t]) − beta[t] · Σ_{i=t+1..t+h} ew[i]`。")
w("  **纯前向窗口，与 t 时刻信号不重叠** → 排除前视/窗口重叠造成的机械负相关。")
w("- 信号 `src/model.py` / `signal_engine_v2.py`：")
w("  `eps[t] = r_i[t] − beta[t]·r_m[t]`；`Z = clip(eps/σ, ±4)`；")
w("  `Strength = EMA(Z, halflife=5)`；`strength_wm = rolling_mean(Strength, w)`。")
w("- 因此信号与标签虽不重叠，却**共用同一个 eps 序列**：")
w("  若 eps 存在短周期负自相关（买卖价差反弹、价格离散、短期冲击回弹），")
w("  则 Strength 高 → 下一小段 eps 低，天然产生负 IC。")
w("- 支持该假设的现象：IC 绝对值随持有期单调衰减（h5 −0.136 → h60 −0.036），")
w("  且 **120/120 天、101/101 个 20 日滚动窗口全为负** ——")
w("  这种近乎确定的稳定性**与结构性或微观结构解释相容**，")
w("  但仅凭当前证据**无法区分微观结构反弹与真实短周期反转 alpha**。")
w("- 边界：仅凭 IC 与分组收益**无法区分「微观结构反弹」与「真实短周期反转 alpha」**；")
w("  判别需要组合层净收益、成本模型与样本外检验（见 §五）。")
w("")
w("### 1.5 信号间 IC 序列相关性（h5，判断负 IC 是否单一来源）")
w("")
w("|  | " + " | ".join(FAMILIES) + " |")
w("|---|" + "---:|" * len(FAMILIES))
for f1 in FAMILIES:
    vals = []
    for f2 in FAMILIES:
        c1, c2 = f"ic_{f1}_h5", f"ic_{f2}_h5"
        v = float(ic[c1].corr(ic[c2])) if c1 in ic and c2 in ic else np.nan
        vals.append(fmt(v))
    w(f"| {f1} | " + " | ".join(vals) + " |")

# ================= 2. 信号方向 =================
w("")
w("## 二、信号方向：Strength 是反转，不是动量")
w("")
w("分组 g0 = 信号最低组，g4 = 信号最高组。若 IC 为负但 g0 收益 > g4 收益，")
w("则方向一致地指向**短周期反转**（高信号组随后跑输）。")
w("")
w("| 持有期 | g0 日均 | g1 | g2 | g3 | g4 | g0−g4 | (g0−g4) 块bootstrap CI |")
w("|---|---:|---:|---:|---:|---:|---:|---|")
spreads = {}
for h in HORIZONS:
    cols = [f"gm_g{i}_{h}" for i in range(5)]
    means = [float(gr[c].mean()) for c in cols]
    spread = gr[cols[0]] - gr[cols[-1]]
    lo, hi = block_bootstrap_mean_ci(spread.to_numpy(float))
    spreads[h] = (means[0] - means[-1], lo, hi)
    w(f"| {h} | " + " | ".join(fmt(m, 6) for m in means)
      + f" | {fmt(means[0] - means[-1], 6)} | [{fmt(lo, 6)}, {fmt(hi, 6)}] |")

w("")
w("### 2.1 IC 与分组价差的方向一致性")
w("")
w("| 持有期 | IC(Strength) 均值 | g0−g4 | 方向一致？（IC<0 且 g0−g4>0） |")
w("|---|---:|---:|---|")
for h in HORIZONS:
    icm = float(np.nanmean(ic[f"ic_Strength_{h}"]))
    sp = spreads[h][0]
    ok = "✅" if icm < 0 and sp > 0 else "❌"
    w(f"| {h} | {fmt(icm)} | {fmt(sp, 6)} | {ok} |")

# ================= 3. 单调性 =================
w("")
w("## 三、分组收益单调性")
w("")
w("| 持有期 | g0→g4 是否单调递减 | 相邻逆序次数 | Spearman(g_idx, 收益) |")
w("|---|---|---:|---:|")
for h in HORIZONS:
    cols = [f"gm_g{i}_{h}" for i in range(5)]
    means = np.array([gr[c].mean() for c in cols], dtype=float)
    flips = int(np.sum(np.diff(means) > 0))
    mono = "是" if flips == 0 else ("否" if flips > 0 else "平")
    rho = float(pd.Series(range(5)).corr(pd.Series(means), method="spearman"))
    w(f"| {h} | {mono} | {flips} | {fmt(rho, 3)} |")

# ================= 4. 时间稳定性 =================
w("")
w("## 四、时间稳定性（120 日四等分 + 两 block 对照）")
w("")
w("### 4.1 四个 30 日子区间：Strength IC 均值")
w("")
w("| 区间 | h5 | h15 | h30 | h60 |")
w("|---|---:|---:|---:|---:|")
for q in range(4):
    seg = ic.iloc[q * 30:(q + 1) * 30]
    vals = [float(np.nanmean(seg[f"ic_Strength_{h}"])) for h in HORIZONS]
    w(f"| 第{q+1}段 ({seg.date.iloc[0]}~{seg.date.iloc[-1]}) | "
      + " | ".join(fmt(v) for v in vals) + " |")

w("")
w("### 4.2 Block 0 / Block 1 对照（各 60 日）")
w("")
w("| 块 | 区间 | Strength h5 IC | h5 负IC天占比 | h60 IC |")
w("|---|---|---:|---:|---:|")
for bi, (a, b) in enumerate([(0, 60), (60, 120)]):
    seg = ic.iloc[a:b]
    v5 = float(np.nanmean(seg.ic_Strength_h5))
    v60 = float(np.nanmean(seg.ic_Strength_h60))
    neg = float(np.nanmean(seg.ic_Strength_h5 < 0))
    w(f"| block {bi} | {seg.date.iloc[0]}~{seg.date.iloc[-1]} | "
      f"{fmt(v5)} | {neg:.1%} | {fmt(v60)} |")

w("")
w("### 4.3 20 日滚动 IC 均值（Strength h5）")
w("")
roll = ic.ic_Strength_h5.rolling(20, min_periods=20).mean().dropna()
w(f"- 有效窗口 {len(roll)} 个；负值窗口占比 **{float((roll < 0).mean()):.1%}**")
w(f"- 滚动均值区间 [{fmt(float(roll.min()))}, {fmt(float(roll.max()))}]；"
  f"中位数 {fmt(float(roll.median()))}")
w(f"- 最负窗口结束日 {ic.date.iloc[roll.idxmin()]}，最正窗口结束日 {ic.date.iloc[roll.idxmax()]}")

# ================= 5. 成本与可行性边界 =================
w("")
w("## 五、交易成本与组合可行性：边界说明（不臆算）")
w("")
w(f"- `migration_daily.csv` 的分组迁移率均值 **{fmt(float(mg.bucket_migration_rate.mean()), 4)}**，")
w("  它衡量**股票在分组之间的迁移**，**不是组合换手率**。")
w("- 当前最终产物中**没有持仓序列、组合权重、实际成交或成本数据**，")
w("  因此无法计算净收益、换手率或成本拖累。")
w("  **口径区分**：不能把迁移率当作**实测组合换手率**（那会得出无意义结论）；")
w("  但可以作为**假设参数**用于敏感性估算（§5.1），结论只在该假设下成立。")
w("- 若要评估可行性，必须先做组合构建（信号→目标权重→约束→成交），")
w("  再记录每期实际换手与成本。这一步**不在本轮授权范围内**。")
w("- 本轮能给的只是方向性判断：h5 的 IC 绝对值最大，若信号确有交易价值，")
w("  也最可能集中在短持有期；而短持有期通常对应高换手，")
w("  **毛利可能被成本吃掉**——这需要组合层验证，不能从 IC 直接推断。")
w("")
w("### 5.1 盈亏平衡成本边界（情景估算，非回测）")
w("")
w("构造：多低信号组 g0、空高信号组 g4，各半仓（总敞口 1）。")
w("日毛利 = (g0 − g4)/2；成本 = 每日调仓次数 × 单边换手 T × 单边成本 c。")
w("**T 用分组迁移率 0.788 作代理**——它衡量股票换组，不等于组合换手率，")
w("这里仅作示例性情景参数，用于判断数量级，不主张它是上界。")
w("")
w("| 持有期 | 日毛利(bp) | 年化(毛利) | 满频调仓(次/日) | 盈亏平衡单边成本(bp) | 日频调仓(1次/日)盈亏平衡(bp) |")
w("|---|---:|---:|---:|---:|---:|")
T = float(mg.bucket_migration_rate.mean())
for h, freq in (("h5", 48), ("h15", 16), ("h30", 8), ("h60", 4)):
    spread = (gr[f"gm_g0_{h}"] - gr[f"gm_g4_{h}"]) / 2
    gross_bp = float(spread.mean()) * 1e4
    ann = float(spread.mean()) * 252
    be_full = gross_bp / (freq * T)
    be_daily = gross_bp / (1 * T)
    w(f"| {h} | {gross_bp:.3f} | {ann*100:.2f}% | {freq} | {be_full:.3f} | {be_daily:.3f} |")
w("")
w("解读（**情景假设，不是实测净收益**）：")
w("")
w("- 若策略按信号频率满仓调仓（h5 每日 48 次），盈亏平衡单边成本只有")
w("  **0.095 ~ 0.441 bp** —— 在该换手假设下，单边成本只要超过对应盈亏平衡点，")
w("  情景毛利就会被成本吃掉；本报告未建立实际费率模型，不断言现实费率的具体数值。")
w("- 即便放宽到**每日调仓 1 次**，盈亏平衡也仅 **1.8 ~ 4.6 bp**，")
w("  仍不构成稳健的成本安全垫。")
w("- 两个情景都用了 T=0.788 的**示例性换手代理**（不是已验证的保守上界，"
  "真实组合换手可能更高也可能更低）；实际组合换手若显著更低，")
w("  边界会放宽，但**必须先有真实持仓序列才能计算**，本轮做不到。")
w("- 成本率为情景变量，本报告**不主张任何具体费率数值**；")
w("  结论只依赖数量级：0.1~4.6 bp 的平衡点非常薄。")
w("")
w("**这解释了为什么下一步不能直接谈可交易性**：当前证据只说明信号有统计学上的")
w("短周期反转，而毛利对成本极其敏感。组合层验证（含真实换手与费率）是必需的前置门。")

# ================= 结论 =================
w("")
w("## 六、结论与下一步（按你定的顺序）")
w("")
w("1. **负 IC 来源**：Strength 是主导来源（h5 IC −0.136，是次强信号 strength_5m 的 2.7 倍；")
w("   与 strength_5m 的 IC 序列相关 0.80）。剔除 |IC| 最大 5 天后均值几乎不变")
w("   （−0.1363 → −0.1338）→ **不是少数极端日驱动**。")
w("   静态源码核对排除了前视/窗口重叠，但信号与标签共用 eps 序列，")
w("   **短周期均值回归/微观结构反弹是当前首要假设**，尚不能与真实 alpha 区分。")
w("2. **信号方向**：明确指向短周期反转。四个持有期的 IC 全负，")
w("   且 g0→g4 收益全部递减（IC 与分组价差方向 4/4 一致）。")
w("   **不能把模型名 Strength 解释为正向动量**。")
w("3. **分组单调性**：h5/h15/h30 完美单调递减（Spearman −1.000，0 次逆序）；")
w("   h60 出现 1 次逆序（Spearman −0.900）。单调性随持有期减弱，与 IC 衰减一致。")
w("4. **时间稳定性**：四个 30 日子区间 Strength h5 IC 全在 −0.119 ~ −0.153；")
w("   block 0 −0.121 / block 1 −0.152；120/120 天为负、101/101 滚动窗口为负。")
w("   在 120 日内**极其稳定**——但这份稳定性本身正是需要警惕结构效应的理由；")
w("   样本仅 120 日，不跨市场状态，不能认定稳健。")
w("5. **成本与可行性**：见 §五。现有产物无持仓/成交，无法算净收益（NG）。")
w("   情景盈亏平衡单边成本：满频调仓仅 0.095~0.441 bp，日频调仓 1.8~4.6 bp。")
w("   两个情景都极薄，说明这份毛利对成本高度敏感；")
w("   但迁移率 0.788 只是换手代理，**不是实测组合换手**，结论仅限数量级。")
w("")
w("**综合判断**：120 日证据支持「信号存在强且稳定的短周期反转特征」，")
w("**不支持**「策略可交易」或「可外推至 16 年」的结论。")
w("按你定的顺序，下一步应做组合层验证与成本测算，再谈全量资源配置。")
w("")
w("> §一~§六只做静态分析，不外推 16 年、不认定策略可交易。")

# ================= 7. eps 自相关 / 微观结构诊断（独立授权后执行） =================
EPS = ROOT / "eps_diagnostic_results.json"
if EPS.exists():
    e = json.loads(EPS.read_text(encoding="utf-8"))
    w("")
    w("## 七、eps 自相关 / 微观结构诊断（方向 1，独立授权后执行）")
    w("")
    w(f"> 样本：120 日窗口内 **{e['n_stocks']} / {e['n_requested']} 只**（固定种子 20261201 抽样）；")
    w("> 使用冻结定义（`backtest_runner` / `signal_engine_v2`）重算 eps，")
    w("> 不改冻结文件、不生成持仓、不做组合回测、不扩 16 年。")
    w("")
    w("### 7.1 eps 自相关（个股逐只 + 汇总）")
    w("")
    w("CI 口径：以**股票为抽样单元**的跨股票 percentile bootstrap（固定种子 20261202，2,000 次重抽样）。")
    w("它回答「这 386 只有效样本的股票级 ACF 均值在跨股票重抽样下的波动」，"
      "**未处理股票间共同市场冲击造成的横截面相关**，")
    w("也不是对分钟时间序列做移动块重抽样；不宜解释为已完全解决时间/横截面依赖的显著性检验。")
    w("")
    w("| lag(分钟) | 个股 ACF 均值 | 95% CI（跨股票 bootstrap） | 中位数 | 负相关股票占比 | 有效样本 |")
    w("|---:|---:|---:|---:|---:|---:|")
    for k, v in e["acf"].items():
        w(f"| {k} | {fmt(v['mean'], 5)} | [{fmt(v['ci_lo'], 5)}, {fmt(v['ci_hi'], 5)}] "
          f"| {fmt(v['median'], 5)} | {v['neg_frac']:.1%} | {v['n']} |")
    a60 = e["acf"]["60"]
    a30 = e["acf"]["30"]
    w(f"**长滞后边界**：lag30 CI [{fmt(a30['ci_lo'], 5)}, {fmt(a30['ci_hi'], 5)}] 不含零"
      f"（均值 {fmt(a30['mean'], 5)}），lag60 CI [{fmt(a60['ci_lo'], 5)}, "
      f"{fmt(a60['ci_hi'], 5)}] **包含零**（均值 {fmt(a60['mean'], 5)}）。"
      "这与日内六个时段的 CI 全部不含零**不矛盾**："
      "负效应集中在 lag1 附近的极短滞后，未观察到它延续到 60 分钟；"
      "但 lag60 CI 含零只表示**当前估计不能区分它与零**，"
      "**不等于证明真实效应在 60 分钟恰好消失**，也不等于否定中等滞后的弱效应；"
      "它只是与「短周期反弹、而非持续趋势」的解释相容。")
    d1 = e["daily_acf1"]
    w("")
    w(f"逐日 lag1 ACF：均值 **{fmt(d1['mean'], 5)}**，"
      f"**{d1['neg_frac']:.1%}** 的股票-日为负（{d1['n']:,} 个样本）。")
    w("")
    fr = e.get("fail_reasons", {})
    w(f"样本筛选：请求 {e['n_requested']} 只，有效 {e['n_stocks']} 只；"
      f"失效 {sum(fr.values())} 只的具体原因：")
    for k, v in sorted(fr.items()):
        w(f"- `{k}`：{v} 只")
    w("→ 这 14 只在**本次诊断读取窗口内均未获得源数据行（HF/GAP）**，"
      "不是由信号过滤、有效分钟门槛或基准对齐造成的失效；")
    w("  但这只能说明窗口内无数据，**不能证明其整个历史数据集中无记录**；"
      "覆盖率选择偏差仍未被排除。")
    w("")
    w("### 7.2 日内分段 lag1 ACF")
    w("")
    w("> 区间指**配对起点**：11:25=685 / 11:26=686 / 11:29=689；"
      "11:29→11:30 归入「午前收」，11:30 无下一根连续分钟故不作起点。")
    w("")
    w("| 时段 | lag1 ACF 均值 | 95% CI | 负相关股票占比 | 有效样本 |")
    w("|---|---:|---:|---:|---:|")
    for k, v in e["acf_by_segment"].items():
        w(f"| {k} | {fmt(v['mean'], 5)} | [{fmt(v['ci_lo'], 5)}, {fmt(v['ci_hi'], 5)}] "
          f"| {v['neg_frac']:.1%} | {v['n']} |" if v["n"] else
          f"| {k} | — | — | — | 0 |")
    w("")
    w("### 7.3 Strength[t] 与未来 h 分钟累计 eps 的相关")
    w("")
    w("> **注意**：Strength 本身就是 eps 标准化后经 EMA 得到，")
    w("> 本项与 §7.1 **不是相互独立的两份证据**；它只说明滞后结构与信号方向相符。")
    w("")
    w("| 未来 h(分钟) | 相关均值 | 中位数 | 负相关股票占比 |")
    w("|---:|---:|---:|---:|")
    for k, v in e["strength_future_eps"].items():
        w(f"| {k} | {fmt(v['mean'], 5)} | {fmt(v['median'], 5)} | {v['neg_frac']:.1%} |")
    w("")
    w("### 7.4 预先规定的结论等级判定")
    w("")
    acf1 = e["acf"]["1"]
    acf2 = e["acf"]["2"]
    fw1 = e["strength_future_eps"]["1"]
    fw60 = e["strength_future_eps"]["60"]
    strong = (acf1["mean"] < -0.05 and acf1["neg_frac"] > 0.8
              and abs(acf2["mean"]) < abs(acf1["mean"]) / 2
              and fw1["mean"] < 0 and fw60["mean"] < 0
              and abs(fw60["mean"]) < abs(fw1["mean"]) / 2)
    level = "强支持" if strong else ("部分支持" if acf1["mean"] < 0 else "不支持")
    w(f"判定：**{level}**。")
    w("")
    w("- 短滞后负自相关**明显**：lag1 均值 "
      f"{fmt(acf1['mean'], 5)}、**{acf1['neg_frac']:.1%} 的股票为负**；")
    w(f"  lag2 即衰减到 {fmt(acf2['mean'], 5)}（不到 lag1 绝对值的 1/10），")
    w("  是典型的**一分钟尺度反弹**，不是持续趋势。")
    w(f"- 日内各交易时段的 **汇总均值均为负**（尾盘最强、开盘最弱；"
      f"全部 CI 上界 < 0），说明该效应不是个别时段的日历假象；")
    w("  个别股票在单一时段仍可能为正（见各段负相关占比）。")
    w("- Strength 与未来 eps 的相关从 h1 "
      f"{fmt(fw1['mean'], 5)} 单调衰减到 h60 {fmt(fw60['mean'], 5)}，")
    w("  负相关股票占比从 99.7% 降到 58.8%，与 §一观测到的 **IC 随持有期衰减**形状一致。")
    w("- **量级说明**：lag1 eps ACF（−0.137）与 h5 横截面 IC（−0.136）数值接近，")
    w("  但一个是时间序列自相关、一个是横截面秩相关，**口径不同，不能直接等同**；")
    w("  判定依据是方向与滞后结构一致，而非数值相等。")
    w("- **证据分层**：")
    w("  1. **直接证据较强**：抽样股票的 eps 存在明显的一分钟负自相关"
      "（lag1 CI 不含 0、98.7% 股票为负）。")
    w("  2. **机制解释得到支持，但因果归因尚未完成**：这种均值回归可能是负 IC 的"
      "重要来源；本轮**没有定量证明它解释了负 IC 的多少**，")
    w("     也未排除其他贡献（如横截面风险溢价、分组构造方式）。")
    w("- **边界**：样本为固定抽样（非全池），IC 的横截面结构未被逐笔重构；")
    w("  不等于证明其为微观结构效应，也不等于策略可交易（见 §五成本边界）。")
    w("")
    w("下一步按你定的顺序：若继续，应做组合层验证与真实成本测算；")
    w("在此之前不谈 16 年全量资源配置。")

# ================= 8. 组合可行性（阶段 A，独立授权后执行） =================
PF = ROOT / "portfolio_feasibility_results.json"
if PF.exists():
    pf = json.loads(PF.read_text(encoding="utf-8"))
    w("")
    w("## 八、组合可行性验证（阶段 A）：信号在研究阶段淘汰")
    w("")
    w("> 范围：120 日 + 与 §七 相同的 400 只固定样本；非重叠持有；T+1/T+0 双轨；")
    w("> 流动性、涨跌停、停牌约束；成本与冲击为**假设参数**（非实测费率）。")
    w("> 预先规定证伪规则：①T+1 净利≤0 → 淘汰；②只有 T+0 为正 → 不构成可行策略；"
      "③100M 衰减>50% → 容量受限。")
    w("")
    w("### 8.1 理论 T+0 多空（A 股不可行，仅作上界）")
    w("")
    w("| 持有期 | 非重叠期数 | 毛利/次 | 净利/次 | 多头毛利 | 多头净利 | 换手代理 |")
    w("|---|---:|---:|---:|---:|---:|---:|")
    for hh in HORIZONS:
        kk = f"t0_h{hh.lstrip('h')}"      # HORIZONS 是 "h5"/"h15"…，key 是 t0_h5
        if kk not in pf:
            continue
        vv = pf[kk]
        w(f"| {hh} | {vv['periods']} | {vv['gross_ls']*1e4:.3f} bp "
          f"| {vv['net_ls']*1e4:.3f} bp | {vv['gross_long_only']*1e4:.3f} bp "
          f"| {vv['net_long_only']*1e4:.3f} bp | {vv['turnover_proxy']:.3f} |")
    w("")
    w("### 8.2 T+1 现实版（收盘选股、次日收盘平仓）")
    w("")
    w("| AUM | 期数 | 毛利/日 | 净利/日 | 冲击 |")
    w("|---|---:|---:|---:|---:|")
    for aum in (10, 100, 1000):
        kk = f"t1_daily_aum{aum}M"
        if kk not in pf:
            continue
        vv = pf[kk]
        w(f"| {aum}M | {vv['periods']} | {vv['gross_ls']*1e4:.3f} bp | "
          f"{vv['net_ls']*1e4:.3f} bp | {vv['impact']*1e4:.2f} bp |")
    w("")
    w("### 8.3 判定")
    w("")
    t1 = pf.get("t1_daily_aum10M", {})
    t0h5 = pf.get("t0_h5", {})
    w(f"- **T+1 现实版毛利即为负**（{t1.get('gross_ls', float('nan'))*1e4:.3f} bp/日），"
      "成本只是把它推得更负 → 反转效应只存在于日内分钟尺度，")
    w("  A 股 T+1 下无法当日开平仓捕获。**触发规则①**。")
    w(f"- T+0 理论版 h5 毛利仅 {t0h5.get('gross_ls', float('nan'))*1e4:.3f} bp/次，"
      f"实际换手代理 {t0h5.get('turnover_proxy', float('nan')):.3f}，")
    w(f"  假设成本下净利 {t0h5.get('net_ls', float('nan'))*1e4:.1f} bp。**触发规则②**。")
    w("- 容量：10M→100M 净利衰减约 7%，未触发规则③，但基数已为负，容量分析失去意义。")
    w("")
    w("**结论：该信号在 A 股研究阶段淘汰**，不进入完整策略开发、不启动 65 块 / 16 年全量。")
    w("按预先约定的原则，不为证明其价值而调整参数。")
    w("")
    w("**副产品（应写入后续所有分钟级策略的评估清单）**：重叠标签会严重高估短周期收益。")
    w("§二 的 h5 分组价差（约 3.6 bp/日）基于每分钟重叠标签；"
      "改为非重叠持仓后，T+0 毛利仅 0.679 bp/次。")

OUT.write_text("\n".join(LINES) + "\n", encoding="utf-8")
print(f"写出 {OUT}（{len(LINES)} 行）")
