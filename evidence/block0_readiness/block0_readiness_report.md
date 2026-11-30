# Block 0 执行准备报告（未启动计算）

**授权状态**：规划已批准；**Block 0 正式执行仍待你明确授权**
**结论**：准备项 6/7 通过，**第 7 项（内存）当前不满足**——机器可用内存被其他程序占住。

---

## 一、运行目录（独立、未覆盖任何旧产物）

| 项 | 值 |
|---|---|
| 目录 | `output/run_120d`（**新建**，与 Block 1、plan_120d 均独立） |
| run_id | `51b297256fd9`（与规划目录 `669f675d679f` 不同，是一次新的 manifest） |
| 区间 | 2026-04-27 ~ 2026-10-23（120 交易日） |
| block 0 | 2026-04-27 ~ 2026-07-23（60 天） |
| block 1 | 2026-07-24 ~ 2026-10-23（60 天） |
| 股票池 | 5,468（无 `--limit-stocks`） |
| 指纹 | `source_manifest_sha 63db06782b0a40cf` / `runner_sha 71c8bd0deea81182` / block 60 / pad 40 / ic 5 |
| 当前状态 | 只有 `manifest.json` + `run.log` + `state/`；**无 checkpoint、无块产物、无 final** |

原 Block 1 目录 `output/formal_trial_block1` 未被触碰（checkpoint mtime 仍为 2026-11-30 00:27:09、run_id `faee1d5c4a45`）。

## 二、RSS 门禁（复用判定由执行器自己做）

护栏要求 RSS 实测必须落在**同一个 out 目录**，因此把 Block 1 的实测复用进 `run_120d/state/worker_rss.json`。
执行器 `--stage memguard` 校验结果：

| 字段 | 值 | 判定 |
|---|---|---|
| measured_at | 2026-11-29 23:47:56（19.6 h 前，上限 168 h） | ✅ 未过期 |
| per_worker_rss | 375.9 MB | — |
| workers | 1 | ✅ |
| block_days | 60 | ✅ |
| ic_step_min | 5 | ✅ |
| runner_sha | `71c8bd0deea81182` | ✅ |
| source_manifest_sha | `63db06782b0a40cf` | ✅ |

日志原文：`workers 1×0.38[memtest 实测 376 MB（1 worker，19.6 h 前）]`
→ **RSS 项通过，无需重测**（若改成 workers=4 必须重测）。

## 三、内存门禁：当前不通过（唯一阻塞项）

```
内存预算: 主进程 1.38 GB + 1×0.38 GB + 余量 0.60 = 2.36 GB
需可用 ≥ 2.56 GB（need / 0.92）
实测可用: 1.94 ~ 2.14 GB   → ❌ 拒绝
```

原因已定位：`python.exe pid=28128` 占用 **5.11 GB**，命令行是 `K:\股市\composite5_sim...` ——
属于你另一条线的进程，**我没有动它**。

| 项 | 值 |
|---|---|
| 总内存 | 17.08 GB |
| 当前可用 | 1.94 GB（多次采样 1.94–2.14） |
| 本任务需要 | ≥ 2.56 GB |
| 缺口 | 约 0.5–0.6 GB |

处理选项（需要你决定，我不擅自动手）：

1. **等那个进程跑完**（最稳妥，无副作用）；
2. 你手动释放部分内存后再启动；
3. 缩小配置 —— 但这会改变研究设计（block=60/pad=40/ic=5 是你定的），**我不建议**。

## 四、Block 0 的启动命令（待授权后原样执行）

```bash
PY="C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe"
$PY backtest_runner.py --stage run \
    --start 2026-04-27 --end 2026-10-23 \
    --block-days 60 --pad-days 40 --ic-step-min 5 \
    --workers 1 --max-blocks 1 --allow-full-run \
    --out output/run_120d
```

- `--max-blocks 1`：跑完 block 0 立即停止，不会进入 block 1
- **不带 `--resume`**：新运行从零开始
- **不带 finalize**：manifest 声明 2 块，只完成 1 块时 finalize 会因"块数不足"拒绝（设计如此）
- 预计耗时：约 1.9 h（按 Block 1 实测 427 ms/股 × 5,468）

## 五、启动前必须满足的三条（缺一不启）

| # | 条件 | 现状 |
|---|---|---|
| 1 | 可用内存 ≥ 2.56 GB | ❌ 当前 1.94 GB |
| 2 | 无其他进程占用 `output/run_120d` | ✅ 目录只有 manifest/log/state |
| 3 | 你的明确执行授权 | ⏸ 待批准 |

## 六、Block 0 完成后将交付的验收项（按你的新增要求）

1. 完整性与闭合：`n_ok + n_nodata + n_err == 5468`；`ts_stats` 行数 == 60×48；日期集合 == manifest 60 日；slot 0–47 齐全无重复
2. **NODATA 逐股明细**（复用 `audit_nodata.py`，按 block 0 重算），并核对：
   - 11 只 L 状态股票**是否真的在 block 0 产生有效信号**（预估它们落在"部分覆盖"，可能产生样本）
   - 688287 在 2026-06-09 之后**是否正确判为无数据，而不是填零**
   - 部分覆盖股票在数据结束后是否被正确截断（不补零、不外推）
3. 异常率（门禁 0.5%）、峰值 RSS、实际耗时、内存护栏日志
4. Beta 分布（`beta_mean` 中位、`neg_ratio`、`gt2_ratio`）与 Block 1 对比
5. 迁移率统计（block 0 无前序状态，首日应为 NaN —— 与 Block 1 同理）
6. 资源：峰值 RSS vs 预算 2.36 GB

## 七、Block 1 的验收口径（已备好比较器）

`compare_block1_rerun.py` 已就绪并**自证有效**：

| 自测 | 构造 | 结果 |
|---|---|---|
| A 同目录自比 | 无差异 | ✅ 0 差异 |
| B 仅首日迁移率 NaN→实数 | 48 个时点 | ✅ PASS，允许差异=48 |
| C 非首日 IC 改 1e-6 | 1 处 | ❌ 报 `ic_Strength_h5: 1 处差异（max\|Δ\|=1.000e-06）` |
| D 首日以外迁移率被填 | 96 处 | ❌ 报 `非首日 96` |

规则：**除 block 首日 `bucket_migration_rate`（原 NaN → 新实数）外，任何字段任何时点的差异都算违规**；
并强制首日 48 个时点齐全。比较内容覆盖 `ts_stats` 逐格、`stock_beta` 逐股、`beta_hist` 五个数组。

用法（Block 1 完成后）：
```bash
python compare_block1_rerun.py \
  --orig output/formal_trial_block1 --orig-block 0 \
  --new  output/run_120d           --new-block 1
```

## 八、本轮未做的事

- ❌ 未执行任何 block（`--stage run` 未运行）
- ❌ 未 `--resume`、未 finalize
- ❌ 未修改 Block 1 任何产物
- ❌ 未修改 V2.8 执行器、冻结模型、基准、信号引擎、标签引擎、冻结参数
- ❌ 未启动 16 年全量
- ❌ 未动那个占 5.11 GB 的外部进程
