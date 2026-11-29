# 回测执行系统 V2.5 交付报告

**日期**：2026-11-29
**状态**：V2.4 的五项残留全部修复并自测通过；**16 年全量计算未启动**
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py`（`09a02d2c…`）/ `label_engine.py`（`f94eb44b…`）/ 冻结参数 / V2 基准

---

## 一、你指出的五项，逐条对应

| 你的编号 | 问题 | 我的确认 | 修复 | 证据 |
|---|---|---|---|---|
| 1 | `beta_hist` 的 years/hist/ystats 未互校；`zip()` 会按最短静默截断；`edges` 未校验 | **完全成立**。原实现只查 `hist.shape[1]` 与 `ystats.shape[1]` | ① 三者行数必须相等；② 年份无重复；③ `edges` 长度必须 1201、端点必须 [-6, 6]、严格递增；④ **计数恒等式**：`直方图和 + 低于下界 + 高于上界 == 该年 n` | 见 §二；E13 用截短 `years` 的样本验证 |
| 2 | `stock_beta` 未校验 block 编号、sidx 范围、股票映射、覆盖闭合 | **成立** | ① `block` 列必须全等于当前块；② `sidx ∈ [0, n_stocks)`；③ `sidx↔symbol` 与 `state/universe.parquet` 快照逐行一致；④ `symbol` 无重复；⑤ **覆盖闭合**：`n_ok + n_nodata + n_err == 股票池大小`，且 `len(stock_beta) == n_ok` | E14：把 sidx 改错 / 删一行，两种都被拒 |
| 3 | 内存门禁 fail-open：实测缺失/损坏/过期/workers 不符时静默回退 220 MB | **成立**，且 220 MB 比实测 282 MB 低估 22% | `_worker_rss_est()` 改为返回 `(值, 来源)`；全量运行（`--allow-full-run` 或 >60 交易日）下任何无效情形**直接拒绝**，不回落。无效判据：文件缺失 / 无法解析 / <100 MB / **workers 不匹配** / **超过 7 天有效期** | E9 拒绝、E10 实测后放行、E11 workers 不符拒绝、E12 过期拒绝 |
| 4 | `final` 的两次 rename 不是原子操作，缺中断恢复与故障注入 | **成立** | 改为两阶段：旧目录改名 `_final_prev` 保留 → 移入新目录 → 成功后才删旧目录；异常时**自动回滚**旧目录；`recover_final()` 在每次 finalize 开头修复"final 缺失、_final_prev 存在"的崩溃残留；新增 `--fault-inject final_swap` | `final_fault.log`：注入失败后 final 仍在且 SHA256 全等；硬崩溃残留可自动恢复且内容全等 |
| 5 | A/B 未比较 `migration_daily.csv` 与 `beta_by_stock_block.csv` | 成立 | 两份已纳入自动对比 | `ab_v25.log`：5 份 CSV 全部 0.000e+00 |

### 附带修复（你在 P0-1 里提到的两个审计问题）

| 问题 | 修复 |
|---|---|
| `source_data_manifest.json` 只存前 5 个文件 | 完整持久化 **10,664 条**（1.5 MB），样例 `['HF','SH/600000.parquet',11988250,1792629113782102000]` |
| 写清单失败被 `except Exception: pass` 吞掉 | 去掉 try/except，写失败直接抛 |
| 未强制检查 HF/GAP 数量是否符合已审计规模 | 每次重建清单后与基线比对：任何变化（文件数、sha）都需要 `--accept-data-change` 才继续，否则拒绝并打印 `文件数 10664→…，sha …→…` |

---

## 二、beta_hist 的新增校验（这是你说"可能静默丢年度"的地方）

`verify_integrity()` 现在逐块执行：

```python
ny, nh, ns = len(years), hist.shape[0], ystats.shape[0]
if not (ny == nh == ns):        raise  # zip() 静默截断的根源
if len(np.unique(years)) != ny: raise  # 年份重复
if edges.shape != (BETA_BINS + 1,): raise
if abs(edges[0] - BETA_LO) > 1e-9 or abs(edges[-1] - BETA_HI) > 1e-9: raise
if not np.all(np.diff(edges) > 0): raise
ident = hist.sum(axis=1) + ystats[:,6] + ystats[:,7] - ystats[:,0]
if np.any(ident != 0):          raise  # 计数不闭合
```

最后一条是**最有力的**：`np.histogram` 只统计落在 [lo, hi] 内的样本，
所以「直方图行和 + 低于下界 + 高于上界」必须精确等于该年样本数 `n`。
任何一个数组被截短、hist 被改写、或 ystats 的 n 与越界计数对不上，都会在这里被抓到。

同时 `beta_hist` 里的 `edges` 从「3 个标记值」改为**真实 1201 个边界**（自描述，约 9.6 KB/块），
否则"校验 edges"本身无从谈起。

---

## 三、内存 fail-closed

```python
def _worker_rss_est(outdir, workers, strict, log) -> tuple[float, str]:
    ...
    if strict:
        raise RuntimeError(f"worker RSS 实测不可用：{reason}。全量运行不允许回退到常数估算")
    log("⚠ …本次非全量运行，暂用常数 220 MB（全量运行会被拒绝）")
