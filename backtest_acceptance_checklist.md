# 第三阶段全量回测启动前验收清单（V2.8）

**用途**：16 年全量计算启动前的逐项门禁。**全部勾选且有证据文件，才可申请审批。**
**当前状态**：A–E 全部通过（含 V2.8 三项修复）；**F 项启动授权待批准（含受控小规模）**
**执行器 SHA**：`71c8bd0deea81182`

判读规则：✅ 有可复核证据；⏸ 未做；❌ 不通过，必须修复后重跑。

---

## A. 冻结资产与环境保护

| # | 检查项 | 通过标准 | 证据 | 状态 |
|---|---|---|---|---|
| A1 | `src/model.py` 未改 | SHA256 前缀 `6782a15249f08ab5` | `sha256_v22.log` | ✅ |
| A2 | `main.py` 未改 | `13f79980d060d498` | 同上 | ✅ |
| A3 | `src/importer.py` 未改 | `7cc255e2f7148ae8` | 同上 | ✅ |
| A4 | `benchmark_minute_v2.parquet` 未改 | `bca519e559a8db12` | 同上 | ✅ |
| A5 | `signal_engine_v2.py` 未改 | 本轮零改动，哈希已写入每次 manifest 指纹 | `manifest.json: fingerprint.engine_sha` | ✅ |
| A6 | 冻结参数无 CLI 入口 | 执行器不暴露 beta/vol/clip/ema 开关 | 代码审阅 | ✅ |
| A7 | 引擎唯一入口 | 无 `model.compute_signals` 调用（对照测试除外） | grep | ✅ |
| A8 | 依赖可用 | numpy/pandas/pyarrow/scipy/psutil；解释器 `pythoncore-3.14-64` | 实测 | ✅ |

> 本机 WorkBuddy 自带 Python 3.13 **无 pyarrow**。所有命令必须显式用
> `C:/Users/hh/AppData/Local/Python/pythoncore-3.14-64/python.exe`。

---

## B. 标签引擎等价性

| # | 检查项 | 通过标准 | 证据 | 状态 |
|---|---|---|---|---|
| B1 | 向量化 ≡ 参考实现 | 20/20 字段组通过 | `output/label_equivalence.csv` | ✅ |
| B2 | NaN 位置同构 | 全部 True | 同上 | ✅ |
| B3 | 有限值最大绝对误差 | ≤1e-15（实测 **0.000e+00**） | 同上 | ✅ |
| B4 | 异常路径覆盖 | 缺口/零成交/NaN价/负价/跨午休/退市尾部 | `label_equivalence_run.log` | ✅ |
| B5 | 速度 | ×600（11.4 s → 19 ms） | 同上 | ✅ |

---

## C. 分块正确性（V2.3 重做）

| # | 检查项 | 通过标准 | 证据 | 状态 |
|---|---|---|---|---|
| C1 | **四档起点确实不同**（旧版三档全落在 pad[0]） | 四档日期互异 | 2018-08-08 / 2018-04-13 / 2017-06-20 / 2010-10-08 | ✅ |
| C2 | 四档 × 12 只 vs 全历史 | 48/48 行通过 | `state/verify_warmup.parquet` | ✅ |
| C3 | 各字段偏差 | beta/eps/sigma ≤1e-12，Z/Strength/CAR ≤1e-9 | 实测 beta 3.0e-13、Z 5.1e-12 | ✅ |
| C4 | 全历史档与参考严格一致 | ≤1e-15 | 同上 | ✅ |
| C5 | **退档路径被真实触发** | 第 1 档不足时自动退档且结果与全历史一致 | 714 < 2522 → 第 3 档 7140，max\|Δ\| 1.05e-12 | ✅ |
| C6 | 残余差已解释 | 随预热加长单调下降（增量滚动舍入底噪） | 40→800 日：beta 3.4e-14→3.8e-15 | ✅ |
| C7 | 逐股逐档 n_pre 留痕 | `verify_warmup.parquet` 含 `trace` 列 | 同上 | ✅ |
| C8 | 薄股处理可区分 | 「上市历史本就不足」→ `warm_full=True` 合法冷启动；其它 → ERR | 代码 + `warm_tier/warm_full` 列 | ✅ |

> C1 是 V2.2 的漏洞：旧版 `pad` 只有 40 天，`pad[len-k]` 对 k=40/120/320 全部取到 `pad[0]`，
> 三个"档位"其实是同一天，等于没测。现改为从完整日历构造。

