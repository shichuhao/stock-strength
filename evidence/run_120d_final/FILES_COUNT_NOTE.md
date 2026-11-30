# 文件计数口径说明：日志「8 个文件」 vs `_final_meta.json` n_files=7

**两个数字都真实，口径不同。** 本文件作为归档记录，澄清歧义；以实际文件清单为准。

## 实际构成（final/ 目录，物理 8 个文件）

| # | 文件 | 性质 |
|---|---|---|
| 1 | `ic_daily.csv` | 交付物 |
| 2 | `group_returns_daily.csv` | 交付物 |
| 3 | `migration_daily.csv` | 交付物 |
| 4 | `beta_diagnostics.csv` | 交付物 |
| 5 | `beta_by_stock_block.csv` | 交付物 |
| 6 | `summary.md` | 交付物 |
| 7 | `_tmp_meta.json` | 身份标记（写 tmp 时即创建） |
| 8 | `_final_meta.json` | 身份标记（切换完成时最后写入） |

## 两种口径

| 口径 | 数值 | 定义 |
|---|---|---|
| 日志 `final/ 已切换完成（8 个文件）` | **8** | 切换后 `final/` 的**物理文件数**（含 `_final_meta.json` 自身） |
| `_final_meta.json` 的 `n_files` | **7** | 写 meta **之前** tmp 内的文件数（代码显式排除 `_final_meta.json`，因其自身尚未写入） |

即：`n_files=7 = 6 份交付物 + _tmp_meta.json`；日志 8 = 7 + meta 自身。
**没有文件丢失或多出**，两条记录指向同一个目录。

## 为何本轮不改执行器

修正日志措辞（如改为「7 份交付物 + 元数据」）需要修改 `backtest_runner.py`，
这会变更 runner SHA 并**作废全部现有 checkpoint 与运行指纹**——为一条日志措辞付出这个代价不成立。
故按约定保持 V2.8（`71c8bd0deea81182`）不动。

**建议列为 V2.9 候选改动**（与未来其他执行器改动一并处理）：
`n_files` 定义改为「交付物文件数（排除全部元数据文件）」，日志措辞同步，避免再产生歧义。

## 核验方法

```bash
ls -1 output/run_120d/final | wc -l      # 8（物理文件）
python -c "import json;print(json.load(open('output/run_120d/final/_final_meta.json'))['n_files'])"  # 7
```
