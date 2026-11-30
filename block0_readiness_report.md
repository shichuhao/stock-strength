# Block 0 执行准备报告（未启动计算）

**授权状态**：规划已批准；**Block 0 正式执行仍待你明确授权**
**结论**：准备项 **7/7 通过**。
内存曾因外部进程（PID 28128）占用被护栏拒绝；该进程已**自行退出**（我未触碰），
实时 memguard 于 2026-11-30 19:35 通过（可用 5.90 GB / 需求 2.36 GB / 上限 5.43 GB）。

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

## 三、内存门禁：曾不通过，现已通过（实时实测）

**第一次（19:23）**：可用 1.94–2.14 GB < 需 2.56 GB → ❌ 拒绝。
定位为 `python.exe pid=28128` 占 5.11 GB（`K:\股市\composite5_sim...`），**未动它**。

**第二次（19:35，实时）**：该进程**已自行退出**（`psutil` 查询返回 NoSuchProcess），
总内存 17.08 GB、可用 **6.04 GB**，memguard 输出：

```
内存预算: 主进程 1.38 GB + workers 1×0.38 [memtest 实测 376 MB，19.8 h 前] + 余量 0.60 = 2.36 GB
可用 5.90 GB，上限 5.43 GB（92%）
✅ 护栏通过（需可用 ≥2.56 GB）
```

| 项 | 第一次 19:23 | 第二次 19:35（实时） |
|---|---|---|
| 可用内存 | 1.94–2.14 GB | **6.04 GB** |
| need | 2.36 GB | 2.36 GB |
| 上限（92%） | 1.94 GB | 5.43 GB |
| 判定 | ❌ 拒绝 | ✅ **通过** |

说明：内存是**运行时条件**，本报告只证明"19:35 这一刻达标"。
真正启动时 `_mem_guard()` 仍会重新读取 `psutil` 并为每块判一次（fail-closed），
所以若届时内存再次被占，执行器仍会拒绝——这是设计意图。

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
| 1 | 可用内存 ≥ 2.56 GB | ✅ 19:35 实测 5.90 GB（执行时仍会重新判） |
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

`compare_block1_rerun.py` 已按第二轮意见重写，并跑完 E–O 共 11 项反证（**11/11**）。

### 本轮补齐的四处边界

| 编号 | 漏洞 | 修法 |
|---|---|---|
| A | `nan_x & ~nan_y` 把 ±Inf 也当成合法目标 | 允许掩码改为 `nan_x & np.isfinite(y) & is_first` |
| B | `isfinite(x) & isfinite(y)` 让「0.5 → Inf」两边都不进检查 | 新增 **Inf 模式**比较：位置必须一致，且符号必须一致 |
| C | 只查 stock_beta 是否多出列，不查缺列 | 列集合**双向**比较（`ts_stats` 同样双向） |
| D | 只用集合比主键，重复项被集合吞掉 | 先各自检查 `duplicated(["date","minute_slot"]) == 0`，再比行数与键集合 |

另：`beta_hist` 数组改用 `np.array_equal(..., equal_nan=True)`，`NaN==NaN` 视为相同、`+Inf` 与 `-Inf` 视为不同，避免 `inf - inf = nan` 让比较失效。

### 反证矩阵（E–O）

| 编号 | 构造 | 期望 | 实际 | 命中信息 |
|---|---|---|---|---|
| E | 首日原 NaN → 新有限实数（48 时点） | PASS | ✅ | 允许差异 48 |
| F | 首日原实数 0.50 → 新 0.55 | FAIL | ✅ | `48 处数值差异（首日 48 处）` |
| G | 首日原实数 → 新 NaN | FAIL | ✅ | `原非NaN→新NaN 48` |
| H | 非首日迁移率被填 | FAIL | ✅ | `2736 处（首日 0 处）` |
| I | 新 ts_stats 多出 `ic_EXTRA_h5` | FAIL | ✅ | `列集合不一致：多 ['ic_EXTRA_h5']` |
| J | 新 stock_beta 重复 symbol | FAIL | ✅ | `stock_beta(新) 存在重复 symbol` |
| K | 首日原 NaN → 新 **+Inf** | FAIL | ✅ | `NaN 模式违规（非法 NaN→非NaN 48）` + `Inf 模式不一致 48 处`；**allowed=0** |
| L | `ic_Strength_h5` 某格有限 → **+Inf** | FAIL | ✅ | `Inf 模式不一致 1 处` |
| M | 新 stock_beta 删除 `beta_std` | FAIL | ✅ | `列集合不一致：缺 ['beta_std']` |
| N | 新 ts_stats 重复主键 | FAIL | ✅ | `存在重复主键 (date, minute_slot)：1 行` |
| O | `beta_hist.yfloat` 出现 Inf | FAIL | ✅ | `数组不一致（含 Inf/NaN 与形状）` |

K 的关键点：它同时被两条规则拦住，且**允许差异计数为 0**（E 是 48），
说明 `NaN → Inf` 没有被误算进"允许"里——这正是 A 项修复要保证的。

### 第三轮补齐：stock_beta 的 Inf 符号 + 非数值列

| 编号 | 漏洞 | 修法 |
|---|---|---|
| E | `stock_beta` 只比 Inf 位置，不比符号（`+Inf → -Inf` 可能放行） | 增加 `np.signbit` 比较，符号不一致即违规 |
| F | `pd.to_numeric(errors="coerce")` 会把脏值静默变成 NaN | 数值列先做 `is_numeric_dtype` 判定，非数值列直接拒绝，不进入 NaN 比较 |