---

## D. 执行器可靠性（V2.3 新增）

| # | 检查项 | 通过标准 | 证据 | 状态 |
|---|---|---|---|---|
| D1 | **断点状态回滚** | 干净 3 块 vs 「保留超前快照 + 删块 + 截断 checkpoint」后 resume：逐字段 max\|Δ\|=0 | `resume_ab_test.log` 全 ✅ | ✅ |
| D2 | 迁移率跨块正确 | `bucket_migration_rate` max\|Δ\|=**0** | 同上 | ✅ |
| D3 | 快照机制 | 每块 `state/after_block_XXXXX.npz`；续跑只认 `start_block-1` | `ls output/ab_resume/state` | ✅ |
| D4 | 原子写 | 状态/块/清单/checkpoint 均 tmp + `os.replace` / fsync | 代码审阅 | ✅ |
| D5 | 非 resume 拒绝覆盖 | 目录已有结果 → exit 3 | 实测 exit 3 | ✅ |
| D6 | 指纹校验 | 改 block-days 续跑 → exit 3 并打印差异字段 | 实测 exit 3 | ✅ |
| D7 | 截断不汇总 | `--max-blocks` 截断 → 跳过 finalize，无 final/ | 实测 exit 0 且 final/ 不存在 | ✅ |
| D8 | 缺块拒绝 finalize | exit 1 + 明确报错 | 实测 `块 1 缺文件` | ✅ |
| D9 | 旧文件残留拒绝 | exit 1 + 列出多余文件 | 实测 `block_00099` 被拒 | ✅ |
| D10 | 多块冒烟 | 4 块 / 39 交易日 / 400 只 / 0 异常 / 完整性通过 | `smoke_test_v23.log` | ✅ |
| D11 | 结果确定性 | `stock_beta` 按 sidx 排序写盘，两次运行可逐行对照 | `resume_ab_test.log` | ✅ |
| D12 | worker 异常门禁 | >0.5% 终止该块 | 实测 11.75% 时终止 | ✅ |
| D13 | 异常分类正确 | 停牌股归 NODATA（带原因），不计入异常率 | 47 只被纠正 | ✅ |
| D14 | **指纹能识别执行器变化** | 改一行 runner 代码后旧 checkpoint exit 3 | 实测：改 `_mem_guard` 日志后原基线 exit 3，打印 `runner_sha` 差异 | ✅ |
| D15 | 指纹含原始数据 | `source_manifest_sha` = 10,664 文件清单哈希 | `manifest.json`：HF 5468 / GAP 5196 / 43.93 GB / 0.9 s | ✅ |
| D16 | 指纹含依赖版本 | python/numpy/pandas/pyarrow/scipy | `deps` = 3.14.6 / 2.5.1 / 3.0.3 / 24.0.0 / 1.18.0 | ✅ |
| D17 | **快照归属校验** | 篡改 meta.run_id 或 block → exit 4；快照缺失 → exit 4 | 实测 `after_block_00001.npz 与当前运行不匹配` / `缺状态快照` | ✅ |
| D18 | **finalize 三类文件全实读** | 缺列/行数不符/网格不全/重复/非空/run_id 全查 | E4 缺块、E5 多余、E6 截断、E7 重复 sidx、E8 run_id 篡改：全部 exit 1 | ✅ |
| D19 | **final 原子替换** | 校验通过后写 `_final_tmp` 再 `os.replace` | 日志「final/ 已原子替换（6 个文件）」；E4–E8 失败均无 final/ | ✅ |
| D20 | A/B 覆盖扩展 | beta_hist / seen.npz / final CSV 也逐字段比 | 全部 max\|Δ\|=0.000e+00 | ✅ |
| D21 | **beta_hist 三维互校** | years 行数 == hist 行数 == ystats 行数；年份无重复 | E13：years 截短 → exit 1 | ✅ |
| D22 | **beta_hist edges 与恒等式** | edges 长度 1201、端点 [-6,6]、严格递增；直方图和+越界==n | 代码 + 全块通过 | ✅ |
| D23 | **stock_beta 范围与覆盖** | block 全等、sidx 在池内、sidx↔symbol 与快照一致、覆盖闭合 | E14a 越界 exit 1；E14b 少行 exit 1 | ✅ |
| D24 | **内存 fail-closed** | 实测缺失/损坏/过期/workers 不符时全量运行拒绝 | E9=1 E10=0 E11=1 E12=1 | ✅ |
| D25 | **final 切换可恢复** | 注入失败后旧 final 仍在且内容一致；崩溃残留可自动恢复 | `final_fault.log` 三阶段 PASS | ✅ |
| D26 | **数据清单完整持久化** | 10,664 条全存、写失败抛错、与基线比对 | `source_data_manifest.json` | ✅ |
| D27 | **日志与源码绑定** | 每次启动打印 runner SHA；结论段断言 log==file | 反例 00：log=file=`e4e5a83e695b2246` | ✅ |
| D28 | **block 列为必需** | 删列必须拒绝 | 反例 01 → 缺列 exit 1 | ✅ |
| D29 | **beta_hist 类型与非负** | integer、全非负、年份集合完整 | 反例 03/04/04b/05 → 全 exit 1 | ✅ |
| D30 | **seen.npz 完整性** | 结构/年份/形状/区间外标记/块内映射 | 代码 + 全块通过 | ✅ |
| D31 | **RSS 时间与配置绑定** | 拒未来、isfinite、绑定 runner/data/block/ic_step/workers | 反例 06/07/08 → 全 exit 1 | ✅ |
| D32 | **final 身份核验** | run_id/fp_digest 不符则停清理并报错 | 反例 09 → exit 1；09b 备份未被删 | ✅ |
| D33 | **基线损坏 fail-closed** | 解析失败拒绝，不降级为首次 | 反例 10 → exit 1 | ✅ |
| D34 | **池卡死看门狗** | 主线程 `wait(timeout=)` 有界退出 + kill 子进程 | worker sleep 11.7s / os._exit 3.0s / 部分结果不误判 / 无残留 | ✅ |
| D35 | **Beta 年度精度** | sum/sumsq 走 float64，按 sidx 确定性累加 | 与直接浮点聚合 \|Δ\|=0.00e+00 | ✅ |
| D36 | **块级 seen 证据** | 每块写独立 seen_block；跨年合法通过、映射缺失拒绝 | 跨年 block exit 0；篡改块级标记 exit 1 | ✅ |
| D37 | **_final_tmp 身份** | 创建即写身份；不符/无标记保留并报错 | 两种反例均 exit 1 且目录保留 | ✅ |
| D38 | **单 worker 看门狗** | workers=1 也走独立进程 + 超时等待 | sleep 10.3s / os._exit 2.1s / 正常 exit 0 / workers=0 启动前拒 | ✅ |
| D39 | **真超时 resume** | 第一次必须真失败且 checkpoint 不前进；第二次必须补跑 | 第一次 exit1+看门狗+ck 1→1；第二次补跑 2 块；与干净运行 0.000e+00 | ✅ |
| D40 | **全局 seen 双向全等** | 与所有块级 OR 完全相等 | 多一个 True / 少一个 True 均 exit 1 | ✅ |

