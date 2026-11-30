# Block 1 正式执行报告（120 日运行的第 2 块，--resume 续跑）

**授权**：比较器 `ad89ea2` 通过 + Block 0 验收通过后，你回复"批准"获批单块续跑
**结论**：✅ **单块成功完成，46.6 分钟，0 异常**；逐格比较器 **PASS**（允许差异恰好 48，全部为首日迁移率 NaN→有限实数）；跑完即停，未 finalize

---

## 一、续跑身份与状态恢复

| 项 | 值 |
|---|---|
| 命令 | `--stage run --resume --max-blocks 1 --allow-full-run`（其余参数与 Block 0 相同） |
| run_id | `525b6e497ee0`（**与 Block 0 同一 run**，指纹核对通过） |
| 状态恢复 | `从快照 after_block_00000.npz 恢复分组状态 (5468,)（meta 与当前运行一致）` |
| 执行块 | block 2/2 = 2026-07-24 ~ 2026-10-23（即"重算 Block 1"） |
| 内存 | 启动时实时可用 **6.96 GB**，need 2.36 GB，上限 6.40 GB ✅ |
| RSS 复用 | 376 MB / 22.1 h（有效期 168 h 内，五项配置匹配） |

## 二、执行结果

| 项 | Block 1（本次重算） | 原 Block 1（独立运行） |
|---|---|---|
| 有效 / NODATA / 异常 | **5,199 / 269 / 0** | 5,199 / 269 / 0（一致） |
| NODATA 分布 | **259 / 6 / 4** | 259 / 6 / 4（一致） |
| 输出时点 | 2,880 | 2,880 |
| 耗时 | 2,794.16 s = 46.6 min | 2,332.77 s = 38.5 min |
| 峰值 RSS | 2.06 GB | 2.006 GB |
| checkpoint | 追加 block 1 一行（共 2 行） | 单行 |

## 三、逐格比较（核心验收）：**PASS**

`compare_block1_rerun.py --orig formal_trial_block1 --orig-block 0 --new run_120d --new-block 1`

| 内容 | 结果 |
|---|---|
| ts_stats 全部数值列（IC/gm/n_ok/迁移率…） | **逐格 0 差异** |
| 首日迁移率 | 原 **48/48 NaN** → 新 **48/48 有限实数**（allowed = 48，唯一允许差异） |
| 非首日迁移率 | 逐格 0 差异 |
| `stock_beta` | 5,199 只 / 17 列逐股一致；`block` 列各侧等于自身块号（0/1，位置标签不参与 diff） |
| `beta_hist` | years / hist / yint / yfloat / edges 全部一致 |
| 结构检查 | 主键唯一、行数、键集合、列集合双向、股票集合 —— 全部通过 |

**结论：连续运行恢复的分组状态正确；除首日迁移率这一预期口径变化外，重算 Block 1 与原独立结果逐位相同。**

## 四、跨块连续性

| 检查 | 结果 |
|---|---|
| block 0 首日迁移率 | 48/48 NaN（无前序状态，符合预期） |
| **block 1 首日迁移率** | **0/48 NaN**（全部继承 block 0 末分组）✅ |
| 日期衔接 | block 0 末日 2026-07-23 → block 1 首日 2026-07-24（相邻 1 个自然日） |
| 两块日期 | 无重叠，合并正好 120 个交易日 |
| 迁移率均值 | block 0 = 0.788198 / block 1 = 0.787806 |

## 五、NODATA 逐股审计（269 只，`--block-index 1`）

| 原因 | 数量 |
|---|---|
| `no_sampled_bar_in_block` | 259 |
| `signals_empty` | 6（4 只 `valid_bars=0`、2 只 < 610 门槛） |
| `no_bars` | 4 |
| **全部 `last_timestamp` 早于块起点 2026-07-24** | ✅ |
| 按状态 | D 258 + L 11 |

12 只"部分覆盖"股票（11 只 L + 688287）在 block 1 **全部为 NODATA**（块内 0 采样 bar）——
与静态预估一致：它们的数据止于 2026-06-09 ~ 07-16，早于 07-24。
**对照 Block 0：同一批股票在 block 0 产生了有效样本。** 两块行为均与数据覆盖一致，无异常。

## 六、过程中的三处修复（均为审计/比较工具，未动执行器）

1. `audit_nodata.py` 期望分布原来硬编码 Block 1 的 259/6/4 → 改为从 `run.log` 按块解析
2. `audit_nodata.py` 多块 manifest 下重放窗口取错（取了全部 120 天）→ 改为按 `--block-index` 切片；
   并支持 `--block-index` 与按块选 checkpoint 记录
   （第一版重放曾得出 12 只"有数据"，就是窗口切错导致 —— 已当场查明并修正）
3. `compare_block1_rerun.py`：`stock_beta.block` 是运行内位置标签（原=0/新=1），
   改为各侧自校验等于自身块号，不参与跨运行 diff

修复后 18 项反证全部回归通过（E–R 11 + P–R 3 + S/T 2 + U/V 2）。

## 七、本轮未做的事

- ❌ 未 finalize（两块产物齐备，但 finalize 需单独授权）
- ❌ 未继续其他块（120 日运行只有 2 块，已全部完成）
- ❌ 未启动 16 年全量
- ❌ 未修改执行器、冻结模型、基准、引擎、参数
- ❌ 未触碰 `output/formal_trial_block1`

## 八、当前 run_120d 状态

- `checkpoint.jsonl`：2 行（block 0 + block 1），run_id `525b6e497ee0`
- `blocks/`：ts_stats / stock_beta / beta_hist 各有 block_00000 与 block_00001
- `state/`：after_block_00000、after_block_00001、seen_block×2、seen、universe、memguard、worker_rss
- `final/`：不存在

证据副本：`evidence/run_120d_block0/`（15 文件）与 `evidence/run_120d_block1/`（13 文件）。

---

## 附：文件计数口径说明（finalize 日志 8 vs `n_files` 7）

finalize 日志写「final/ 已切换完成（8 个文件）」，而 `_final_meta.json` 记 `n_files=7`。
两者都真实，口径不同：

- **8** = 切换后 `final/` 的**物理文件数**（含 `_final_meta.json` 自身）
- **7** = 写 meta **之前** tmp 的内容数（代码显式排除 meta 自身）= **6 份交付物 + `_tmp_meta.json`**

**没有文件丢失或多出**，两条记录指向同一个目录。详见 `evidence/run_120d_final/FILES_COUNT_NOTE.md`。

不改执行器的理由：修日志措辞需要变更 runner SHA、作废全部 checkpoint，代价不成立；
已列为 V2.9 候选改动（`n_files` 定义改为交付物文件数、排除全部元数据文件）。