```

`strict = args.allow_full_run or len(sel) > UNGUARDED_DAYS`，逐块传入 `run_block`。
非全量（小样本/冒烟）仍可用常数，但日志会明确标注「全量运行会被拒绝」。

实测四条反例（`v25_guards.log` + 单独复现）：

| 场景 | 结果 |
|---|---|
| E9 全量运行、无 `worker_rss.json` | exit **1**，`worker RSS 实测不可用：缺实测文件 worker_rss.json` |
| E10 同目录跑 memtest 后 | exit **0**，日志 `workers 2×0.29[memtest 实测 290 MB（2 worker，0.0 h 前）]` |
| E11 改写 `workers=9`（本次 2） | exit **1**，`实测时的 workers=9，本次 workers=2，不匹配` |
| E12 把 mtime 改到 30 天前 | exit **1**，`实测已过期 30.0 天（上限 7 天）` |

---

## 四、final 切换：故障注入证明

`test_final_swap_fault.py` 三阶段：

```
阶段 1：正常生成 final/（6 文件），记录每个文件 SHA256
阶段 2：--fault-inject final_swap  →  exit 1
        ✅ final/ 仍然存在
        ✅ final/ 内容与切换前一致
        残留目录：无
阶段 3：构造硬崩溃残留（final 不见了、旧结果在 _final_prev/）
        finalize exit 0
        ✅ final/ 已重新生成    ✅ 内容与阶段 1 一致    _final_prev 已清理
