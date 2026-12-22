# Q1 D3 目标总体与 W_h 附录冻结记录（Shi，2026-12-22）

**授权**：“可以，现在正式冻结 D3 和 W_h 附录。”

---

## 一、冻结内容

| 项 | 冻结值 |
|---|---|
| Q1 目标总体 | **D3**：U=A∪B=3,347 家；上市期内公司-年（`listing_year ≤ fiscal_year ≤ delisting_year`，无退市则只判上市） |
| 目标公司-年总数 | **44,778** |
| 四段公司-年数 | 9,308 / 10,824 / 11,917 / 12,729 |
| W_h | **.20787 / .241726 / .266135 / .284269** |
| 原样本 | `sample_500.csv` 500 行原样保留 |
| D3 分析样本 | **423 行框内条件子样本**（n=423，不是预注册 500，非框域分层） |
| 框外 | **77 行**标 `out_of_frame`（A-only 6、A∩B 6、B-only 65） |
| 框内 PDF 状态 | **195/423 = 46.10% 可得；228/423 = 53.90% 缺失留分母** |
| 框外 PDF | 1/77 可得（002655 2011），仅归档、不入 D3 分母 |
| 年段可得率 | 63.74% / 16.84% / 13.16% / 86.18%（2010–2013 至 2022–2025） |
| 日期来源 | `O:/data/qlib_cn/ext/cn_data/stock_basic.csv` |

## 二、正式文件与哈希

| 文件 | SHA-256 |
|---|---|
| `research/C_Q1_POPULATION_WEIGHTS_V1_3.md` | 冻结定义与 W_h 正文 |
| `research/Q1_WH_APPENDIX_V1.json` | 冻结附录（状态 `FROZEN_BY_SHI_2026-12-22`） |
| `stock_basic.csv` | `a56bb8e30632eb7a0b4212708478bc2953997264a26421012afaafc9d599b519` |
| `q1_frame_universe_3347_company_years.csv` | `3d9691349ac5cc20a62bccb32fad7a8664d0a031ead9f2e0596188f3a66fc3d8` |
| `sample_500.csv` | `171ed71901bc1b37b4bf6d528f459b65d3efe7bfc5548417c5845148d4db554f` |

## 三、冻结不包含 / 未授权

- Q1 人工标注、解析、盲标；
- Q3 实证抽样（Q3a/b/c）；
- 任何扩样或 N=3,347 模拟；
- PIT 回归；
- 250 家从 v1.2 C6 移出（需另立协议修订）。

core36、2 条重述样本与 `pit_eligible / c1_level / c1_exhaustive / sample_role` 全部继续冻结。
