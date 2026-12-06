from pathlib import Path

p = Path("research/RESEARCH_STATUS.md")
s = p.read_text(encoding="utf-8")
old = """- ⏸ **A2.0 暂停**；G3 / A2.1 / A2.2 / 65 块 / 16 年均不启动；冻结件不修改"""
new = """- 🔒 **研究基线 V1 冻结（2026-12-06，`BASELINE_V1.md`）**：数据字典、日历逐行一致、
  结果一致性、数据指纹全部归档；旧结果列入失效清单；日历错位事故单独留痕
- **超额差异归因**：2010–2014 超额变化 −20.33bp，除权缺口可解释 −34.68bp
  （多头 +99.84bp vs 基准 +134.52bp，基准股息更高），残差 +14.35bp 来自排序微调
- **研究目标已调整**：不再以"寻找显著因子"为目标，改为"在正确复权下评估传统反转的
  统计稳定性、增量信息与交易约束"
- ⏸ A2.0 / A2.1 / A2.2 / G3 / 65 块 / 16 年均不启动；冻结件不修改"""
assert old in s
s = s.replace(old, new, 1)
p.write_text(s, encoding="utf-8")
print("status updated")
