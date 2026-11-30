# Block 0 正式执行报告（120 日运行的第 1 块）

**授权**：比较器 `bfe8334` 通过后获批执行 Block 0；`--max-blocks 1`、不 resume、不 finalize
**结论**：✅ **单块成功完成，38.5 分钟，0 异常**；已按 `--max-blocks=1` 停止，未进入 Block 1

---

## 一、身份与配置

| 项 | 值 |
|---|---|
| runner SHA256[:16] | `71c8bd0deea81182`（与 manifest 指纹一致） |
| run_id | `525b6e497ee0` |
| 数据清单 SHA（JSON 内部 `sha`） | `63db06782b0a40cf`（与指纹一致） |
| 区间 / 块数 | 2026-04-27 ~ 2026-10-23，manifest 声明 **2 块**，已完成 **1 块** |
| block 0 | 2026-04-27 ~ 2026-07-23（60 交易日） |
| 参数 | block=60 / pad=40 / ic_step=5 / workers=1 |
| 股票池 | 5,468（无 `--limit-stocks`） |

## 二、执行结果

| 项 | 值 |
|---|---|
| 退出码 | **0** |
| 实际耗时 | 2,285.9 s（worker 阶段）→ 整块 **2,311.74 s = 38.5 min** |
| 有效 / 无数据 / 异常 | **5,211 / 257 / 0** |
| 异常率 | 0.00%（门禁 0.5%） |
| 输出时点 | **2,880** = 60 日 × 48 槽 |
| 进程树峰值 RSS | **2.048 GB** |
| 内存预算 | need 2.36 GB / 启动时实时可用 **6.27 GB** / 上限 5.77 GB |
| 停止方式 | 日志 `达到 --max-blocks=1，停止` → `本次跑了 1 块` |

**闭合关系**：5,211 + 257 + 0 = 5,468 ✅；2,880 = 60×48 ✅

## 三、完整性核查

| 检查 | 结果 |
|---|---|
| `ts_stats` 行数 | 2,880 |
| 日期集合 == manifest 前 60 日 | ✅ 完全相等 |
| `minute_slot` | 0–47 全集 |
| `(date, slot)` 重复 | 0 |
| `n_valid` 全 NaN 行 | 0（中位 4,930） |
| 首日迁移率 | **48/48 为 NaN**（本块无前序状态，符合预期） |
| `stock_beta` | 5,211 行，block 全 0，sidx 无越界 |
| `beta_hist` | years=[2026]，hist (1,1200)，yint (1,6)，yfloat (1,2)，edges (1201) |
| `seen_block` | 1×5,468，True 数 5,211 == n_ok |
| 状态快照 | `after_block_00000.npz`，meta 含 run_id/block/n_stocks/fp_digest |
| `final/` | **不存在** |
| `blocks/*/block_00001.*` | **不存在**（未进入第二块） |

## 四、NODATA 逐股审计（257 只）

审计脚本直接调用执行器 `_process_stock()` 取原因码，**精确复现**运行日志：

| 原因 | 数量 | 细分 |
|---|---|---|
| `no_sampled_bar_in_block` | 249 | 块内无采样 bar |
| `signals_empty` | 4 | `valid_bars=0`（有 bar 但全零成交） |
| `no_bars` | 4 | 无可用 bar |

- **257 只全部 `last_timestamp` 早于块起点 2026-04-27**，且**全部为 D 状态**
- 与静态预估的"必然无数据 257 只"**完全吻合**
- 辅助诊断列（bars / valid_bars / sig_rows / sampled_rows / finite_beta）**257/257 非空**

> 审计脚本原先把 Block 1 的 259/6/4 硬编码为期望值，对 Block 0 误报"不一致"；
> 已改为从本次 `run.log` 解析期望值（不同块分布本就不同）。

## 五、你特别要求的三项核对

### 1. 11 只 L 状态股票是否真的在 Block 0 产生有效信号 —— **是，11/11 全部产生**

