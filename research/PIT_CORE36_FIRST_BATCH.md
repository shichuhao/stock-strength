# C 方向第一批 PIT 可回测核心样本（core36）

**时间**：2026-12-20
**授权**：Shi 批准定义 A + 仅 core36 `pit_eligible = 1` + 强制 `c1_level = STATISTICAL`
**产物**：`C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv`（更新）、`pit_final_eligibility_review.csv`

---

## 一、`pit_eligible = 1` 的定义（已执行）

> 该记录具备**可用于 PIT 回测**的：首次披露值、有效披露时间、可追溯版本链、原文证据，
> 以及**统计级**公告覆盖审查。
>
> **不表示**已经证明历史上不存在任何未发现的重述。

---

## 二、字段变更（只改 core36）

| 字段 | core36（36 条） | 重述样本 2 条 | 其他（105 conditional + 52 excluded） |
|---|---|---|---|
| `pit_eligible` | **1** | 0（保持不变） | 0 |
| `c1_level` | `STATISTICAL` | `STATISTICAL` | 空 |
| `c1_method` | `835_keyword_full_audit + independent_nonkeyword_sampling` | 同 | 空 |
| `c1_exhaustive` | `false` | `false` | 空 |
| `sample_role` | `core36_pit` | `version_chain_sample` | 空 |

---

## 三、执行后断言（全通过）

| 断言 | 结果 |
|---|---|
| `pit_eligible == 1` 的总数 | **恰好 36** |
| 全部落在 `sample_role == core36_pit` | ✅ |
| 2 条重述样本 `pit_eligible` | **0**（未混入） |
| `dim_eligibility` 统计 | **36 / 105 / 52 未变** |
| `c1_level` | 36 条均为 `STATISTICAL` |
| `c1_exhaustive` | 无一条为 true（**没有升级成穷尽级**） |
| `c1_method` | 36 条一致 |

---

## 四、样本边界（不可含糊）

| 样本 | 数量 | 用途 |
|---|---:|---|
| **core36** | 36 | ✅ 可直接用于 PIT 回测的基准样本（`pit_eligible=1`） |
| **重述样本 2** | 2 | 版本链验证样本（`pit_eligible=0`），**不混入 core36** |

> 后续任何回归的**样本使用规则与实验授权仍另行设定**，本次只完成数据资格。

---

## 五、C1 残余风险声明（必须随数据引用）

- `c1_level = STATISTICAL`
- `c1_exhaustive = false`
- 方法 = 835 条关键词公告全审 + 两批独立非关键词抽样 500（漏网 0.2% ≤ 0.5% 阈值）
- **不是零漏检证明**；残余漏网风险按阈值可接受

---

## 六、未做的事

- 未下载新数据、未补数据
- 未启动回归
- 原始版本链、审计记录、旧状态全部保留

---

## 七、下一步（待定）

1. 设定 C 方向回测的样本使用规则（只准用 core36 / 版本链样本单独报告）
2. 回归实验的独立授权