---

## E. 内存（V2.4：memtest 与护栏同源）

| # | 检查项 | 通过标准 | 证据 | 状态 |
|---|---|---|---|---|
| E1 | 预算函数单一实现 | memtest 与 `_mem_guard` 都调 `mem_budget()` | 代码 + `state/memtest.json` 里 `guard_function` | ✅ |
| E2 | 默认规模实测 | 2880×5468×9 实跑 `_block_stats` | 主进程峰值 **1.29 GB**（估算 1.38，比值 0.93） | ✅ |
| E3 | worker RSS 实测归档 | 实跑 240 只 × 4 进程测得并落盘 | **282 MB**，`state/worker_rss.json`（含 tree_peak / baseline / n_jobs / 时间段） | ✅ |
| E4 | 护栏采用实测值 | `max(220 MB, 实测)`，日志标明来源 | 日志出现 `(memtest实测)` | ✅ |
| E5 | 同一余量公式 | 0.45×矩阵峰值，夹 [0.15, 0.60] GB | 默认余量 0.60 GB | ✅ |
| E6 | 同一门槛 | `need ≤ 0.92 × avail` | 默认 need 3.11 GB → 需可用 **≥3.38 GB**（按 3.4 GB 卡） | ✅ |
| E7 | 两边结论一致（端到端） | memtest 与 `--stage memguard` 的 min_avail 完全相同 | 均 3.3821 GB / need 3.1116 GB / worker 282 MB | ✅ |
| E8 | psutil 失败拒运行 | 不把 avail 当无穷大 | 代码审阅 | ✅ |
| E9 | 启动前现场确认 | 每次启动前重跑 memtest 且 `--out` 与正式运行一致 | ⏸ 需现场执行 | ⏸ |

