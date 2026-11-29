# 回测执行系统 V2.3 交付报告

**日期**：2026-11-26
**状态**：V2.2 的四项 P0 + 四项 P1 全部修复并自测通过；**16 年全量计算未启动**
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py` / 冻结参数 / V2 基准

---

## 一、你指出的问题，逐条对应

| 你的编号 | 问题 | 我的确认 | 修复 | 证据 |
|---|---|---|---|---|
| P0-1 | `prev_buckets.npz` 只存最新状态，续跑会拿到 block 1 的状态而非 block 0 | **成立**。`state_p` 每次覆盖写，续跑无条件加载 | 每块写 `state/after_block_XXXXX.npz`；checkpoint 记 `state_after`；续跑只从 `start_block-1` 的快照恢复；不连续默认作废缺口后的块并逐条打印 | `resume_ab_test.log`：3 块 × 全字段 max\|Δ\|=**0.000e+00** |
| P0-1b | D8 只证明能重算，未证明状态能回滚 | **成立**，且比你说的更糟：快照可能"超前"于 checkpoint | 新增 A/B 对照：**保留** `after_block_00001.npz`（超前快照）+ 删 block1 产物 + 截断 checkpoint 后再续跑 | 若误用超前快照，block1 首日迁移率必然非 0；实测 0.000e+00 |
| P0-1c | 状态/块文件应原子替换 | 成立 | `_atomic_parquet/_atomic_npz/_atomic_text`：同目录 tmp + `os.replace`；checkpoint 追加后 `fsync` | 代码 |
| P0-2 | `got is None` / `ts.size<300` 直接 return，不试更长窗口 | **成立** | 改为 `continue` 逐档后试 | 四档 trace 落盘 `verify_warmup.parquet` |
| P0-2b | 8× 后仍不足也继续算，循环后无强制检查 | **成立** | 末档改为**全历史**；末档仍不足时：`warm_full=True` → 合法冷启动（记录）；否则返回 ERR 拒绝该股 | 代码 + `warm_tier/warm_full` 列 |
| P0-2c | verify 的 `pad` 只有 40 天，三档起点全落在 `pad[0]` | **成立**（`pad[len(pad)-40/120/320]` 均取到 `pad[0]`） | 起点改由**完整日历**构造 | 四档起点：2018-08-08 / 2018-04-13 / 2017-06-20 / 2010-10-08 |
| P0-2d | verify 没真正覆盖薄股 | 成立（按 `records` 最小的三只全历史无信号，被跳过） | 先实测筛选"1× pad 内 < 2522 有效分钟"的候选；并新增**确定性退档压测**（第 1 档压到 3 个交易日） | 714 < 2522 → 退到第 3 档（7140），与全历史 1.05e-12 |
| P0-3 | `_mem_guard` 只算 W（567 MB），真实峰值 ≈1.7 GiB | **成立** | ① rank 按行分块（`_rank_rows` 不再整块 float64）；② 相关系数/分组均值按 256 行分块；③ `estimate_peak_bytes()` 按实际分配顺序建模；④ psutil 失败即拒绝；⑤ 运行期采样进程树峰值 RSS 写入 checkpoint | 实测主进程峰值 **1.24 GB**，估算 1.38 GB（比值 0.90） |
| P0-4 | finalize 不校验完整性；`--max-blocks` 截断仍汇总 | **成立** | 校验块数/块号连续/run_id/三类文件可读/日期无缺无重/无多余旧文件；截断时跳过 finalize 并打印 | 五道门实测：exit 3 / 3 / 0+无final / 1 / 1 |
| P0-4b | manifest 无指纹 | 成立 | 指纹 = start/end/block_days/pad_days/ic_step/n_stocks/universe_sha/benchmark_sha/engine_sha/label_sha | 改 block-days 续跑 → exit 3 并打印差异字段 |
| P1-1 | 迁移率冒充换手率；文档有单位错误 | **成立，且我的 16% 错得离谱**：0.80×20bps = 16 bps = **0.16%**，我高估两个数量级 | 更名 `bucket_migration_rate`；summary 加口径警告；计划/清单删除该表述 | `summary.md` |
| P1-2 | beta 直方图 [-6,6] 截断使极端值消失 | 成立 | 年度 n/均值/std/负值占比/极端占比改用**精确累加器**；补 `n_below_lo`/`n_above_hi` | `beta_diagnostics.csv` |
| P1-3 | 冒烟证据与清单不一致（清单 4 块，日志 1 块） | **成立**。我第一次跑 4 块后为了排查采样 bug 重跑了 1 块版本，清单没跟着改 | 重做 4 块冒烟并保存完整日志 | `v23_full_test.log`：4 块 / 39 交易日 / 0 异常 / 完整性通过 |
| P1-4 | worker 异常静默 | 成立 | 区分 `NODATA`（带原因）与 `ERR`；ERR 落 `worker_errors/*.parquet`；异常率 >0.5% 终止该块 | 门禁在 11.75% 时正确终止 |
| 禁止项 | 不要优化 `groupby.transform(lambda)` | 遵从 | 未改 `signal_engine_v2.py`（哈希 `09a02d2c…` 与验收时一致） | SHA256 |

---

## 二、只有真跑才会暴露的三个 bug（都在本轮 A/B 与冒烟中被抓到）

1. **`np.load` 句柄泄漏** → Windows `os.replace` 报 `WinError 5 拒绝访问`。
   `NpzFile` 不关闭会一直持有文件句柄，续跑写 `seen.npz` 时直接崩。全部 `np.load` 改 `with`。
   这是 D8 那次"通过"完全掩盖掉的问题——只有真正做 A/B 对照才会撞上。
2. **`stock_beta` 行序不定**：`imap_unordered` 到达顺序随机，落盘未排序 → 两次运行无法逐行对照。
   已按 `sidx` 排序写盘（确定性输出本身也是可审计性要求）。
3. **停牌股被误判为异常**：块内有 bar 但无有效分钟（整段停牌）曾返回 ERR，
   47 只股票触发 11.75% 异常率、门禁误杀该块。现归为 NODATA 并记录原因。

---

## 三、内存：你的估算是准的

| 项 | 你的估算 | 我的实测 |
|---|---|---|
| W 矩阵 | 567 MB | 0.69 GB（含分配开销） |
| 标签 Rank（4×float64） | 504 MB | 已消除（改为逐 horizon + float32 + 分块） |
| 分数 Rank（5×float64） | 630 MB | 已降为 5×float32 = 0.31 GB |
| 合计 | ≈1.70 GiB | **实测峰值 1.24 GB**（改分块前实测 1.68 GB） |
| 6 worker 总预算 | — | 1.68 + 6×0.22 + 0.6 = **4.20 GB > 可用 3.94 GB → 跑不了** |

**结论：V2.2 的默认配置（block=60 / 6 worker）在这台机器上本来就跑不起来。**
现默认降为 **4 worker**，并按下表标定：

| 可用内存 | 建议 | 矩阵峰值 |
|---|---|---|
| ≥3.0 GB | block=60 / workers=4 | 1.38 GB |
| 2.5–3.0 GB | block=40 / workers=4 | 1.06 GB |
| 2.0–2.5 GB | block=30 / workers=3 | 0.90 GB |

- 单 worker RSS 实测 **205 MB**（4 worker 树峰值 1.07 GB、6 worker 1.48 GB），常数取 220 MB。
- `WORKER_RSS_EST` 与 `RESERVE` 都不再是拍的：worker 按实测，余量按规模标定（0.45×矩阵峰值，夹 [0.15, 0.60] GB）。
  后者是因为固定 0.6 GB 余量会把 6 MB 的冒烟作业也拦掉（实测发生过）。
- 判定改为 `need ≤ 0.92 × avail`（留 8%）。psutil 读不到 → 直接拒绝，不再当无穷大。
- 每块开算前打印 `主进程峰值 / workers×RSS / 余量 = need` 与 `avail`，事后可在日志复核。

---

## 四、自测结果（`v23_full_test.log`，9 项全绿）

| 套件 | 结果 |
|---|---|
| B 标签等价性 | PASS，20/20，全期 max\|Δ\|=**0.000e+00**，NaN 同构全 True |
| C 预热四档 | 48/48 通过；四档起点互异 |
| C2 退档压测 | 3/3：714 → 第 3 档 7140，与全历史 1.05e-12 / 8.28e-13 / 1.57e-12 |
| D 四块冒烟 | 4 块 / 39 交易日 / 400 只 / **0 异常** / 完整性校验通过 |
| D1 断点回滚 A/B | 3 块 × 全字段 max\|Δ\|=**0.000e+00**（含 `bucket_migration_rate`） |
| E1 非 resume 拒绝启动 | exit **3** |
| E2 指纹不匹配拒绝续跑 | exit **3**（打印 `block_days (10,5)` 等差异） |
| E3 截断不 finalize | exit 0 且 `final/` 不存在 |
| E4 缺块拒绝汇总 | exit **1**（`块 1 缺文件：block_00001.parquet`） |
| E5 旧文件残留拒绝 | exit **1**（`block_00099` 被拒） |

冒烟分块细节（每块）：有效 351/349/342/326，无数据 49/51/58/74，异常 **0**，峰值 RSS 1.08–1.10 GB。

---

## 五、仍然存在的边界（不粉饰）

1. **真实数据压不到退档路径**：40 只候选薄股在 1× pad（40 交易日）内都有 ≥2522 有效分钟。
   这本身是好消息（默认 pad 足够），但意味着退档代码路径**只能靠合成压测证明**（已做）。
2. **时间预估波动 2 倍**：plan 探针在两次不同负载下给出 248 ms 与 535 ms / 股票·块
   （4.1 h vs 13.2 h）。**不要用预估值排期**，用首块实测 `sec` 外推。
3. **可用内存本身在波动**（实测区间 1.58–4.09 GB）。启动前必须现场跑 `--stage memtest`，
   被护栏拒绝时按上表降参，而不是绕过护栏。
4. J1–J8 八项已知未覆盖（代理退市日、ST 缺失、5 分钟 IC 幅度存疑、IC 采样粒度、
   per-stock beta 月度粒度、真实换手率未实现、未做子集切分、退档压测为合成构造）已写入验收清单 §J。

---

## 六、文件清单

| 文件 | 说明 | SHA256[:16] |
|---|---|---|
| `backtest_runner.py` | V2.3 执行器（66 KB） | `4e1d83dc2d576e59` |
| `label_engine.py` | 向量化标签 | `f94eb44ba912c96b` |
| `test_label_equivalence.py` | 标签等价性证明 | `688ffb52ef2ca65a` |
| `test_resume_consistency.py` | **新增**，断点回滚 A/B 对照 | `3b4944f8567227af` |
| `run_v23_suite.sh` | **新增**，9 项自测链 | — |
| `backtest_execution_plan.md` | 执行计划 V2.3 | — |
| `backtest_acceptance_checklist.md` | 验收清单 V2.3（A–J） | — |
| `v23_full_test.log` | 全量自测链输出 | — |
| `resume_ab_test.log` / `verify_v23.log` / `smoke_test_v23.log` | 各自详细日志 | — |

冻结件核对：`src/model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、
`src/importer.py` `7cc255e2f7148ae8`、`benchmark_minute_v2.parquet` `bca519e559a8db12` —— **全部未变**。
`signal_engine_v2.py` `09a02d2cfec4714e` —— 与 V2.2 验收时一致，本轮零改动。

---

## 七、本轮停止位置

- ✅ 已交付：V2.3 源码、两份文档、全套日志与 CSV、SHA256
- ⏸ 等待：你对源码与上述证据的人工审查
- ❌ 未做：16 年全量计算、任何全量脚本运行、`compute_signals_v2` 优化

**本轮到此停止，不申请启动全量回测。**