| symbol | n_bars | beta_n | beta_mean | beta_std | neg_ratio |
|---|---|---|---|---|---|
| 000004 | 17,602 | 495 | 0.0532 | 0.1247 | 0.384 |
| 002808 | 17,362 | 520 | 0.2928 | 0.4249 | 0.371 |
| 002898 | 17,362 | 376 | 0.0104 | 0.1560 | 0.492 |
| 300029 | 17,122 | 479 | 0.9547 | 0.5688 | 0.004 |
| 600193 | 13,440 | 514 | 2.8068 | 0.7700 | 0.000 |
| 600421 | 13,920 | 410 | 0.0412 | 0.3080 | 0.561 |
| 600599 | 13,920 | 525 | −0.3719 | 0.3242 | 0.966 |
| 600608 | 16,544 | 492 | 0.5157 | 0.6968 | 0.252 |
| 600636 | 14,160 | 649 | 0.2680 | 0.1169 | 0.000 |
| 600696 | 14,160 | 609 | 0.4142 | 0.4687 | 0.223 |
| 605081 | 16,881 | 379 | −2.2698 | 0.9014 | 0.929 |

`beta_n` 全部 > 0，`n_bars` 13,440–17,602 —— 与"部分覆盖"的静态判断一致。
这也解释了为什么 Block 0 的 NODATA 里**没有任何非 D 股票**。

### 2. 688287 在 2026-06-09 之后是否被正确判为无数据（而非填零）—— **是**

| 项 | 值 |
|---|---|
| `stock_beta` | n_bars 12,960，beta_n 657 |
| 逐股重放的 bar 区间 | 2026-02-27 09:31 ~ **2026-06-08 15:00** |
| 2026-06-10 之后的 bar 数 | **0** |

未外推、未补零。目录 `last_timestamp` 记的是 2026-06-09 09:30，而 09:30 这根不在
分钟索引集合内（`MINUTES` 从 09:31 起），因此最后一根有效 bar 是 06-08 15:00 —— 两者不矛盾。

### 3. 部分覆盖股票在数据结束后是否被正确处理 —— **是**

12 只"部分覆盖"股票（11 只 L + 688287）全部产生有效结果，且数据结束后不再有 bar；
没有出现"数据结束后继续填零"的样本。佐证：`n_valid` 每天非零、无全 NaN 行，
`stock_beta` 的 `beta_n` 与逐股重放的有限 beta 数一致。

## 六、产物

```
output/run_120d/
├── manifest.json                  run_id 525b6e497ee0，2 块声明
├── checkpoint.jsonl               1 行（仅 block 0）
├── run.log                        完整日志
├── nodata_audit.csv               257 只逐股明细
├── blocks/ts_stats/block_00000.parquet      852,973 B
├── blocks/stock_beta/block_00000.parquet    437,485 B
├── blocks/beta_hist/block_00000.npz           5,470 B
└── state/{after_block_00000,seen_block/block_00000,seen,universe,memguard,worker_rss}
```

证据副本：`evidence/run_120d_block0/`（15 文件 / 1.44 MB），与 `output/run_120d` 逐文件一致。

## 七、本轮未做的事

- ❌ 未执行 Block 1（`--max-blocks=1` 已生效）
- ❌ 未 `--resume`
- ❌ 未 finalize（无 `final/`）
- ❌ 未修改执行器、冻结模型、基准、引擎、参数
- ❌ 未触碰 Block 1 的 `output/formal_trial_block1`
- ❌ 未启动 16 年全量

## 八、下一步（待授权）

Block 1 需要在**同一 run** 内续跑：

```bash
$PY backtest_runner.py --stage run --start 2026-04-27 --end 2026-10-23 \
  --block-days 60 --pad-days 40 --ic-step-min 5 --workers 1 \
  --max-blocks 1 --resume --allow-full-run --out output/run_120d
```

预期：从 `after_block_00000.npz` 恢复分组状态（不重新初始化），完成 block 1，
然后用 `compare_block1_rerun.py` 与原 Block 1 做**逐格**比较
（唯一允许差异：首日迁移率 NaN → 有限实数，48 个时点）。
