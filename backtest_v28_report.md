# 回测执行系统 V2.8 交付报告

**日期**：2026-11-29
**状态**：V2.7 的三项残留修复完成；**16 年全量计算未启动、受控小规模正式运行也未启动**
**执行器 SHA256[:16]**：`71c8bd0deea81182`（`backtest_runner.py`，108,741 B）
**未改动**：`model.py` / `main.py` / `importer.py` / `signal_engine_v2.py` / `label_engine.py` / 冻结参数 / V2 基准

---

## 一、三项修复

| 你的编号 | 问题 | 修复 | 验证 |
|---|---|---|---|
| P0-1 | `workers<=1` 直接在主进程同步调用 `_process_stock`，看门狗完全绕过；`workers=0` 也进这个分支 | 删除本地同步分支，**所有合法 workers 都走 `ProcessPoolExecutor` + `wait(timeout=)`**；`_run_jobs_iter` 与 CLI 双处校验 `workers >= 1` | workers=1 sleep → **10.3 s** 退出；workers=1 `os._exit` → **2.1 s** 退出；workers=1 正常 → exit 0；workers=0 → exit 2 启动前拒绝 |
| P0-2 | V2.7 测试 04 是假阳性：第一次正常跑完 3 块，第二次 `--resume` 跑 0 块，却被称为"超时后 resume" | 重做测试：先干净跑 3 块作基线；失败目录先只跑 1 块；从实际 `state/universe.parquet` 读取一个**确定存在**的股票注入故障；第一次必须断言非零退出 + 看门狗日志 + checkpoint 仍为 1；第二次必须真的补跑 2 块；最后与干净运行逐字段比较 | 第一次 exit 1 / 10.9 s / 看门狗命中 / checkpoint **1→1**；第二次 `本次跑了 2 块` / checkpoint 3；与干净运行 **max\|Δ\|=0.000e+00** |
| P1-1 | 全局 seen 只查 `block ⊆ global`，反向缺失查不到，年度 `n_stocks` 会被高估 | 逐块累积 `expected_seen[y] = OR(block_flags)`，遍历完所有块后对每个年份做 `np.array_equal(global, expected)` 双向全等；区间外空年份允许全 False | 全局多加一个 True → exit 1；全局少一个 True → exit 1，均命中"全局 seen 与块级 OR 不一致" |

关于 P0-2，你那句判断是对的：正常完成后再执行的 `--resume` 不是故障恢复测试。我上一轮把"第二次成功、checkpoint 3 块"当成了证据，**没有断言第一次真的失败**，这是证据造假（虽然是无意的）。这轮第一次运行的退出码、看门狗日志、checkpoint 数量三项都做了硬断言，故障注入的股票代码也不再靠猜。

---

## 二、V2.8 验收测试（`v28_test.log`，10/10 PASS）

| # | 测试 | 结果 |
|---|---|---|
| 01 | workers=1 + 永久 sleep | exit 1，**10.3 s**（限 45 s），看门狗命中 |
| 02 | workers=1 + `os._exit(7)` | exit 1，**2.1 s**（限 45 s） |
| 03 | workers=1 正常运行 | exit 0，3.7 s |
| 04 | workers=0 | exit **2**，启动前拒绝 |
| 05a | 干净基线（3 块 + finalize） | exit 0 |
| 05b | 真超时 | exit 1，10.9 s，看门狗命中，checkpoint **1→1**（只保留连续完成块），注入股票 `000004`（从 `universe.parquet` 实读） |
| 05c | 第二次 resume | exit 0，**实际补跑 2 块**，checkpoint 3 |
| 05d | 与干净运行比较 | 块产物 + 5 份 final CSV，**max\|Δ\|=0.000e+00** |
| 06 | 全局 seen 多一个 True | exit 1，双向校验命中 |
| 07 | 全局 seen 少一个 True | exit 1，双向校验命中 |

V2.7 已通过的部分（多 worker 看门狗、ystats 精度、确定性浮点累加、跨年 block、块级 seen、`_final_tmp` 身份、final 故障恢复、A/B 全字段一致）按你的意见**不返工**；本轮日志只使用当前 `71c8bd0deea81182` 的执行器产出，不拿 V2.7 旧日志充当 V2.8 证据。

### 按第八轮建议补强：`cmpdir()` 已覆盖 NPZ

你指出 `cmpdir()` 只比了 ts_stats / stock_beta / 五份 CSV，漏了 beta_hist 与 seen。
现已在 `test_v28.py` 的 `cmpdir()` 中加入：

- `beta_hist/*.npz` 的 `hist` / `yint` / `yfloat` / `years` / `edges`（跳过 `run_id`）；
- `state/seen.npz` 与所有 `state/seen_block/*.npz` 的 `years` / `flags`。

并做了**自证**（证明这项检查不是空转）：对 `v28_clean` 的副本分别篡改一处，`cmpdir` 全部报出差异：

| 篡改 | cmpdir 结果 |
|---|---|
| 自身比较（未改） | True，`max\|Δ\|=0.000e+00` |
| `beta_hist.yfloat[0,1] += 1e-6` | False，`yfloat:1.00e-06` |
| `seen_block.flags[0,0]` 取反 | False，`seen_block…:flags:1` |
| `seen.npz.flags[1,5]` 取反 | False，`seen.npz:flags:1` |

扩展后重跑 V2.8 十项测试仍 10/10 通过（`05d max\|Δ\|=0.000e+00`），runner SHA 未变（测试脚本改动不影响执行器）。

---

## 三、冻结文件

`model.py` `6782a15249f08ab5`、`main.py` `13f79980d060d498`、
`importer.py` `7cc255e2f7148ae8`、`benchmark_minute_v2.parquet` `bca519e559a8db12`、
`signal_engine_v2.py` `09a02d2cfec4714e`、`label_engine.py` `f94eb44ba912c96b` —— **全部未变**。
`compute_signals_v2` 的 `groupby.transform(lambda)` 仍未优化，按你的禁令保持原样。

---

## 四、仍然存在的边界

1. **RSS 是下界近似、不是上界保证**；只做配置一致性检查。
2. **数据清单是文件属性哈希**，识别不了"内容改写且大小与时间戳都不变"。
3. `_final_meta.json` / `_tmp_meta.json` 防混淆不防篡改。
4. 看门狗超时 `BT_STALL_TIMEOUT` 默认 180 s（测试用 7–8 s）；默认块实测 3–12 分钟/块，正常不会触发。
5. workers=1 现在多一个独立进程的开销（约 200–300 MB），这是为获得看门狗保护付出的代价，不是 bug。
6. J1–J9 九项未覆盖项仍在验收清单里，一条未删。

---

## 五、本轮停止位置

- ✅ 已交付：V2.8 源码、10 项验收日志、汇总日志，全部绑定 `71c8bd0deea81182`
- ⏸ 等待：你第八轮人工验收
- ❌ 未做：16 年全量回测、**受控小规模正式运行**（你说 V2.8 通过后再判断，我不会自行启动）

**本轮到此停止。**
