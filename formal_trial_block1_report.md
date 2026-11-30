# 正式数据受控试运行报告：Block 1

**授权依据**：V2.8 第八轮验收通过，授权「一个正式数据 block、完整股票池、连续 60 交易日、workers=1、不 finalize、不自动继续」
**执行日期**：2026-11-29 23:48 → 2026-11-30 00:27（柏林时间）
**结论**：✅ **三道门全部通过，1 个 block 成功完成**；未 finalize、未 resume、未跑第二个 block

---

## 一、门 1：Plan

| 项 | 值 |
|---|---|
| runner SHA256[:16] | `71c8bd0deea81182` |
| run_id | `faee1d5c4a45` |
| 窗口 | 2026-07-24 ~ 2026-10-23，**连续 60 个交易日** |
| block 数 | **1** |
| 股票池 | **5,468**（SH 2,423 / SZ 3,045 / 退市 D 258），**未用 `--limit-stocks`** |
| 参数 | block_days=60 / pad_days=40 / ic_step_min=5 / workers=1 |
| 数据清单 SHA | `63db06782b0a40cf`（10,664 文件：HF 5,468 / GAP 5,196，43.93 GB） |
| universe_sha | `19bf4b5d5bbfbf55` |
| 依赖 | python 3.14.6 / numpy 2.5.1 / pandas 3.0.3 / pyarrow 24.0.0 / scipy 1.18.0 |
| 输出目录 | `output/formal_trial_block1`（新建，未覆盖任何旧版本） |

探针给出 2.23 h 预估（20 只冷缓存样本 1,465.6 ms/只），**实际远低于此**，见 §四。

---

## 二、门 2：Memtest / Memguard

| 项 | 值 |
|---|---|
| 矩阵规模 | 2,880 × 5,468 × 9 float32 |
| 主进程实测峰值 RSS | **1.354 GB**（估算 1.38，比值 0.98） |
| 单 worker 实测 RSS | **375.9 MB**（240 只 / 1 进程，89.3 s） |
| 动态余量 | 0.60 GB |
| need | **2.36 GB** |
| 需可用内存 | **≥2.565 GB**（need / 0.92） |
| 当时可用 | 6.038 GB → ✅ 通过 |

**RSS 配置绑定核对**（你特别强调的一项）：

| 字段 | 值 |
|---|---|
| `worker_rss.json.source_manifest_sha` | `63db06782b0a40cf` |
| `manifest.fingerprint.source_manifest_sha` | `63db06782b0a40cf` |
| `output/source_data_manifest.json` 内部 `sha` | `63db06782b0a40cf` |

**三者完全一致**。没有重建基线、没有使用 `--init-data-baseline`、没有 `--accept-data-change`。

> 核验说明：清单 SHA 是 JSON **内部字段** `sha`，不是 JSON 文件本身的哈希。我一开始误把文件哈希拿去比对，得到不同的值；按字段重核后三者一致。

---

## 三、门 3：Run（仅 1 块）

```
--start 2026-07-24 --end 2026-10-23 --block-days 60 --pad-days 40
--ic-step-min 5 --workers 1 --max-blocks 1 --allow-full-run
```

| 项 | 值 |
|---|---|
| 退出码 | **0** |
| 实际耗时 | -workers 阶段 2,304.2 s；整块 **2,332.77 s = 38.9 分钟** |
| 有效股票 | **5,199 / 5,468**（95.1%） |
| 无数据 | **269**，原因：`no_sampled_bar_in_block=259`、`signals_empty=6`、`no_bars=4` |
| worker 异常 | **0**（异常率 0.00%，门禁 0.5%） |
| 预热档位 | 全部命中 **tier 0**（40 天 pad 足够，无退档） |
| 输出时点 | **2,880** = 60 日 × 48 槽 |
| 分组迁移率均值 | 0.7878（**不是**组合换手率） |
| 进程树峰值 RSS | **2.006 GB** |
| 护栏记录 | need 2.36 GB / 可用 6.03 GB / 上限 5.55 GB，全程通过 |

**跑完即停**：checkpoint 只有 1 行，`本次跑了 1 块`。未 finalize（无 `final/` 目录）、未 resume、未跑第二个 block。

---

## 四、产物完整性核查（只读，未跑 finalize）