> 阈值表由 `python -c` 直接调用 `mem_budget()` 生成（不是手算）：
> 60/4→3.38 GB、40/4→2.90 GB、30/4→2.65 GB、30/3→2.34 GB、20/3→2.09 GB、20/2→1.78 GB。

## F. 启动授权（人工）

| # | 检查项 | 通过标准 | 状态 |
|---|---|---|---|
| F1 | 全量参数确认 | `block=60 / pad=40 / ic_step=5 / workers=4`，且现场可用内存 ≥3.4 GB | ⏸ |
| F2 | 分段切分确认 | 6 段 × 11 块 + finalize | ⏸ |
| F3 | 时间预期确认 | **6.1–13.2 h**（4 worker；按首块实测外推，不用 plan 预估排期） | ⏸ |
| F4 | **Shi 明确批准** | 单独审批；与本清单通过不互为条件 | ⏸ |

---

## G. 运行中监控（每段结束）

| # | 检查项 | 通过标准 |
|---|---|---|
| G1 | 块数递增 | checkpoint 行数单调增，块号连续 |
| G2 | 单块耗时 | 默认块 ≤900 s；超 3 倍说明负载过高，停跑 |
| G3 | 有效股票数 | 每块 ≥3,500（早期年份更少属正常） |
| G4 | 异常率 | 每块 `err_rate` ≤0.5%（已自动执行） |
| G5 | 峰值 RSS | 每块 `peak_rss` ≤ 可用内存 70% |
| G6 | 参数未漂移 | 段间不得改 start/end/block-days |

---

## H. 交付核对（跑完后）

| # | 检查项 | 通过标准 |
|---|---|---|
| H1 | 完整性门自动通过 | finalize 打印「N 块连续、M 个交易日无缺无重、无旧残留」 |
| H2 | final/ 齐全 | ic_daily / group_returns_daily / migration_daily / beta_diagnostics / beta_by_stock_block / summary.md |
| H3 | 日期覆盖 | ic_daily 行数 == 交易日数（3,898） |
| H4 | beta 诊断分年齐全 | 2010–2026 逐年一行，含 `n_below_lo`/`n_above_hi` |
| H5 | 三条风险声明在位 | summary.md 末尾齐全 |
| H6 | 口径警告在位 | summary.md 含 `bucket_migration_rate` 与 IC 采样两条警告 |
| H7 | SHA256 复核 | 冻结四件仍与 §A 一致 |

---

## I. 一票否决项

1. 冻结文件 SHA256 与 §A 不一致。
2. 完整性门未通过（缺块/日期缺重/旧文件残留）却出了问题结果。
3. 段间改动过 `start`/`end`/`block-days`（多道门会拦，但若被绕过则整段作废）。
4. beta `neg_ratio` 大幅偏离（>10%）或 `gt2_ratio` 异常 → 先查再算。
5. **只报 IC 不报扣费后收益**，或用 `bucket_migration_rate` 代替换手率算成本。

---

## J. 已知未覆盖项（必须写进正式报告）

| # | 项 | 说明 |
|---|---|---|
| J1 | 退市日期为代理值 | `last_timestamp` 非官方退市日，258 只 D 状态可能偏早 |
| J2 | 历史 ST 状态缺失 | ST 全纳入，影响范围未验证 |
| J3 | 5 分钟 IC 幅度存疑 | −0.22 更可能是买卖价差跳动；须先完成 §八 三项检验 |
| J4 | IC 采样为每 5 分钟 | 不与「每分钟截面 IC」可比 |
| J5 | per-stock beta 为月度粒度 | 跨块分位未合并（内存所限），年度用 pooled 直方图 |
| J6 | 真实换手率未实现 | `bucket_migration_rate` 不含权重，成本须另算 |
| J7 | 未做分市值/行业/ST 子集 | 属分析层，需另立脚本 |
| J8 | 原始数据清单用「文件属性」而非内容哈希 | 检测增删改名/大小/时间戳变化，检测不到"内容改写但大小与时间戳都不变"的极端情形 |
| J9 | 退档压测为合成构造 | 真实数据 40 天 pad 未触发退档（说明默认参数足够），故用 3 日首档压测证明路径 |
