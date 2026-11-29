# 第三阶段全量回测执行计划（V2.3）

**状态**：执行系统 V2.8 已修复并自测通过；**16 年全量计算与受控小规模正式运行均未启动**
**上一版**：V2.5 因「日志与源码无绑定 / block 列非必需 / beta_hist 缺类型与非负 / RSS 未绑配置 / final 无身份核验 / 基线损坏被当首次」被驳回
**执行器 SHA256[:16]**：`71c8bd0deea81182`（每次启动打印，日志首行可核）
**适用范围**：`backtest_runner.py` / `label_engine.py` + 本文件 + `backtest_acceptance_checklist.md`

---

## 一、冻结关系（不得在本计划内变更）

| 项 | 内容 | 落地方式 |
|---|---|---|
| 信号引擎 | `signal_engine_v2.compute_signals_v2()`，唯一入口 | 只调它；**明确不优化其 `groupby.transform(lambda)`** |
| 标签 | `label_engine.forward_returns_fast()` | 与 `preflight_check.forward_returns()` 逐位等价（max\|Δ\|=0） |
| 冻结参数 | beta 2400/600、vol 120/30、clip ±4、EMA5 | 不暴露 CLI 开关，走引擎默认值 |
| 基准 | `benchmark_minute_v2.parquet` | 只读，指纹含其 SHA256 |
| 模型文件 | `model.py` / `main.py` / `importer.py` | 只读 |

**运行指纹**（任一变化 → 旧 checkpoint 拒绝续跑，exit 3）：
`runner_version` / `runner_sha` / `engine_sha` / `label_sha` / `data_entry_sha` /
`benchmark_sha` / `universe_sha` / `source_manifest_sha`（10,664 个原始文件清单哈希）/
`deps`（python、numpy、pandas、pyarrow、scipy 版本）/ 区间与分块参数。

关于「不优化引擎」：`compute_signals_v2` 里 221/346 ms 花在 `groupby.transform(lambda)`，
换成 `groupby.rolling` 预计省 30–40%，但那会把已验收的数学一致性重新拉回审查范围。
**本版明确不做**；风险优先级是 状态恢复 > 预热正确性 > 内存安全 > 速度。

---

## 二、V2.3 修复对照

