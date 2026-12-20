"""扫描 sample2，并按 C1 v2 规则分类：v2_candidate vs template_only。"""
from __future__ import annotations

import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

KW_TXT = ("会计差错", "前期差错", "追溯调整", "追溯重述", "重新编制", "重述", "更正")
LABEL = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")
NUM = re.compile(r"-?[\d,]+\.\d{2}")

s2 = pd.read_csv(OUT / "c1_sample2_500.csv", dtype={"art_code": str})
arts = s2.art_code.tolist()


def scan(art):
    p = PDF / f"{art}.pdf"
    if not p.exists():
        return dict(art_code=art, ok=False)
    try:
        with pdfplumber.open(p) as doc:
            pages = []
            for pg in doc.pages[:50]:
                pages.append(pg.extract_text() or "")
        t = "\n".join(pages)
        hits = [k for k in KW_TXT if k in t]
        has_np = any(lb in t for lb in LABEL) and bool(NUM.search(t))
        # v2: 是否勾选"是"（追溯调整或重述）或 "会计差错…适用"
        v2 = False
        for m in re.finditer(r"追溯调整或重述", t):
            seg = t[m.start():m.start() + 80]
            if "√ 是" in seg or "√是" in seg:
                v2 = True
                break
        if "会计差错更正需追溯重述的情况说明" in t:
            i = t.find("会计差错更正需追溯重述的情况说明")
            seg = t[i:i + 80]
            if "适用" in seg and "不适用" not in seg[:len(seg) // 2 + 10]:
                v2 = True
        return dict(art_code=art, ok=True, text_chars=len(t),
                    kw_hits=";".join(hits), has_np=has_np,
                    v2_candidate=v2,
                    v1_leak=bool(hits and has_np and any(
                        k in hits for k in ("会计差错", "前期差错", "追溯调整", "追溯重述"))))
    except Exception:
        return dict(art_code=art, ok=False)


with ThreadPoolExecutor(max_workers=4) as ex:
    res = list(ex.map(scan, arts))
df = pd.DataFrame(res).merge(s2[["art_code", "title", "notice_date"]], on="art_code")
df.to_csv(OUT / "c1_sample2_500_result.csv", index=False, encoding="utf-8-sig")

ok = df[df.ok == True]
print("成功扫描:", len(ok), "/", len(df))
print("v1_leak(同旧定义):", int(ok.v1_leak.sum()), "| rate", round(ok.v1_leak.mean(), 4))
print("v2_candidate:", int(ok.v2_candidate.sum()))
print("\nv2 candidates:")
print(ok[ok.v2_candidate][["notice_date", "title", "kw_hits"]].to_string(index=False))
print("\n模板类漏网(有kw无勾选)样例:")
tmpl = ok[ok.v1_leak & ~ok.v2_candidate]
print("count:", len(tmpl))
print(tmpl[["notice_date", "title"]].head(12).to_string(index=False))
