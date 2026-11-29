# 回测执行系统 V2.7 交付报告

**日期**：2026-11-29
**状态**：V2.6 的五项修复完成；**16 年全量计算未启动**
**执行器 SHA256[:16]**：`14f1d6ee71c52770`（`backtest_runner.py`，107,975 B）
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py` / `label_engine.py` / 冻结参数 / V2 基准

---

## 一、五项修复逐条

| 你的编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| 1 | 看门狗只 terminate 池，主线程仍可能挂在已阻塞的迭代器上 | 彻底换成 `ProcessPoolExecutor` + **`wait(pending, timeout=STALL_TIMEOUT, return_when=FIRST_COMPLETED)`** —— 主线程自己执行带超时的等待；超时后 `shutdown(cancel_futures=True)` + 对每个子进程 `kill()`；`fut.result()` 捕获 `BrokenProcessPool` 等异常并计入 ERR | worker sleep → 11.7 s 退出；worker `os._exit()` → 3.0 s 退出；部分结果（5/6）不被误判完成；无遗留 worker |
| 2 | `ystats` 把 beta 总和与平方和转成 int64，逐股票截断 | 拆成 `yint`（6 列 int64：n/nneg/ngt2/ngt3/nbelow/nabove）与 `yfloat`（2 列 float64：beta_sum/beta_sumsq）；验证逐列检查类型、非负、`isfinite`、`sumsq>=0`；`finalize` 用 float64 算均值/std；并**按 sidx 排序后做确定性浮点求和** | 直接聚合对照：sum 误差 **0.00e+00**、sumsq 误差 **0.00e+00**；A/B 的 yfloat 也全 0.000e+00 |
| 3 | seen 映射拿累计 OR 反推每个 block，跨年 block 会误拒、也证明不了逐块 | 新增 `state/seen_block/block_XXXXX.npz`（每块每股票每年的真实样本标记）；验证时检查块级年份 == beta_hist 年份、形状/类型/全 False 年、块级 True 被全局覆盖，且 stock_beta 的股票**只需在本块至少一年有样本**（不再要求所有年份） | 跨年 block（2025-12-15→2026-01-20）合法通过；抹掉块级年度标记 → exit 1 |
| 4 | `_final_tmp` 身份不明时仍被静默删除 | 目录**创建时**就写 `_tmp_meta.json`（run_id + fp_digest）；`_check_tmp_identity()` 三态处理：身份一致才清理、不符则保留并报错、无标记则保留并报错 | 篡改 run_id → exit 1 且目录保留；删掉标记 → exit 1 且目录保留 |
| 5 | argparse 描述与文件头版本文字停在 V2.3 | 统一 V2.7（模块头、修复清单标题、`RUNNER_VERSION`、`argparse.description`） | 启动首行 `v2.7 sha=…` |

### 修复过程中抓到的两个额外错误（都由新测试暴露）

1. **finalize 的 8 列映射错误**：`yint`(6 列) 直接加到 `per_year_stat`(8 列) 触发广播 `ValueError`，导致跨年 block 在正常路径上失败。已改为显式槽位映射 `[0,3,4,5,6,7]`，float 值填 `[1],[2]`。
2. **浮点累加顺序不确定**： worker 完成顺序变化会让 `yfloat` 出现 ~3e-11 的 A/B 差异（整数时不存在）。已改为按 `sidx` 升序累加，消除顺序依赖。

---

## 二、V2.7 验收测试（`v27_test.log`，12/12 PASS）

| # | 测试 | 结果 |
|---|---|---|
| 01 | worker 永久 sleep | exit 1，**11.7 s**（限 60 s），命中「无结果」 |
| 01b | 无遗留 worker | 残留 `[]` |
| 02 | worker `os._exit()` | exit 1，**3.0 s**（限 60 s） |
| 02b | 无遗留 worker | 残留 `[]` |
| 03 | 部分结果后再卡死 | exit 1，报告 `已收到 5/6`，**未误判完成** |
| 04 | 超时后 resume | exit 0，checkpoint 3 块（从最后连续完成块恢复） |
| 05 | Beta 年度总和 | `ystats_sum=-0.444444334000` == 直接聚合，\|Δ\|=**0.00e+00** |
| 06 | Beta 年度平方和 | `7.122389357742` == 直接聚合，\|Δ\|=**0.00e+00**；mean/std 同步 |
| 07 | 跨年 block 合法 | exit 0，完整性通过（25 交易日 / 1,200 行） |
| 08 | 块级映射缺失 | exit 1，命中拒绝 |
| 09 | `_final_tmp` run_id 不符 | exit 1，目录**保留** |
| 10 | `_final_tmp` 无身份标记 | exit 1，目录**保留** |

> 测试用故障注入通过环境变量 `BT_TEST_HANG` / `BT_TEST_OSEXIT` / `BT_STALL_TIMEOUT` 控制，生产环境为空则不产生任何影响。

---

## 三、正向链路（同一份 `14f1d6ee` 源码）

| 组 | 结果 |
|---|---|
| 四块冒烟 | 4 块 / 39 交易日 / 1,872 行 / 0 异常 / `final/ 已切换完成（8 个文件）` |
| final 故障注入 | 注入失败后 final 仍在且 SHA256 全等；硬崩溃残留自动恢复 → PASS |
| A/B 断点回滚 | ts_stats、stock_beta、beta_hist（hist/**yint+yfloat**/years/edges）、seen.npz、5 份 final CSV **全部 0.000e+00** → PASS |

`final/` 现在是 8 个文件（6 份交付物 + `_final_meta.json` + `_tmp_meta.json` 相关身份文件，按阶段写入），身份文件内容确定性，故 A/B 与故障注入的逐文件哈希比对仍成立。

---

## 四、证据链

所有证据日志首行都打印 `v2.7 sha=14f1d6ee71c52770`，汇总日志 `v27_full_test.log` 顶部再打印一次；A/B 的两个子进程日志首行也一致。代码每次改动后我都重跑了全部证据（本轮重跑三次：确定性累加前、后、最终版）。

冻结件：`model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、`importer.py` `7cc255e2f7148ae8`、
`benchmark_minute_v2.parquet` `bca519e559a8db12`、`signal_engine_v2.py` `09a02d2cfec4714e`、
`label_engine.py` `f94eb44ba912c96b` —— **全部未变**。

---

## 五、仍然存在的边界

1. **RSS 是下界近似，不是上界保证**——只做配置一致性检查，不当内存绝对安全证明。
2. **数据清单是文件属性哈希**，识别不了"内容改写且大小与时间戳都不变"。
3. **`_final_meta.json` / `_tmp_meta.json` 防混淆不防篡改**。
4. **跨年 seen 的合法性判据放宽为"每块至少一年有样本"**：这是按你指出的真实语义修正的；若某股票在块内两年都有样本，块级 flags 会两年都 True。
5. **worker 超时阈值 180 s 是经验值**（测试用 8 s）；默认块实测 3–12 分钟/块，正常不会触发。
6. J1–J9 九项未覆盖项仍在验收清单里，一条未删。

---

## 六、本轮停止位置

- ✅ 已交付：V2.7 源码、12 项验收测试日志、四块冒烟、故障注入、A/B，全部绑定同一 runner SHA
- ⏸ 等待：你第七轮人工验收；你提到 V2.7 通过后可先做**受控小规模正式运行**——那一步仍需单独批准
- ❌ 未做：16 年全量、任何冻结件改动、`compute_signals_v2` 优化

**本轮到此停止，不申请启动全量回测。**
