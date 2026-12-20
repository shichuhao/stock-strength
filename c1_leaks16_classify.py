"""第一步：分类 16 条漏网公告 + 定义 C1 v2 规则。"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

sp = pd.read_csv(OUT / "c1_audit_sample_500_result.csv", dtype={"art_code": str})
leak = sp[sp.leak == True].copy()

PERIODIC = ("半年度报告", "年度报告", "季度报告", "季度报告正文", "季度报告全文", "审计报告")
rows = []
for r in leak.itertuples(index=False):
    title = r.title or ""
    is_periodic = any(k in title for k in PERIODIC)
    # 看正文里关键词出现的上下文（最多3处）
    ctx = []
    p = PDF / f"{r.art_code}.pdf"
    if p.exists():
        try:
            with pdfplumber.open(p) as doc:
                for pi, pg in enumerate(doc.pages[:40]):
                    t = pg.extract_text() or ""
                    for kw in ("追溯调整", "前期差错", "重述", "更正"):
                        i = t.find(kw)
                        if i >= 0:
                            ctx.append(f"p{pi+1}:{t[max(0,i-30):i+30].replace(chr(10),' ')}")
                            break
                    if len(ctx) >= 2:
                        break
        except Exception:
            pass
    # 分类
    if not is_periodic:
        cat = "定增/其他公告"
    elif "审计报告" in title:
        cat = "定期报告相关·审计报告"
    elif "年度报告" in title and "半年" not in title and "季度" not in title:
        cat = "定期报告·年报正文"
    else:
        cat = "定期报告·半年报/季报"
    rows.append(dict(art_code=r.art_code, title=title[:60], cat=cat,
                     kw_hits=r.kw_hits, np=r.np_lines[:120] if isinstance(r.np_lines, str) else "",
                     ctx=" || ".join(ctx)[:260]))

out = pd.DataFrame(rows)
out.to_csv(OUT / "c1_leaks16_classify.csv", index=False, encoding="utf-8-sig")
print(out.cat.value_counts().to_string())
print()
for x in out.itertuples(index=False):
    print(f"[{x.cat}] {x.title[:48]}")
    print("    ", x.ctx[:180])
