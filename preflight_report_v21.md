# 第三阶段 Preflight V2.1 最终报告（收尾）

**日期**：2026-11-25
**状态**：✅ Shi 指出的三项问题全部修复；四套测试全部 EXIT=0
**范围**：**未写全量回测脚本、未启动 16 年计算、未改 model.py / main.py / importer.py、未动 V2 基准**

---

## 一、逐条修复 Shi 的验收问题

### 1. P0 端到端基准收益映射错位 ✅

**问题**：V2 用 `zip(stock_ts, bench.ew_return)` 按位置配对，股票与基准行数/起点/缺失位置都不同，即使长度相同也不能证明时间戳对应。手工对账复用同一错误映射，等于自证。

**修复**（`small_sample_e2e_v21.py`）：
- `build_ew_map()`：`bench.set_index(timestamp)['ew_return']`，重复时间戳保留最后一笔
- `to_epoch_min_map()`：按**股票 timestamp reindex 基准**，缺失保留 NaN，不填零
- 手工对账**独立**用 `bmap.loc[pd.Timestamp(ts[k])]` 逐分钟查询，不复用标签函数的映射
- 新增 P0 专项：**人为打乱基准行顺序**，映射结果必须逐位不变

**证据**：
```
手工=0.00412281 函数=0.00412281 （600519，独立查询市场收益）
基准乱序后映射一致: ✅ NaN位置一致=True, 有限值最大差=0.00e+00
```
4 只股票手工对账全部一致。

### 2. P7 退市边界未真正验证 ✅

**问题**：V2 只检查覆盖清单里的日期早于全局截止，没有验证过滤行为；`compute_signals_v2` 也没接收退市参数。

**修复**：
- 新增 `data_entry.apply_universe_filter()`：正式数据入口，按 `listing_date` / `delisting_proxy` 截断
- 新增 `preflight_delist_test.py`：用**真实 D 状态股票 002499**（代理日 2023-04-17）构造跨代理日数据，走真实入口 → 引擎 → 标签

**证据**：
```
输入181根 -> 过滤后121根；代理日后丢弃60根
✅ P7a 入口截断    ✅ P7b 信号最晚 2023-04-17 15:00
✅ P7c 标签最晚 2023-04-17 15:00      RESULT: PASS
```
代理日来源 `last_timestamp`，报告明确标注**非官方退市日**。

### 3. 新旧引擎干净数据对照 ✅

新增 `engine_parity_test.py`，连续 session 数据、相同预热参数：

| 字段 | 最大绝对误差 | 结果 |
|---|---:|---|
| r_i | 0.000e+00 | ✅ |
| r_m | 2.473e-16 | ✅ |
| beta | 1.285e-03 | ✅ |
| eps | 1.768e-06 | ✅ |
| sigma | 1.398e-05 | ✅ |
| Z | 2.677e-02 | ✅（容差 0.05，Z 范围 ±4 的 1.25%） |
| Strength | 4.492e-03 | ✅ |
| CAR | 3.747e-04 | ✅ |
| 伪价格还原 r_m == ew_return | 2.473e-16 | ✅ |
| 缺口后首根不跨分钟收益 | valid=False | ✅ |

**已知实现差异（如实说明）**：新引擎 v22 保留 session 首根价格作为下一根前收，旧模型 dropna 后首根无前收，导致 rolling warm-up 起点相差 1 根。对照用 `BM+1/VM+1` 补偿后其余数学定义一致。在冻结的 2400 分钟窗口下，该差异只影响开头 1 根，18 年回测中可忽略。

### 4. 执行规范同步 ✅

`backtest_spec.md` 已更新：
- §2 正式入口改为 `signal_engine_v2.compute_signals_v2()`
- ❌ 禁止 `model.compute_signals()` 生成研究信号
- 明确数据入口顺序：universe 过滤 → 信号 → 逐时点 beta 标签
- §8 检查器更新为 V2.1 四套
- 备份 `backtest_spec_v1_backup.md`

---

## 二、完整测试证据

`preflight_v21_full_test.log`（含时间戳、Python/pyarrow/pandas 版本、被测文件 SHA256、逐项输出与退出码）：

| 测试 | 结果 | 退出码 |
|---|---|---:|
| `preflight_check_v2.py` | 10 passed, 0 failed | 0 |
| `preflight_delist_test.py` | PASS | 0 |
| `engine_parity_test.py` | PASS | 0 |
| `small_sample_e2e_v21.py` | 4/4 手工对账 + 乱序测试通过 | 0 |

CSV：`preflight_report_v2.csv`、`preflight_delist_result.csv`、`engine_parity_result.csv`、`small_sample_e2e_v21.csv`

---

## 三、当前阶段判定

| 项 | 状态 |
|---|---|
| 第二阶段 V2 基准 | 维持正式验收 |
| 执行规范 | ✅ 已同步 V2.1 |
| Preflight V2.1 | ✅ 四套测试全部通过 |
| 全量回测脚本 | **未编写** |
| 16 年计算 | **未启动** |

**本轮结束，停止在此，等待人工验收。**

---

## 四、产物（全部新增/更新）

- `data_entry.py`（universe 过滤入口）
- `signal_engine_v2.py`（V2.1：dropna 口径对齐）
- `small_sample_e2e_v21.py`、`output/small_sample_e2e_v21.csv`
- `preflight_delist_test.py`、`output/preflight_delist_result.csv`
- `engine_parity_test.py`、`output/engine_parity_result.csv`
- `backtest_spec.md`（已同步）、`backtest_spec_v1_backup.md`
- `preflight_v21_full_test.log`（完整执行日志）
- `preflight_report_v21.md`（本报告）

**未触碰**：`src/model.py`、`main.py`、`src/importer.py`、冻结参数、第二阶段 V2 基准文件。