RESULT: PASS
```

关键点：**旧 final 直到新 final 就位才被删除**；中途失败自动回滚；
即使进程在最坏处被强杀，下次 finalize 开头 `recover_final()` 会把 `_final_prev` 恢复成 `final`。

---

## 五、A/B（5 份 CSV 全覆盖）

```
✅ block0/1/2 ts_stats      max|Δ|=0.000e+00
✅ block0/1/2 stock_beta    max|Δ|=0.000e+00
✅ block0/1/2 beta_hist     max|Δ|=0.000e+00（hist/ystats/years/edges）
✅ seen.npz                 years/flags 一致
✅ ic_daily.csv             max|Δ|=0.000e+00
✅ group_returns_daily.csv  max|Δ|=0.000e+00
✅ migration_daily.csv      max|Δ|=0.000e+00   ← 本轮新增
✅ beta_diagnostics.csv     max|Δ|=0.000e+00
✅ beta_by_stock_block.csv  max|Δ|=0.000e+00   ← 本轮新增
RESULT: PASS
```

---

## 六、完整自测结果（`v25_full_test.log`）

| 组 | 结果 |
|---|---|
| A 内存同源 | memtest 与 memguard 的 `worker_rss=290 MB / need=1.033 GB / min_avail=1.123 GB` 三者全等 |
| B 标签等价 | 未改 `label_engine.py`，沿用 V2.4 的 20/20、max\|Δ\|=0 |
| D 四块冒烟 | 4 块 / 39 日 / 0 异常 / 完整性通过 / final 切换完成 |
| P0-4b 故障注入 | PASS（见 §四） |
| D1 A/B | PASS（见 §五） |
| E1 非 resume | exit 3 |
| E2 指纹不匹配 | exit 3 |
| E2b 快照 meta 篡改 | exit 4 |
| E2c 快照缺失 | exit 4 |
| E3 截断不 finalize | exit 0，无 `final/` |
| E4 缺块 | exit 1 |
| E5 多余旧文件 | exit 1 |
| E6 ts_stats 截断（全日期仍在） | exit 1（`minute_slot 不完整`） |
| E7 stock_beta 重复 sidx | exit 1 |
| E8 beta_hist run_id 篡改 | exit 1 |
| E9 全量缺实测 | exit 1 |
| E10 实测后放行 | exit 0 |
| E11 workers 不符 | exit 1 |
| E12 实测过期 | exit 1 |
| E13 beta_hist 的 years 截短（hist/ystats 不动） | exit 1，`行数不一致：years=0 hist=1 ystats=1` |
| E14a stock_beta 的 sidx 越界（改 999999） | exit 1，`sidx 越界：[1, 999999] vs 股票池 [0,400)` |
| E14b stock_beta 少一行（349→348） | exit 1，`行数 348 != checkpoint n_ok 349` |

E13 正是你担心的那个场景：`zip()` 在 years 被截短时会静默少算一个年度，现在被行数一致性拦住。

---

## 七、仍然存在的边界

1. **数据清单是文件属性哈希**，识别不了"内容改写且大小与时间戳都不变"的情形（J8 保留）。
2. **worker RSS 只在 memtest 时实测**，取的是"当时负载下"的单进程占用。它是**下界近似**，
   不是上界保证；护栏已按 `max(常数, 实测)` 取大，并把 7 天有效期当作过期。
3. **可用内存波动大**（本轮观察到 1.4–7.7 GB）。全量需 ≥3.4 GB，机器忙时会被拒。
4. **时间预算 6.1–13.2 h 是两点外推**，真实值须用首块 `sec` 修正。
5. **A/B 的 run_id 天然不同**，`beta_hist.run_id` 与快照 `meta` 不参与比较（按设计）。
6. J1–J9 九项未覆盖项仍在验收清单里，未删除任何一条。

---

## 八、文件清单

| 文件 | SHA256[:16] | 说明 |
|---|---|---|
| `backtest_runner.py` | `53be5e17d8ce15af` | V2.5 执行器（89 KB） |
| `label_engine.py` | `f94eb44ba912c96b` | 未改 |
| `test_resume_consistency.py` | `3025fd18d1c022e6` | A/B 扩到 5 份 CSV |
| `test_final_swap_fault.py` | `9759ba5506dd1e57` | **新增**，final 切换故障注入 |
| `test_label_equivalence.py` | `688ffb52ef2ca65a` | 未改 |
| `run_v25_guards.sh` | — | **新增**，E1–E12 |

冻结件：`model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、
`importer.py` `7cc255e2f7148ae8`、`benchmark_minute_v2.parquet` `bca519e559a8db12`、
`signal_engine_v2.py` `09a02d2cfec4714e`、`label_engine.py` `f94eb44ba912c96b` —— **全部未变**。

数据清单：10,664 文件（HF 5,468 / GAP 5,196），43.93 GB，sha `63db06782b0a40cf`，**完整 10,664 条已持久化**。

---

## 九、本轮停止位置

- ✅ 已交付：V2.5 源码、故障注入日志、A/B 结果、完整自测日志
- ⏸ 等待：你对源码与上述证据的人工验收
- ❌ 未做：16 年全量、`compute_signals_v2` 优化（仍明确禁止）、任何冻结件改动

**本轮到此停止，不申请启动全量回测。**
