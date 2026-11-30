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
| `audit_nodata.py` | 生成上表的脚本，可直接复算 |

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

它们的 `last_timestamp` 集中在 **2026-06-23 ~ 2026-07-16**，即窗口开始前 1 至 1 个月停止有数据，但目录 `universe_status` 仍是 L。
结论：**目录状态滞后**（已实际停止交易/停牌，尚未被标为 D），不是因子计算或数据读取失败。
处理方式不影响本块结果（这些股票在窗口内本就不可交易）；但在全量运行中会让"在池但无数据"的股票数偏高，建议后续单独跟踪这一组的状态更新。

## 复算

```bash
python audit_nodata.py     # 直接调用执行器 _process_stock，复现 259/6/4 与逐股明细
```

审计脚本**不重实现流水线**：原因码直接取自 `_process_stock` 的返回值，因此与运行期在构造上一致。
