# 回测执行系统 V2.6 交付报告

**日期**：2026-11-29
**状态**：V2.5 的七项修复 + 一项自查发现全部完成；**16 年全量计算未启动**
**执行器 SHA256[:16]**：`e4e5a83e695b2246`（`backtest_runner.py`，100,343 B）
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py` / `label_engine.py` / 冻结参数 / V2 基准

---

## 一、先回答你最在意的那条：日志与源码的绑定

V2.5 的版本号确实乱了三处：文件头写 V2.3、`RUNNER_VERSION` 是 `2.4`、测试脚本头写 V2.4。
根因是我每次改代码只加补丁、没有维护版本字符串——这是流程问题，不是笔误。

现在：

- `RUNNER_VERSION = "2.6"`，模块头 `V2.6`，测试脚本头 `V2.6`。
- **每次进程启动第一行就打印自身 SHA**：
  ```
  === backtest_runner v2.6 sha=e4e5a83e695b2246 stage=run ===
  ```
  该行写进 `run.log`，随产物一起归档。
- 反例矩阵的结论段再打印一次 `runner sha256 = e4e5a83e695b2246`，并断言它与日志首行一致（案例 00）。
- 本次所有证据的产出日志首行都是同一个 sha，可逐一核对：

| 证据 | 日志首行 |
|---|---|
| `v26_negative.log` | `runner sha256 = e4e5a83e695b2246` + 每个子进程 `v2.6 sha=…` |
| `smoke_v26.log` | `v2.6 sha=e4e5a83e695b2246 stage=all` |
| `output/ab_clean/run.log` | `v2.6 sha=e4e5a83e695b2246 stage=run` |
| `output/ab_resume/run.log` | `v2.6 sha=e4e5a83e695b2246 stage=finalize` |
| `output/v26_smoke/run.log` | `v2.6 sha=e4e5a83e695b2246 stage=all` |

V2.5 那批日志（`v25_full_test.log` 等）我**不再当作 V2.6 的证据**，本轮全部重跑。

---

## 二、七项修复逐条

| 你的编号 | 问题 | 修复 | 反例结果 |
|---|---|---|---|
| 1 | 版本号/日志与源码无绑定 | 版本统一 V2.6；启动打印 runner SHA；结论段再打印并断言一致 | 案例 00 PASS（log=file） |
| 2 | `stock_beta.block` 缺失时反而通过 | `block` 进 `sb_cols` 必需集，且改为无条件 `np.all(sb["block"] == b)` | 01 删列 → 缺列 exit 1；02 改编号 → `block 列并非全等于` exit 1 |
| 3 | beta_hist 缺类型/非负/年份完整性 | types 必须 integer；`hist`/`ystats` 全非负；年份集合必须等于该块交易日年份；恒等式保留 | 03 负计数（**总和不变**，正负抵消）→ exit 1；04 非整数 → exit 1；04b 负计数 → exit 1；05 三数组同时丢年 → `年份集合不完整` exit 1 |
| 4 | `seen.npz` 无完整性校验 | 结构（years/flags）、years 整数且不重复、flags 形状 `(n_years, n_stocks)`、区间外年份不得有 True 标记、**每个 block 里出现的 (year, sidx) 必须在 seen 中为 True** | 全块通过；区间外带标记会报错 |
| 5 | RSS 时间戳可被改到未来、无配置绑定 | 改用 `measured_at` 解析（拒绝未来 >60 s）；`isfinite` 且 >0；绑定 `runner_sha` / `source_manifest_sha` / `block_days` / `ic_step_min` / `workers`；7 天有效期保留 | 06 未来时间 → exit 1；07 NaN → `不可信` exit 1；08 数据指纹不符 → `配置与本次不一致` exit 1 |
| 6 | `recover_final` 无身份核验 | `final/` 与 `_final_prev/` 都必须带 `_final_meta.json`（run_id + fp_digest）；无法确认时**不删任何东西**并报错；成功路径删备份前也核身份 | 09 备份 run_id 篡改 → `身份无法确认` exit 1；09b 备份仍在（未被误删）PASS |
| 7 | 数据基线损坏被当成"首次建立" | 存在但解析失败 → 直接拒绝（提示人工核对后 `--init-data-baseline`）；缺失且正式运行 → 拒绝；`--accept-data-change` 明确不能替代 | 10 截断 JSON → exit 1 |

### 一项自查发现（不是你的清单，但属于同一类）

A/B 跑到 block 3 时**整段挂死 9 分钟无输出**，4 个 worker 都活着但零结果——这是 `imap_unordered` 在子进程死亡/卡死时不报错、永久阻塞。
这不是本轮改动引入的，但它是"看起来在跑、其实不前进"的最危险形态。已加看门狗：

- 独立线程监控"最后一次收到结果的时刻"，超过 `STALL_TIMEOUT=180 s` 就 `pool.terminate()`；
- 循环结束后校验 `n_seen == len(jobs)`，不足则抛错并提示 `--resume` 重跑该块。

现在这类故障会变成一条明确报错，而不是无声挂死。

---

## 三、反例矩阵（`v26_negative.log`，13/13 PASS）

| # | 反例 | 退出码 | 命中信息 |
|---|---|---|---|
| 00 | 日志 SHA 与源码 SHA 不一致 | 0（一致） | log=`e4e5a83e…` file=`e4e5a83e…` |
| 01 | 删除 `stock_beta.block` 列 | 1 | 缺列 |
| 02 | `stock_beta.block` 编号改错 | 1 | `block 列并非全等于` |
| 03 | `hist` 负计数（同时把另一格 +10，**总和不变**） | 1 | 负计数 |
| 04 | `ystats` 非整数类型 | 1 | 非整数类型 |
| 04b | `ystats` 负计数 | 1 | 负计数 |
| 05 | 三个数组同时丢年（长度仍一致） | 1 | 年份集合不完整 |
| 06 | RSS 时间戳在未来 +1 天 | 1 | 时间在未来 |
| 07 | RSS 数值 = NaN | 1 | 不可信 |
| 08 | RSS 来自不同数据指纹 | 1 | 配置与本次不一致 |
| 09 | 备份 `run_id` 与 manifest 不符 | 1 | 身份无法确认 |
| 09b | 上述场景下备份**未被误删** | 1 | `_final_prev` 与 `final` 同时存在 |
| 10 | `source_data_manifest.json` 截断 | 1 | 基线 |

案例 03 是特意按你描述构造的："正负同时出现、总和仍等于 n" —— 只靠恒等式确实抓不住，现在被非负检查拦住。
案例 05 则是"三个数组一起丢年、长度检查也过不去"的情形，改由**年份集合**兜住。

---

## 四、正向链路（同一份 `e4e5a83e` 源码）

| 组 | 结果 |
|---|---|
| 四块冒烟 | 4 块 / 39 交易日 / 1,872 行 / 0 异常 / `final/ 已切换完成（7 个文件）` |
| final 故障注入 | 注入失败后 `final/` 仍在且 SHA256 全等；硬崩溃残留自动恢复且内容全等 → PASS |
| A/B 断点回滚 | ts_stats、stock_beta、beta_hist（hist/ystats/years/edges）、seen.npz、5 份 final CSV **全部 0.000e+00** → PASS |

`final/` 现在是 7 个文件（6 份交付物 + `_final_meta.json` 身份文件），身份文件内容确定性（不含时间戳），因此 A/B 与故障注入的逐文件哈希比对仍然成立。

---

## 五、契约层面的变化（会拒绝旧目录）

1. `final/` 多了 `_final_meta.json`；**V2.6 之前的 final 目录没有它，会被 `recover_final` 判为"身份无法确认"并拒绝**——需 `--fresh`。
2. `beta_hist` 的 `edges` 已是真实 1,201 个边界（V2.5 起），旧块（3 个标记值）会被拒。
3. 指纹含 `runner_sha`，任何执行器改动都会让旧 checkpoint 无法续跑（这是设计意图，本轮已实测复现）。

---

## 六、仍然存在的边界（不粉饰）

1. **RSS 是下界近似，不是上界保证**：它测的是"当时负载下单 worker 的占用"。你指出的这一点我完全接受，门禁只应被理解为"配置层面的一致性检查"，不能当成内存绝对安全的证明。
2. **数据清单是文件属性哈希**（路径+大小+mtime），不是内容哈希；能识别增删改名/大小/时间戳变化，识别不了"内容改写且大小与时间戳都不变"（J8 保留）。
3. **`_final_meta.json` 只证明"这个目录属于哪次运行"**，不防篡改——它可以被同步改掉。它不是安全机制，是防混淆机制。
4. **看门狗阈值 180 s 是经验值**：若某块单股异常慢（>180 s/只）会误杀；默认块 60 交易日的实测单块约 3–12 分钟，不太可能触发。
5. J1–J9 九项未覆盖项仍在验收清单里，一条未删。

---

## 七、文件清单

| 文件 | SHA256[:16] | 说明 |
|---|---|---|
| `backtest_runner.py` | `e4e5a83e695b2246` | V2.6 执行器（100 KB） |
| `test_v26_negative.py` | `68d63cc1207447b6` | **新增**，13 项反例矩阵 |
| `test_resume_consistency.py` | `3025fd18d1c022e6` | 未改（已含 5 份 CSV） |
| `test_final_swap_fault.py` | `9759ba5506dd1e57` | 未改 |
| `label_engine.py` | `f94eb44ba912c96b` | 未改 |

冻结件：`model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、
`importer.py` `7cc255e2f7148ae8`、`benchmark_minute_v2.parquet` `bca519e559a8db12`、
`signal_engine_v2.py` `09a02d2cfec4714e`、`label_engine.py` `f94eb44ba912c96b` —— **全部未变**。

---

## 八、本轮停止位置

- ✅ 已交付：V2.6 源码、13 项反例日志、四块冒烟、故障注入、A/B，全部绑定同一 runner SHA
- ⏸ 等待：你对源码与证据链的第六轮验收
- ❌ 未做：16 年全量、任何冻结件改动、`compute_signals_v2` 优化

**本轮到此停止，不申请启动全量回测。**