反证（`test_compare_inf.py`，**3/3**）：

| 编号 | 构造 | 实际 |
|---|---|---|
| P | `stock_beta.beta_mean` 原 **+Inf** → 新 **-Inf** | ✅ `Inf 符号不一致（+Inf vs -Inf）` |
| Q | 原 **-Inf** → 新 **+Inf** | ✅ `Inf 符号不一致（+Inf vs -Inf）` |
| R | 两侧新增非数值列 `note_col` | ✅ `非数值列`（未被 coerce 成 NaN 放过） |

回归：E–O 仍 **11/11** 通过（改动未破坏既有规则）。

### 第四轮补齐：首日迁移率的强制规则（无条件，不再依赖 NaN 模式差异触发）

| 编号 | 漏洞 | 修法 |
|---|---|---|
| G | 两侧首日迁移率**都是 NaN** 时，NaN 模式相同 → 比较器静默通过；但连续运行首日**必须**继承 Block 0 状态 | `bucket_migration_rate` 改为**无条件**分支：原首日必须 48/48 为 NaN（独立运行无前序状态），新首日必须 48/48 为有限实数（继承 Block 0），否则违规 |
| H | 两侧首日**都是相同实数**时同样漏过 | 同上：原首日非全 NaN 即违规 |

反证（`test_compare_st.py`，**2/2**）：

| 编号 | 构造 | 实际 |
|---|---|---|
| S | 两侧首日均为 NaN | ✅ `新连续运行首日仅 0/48 个迁移率为有限实数（应从 Block 0 继承分组状态；异常值：NaN 48）` |
| T | 两侧首日均为相同有限值（0.78） | ✅ `原独立运行首日仅 0/48 个迁移率为 NaN（预期全部 NaN：独立运行没有前序分组状态）` |

回归：E–R 仍 **11/11**、P–R 仍 **3/3**（改动未破坏既有规则）。反证合计 **16 项**。

### 第五轮补齐：两处回归修复（44cd9f8 引入）+ U/V 反证

| 编号 | 回归 | 修法 |
|---|---|---|
| A | 重写时把已验收的 `stock_beta` `is_numeric_dtype` 前置检查删掉了，脏字符串可能被 `coerce` 成 NaN 蒙混 | 恢复该检查，两侧 dtype 任一非数值即拒绝 |
| B | 迁移率非首日只比 Inf **位置**，不比**符号**（`+Inf → -Inf` 可能放行） | 非首日增加 `np.signbit` 比较，符号不一致即违规 |

反证（`test_compare_uv.py`，**2/2**）：

| 编号 | 构造 | 实际 |
|---|---|---|
| U | `stock_beta.beta_mean` 两侧都变成相同的字符串内容 | ✅ `非数值列，拒绝以 NaN 方式放过` |
| V | 迁移率非首日同一格子 `+Inf → -Inf`（位置相同） | ✅ `非首日不一致（NaN 0 / Inf 位置 0 / Inf 符号 1 / 数值 0）` |

回归：E–R **11/11**、P–R **3/3**、S/T **2/2**。反证合计 **18 项**。

### 规则总结

**除 block 首日 `bucket_migration_rate` 由 NaN 变为有限实数外，任何字段、任何时点、任何数值差异（含 ±Inf 与 NaN 模式）都算违规。**

## 八、本轮未做的事

- ❌ 未执行任何 block（`--stage run` 未运行）
- ❌ 未 `--resume`、未 finalize
- ❌ 未修改 Block 1 任何产物
- ❌ 未修改 V2.8 执行器、冻结模型、基准、信号引擎、标签引擎、冻结参数
- ❌ 未启动 16 年全量
- ❌ 未动那个占 5.11 GB 的外部进程


---

## 九、Block 1 续跑准备（2026-11-30 21:33，未启动）

### 前置状态

| 项 | 值 |
|---|---|
| run_120d checkpoint | 仅 block 0（run_id `525b6e497ee0`） |
| 状态快照 | `after_block_00000.npz`：meta（block=0 / run_id / n_stocks=5468 / fp_digest `aabb5721…`），分组 shape (5468,)，值域 -1~4，NaN 0 |
| RSS 实测 | 2026-11-29 23:47:56，已过 **21.8 h / 168 h** → 有效 |
| RSS 配置五项 | workers=1 / block_days=60 / ic_step=5 / runner_sha / source_manifest_sha **全匹配** |
| 实时 memguard（21:33） | 可用 **6.59 GB** / need 2.36 GB / 上限 6.06 GB → ✅ 通过 |

### 待执行的命令（授权后原样执行）

```bash
$PY backtest_runner.py --stage run --start 2026-04-27 --end 2026-10-23   --block-days 60 --pad-days 40 --ic-step-min 5 --workers 1   --max-blocks 1 --resume --allow-full-run --out output/run_120d
```

执行器将实时重读内存；从 `after_block_00000.npz` 恢复分组状态（不重新初始化）；
`--max-blocks 1` 完成即停；不带 finalize。

### 完成后的验收步骤

1. `compare_block1_rerun.py --orig output/formal_trial_block1 --orig-block 0       --new output/run_120d --new-block 1` → 唯一允许差异：首日迁移率 48 时点 NaN→有限实数
2. NODATA 逐股审计（block 1 应复现其运行日志分布）
3. 跨块连续性：block 1 首日迁移率非 NaN 且与 block 0 末日分组衔接
