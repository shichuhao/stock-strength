# C_DIRECTION_DATA_AVAILABILITY_BASELINE

**版本**：v1（2026-12-08）
**数据文件**：`output/c_pit/C_DIRECTION_DATA_AVAILABILITY_BASELINE.csv`（193 行）
**审计结果**：`output/c_pit/baseline_audit.json`

> 这是一份**数据入口清单**，不是审计报告。
> 任何 C 方向实验必须从本文件取数，并携带下列维度，不得只取 `L3_final_value` 一列。

---

## 一、三层结构

| 层 | 字段前缀 | 内容 | 用途 |
|---|---|---|---|
| L1 原始记录 | `L1_*` | 解析值、解析路径、来源页 | 保留完整历史，不可改 |
| L2 证据核验 | `L2_*` | 是否在 55 条抽检内、核验状态、证据说明 | 判断数值可信度 |
| L3 研究可用 | `L3_*` | 最终采用值 | 实验取数 |

---

## 二、五个维度（互不替代）

### 1. `dim_value_evidence` 数值证据

| 值 | 含义 | 数量 |
|---|---|---:|
| `cross_checked` | 与东财 F10 独立交叉一致 | 35 |
| `verified_original` | 原文核验（合并利润表 / 目视 / 退市股自建） | 19 |
| `unresolved` | 证据冲突未定 | 1 |
| `none` | 未做证据核验 | 138 |

### 2. `dim_f10_relation` 与东财 F10 的关系

| 值 | 含义 | 数量 |
|---|---|---:|
| `match` | 一致 | 35 |
| `restatement_suspected` | 原文与 F10 不同，未找到更正公告 | 2 |
| `restatement_confirmed` | **已找到更正公告，证明 F10 是重述值** | 2 |
| `conflict` | 数值冲突（含 000632 未决） | 3 |
| `unavailable` | F10 不支持（退市股） | 14 |
| `not_checked` | 有值但未交叉 | 87 |
| `not_applicable` | 本无值 | 51 |

### 3. `dim_disclosure_time` 披露时间

| 值 | 含义 | 数量 |
|---|---|---:|
| `notice_date_only` | 仅有公告列表日期，**未证首次披露版本** | 193 |
| `first_disclosure_verified` | 已证首次披露且无后续更正 | **0** |

→ **因此 `pit_eligible` 全为 False**。这是刻意的：有公告日期 ≠ 证明该值是当时披露值。

### 4. `dim_table_source` 表格来源

| 值 | 含义 |
|---|---|
| `consolidated_income_statement` | 合并利润表/年度列 |
| `summary_table` | 摘要表格 |
| `narrative` | 董事会报告叙述（**最弱**） |
| `unknown` | 未定位 |

### 5. `dim_eligibility` 研究资格

| 值 | 含义 | 数量 |
|---|---|---:|
| `eligible` | 数值经原文或交叉核验，且非重述嫌疑 | **36** |
| `conditional` | 有值但单一来源/重述嫌疑/未核验 | **105** |
| `excluded` | 无值或数值未决 | **52** |

---

## 三、必须遵守的取数规则

1. **不得用 `dim_value_evidence != none` 替代 `dim_eligibility`。**
   19 条 `verified_original` 中有 14 条退市股属单一来源，只给 `conditional`。

2. **不得把 `verified_original` 自动当 `eligible`。**
   3 条疑似重述（000752 2017/2020、600579 2017）数值虽已原文确认，
   但 F10 给出相反/差异值，历史版本关系不清 → `conditional`。

3. **`pit_eligible` 目前全 False。**
   要转 True，必须逐条补充：首次公告日 + 无更正公告证明 + 原文版本号。

4. **缺失不补。**
   52 条 `excluded` 中 51 条为无值（5 扫描 + 46 结构失败），
   禁止用 F10 当前值填补。

5. **600750/600753 使用原文值**（708,291,520.66 / −51,495,343.33），
   不使用 F10 的 718,666,447.99 / −51,359,348.50。

---

## 四、审计结果（全部通过）

| 检查 | 结果 |
|---|---|
| 193 条全部保留 | ✅ |
| 唯一键（code+fiscal_year+report_type+source_document） | ✅ |
| 142 条有值可追溯 | ✅ |
| 55 条抽检全部映射 | ✅ |
| 600750 用原文修正值 | ✅ |
| 600753 用原文值 | ✅ |
| 000632 2011 未决且 excluded | ✅ |
| 无零值填充 | ✅ |
| 重述嫌疑不入 eligible | ✅ |
| 退市股 14 条标单一来源 conditional | ✅ |
| PIT 与数值准确率分开统计 | ✅（pit_eligible=0） |

---

## 五、当前可信数字

| 指标 | 值 |
|---|---:|
| 原始记录 | 193 |
| 有解析值 | 142（73.6%） |
| 做过证据核验 | 55 |
| 数值证据成立（cross_checked + verified_original） | **54** |
| 其中独立第三方交叉（F10） | 35 |
| 其中单一来源（退市股自建） | 14 |
| 未决 | 1 |
| **可进回归（eligible）** | **36** |
| 有条件可用（conditional） | 105 |
| 排除（excluded） | 52 |
| **PIT 合格** | **0** |

**结论：目前没有任何一条记录通过 PIT 门槛。**
若要做时点回测，必须先完成披露时间证据，而不是先跑回归。

---

## 附：v1.1 状态变更（2026-12-20）

| 记录 | 原状态 | 新状态 | 依据 |
|---|---|---|---|
| 000752 2017 | `restatement_suspected` / conditional | `restatement_confirmed` / conditional | 2025-04-25 更正公告：归母 9,523,725.85 → 7,678,104.92 |
| 600753 2023 | `conflict` / **eligible** | `restatement_confirmed` / **conditional** | 2026-04-11 更正公告：归母 −51,495,343.33 → −51,359,348.50 |

600753 2023 因此从 eligible 移出，eligible 由 37 降为 **36**。
`pit_eligible` 仍为 0。旧版本保存在 git 历史中，未覆盖。