| 检查 | 结果 |
|---|---|
| `runner_sha` == 归档源码 SHA | `71c8bd0deea81182` ✅ |
| checkpoint.run_id == manifest.run_id | `faee1d5c4a45` ✅ |
| `ts_stats` 行数 | 2,880 == 60×48 ✅ |
| `date` 集合 | 与 manifest 的 60 个交易日**完全相等** ✅ |
| `minute_slot` | 0–47 全集 ✅ |
| `(date, slot)` 重复 | 0 ✅ |
| `n_valid` 非 NaN | 2,880/2,880；中位 **4,811** ✅ |
| `stock_beta` | 5,199 行；`block` 全为 0；sidx ∈ [0,5468)；无重复 ✅ |
| `beta_mean` 中位 | 0.9899（冻结 2400 分钟窗口下接近 1） ✅ |
| `beta_hist` | keys `years/hist/yint/yfloat/edges/run_id`；years=[2026]；hist (1,1200)；edges (1201)；run_id 一致 ✅ |
| `seen_block` | years=[2026]，flags (1,5468)，True 数 5,199 == n_ok ✅ |
| `global seen` | years=[2025,2026,2027]，区间外全 False，2026 年 True 数 5,199 ✅ |
| 状态快照 | `after_block_00000.npz`，shape (5468,)，meta 含 run_id/block/n_stocks/fp_digest/runner_version ✅ |

**beta 诊断快览**（块内样本，非全量结论）：`beta_mean` 中位 0.9899、`neg_ratio` 中位 0、`gt2_ratio` 中位 0 —— 与 V2.2 用 2400 分钟窗口得到的结论一致，那四个负 beta（60 分钟窗口）确实不具代表性。

---

## 五、交付文件

```
output/formal_trial_block1/
├── manifest.json                  run_id + 完整指纹 + 60 日清单
├── checkpoint.jsonl               1 行：n_ok/n_nodata/n_err/peak_rss/mem_need
├── run.log                        完整运行日志（含内存预算、异常分类、耗时）
├── blocks/ts_stats/block_00000.parquet    846,134 B
├── blocks/stock_beta/block_00000.parquet  440,899 B
├── blocks/beta_hist/block_00000.npz         5,293 B
├── state/after_block_00000.npz              2,778 B
├── state/seen_block/block_00000.npz           764 B
├── state/seen.npz                             818 B
├── state/universe.parquet                  63,357 B
├── state/{memtest,memguard,worker_rss}.json
└── （无 final/ —— 按要求未汇总）
```

外部证据：`plan_formal.log`、`memtest_formal.log`、`run_formal_block1.log`。

---

## 六、值得注意的偏差

1. **耗时预估严重偏高**：探针 1,465.6 ms/只 → 2.23 h；实际 38.9 min（约 427 ms/只）。原因是探针跑在冷缓存/首轮加载状态。
   后续排期应以**首块实测**为准，不要用 plan 的探针值。
2. **峰值 RSS 高于 memtest 预算里的单 worker 值**：memtest 实测 376 MB/worker，正式运行树峰值 2.006 GB（含主进程 1.35 GB + worker）。
   总预算 2.36 GB 与实际 2.01 GB 同量级，护栏有效；RSS 仍是下界近似，不是安全上界。
3. **269 只无数据股票**已逐股审计（`evidence/formal_trial_block1/nodata_audit.csv`）：259 / 6 / 4 精确复现，全部 `last_timestamp` 早于块起点 2026-07-24，不是 worker 异常。
   其中 11 只目录状态为 L，但数据源最后记录早于研究窗口 —— **实际上市、停牌或数据源缺失原因待核实**，不能据此推断其交易状态，也不应永久剔除。
4. 全程未出现跨年退档（2026 单一年度），退档路径仍只由 V2.7 的合成压测证明。

---

## 七、授权边界遵守情况

- ✅ 仅 1 个 block，跑完立即停止
- ✅ 完整股票池，无 `--limit-stocks`
- ✅ workers=1，严格护栏（`--allow-full-run`）
- ✅ 新目录，未覆盖旧版本
- ❌ **未** finalize
- ❌ **未** resume
- ❌ **未** 跑第二个 block
- ❌ **未** 修改冻结模型、基准、信号引擎、标签引擎或参数
- ❌ **未** 启动 16 年全量

**等待你对首块结果的审查，再决定是否批准后续 block。**