| 编号 | 问题 | 修复 | 证据 |
|---|---|---|---|
| P0-1 | `prev_buckets.npz` 只存最新状态，续跑会拿到「超前」状态，块首日迁移率错误 | 每块写 `state/after_block_XXXXX.npz`；checkpoint 记录快照名；续跑只从**最后连续完成块**的快照恢复；不连续时默认作废缺口之后的块（`--strict-contiguity` 直接拒绝）；状态/块文件一律 tmp + `os.replace` | `resume_ab_test.log`：3 块逐字段 max\|Δ\|=**0.000e+00**，含 `bucket_migration_rate` |
| P0-2 | 预热不足时静默使用不完整历史；verify 三档起点全落在 pad[0] | 读取失败/样本过少时继续试更长窗口；四档 = pad×1/×3/×8/**全历史**；末档仍不足时区分「上市历史本就不足」（合法冷启动 `warm_full=True`）与其它（返回 ERR 拒绝该股）；verify 起点由**完整日历**构造 | `verify_v23.log`：48/48；四档起点 2018-08-08 / 2018-04-13 / 2017-06-20 / 2010-10-08 |
| P0-2b | 真实数据压不到退档路径 | 新增确定性压测：第 1 档压到 3 个交易日 | 714 < 2522 → 退到第 3 档（7140），与全历史 1.05e-12 |
| P0-3 | `_mem_guard` 只算 W（567 MB），实际峰值 ~1.7 GB | rank 也分块化；相关系数/分组均值分块；`estimate_peak_bytes()` 按实际分配顺序建模；psutil 失败即拒绝；运行期采样进程树峰值 RSS 写入 checkpoint | `memtest.json`：估算 1.38 GB / 实测峰值 **1.24 GB**（比值 0.90），W-only 0.69 GB |
| P0-4 | finalize 不校验完整性；`--max-blocks` 截断仍汇总 | 校验块数/块号连续/run_id/三类文件可读/日期无缺无重/无多余旧文件；截断时跳过 finalize；非 resume 且目录已有结果时拒绝启动 | 四道门实测 exit 3 / 3 / 跳过 / 1（缺块、多余文件各 1）|
| P0-4b | manifest 无指纹，不同配置可误续跑 | 指纹含 start/end/block_days/pad_days/ic_step/n_stocks/universe_sha/benchmark_sha/engine_sha/label_sha | 改 block-days 后续跑 → exit 3 并打印差异字段 |
| P1-1 | `turnover_Strength` 冒充组合换手率 | 更名 `bucket_migration_rate`；summary 加口径警告 | `summary.md` 含警告段 |
| P1-2 | beta 直方图 [-6,6] 截断使极端值从统计中消失 | 补 `n_below_lo`/`n_above_hi`；年度 n/均值/std/负值占比/极端占比改用**精确累加器** | `beta_diagnostics.csv` 新增越界列 |
| P1-3 | 冒烟证据与清单不符 | 重做 4 块冒烟并存完整日志 | `smoke_test_v23.log`：4 块 / 39 交易日 / 400 只 / 0 异常 / 完整性通过 |
| P1-4 | worker 异常静默造成样本缺失 | 区分 `NODATA`（带原因）与 `ERR`；ERR 落 `worker_errors/*.parquet`；异常率 >0.5% 终止该块 | 47 只停牌股从 ERR 纠正为 NODATA；门禁在 11.75% 时正确终止 |

### V2.4 追加修复（对应上一轮审查）

| 编号 | 问题 | 修复 | 证据 |
|---|---|---|---|
| P0-A | 指纹只有参数，识别不了执行器/过滤代码/原始数据/依赖变化 | 指纹补 `runner_sha` / `data_entry_sha` / `source_manifest_sha` / `deps`（python+numpy+pandas+pyarrow+scipy）；原始数据用「文件清单哈希」（路径+字节数+mtime_ns，10,664 文件 / 43.93 GB，0.9 s）而非内容哈希 | 改一行 runner 代码后旧 checkpoint 立刻 exit 3，打印 `runner_sha` 差异 |
| P0-B | `verify_integrity` 只读了 ts_stats 的 date 列，stock_beta 与 beta_hist 未实际读取 | 三类文件全部实读：ts_stats 校验列集/行数==checkpoint n_ts/网格 `交易日×slot` 完全一致/无重复 (date,slot)；stock_beta 校验列集/非空/sidx 无重复；beta_hist 校验数组键/形状/run_id | E6（截断但全日期仍在）与 E7（重复 sidx）与 E8（run_id 篡改）全部 exit 1 |
| P0-C | finalize 边校验边写，可能留下半套 final | 先校验 → 全部写入 `_final_tmp/` → `os.replace` 原子换入 `final/`（旧目录先改名再删） | 日志「final/ 已原子替换（6 个文件）」；E4–E8 失败时均未产生 final/ |
| P0-D | memtest 用固定 RESERVE、不走 92% 门槛，与正式护栏两套算法 | 抽出 `mem_budget()` 单一实现，memtest 与 `_mem_guard` 都调它；worker RSS 由 memtest **实测**并归档 `state/worker_rss.json`，正式护栏优先采用；新增 `--stage memguard` 只跑判定 | 端到端一致：memtest 与 memguard 的 `min_avail_required` 均为 **3.3821 GB**、need 均为 3.1116 GB、worker_rss 均为 282 MB |
| P1-A | 时间预算混用 6/4 worker | 全部按 4 worker 重算 | 6.1–13.2 h |
| P1-B | A/B 未覆盖 beta_hist / seen.npz / final | 测试扩展到 beta_hist(hist,ystats,years,edges)、seen.npz(years,flags)、final 三个 CSV | 全部 max\|Δ\|=0.000e+00 |
| P1-C | 快照只有数组，无归属信息 | 快照写入 meta（run_id/block/n_stocks/fp_digest/runner_version）；恢复时逐项校验 | 篡改 run_id 或 block → 干净 exit 4 |

### V2.5 追加修复

| 编号 | 问题 | 修复 | 证据 |
|---|---|---|---|
| P0-E | `beta_hist` 的 years/hist/ystats 未互校，`zip()` 会按最短静默截断；`edges` 未校验 | 三者行数必须相等、年份无重复、`edges` 长度 1201/端点 [-6,6]/严格递增、**计数恒等式**（直方图和+越界==n）；`edges` 改为存真实 1201 个边界 | E13：years 截短 → `行数不一致：years=0 hist=1 ystats=1`，exit 1 |
| P0-F | `stock_beta` 未校验 block 编号、sidx 范围、映射、覆盖闭合 | block 全等于当前块；sidx ∈ [0,n_stocks)；sidx↔symbol 与 `state/universe.parquet` 逐行一致；覆盖闭合 `n_ok+n_nodata+n_err==股票池` 且 `len(sb)==n_ok` | E14a sidx 越界 → exit 1；E14b 少一行 → `348 != n_ok 349`，exit 1 |
| P0-G | 内存 fail-open：实测缺失/损坏/过期/workers 不符时静默回退 220 MB | `_worker_rss_est` 返回 `(值, 来源)`；全量运行任何无效情形**直接拒绝**；判据含 workers 匹配与 7 天有效期 | E9 拒绝 / E10 放行 / E11 workers 不符拒绝 / E12 过期拒绝 |
| P0-H | `final` 两次 rename 非原子，无恢复与故障注入 | 两阶段切换（旧目录保留可回滚）+ 失败自动回滚 + `recover_final()` 修复崩溃残留 + `--fault-inject final_swap` | `final_fault.log`：注入失败后 final 仍在且 SHA256 全等；硬崩溃残留自动恢复 |
| P0-I | 数据清单只存 5 个文件、写失败被吞、未比对已审计规模 | 完整 10,664 条持久化；写失败抛错；与基线比对，变化需 `--accept-data-change` | `output/source_data_manifest.json` 含 10,664 条；sha `63db0678…` |
| P1-D | A/B 缺 `migration_daily.csv` 与 `beta_by_stock_block.csv` | 已纳入 | 5 份 CSV 全部 0.000e+00 |

### V2.6 追加修复

| 编号 | 问题 | 修复 |
|---|---|---|
| P0-J | 版本号三处不一致，日志无 runner SHA | 统一 V2.6；启动首行打印 `v2.6 sha=<16>`；反例矩阵结论段断言 log==file |
| P0-K | `stock_beta.block` 缺失时反而通过 | `block` 进必需列集 + 无条件 `np.all(block==b)` |
| P0-L | beta_hist 缺类型/非负/年份完整性；正负抵消、三数组同丢年都能过 | integer 类型、全非负、年份集合 == 本块交易日年份 |
| P0-M | `seen.npz` 无校验 | 结构/年份/形状 + 区间外不得有 True + 每块 (year,sidx) 必须在 seen 中为 True |
| P0-N | RSS 未来时间戳与跨配置复用 | 用 `measured_at` 判龄、拒绝未来、`isfinite`、绑定 runner/data/block/ic_step/workers |
| P0-O | `recover_final` 无身份核验，final 存在就删备份 | `_final_meta.json`（run_id+fp_digest）；不符则**不删**并报错 |
| P0-P | 数据基线损坏被降级为"首次建立" | 解析失败直接拒绝；缺失且正式运行拒绝；`--init-data-baseline` 显式初始化 |
| P0-Q | **自查**：`imap_unordered` 子进程卡死时永久阻塞（A/B 实测挂死 9 分钟） | 看门狗线程 180 s 无结果即 terminate，并校验 `n_seen == len(jobs)` |

### V2.7 追加修复

| 编号 | 问题 | 修复 |
|---|---|---|
| P0-R | 看门狗 terminate 后主线程仍可能挂在 imap 上 | 改 `ProcessPoolExecutor` + `wait(timeout=)` 主线程有界等待；超时 kill 全部子进程 |
| P0-S | ystats 把 beta 总和/平方和截断成 int64 | 拆 `yint`(6×int64)/`yfloat`(2×float64)，按 sidx 确定性累加，逐列校验 |
| P0-T | seen 映射拿全局累计反推每个 block，跨年会误拒 | 新增 `state/seen_block/block_XXXXX.npz` 块级年度证据 |
| P0-U | `_final_tmp` 身份不明时被静默删 | 创建即写 `_tmp_meta.json`；不符/无标记均保留并报错 |
| P0-V | 版本文字停在 V2.3 | 统一 V2.7 |

### V2.8 追加修复

| 编号 | 问题 | 修复 |
|---|---|---|
| P0-W | `workers<=1` 走主进程同步路径，完全绕过看门狗 | 所有合法 workers 统一走 `ProcessPoolExecutor` + `wait(timeout=)`；`workers<1` 双处拒绝 |
| P0-X | V2.7 的"超时后 resume"是假阳性（第一次没超时） | 重做测试：从 universe.parquet 实读注入股票；第一次硬断言失败+看门狗+checkpoint 不前进；第二次必须补跑；与干净运行逐字段比 |
| P1-Y | 全局 seen 只查单向子集 | 逐块 OR 累积后与全局 seen 做 `np.array_equal` 双向全等 |

### 只有真跑才暴露的三个 bug

1. **`np.load` 句柄泄漏**：`NpzFile` 不关闭 → Windows 下 `os.replace` 报 `WinError 5 拒绝访问`，
   续跑写 `seen.npz` 时直接崩溃。全部改为 `with` 上下文。
2. **`stock_beta` 行序不定**：`imap_unordered` 到达顺序随机，落盘未排序 → 两次运行无法逐行对照。
   已按 `sidx` 排序后写盘。
3. **停牌股被误判为异常**：块内有 bar 但无有效分钟（整段停牌）曾返回 ERR，触发异常率门禁误杀。
   现归为 NODATA 并记录原因。

---

## 三、资源预算（实测）

### 3.1 内存（默认规模 2880×5468×9，全部来自 `mem_budget()` 的实算）

| 项 | 估算 | 实测 |
|---|---|---|
| W 矩阵（9×float32） | 0.57 GB | 0.74 GB（仅 W 分配后 RSS） |
| 5 个分数秩 + 1 个标签秩 + 分块临时 + 基础开销 | 0.81 GB | — |
| **主进程峰值** | **1.38 GB** | **1.29 GB**（比值 0.93） |
| 单 worker RSS | — | **282 MB**（memtest 实跑 240 只 × 4 进程测得，归档 `state/worker_rss.json`；另一次测量为 274 MB，随负载浮动） |
| 4 worker 合计 | — | 1.10 GB |
| 动态余量（0.45×矩阵，夹 [0.15, 0.60] GB） | 0.60 GB | — |
| **need** | — | **3.11 GB** |
| **需系统可用内存** | — | **≥ 3.38 GB**（need / 0.92；工程上按 **3.4 GB** 卡） |

worker RSS 由 memtest 实测后写入 `state/worker_rss.json`；正式护栏用
`max(常数 220 MB, 实测)`，日志会标明用的是「memtest 实测」还是「常数」。
**memtest 必须与正式运行用同一个 `--out`**，否则实测值不会进入该次运行的预算。

按 `mem_budget()` 实算的降级矩阵（`python -c` 直接调用同一函数得出，不是手算）：

| block_days | workers | 矩阵峰值 | need | **需可用内存** |
|---|---|---|---|---|
| 60 | 4 | 1.38 GB | 3.11 GB | **3.38 GB** |
| 40 | 4 | 1.06 GB | 2.67 GB | 2.90 GB |
| 30 | 4 | 0.90 GB | 2.44 GB | 2.65 GB |
| 30 | 3 | 0.90 GB | 2.16 GB | 2.34 GB |
| 20 | 3 | 0.74 GB | 1.92 GB | 2.09 GB |
| 20 | 2 | 0.74 GB | 1.64 GB | 1.78 GB |

判定 `need ≤ 0.92 × avail`，不满足直接 `MemoryError` 并给出 `min_avail` 建议值。

### 3.2 时间（全部按 **4 worker** 计算）

`--stage plan` 探针在不同负载下测到 **248 ms 与 535 ms** / 股票·块。
355,420 股票·块 ÷ 4 进程：

| 单点 | 4 worker | 6 worker（仅参考，非默认） |
|---|---|---|
| 248 ms | **6.1 h** | 4.1 h |
| 535 ms | **13.2 h** | 8.8 h |

上一版把「6 worker 的 4.1 h」和「4 worker 的 13.2 h」拼成 4.1–13.2 h，是错的。
**默认配置（4 worker）应为 6.1–13.2 h**，且必须用首块 `sec` 外推，不用 plan 值排期。

### 3.3 磁盘

`< 50 MB`（三类块文件 × 65 块）。不是约束。

---

## 四、分批运行

分段是**强制**的：本环境后台子进程会被 Job Object 回收，单进程长跑不可靠。

| 段 | 命令 | 预期 |
|---|---|---|
| S0 | `--stage memtest --workers 4` | ~1 min，确认内存 |
| S0b | `--stage verify` | ~2 min，预热四档 + 退档压测 |
| S1–S6 | `--stage run --max-blocks 11`（首段不带 `--resume`） | 1.0 ~ 2.2 h/段（6.1–13.2 h ÷ 6） |
| S7 | `--stage finalize` | ~1 min |

```bash
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
$PY backtest_runner.py --stage run --resume --max-blocks 11 --allow-full-run --out output/backtest
```

- `--allow-full-run` 是刻意摩擦：待处理 > 60 交易日必须显式给出。
- **段间禁止改动 `--start / --end / --block-days`**：指纹会拒绝续跑（这是保护）。
- 中途失败时 `--resume` 自动从第一个缺口重算后续块并打印作废清单。

### 无人值守（可选）

`schtasks /Create` 默认「电池模式不启动」，必须用 `/XML` 导入并设
`<DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>` +
`<StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>` +
`<ExecutionTimeLimit>PT3H</ExecutionTimeLimit>`。

---

## 五、输出与口径

```
output/backtest/
├── manifest.json                  run_id + 指纹 + 交易日清单 + 每块日期范围
├── checkpoint.jsonl               run_id/block/日期/耗时/快照名/异常计数/峰值RSS
├── blocks/ts_stats/               每采样时点 IC / 分组均值 / bucket_migration_rate
├── blocks/stock_beta/             每股票每块 beta 摘要（按 sidx 排序，确定性）
├── blocks/beta_hist/              每年直方图 + 精确累加器 + run_id
├── blocks/worker_errors/          仅在有 ERR 时生成
├── state/after_block_XXXXX.npz    每块分组快照（续跑唯一依据）
├── state/seen.npz、memtest.json、verify_*.parquet
└── final/ ic_daily.csv, group_returns_daily.csv, migration_daily.csv,
          beta_diagnostics.csv, beta_by_stock_block.csv, summary.md
```

**两条口径警告（已写进 summary.md）**：

1. `bucket_migration_rate` 是**相邻交易日分组变动比例**，不是组合换手率：不含权重，
   也不区分 G0→G1 与 G0→G4 的仓位差异，**不得用它推算交易成本**。
   正确做法是持仓权重层面 `Turnover_t = ½·Σ|w_t − w_{t−1}|`，需先定多空组合权重规则。
2. IC 是每 `ic_step_min`（默认 5）分钟一个截面的均值，不等于「每分钟截面 IC」。

### 上一版的单位错误（已更正）

V2.2 写过「0.80 × 20 bps ≈ 日成本 16%」——**错了**：
0.80 × (10+10) bps = 16 bps = **0.16%**。据此推断成本会高估两个数量级。
该表述已删除，并禁止用迁移率代替换手率。

---

## 六、Beta 诊断

| 视角 | 文件 | 粒度 | 口径 |
|---|---|---|---|
| 全市场分钟样本 | `beta_diagnostics.csv` | 逐年 | n/均值/std/负值占比/极端占比来自**精确累加器**；分位由 0.01 宽直方图插值（误差≤0.01）；越界样本单列 `n_below_lo`/`n_above_hi`，计入 n 与极端占比但不参与分位 |
| 单只股票 | `beta_by_stock_block.csv` | 每股每块（≈1 月） | n/mean/std/min/max/neg/gt2/gt3/p05/p50/p95 |
| 预热质量 | `state/verify_warmup.parquet` | 每股每档 | n_pre、n_pre_full、四档 trace、各字段 max\|Δ\| |
| 退档压测 | `state/verify_escalation.parquet` | 每股 | 第 1 档有效分钟、命中档位、与全历史偏差 |
| 内存证据 | `state/memtest.json` / `state/worker_rss.json` | 每次测压 | 主进程峰值、单 worker RSS、need、min_avail、verdict |

两个视角必须同时报：pooled 会被长覆盖股票主导；per-stock 不受覆盖长度支配。
采样口径：beta 诊断基于每 5 分钟一个时点（每日 48 个），不是全部分钟。

---

## 七、必带风险声明

1. 退市日期是 `last_timestamp` **代理值**，258 只 D 状态股票可能早于真实退市日，不得包装成官方日期。
2. 历史 ST 状态缺失，ST 全部纳入；影响范围未完整验证。
3. 新引擎已修正旧模型跨午休/跨缺口缺陷；回测全程使用新引擎连续性规则，旧模型不得回流。

---

## 八、首轮结果必做的自检（顺序不能反）

冒烟显示 5 分钟 IC ≈ **−0.22**，量级远超常见水平。解释任何结论前必须完成：

1. **符号方向**：负 IC = 短期反转，不是模型失效。
2. **幅度来源**：按价格档/流动性分组看 IC。若低价股、低流动性股上显著更大，
   基本可判定是**买卖价差跳动（bid-ask bounce）**，而非可交易反转。
3. **成本检验**：先按持仓权重算真实换手，再乘双边成本；`bucket_migration_rate` 不能用于此步。
   净收益算清之前，不得宣称模型有效。

---

## 九、未授权事项

- ❌ 未启动 16 年全量；本轮只做 V2.3 修复与小规模验证
- ❌ 未修改 `model.py` / `main.py` / `importer.py` / 冻结参数 / 基准
- ❌ 未优化 `compute_signals_v2`（明确禁止）
- ⏸ 多空组合净值、成本模型、分市值/分行业/分 ST 子集：属分析层，需另立脚本与授权
