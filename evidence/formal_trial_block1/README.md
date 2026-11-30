# 试运行 Block 1 证据包

本目录是 `output/formal_trial_block1/` 的只读副本（`output/` 被 .gitignore 排除，故复制到这里供独立复核）。

## 身份

| 项 | 值 |
|---|---|
| runner SHA256[:16] | `71c8bd0deea81182`（V2.8） |
| run_id | `faee1d5c4a45` |
| 数据清单 SHA（清单内部 `sha` 字段） | `63db06782b0a40cf` |
| universe_sha | `19bf4b5d5bbfbf55` |
| 窗口 | 2026-07-24 ~ 2026-10-23（60 交易日） |
| 股票池 | 5,468（SH 2,423 / SZ 3,045；其中 universe_status=D 258） |

> 注意：`source_data_manifest.json` 里比较的是 **JSON 内部 `sha` 字段**（文件清单哈希），不是 JSON 文件本身的哈希。

## 文件

| 文件 | 说明 |
|---|---|
| `manifest.json` | 运行指纹 + 60 日清单 + 块定义 |
| `checkpoint.jsonl` | 1 行：n_ok=5199 / n_nodata=269 / n_err=0 / sec=2332.77 / peak_rss |
| `run.log` | 完整运行日志（含内存预算与异常分类） |
| `blocks/ts_stats/block_00000.parquet` | 2,880 行 × 49 列（60 日 × 48 槽） |
| `blocks/stock_beta/block_00000.parquet` | 5,199 行，按 sidx 排序 |
| `blocks/beta_hist/block_00000.npz` | years / hist / yint / yfloat / edges / run_id |
| `state/after_block_00000.npz` | 分组快照 + meta(run_id/block/n_stocks/fp_digest) |
| `state/seen_block/block_00000.npz` | 块级年度股票证据（flags 1×5468，True=5199） |
| `state/seen.npz` | 全局累计（years 2025/2026/2027） |
| `state/universe.parquet` | sidx↔symbol 快照 |
| `state/{memtest,memguard,worker_rss}.json` | 内存实测与护栏记录 |
| `nodata_audit.csv` | **269 只无数据股票逐股明细**（见下） |
| `audit_nodata.py` | 生成上表的脚本，可直接从本目录复算 |
| `source_data_manifest.json` | 数据清单核验副本（10,664 条，见下方说明） |

### 关于 `source_data_manifest.json`（核验副本，非运行时快照）

- 本文件 `built_at = 2026-11-30 17:40:04`，**晚于正式运行（2026-11-30 00:27）**，是运行后重新生成的清单。
- 其**文件列表哈希 `sha = 63db06782b0a40cf`** 与运行期 `manifest.fingerprint.source_manifest_sha`、
  以及 `state/worker_rss.json` 的绑定值**三者一致**，因此可确认清单内容与运行时相同。
- 用途：让审查者能逐条核对 10,664 个源文件的相对路径、字节数、`mtime_ns`，而不只相信一个 16 位 SHA。
- **已知改进项**：未来正式运行应在运行目录中直接保存"运行时清单快照"，避免依赖事后重建。
  （本轮按你的要求未修改 V2.8 执行器。）

## NODATA 审计结论（269 只）

**全部 269 只的 `last_timestamp` 都早于块起点 2026-07-24**，即窗口内根本没有 bar。这不是计算失败。

| 执行器原因 | 数量 | 细分 | 说明 |
|---|---|---|---|
| `no_sampled_bar_in_block` | 259 | 全为"窗口内无采样 bar" | 有效分钟 711 ~ 819,722（中位 475,198），数据真实存在，只是都在窗口之前 |
| `signals_empty` | 6 | 4 只 `valid_bars=0`（有 bar 但全是零成交/无效分钟）；2 只 `valid_bars≤236`（< 引擎门槛 610） | 引擎返回空的真实原因 |
| `no_bars` | 4 | HF 文件仅 27–85 KB、窗口内 0 行 | 数据在 2010 年就结束 |

按目录状态：**D（退市）258 只 + L（在市）11 只**。

### 11 只非 D 股票（你算出的 ≥11 口径）

`000004 / 002808 / 002898 / 300029 / 600193 / 600421 / 600599 / 600608 / 600636 / 600696 / 605081`

它们的 `last_timestamp` 集中在 **2026-06-23 ~ 2026-07-16**，早于 Block 1 起点 2026-07-24。

**L 状态，但数据源最后记录早于研究窗口；实际上市、停牌或数据源缺失原因待核实。**
当前只能确认这些股票在本研究窗口内没有可用数据，**不能据此推断其实际交易状态**，
也不应永久从股票池剔除。

结论：**数据源覆盖截止早于研究窗口，目录状态与数据覆盖情况存在不一致，原因待核实。**

这组股票不影响本块结果（窗口内没有贡献任何样本）；但全量运行中会让"在池但无数据"的数量偏高，
建议后续单独跟踪，并逐块按实际数据判断，而不是一次性剔除。

## 复算（从本目录）

审计脚本**不重实现流水线**：`reason` 直接取自 `backtest_runner._process_stock()` 的返回值；
`bars / valid_bars / sig_rows / sampled_rows / finite_beta` 是辅助诊断量，不参与判定。

```bash
# 在仓库根目录执行（产物读 evidence/，原始数据仍在本地磁盘）
python evidence/formal_trial_block1/audit_nodata.py     --repo .     --evidence-dir evidence/formal_trial_block1     --hf-root   O:/data/hf-ashare-1min/data/stock_1m     --gap-root  O:/data/hf-ashare-1min-gap     --meta      O:/data/hf-ashare-1min/metadata/coverage_by_instrument.csv     --benchmark output/benchmark_minute_v2.parquet
```

**运行前提**（重要）：

- 需要 `backtest_runner.py`（`--repo` 指向仓库根目录，脚本从中 import 执行器）；
- 需要本地 HF/GAP 分钟数据与 V2 基准 parquet —— **43.93 GB 原始数据不入 Git**，
  因此本脚本不是"只靠仓库就能跑"的；
- 若只需离库核对（不重放计算），直接读 `nodata_audit.csv` 即可。

复算时会先做**身份映射校验**：`sidx / symbol / exchange` 三列必须逐行相等
（只比 `sidx` 不足以排除"代码或交易所错位"）。
