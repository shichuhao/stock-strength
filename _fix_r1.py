from pathlib import Path
p=Path("portfolio_g1r1.py"); s=p.read_text(encoding="utf-8")
old = '''                if dt not in rebal_dates or i + L >= len(cal):
                    continue                          # 跳过新开仓，但已有持仓照常退出'''
new = '''                # 有未平仓（卖出延迟）时不开新 cohort：严格遵守非重叠
                if dt not in rebal_dates or i + L >= len(cal) or pos or pending:
                    continue                          # 跳过新开仓，但已有持仓照常退出'''
assert old in s; s=s.replace(old,new,1)
p.write_text(s,encoding="utf-8"); print("non-overlap enforced")
