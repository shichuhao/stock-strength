# stock-strength — A 股分钟级第三阶段回测执行系统

基于分钟级 HF+GAP 数据（10,664 个 parquet / 43.93 GB）的全市场因子回测执行器。
信号引擎与标签引擎已经过八轮人工源码级验收（V2.2 → V2.8），当前执行器版本 **V2.8**。

## 架构

```
分钟数据 (HF + GAP) ──► benchmark_builder_v22 ──► signal_engine_v2 ──► label_engine
        │                                                            │
        └──────────────► backtest_runner V2.8（分块流式 + 断点续跑）
```

- **信号引擎** `signal_engine_v2.compute_signals_v2()`：β(2400/600)、σ(120/30)、clip ±4、EMA5 —— 冻结
- **标签引擎** `label_engine.forward_returns_fast()`：与参考实现逐位一致（max|Δ|=0），×600 加速
- **执行器** `backtest_runner.py`：分块流式、断点续跑、状态快照、内存护栏、完整性门禁

## 分块语义

block = 连续 60 个交易日，左侧 40 个交易日预热（pad×1/×3/×8/全历史四档自适应）；
截面每 5 分钟采样一次（每日 48 时点）。跨午休/跨缺口/跨年均有连续性规则。

## 运行

```bash
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
$PY backtest_runner.py --stage plan     # 探针 + 指纹
$PY backtest_runner.py --stage memtest  # 内存实测（与护栏同一函数）
$PY backtest_runner.py --stage verify   # 预热四档 + 退档压测
$PY backtest_runner.py --stage run --max-blocks 11 --resume --allow-full-run
$PY backtest_runner.py --stage finalize
```

安全闸：待处理 >60 交易日必须显式 `--allow-full-run`；全量运行必须有同配置的
worker RSS 实测（缺失/损坏/过期/workers 不符 → 拒绝）。

## 验收状态（八轮人工源码审查）

| 轮次 | 结果 | 关键修复 |
|---|---|---|
| V2.2 | ✅ | 标签引擎逐位等价（20/20，max\|Δ\|=0） |
| V2.3 | ❌ | 断点状态回滚、预热四档、内存预算、finalize 完整性 |
| V2.4 | ❌ | 运行指纹、三类文件实读、内存同源、A/B 扩展 |
| V2.5 | ❌ | beta_hist 三维/恒等式、stock_beta 范围、内存 fail-closed、final 恢复 |
| V2.6 | ❌ | 版本绑定、block 必需、类型与非负、RSS 配置绑定、基线 fail-closed |
| V2.7 | ❌ | 看门狗改 `wait(timeout=)`、ystats 浮点精度、块级 seen、_final_tmp 身份 |
| V2.8 | ✅ | workers=1 看门狗、真超时 resume、全局 seen 双向全等 |
| 试运行 | ✅ | 正式数据 1 个 block：5,468 只 / 38.9 min / 0 异常 / 峰值 RSS 2.01 GB |

## 受控试运行结果（Block 1）

- 窗口 2026-07-24 ~ 2026-10-23（60 交易日），完整股票池 5,468 只，workers=1
- 有效 5,199 / NODATA 269（259 只无块内采样 bar、6 只 signals_empty、4 只 no_bars；11 只 L 状态股票的数据覆盖原因待核实）/ 异常 0
- 峰值进程树 RSS 2.006 GB；实际 38.9 分钟
- `beta_mean` 中位 0.9899（冻结 2400 分钟窗口），`neg_ratio` 中位 0

## 已知边界

- 数据清单用文件属性（路径+大小+mtime）而非内容哈希，识别不了"内容改写但属性不变"
- RSS 是下界近似，不是内存安全上界
- 退市日期为 `last_timestamp` 代理值；历史 ST 状态缺失
- 「在池但窗口内无数据」不等于停牌/退市：11 只 L 状态股票的数据覆盖原因待核实，不得据此断言其交易状态或永久剔除
- `bucket_migration_rate` 是分组迁移率，不是组合换手率，不得用于成本推算

## 文件

- `backtest_runner.py` — 执行器 V2.8
- `signal_engine_v2.py` / `label_engine.py` — 冻结引擎
- `backtest_execution_plan.md` / `backtest_acceptance_checklist.md` — 计划与验收清单
- `backtest_v2?_report.md` — 各轮验收报告
- `test_v28.py` / `test_v27.py` / `test_resume_consistency.py` / `test_final_swap_fault.py` / `test_label_equivalence.py` — 测试
- `formal_trial_block1_report.md` — 受控试运行报告

## 研究归档（方法论）

本轮研究已归档为可复用框架，入口在 `research/`：

| 文件 | 作用 |
|---|---|
| `research/RESEARCH_METHODS.md` | 五阶段研究链、统计与组合口径、证据等级 |
| `research/RESEARCH_GATES.md` | 每阶段进入/通过/淘汰条件（含一页速查） |
| `research/RESEARCH_CASES.md` | 四个失败案例（日内反转、eps、因子族、价值 NG） |
| `research/DATA_REQUIREMENTS.md` | 现有数据能力边界与缺口 |
| `research/RESEARCH_STATUS.md` | 当前结论、冻结项、重启条件、证据索引 |

研究结论：**当前数据 + 120 日窗口，未发现通过「统计 + 交易可行性」双重检验的信号。**
16 年全量、65 块、组合原型均未启动、未授权；V2.8 执行器与冻结件未修改。
