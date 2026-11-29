# 回测执行系统 V2.4 交付报告

**日期**：2026-11-29
**状态**：V2.3 的三项 P0 + 三项 P1 全部修复并自测通过；**16 年全量计算未启动**
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py`（`09a02d2c…`）/ 冻结参数 / V2 基准

---

## 一、你指出的问题，逐条对应

| 你的编号 | 问题 | 我的确认 | 修复 | 证据 |
|---|---|---|---|---|
| P0-1 | 指纹只是参数指纹，识别不了执行器/过滤代码/原始数据/依赖变化 | **成立**。旧指纹只有区间、分块、股票池、基准、引擎、标签 | 补 `runner_sha`、`data_entry_sha`、`source_manifest_sha`、`deps`（python/numpy/pandas/pyarrow/scipy） | 见 §三，**我改一行 runner 代码后旧 checkpoint 立刻 exit 3** |
| P0-1b | 原始数据变化识别不到 | 成立 | 建不可变数据集清单：10,664 文件（HF 5468 / GAP 5196）的「相对路径+字节数+mtime_ns」取哈希，0.9 s，不逐文件算内容哈希 | `manifest.json: source_manifest_sha=63db0678…` |
| P0-1c | 快照应含 run_id/block/股票数/指纹摘要 | 成立 | 快照写入 `meta`（run_id、block、n_stocks、fp_digest、runner_version）；恢复时逐项校验，不匹配 → exit 4 | 篡改 run_id 或 block → `与当前运行不匹配` + exit 4 |
| P0-2 | `verify_integrity` 只读了 ts_stats 的 date 列，stock_beta 与 beta_hist 未实读；且可能"每个交易日留一行"就通过 | **完全成立**。原实现只有 `pd.read_parquet(p, columns=["date"])` | 三类文件全部实读：ts_stats 校验列集、行数==`checkpoint.n_ts`、网格==`交易日×minute_slot` 全等、`(date,slot)` 无重复、`n_valid` 非全空；stock_beta 校验列集、非空、`sidx` 无重复；beta_hist 用 `np.load` 校验数组键/形状/`run_id` | E6（截断到 slot 0/1，日期仍全覆盖）→ exit 1；E7（重复 sidx）→ exit 1；E8（run_id 篡改）→ exit 1 |
| P0-2b | finalize 边校验边写，可能留下半套 final | 成立 | 全量写入 `_final_tmp/`，成功后 `os.replace` 换入 `final/`（旧目录先改名再删） | 日志「final/ 已原子替换（6 个文件）」；E4–E8 失败时均无 `final/` |
| P0-3 | memtest 用固定 RESERVE、不走 92% 门槛，与正式护栏两套算法 | **成立**。`memtest` 是 `peak + workers×220MB + 600MB` 且 `need < avail`；护栏是动态余量 + 0.92 | 抽出 `mem_budget()` 单一实现，两处都调它；worker RSS 由 memtest **实测**归档，护栏优先采用；新增 `--stage memguard` 只跑判定 | 见 §四：两边 `min_avail_required` 均 **3.3821 GB** |
| P0-3b | 205 MB 只是报告里的数字，没有测量证据 | 成立 | memtest 实跑 240 只 × 4 进程，归档 `state/worker_rss.json`（tree_peak / baseline / n_jobs / 时间段） | 实测 **282 MB**（另一次 274 MB，随负载浮动） |
| P1-1 | 时间预算混用 6/4 worker | **成立，是算术错误**。4.1 h 是 6 worker、13.2 h 是 4 worker | 全部按 4 worker：**6.1–13.2 h** | 计划 §3.2 |
| P1-2 | A/B 未覆盖 beta_hist / seen.npz / final | 成立（你人工补了，但测试没覆盖） | 测试扩展到 beta_hist(hist,ystats,years,edges)、seen.npz(years,flags)、final 三个 CSV | 全部 max\|Δ\|=0.000e+00 |

---

## 二、修复过程中被我自己踩到的两个问题

1. **数据清单路径拼错**：`HF` 常量本身已含 `data/stock_1m`，我又拼了一次 → 目录不存在，
   而第一版代码把它记成一条 `<missing>` 就"成功"生成了清单（HF 只有 1 个文件）。
   这是**安静失败**，比报错危险。已改为：源数据根不存在直接抛错。
   修正后 10,664 文件 / 43.93 GB，与 `rglob` 实数一致。
2. **三层嵌套被 Job Object 回收**：把 A/B 测试放进 `run_v24_suite.sh`（bash → python → python → 进程池）
   时，脚本在 A/B 段被静默截断（连续两次，同一位置）。改为顶层单跑后拼接日志。
   这与之前记录的"后台子进程会被回收"是同一机制，已写进报告与记忆。

---

## 三、指纹：用它自己的失败来证明有效

改一行 `_mem_guard` 的日志文本后，用旧基线续跑：

```
❌ 指纹不匹配，拒绝续跑：{'runner_sha': ('e9a3…', '688254d8b6766bc9')}
EXIT=3
```

当前完整指纹（`manifest.json: fingerprint`）：

| 字段 | 值 |
|---|---|
| `runner_version` | 2.4 |
| `runner_sha` | `688254d8b6766bc9` |
| `engine_sha` | `09a02d2cfec4714e`（与验收时一致） |
| `label_sha` | `f94eb44ba912c96b` |
| `data_entry_sha` | `e12d2187a6fb89bc` |
| `benchmark_sha` | `bca519e559a8db12` |
| `universe_sha` | `19bf4b5d5bbfbf55` |
| `source_manifest_sha` | `63db06782b0a40cf`（10,664 文件 / 43.93 GB / 0.9 s） |
| `deps` | python 3.14.6 / numpy 2.5.1 / pandas 3.0.3 / pyarrow 24.0.0 / scipy 1.18.0 |

**已知局限**（已写入验收清单 J8）：清单用文件属性而非内容哈希，能识别增删改名、大小、时间戳变化，
但识别不了"内容被改写且大小与时间戳都不变"的极端情形。要做到那一点必须对 43.93 GB 全量算哈希。

---

## 四、内存：memtest 与护栏现在是同一套算法

同一份配置（2880×5468、4 worker），两个独立入口给出**逐位相同**的结论：

```
memtest.min_avail_required = 3.3821 GB
memguard.min_avail_required = 3.3821 GB
need: memtest 3.1116 / memguard 3.1116 GB
worker_rss: memtest 282 MB / memguard 282 MB
一致
```

实测构成：

| 项 | 值 |
|---|---|
| 主进程峰值（2880×5468×9 实跑 `_block_stats`） | **1.309 GB**（估算 1.384，比值 0.95） |
| 仅 W 分配后 RSS | 0.752 GB |
| 单 worker RSS（240 只 × 4 进程实测） | **282 MB** |
| 动态余量（0.45×矩阵，夹 [0.15, 0.60] GB） | 0.60 GB |
| **need** | **3.112 GB** |
| **需可用内存** | **≥3.38 GB**（工程按 3.4 GB 卡） |

阈值表由 `python -c` **直接调用 `mem_budget()`** 生成，不是手算：

| block_days | workers | 矩阵峰值 | need | 需可用内存 |
|---|---|---|---|---|
| 60 | 4 | 1.38 GB | 3.11 GB | **3.38 GB** |
| 40 | 4 | 1.06 GB | 2.67 GB | 2.90 GB |
| 30 | 4 | 0.90 GB | 2.44 GB | 2.65 GB |
| 30 | 3 | 0.90 GB | 2.16 GB | 2.34 GB |
| 20 | 3 | 0.74 GB | 1.92 GB | 2.09 GB |
| 20 | 2 | 0.74 GB | 1.64 GB | 1.78 GB |

上一轮"计划写 ≥3.0 GB 但代码要 3.11 GB"的不一致已消除：文档数字全部来自同一函数。

---

## 五、finalize：三类文件实读 + 网格全等 + 原子替换

`verify_integrity()` 现在逐块做：

| 检查 | 判据 |
|---|---|
| 三类文件存在 | ts_stats / stock_beta / beta_hist |
| ts_stats 列集 | `date`、`minute_slot`、`n_valid`、`bucket_migration_rate`、20 个 ic、20 个 gm |
| 行数 | == `checkpoint.n_ts`，且 == `该块交易日数 × (240//ic_step)` |
| 日期集合 | 与 manifest 该块区间完全相等（多/缺都报） |
| minute_slot | == `{0..nslot-1}` 全集 |
| 重复 | `(date, minute_slot)` 重复数 == 0 |
| stock_beta | 列集齐全、非空、`sidx` 无重复 |
| beta_hist | 数组键齐全（years/hist/ystats/edges/run_id）、`hist.shape[1]==1200`、`ystats.shape[1]==8`、`run_id==manifest.run_id` |

E6 是关键回归：把 block1 的 ts_stats 截成只留 `minute_slot < 2`（**每个交易日仍至少一行**），
旧实现会通过，现在报 `minute_slot 不完整：2/48` 并 exit 1。

---

## 六、自测结果

**总日志 `v24_full_test.log`**（D1 与 E 组因三层嵌套被回收，改为顶层单跑后拼接，日志内有说明）：

| 套件 | 结果 |
|---|---|
| E0 memtest 默认规模 | 主进程峰值 1.309 GB、worker 282 MB、need 3.112 GB、min_avail 3.382 GB、✅ |
| E0b memguard | 与 memtest 逐个数字相同，✅ |
| E0c 同源一致性 | min_avail/need/worker_rss 三项全等，PASS |
| B 标签等价 | 20/20，max\|Δ\|=**0**，NaN 同构 |
| C 预热四档 | 48/48；四档起点互异 |
| C2 退档压测 | 714 → 第 3 档 7140，与全历史 1.05e-12 |
| D 四块冒烟（4 worker） | 4 块 / 39 日 / 0 异常 / 完整性通过 / final 原子替换 |
| D1 断点回滚 A/B | ts_stats、stock_beta、beta_hist、seen.npz、三个 final CSV **全部 0.000e+00** |
| E1 非 resume | exit **3** |
| E2 指纹不匹配 | exit **3** |
| E2b 快照 meta 篡改 | exit **4** |
| E2c 快照缺失 | exit **4** |
| E3 截断不 finalize | exit 0 且无 `final/` |
| E4 缺块 | exit **1** |
| E5 多余旧文件 | exit **1** |
| E6 ts_stats 截断（全日期仍在） | exit **1**（`minute_slot 不完整`） |
| E7 stock_beta 重复 sidx | exit **1** |
| E8 beta_hist run_id 篡改 | exit **1** |

---

## 七、仍然存在的边界

1. **数据清单是文件属性哈希**，不是内容哈希（J8）。43.93 GB 全量内容哈希每次至少数十分钟，不现实。
2. **worker RSS 随负载浮动**（274–282 MB）。护栏取 `max(220 MB, 实测)`，实测值来自同 `--out` 目录的 memtest；
   若 memtest 与正式运行用不同 `--out`，护栏退回常数 220 MB，**会用偏小的值**。计划已写明必须同目录。
3. **可用内存本身波动大**（本轮观察到 1.4–7.2 GB）。默认配置需 ≥3.4 GB，机器忙时会被拒；
   这是设计意图（fail-fast），不是缺陷 —— 但意味着启动时机需要挑。
4. **时间预算 6.1–13.2 h 是两点外推**（248 / 535 ms），真实值须用首块 `sec` 修正。
5. J1–J9 九项（代理退市日、ST 缺失、5 分钟 IC 幅度存疑、IC 采样粒度、per-stock beta 月度粒度、
   真实换手率未实现、未做子集切分、退档压测为合成构造、数据清单非内容哈希）已写入验收清单。

---

## 八、文件清单

| 文件 | SHA256[:16] | 说明 |
|---|---|---|
| `backtest_runner.py` | `688254d8b6766bc9` | V2.4 执行器（80 KB） |
| `label_engine.py` | `f94eb44ba912c96b` | 未改 |
| `test_resume_consistency.py` | `35e648362e7ca72a` | 扩展 A/B 覆盖 |
| `test_label_equivalence.py` | `688ffb52ef2ca65a` | 未改 |
| `superseded` | — | `run_v23_suite.sh` 已被 `run_v24_suite.sh` + `run_v24_guards.sh` 取代 |

新增/更新产物：`v24_full_test.log`、`ab_v24.log`、`v24_guards.log`、`memtest_v24.log`、
`output/v24_mem/state/{memtest,worker_rss,memguard}.json`、`output/v24_verify/state/verify_*.parquet`、
`output/v24_smoke/`（4 块完整产物）、`output/ab_clean` / `output/ab_resume`（A/B 全量对照）。

冻结件核对：`model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、
`importer.py` `7cc255e2f7148ae8`、`benchmark_minute_v2.parquet` `bca519e559a8db12`、
`signal_engine_v2.py` `09a02d2cfec4714e` —— **全部未变**。

---

## 九、本轮停止位置

- ✅ 已交付：V2.4 源码、两份文档（数字与代码一致）、完整日志与证据文件
- ⏸ 等待：你对源码、日志、A/B 对照、内存实测数据的审查
- ❌ 未做：16 年全量、任何全量脚本运行、`compute_signals_v2` 优化（仍明确禁止）

**本轮到此停止，不申请启动全量回测。**
