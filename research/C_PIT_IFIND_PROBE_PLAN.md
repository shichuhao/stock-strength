# iFinD PIT 能力探测：现状与测试方案

**时间**：2026-12-08
**结论先行**：授权已生效（不再 401），但**MCP 请求配额已耗尽**，仍无法实测 PIT。
PIT 能力至今**未证实**。

---

## 一、实测证据

| 检查项 | 结果 |
|---|---|
| 环境变量 `IFIND_MCP_TOKEN` | 已设置 |
| 技能配置 `config/mcp_config.json` 的 `auth_token` | 已设置（12 字符，疑似占位/过期） |
| 调用 `listTools('stock')`（旧 token） | HTTP 401 Gateway authentication failed |
| 重新授权后 `get_security_indicators` | ✅ 不再 401，返回"**MCP请求用量已耗尽**" |
| 重新授权后 `get_stock_summary` | 同上（账号级配额耗尽） |
| `mcp.json` 中是否配置 iFinD 服务 | ❌ 未配置（只有 connector-proxy / playwright / windows-mcp / desktop-touch / lighthouse-ops） |
| 本机 `iFinDPy`（QuantAPI 客户端） | ❌ 未安装 |

→ 三条通路（MCP 技能 / QuantAPI / 已配置 MCP 服务）目前**都不可用**。

---

## 二、一个必须先厘清的产品差异

Shi 引用的 `ths_np_atoopc_pit_stock`、`THS_BD`/`THS_DS` 属于 **iFinD QuantAPI（量化数据接口）**，
是付费订阅的独立产品。

而本机安装的 `ifind-finance-data` 技能，走的是 **MCP 自然语言取数服务**（`mcp.51ifind.com`），
两者不是同一个东西：

| 维度 | QuantAPI | 本机 MCP 技能 |
|---|---|---|
| 调用方式 | Python `iFinDPy` + `THS_BD/THS_DS` | HTTP MCP，自然语言 query |
| PIT 指标 | 官方文档明确提供 | **未证实** |
| 需要 | 量化接口订阅 + 账号 | MCP 密钥（免费/个人/企业配额） |

**因此：即使 MCP 密钥修好，也不等于能取 `ths_np_atoopc_pit_stock`。**
必须先确认 MCP 侧是否透出该指标，再谈替换数据源。

---

## 三、测试方案（待凭据到位即可执行）

### 样本与目的

| 代码 | 目的 |
|---|---|
| 600519 | 常规 PIT 基线 |
| 600005 | 退市股历史 PIT 是否可查 |
| 000892 | 历史财报修订/更正是否保留多版本 |
| 002288 | 与自建已核验值比对（2013=46,079,587.57；2014=6,800,912.83） |
| 601699 | 与自建已核验值比对（2015=103,019,497.45） |

### 每家公司的六项检查

1. 选一份历史年报，确定首次公告日 D
2. 查 D−1、D、D+1 三个观察日的 PIT 值
3. 断言：D−1 为空或仍是上一期；D 或 D+1 出现新值
4. 查更正/修订公告日序列，检查 PIT 值在更正前后是否随之变化
5. 与原始年报合并利润表数值对齐（002288 / 601699 用已核验值）
6. 退市股（600005）检查退市前后是否仍可查询历史 PIT

### 通过标准

| 项 | 要求 |
|---|---|
| 时间可追溯 | 三个观察日能区分"披露前/披露后" |
| 版本可追溯 | 更正前后值发生变化，且能列出变更日期 |
| 口径一致 | 与自建核验值相对误差 < 0.1% |
| 退市覆盖 | 600005 能返回退市前年度值 |
| 报表口径 | 明确区分"合并报表"与"合并报表调整" |

任一不满足 → 不替换数据源。

---

## 四、需要 Shi 做的两件事

1. **MCP 密钥**：到 https://mcp.51ifind.com/?cid=c1_WBhY#/profile 重新获取，
   写入 `C:\Users\hh\.workbuddy\skills\ifind-finance-data\config\mcp_config.json` 的 `auth_token`
   （**不要贴到聊天里**）
2. **若要 QuantAPI**：需单独订阅 iFinD 量化接口，并安装 `iFinDPy`

---

## 五、脚本

`ifind_pit_probe.py`：凭据到位后直接运行，输出
`output/c_pit/ifind_pit_probe.csv`（公司/报告期/观察日/返回值/是否为空/与自建值差异）。
脚本先探测 `iFinDPy`，缺失则回退 MCP 技能通道；两条都不通则打印明确原因，不伪造数据。
