"""方案 B 审计：全文扫描 1335 份 —— 关键词 835 全面审 + 非关键词 500 抽审。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
import pdfplumber

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

KW_TXT = ("会计差错", "前期差错", "追溯调整", "追溯重述", "重新编制", "重述", "更正")
NUM = re.compile(r"-?[\d,]+\.\d{2}")
LABEL = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")


def scan(art):
    p = PDF / f"{art}.pdf"
    if not p.exists():
        return dict(art_code=art, ok=False, text_chars=0, kw_hits="", has_np=False,
                    np_lines="", pages=0, note="pdf_missing")
    try:
        with pdfplumber.open(p) as doc:
            pages = len(doc.pages)
            txt = []
            for pg in doc.pages[:60]:
                txt.append(pg.extract_text() or "")
        t = "\n".join(txt)
        hits = [k for k in KW_TXT if k in t]
        np_lines = [ln.strip()[:100] for ln in t.split("\n")
                    if any(lb in ln for lb in LABEL) and NUM.search(ln)]
        return dict(art_code=art, ok=True, text_chars=len(t),
                    kw_hits=";".join(hits), has_np=bool(np_lines),
                    np_lines=" | ".join(np_lines[:3]), pages=pages, note="")
    except Exception as e:
        return dict(art_code=art, ok=False, text_chars=0, kw_hits="", has_np=False,
                    np_lines="", pages=0, note=f"err:{str(e)[:40]}")


kw = pd.read_csv(OUT / "c1_audit_keyword_835.csv", dtype={"art_code": str})
sp = pd.read_csv(OUT / "c1_audit_sample_500.csv", dtype={"art_code": str})
allarts = sorted(set(kw.art_code) | set(sp.art_code))
print("扫描:", len(allarts), flush=True)

res = []
with ThreadPoolExecutor(max_workers=4) as ex:
    for i, r in enumerate(ex.map(scan, allarts), 1):
        res.append(r)
        if i % 200 == 0:
            print(" ", i, flush=True)
df = pd.DataFrame(res)
df.to_csv(OUT / "c1_text_scan_1335.csv", index=False, encoding="utf-8-sig")

kwm = kw.merge(df, on="art_code", how="left")
spm = sp.merge(df, on="art_code", how="left")

# 关键词组：有金融更正类文本且提到归母的才算 related；否则 noise
kwm["audit_class"] = ["related" if (isinstance(k, str) and k and h and f) else
                      "noise" if o else "missing" for k, h, f, o in
                      zip(kwm.kw_hits, kwm.has_np, kwm.fillna(True)["ok"]
                          if False else kwm.ok, kwm.ok)]
# simpler
def klass(row):
    if not row.ok:
        return "missing"
    if row.kw_hits and row.has_np:
        return "related"
    return "noise"
kwm["audit_class"] = kwm.apply(klass, axis=1)

# 非关键词抽样：是否有漏网（正文含会计差错/追溯/重新编制 且 有归母行）
spm["leak"] = spm.apply(lambda r: bool(r.ok and r.kw_hits and r.has_np
                                        and any(k in r.kw_hits for k in ("会计差错", "前期差错", "追溯调整", "追溯重述", "重编"))), axis=1)

print("关键词 835:", kwm.audit_class.value_counts().to_dict())
print("抽样 500: 漏网", int(spm.leak.sum()), "|", round(spm.leak.mean() * 100, 2), "%")
print("抽样 kw_hits 分布:", spm.kw_hits.fillna("").value_counts().head(8).to_dict())
kwm.to_csv(OUT / "c1_audit_keyword_835_result.csv", index=False, encoding="utf-8-sig")
spm.to_csv(OUT / "c1_audit_sample_500_result.csv", index=False, encoding="utf-8-sig")

summary = {
    "keyword_total": len(kwm), "keyword_class": kwm.audit_class.value_counts().to_dict(),
    "sample_total": len(spm), "sample_leak": int(spm.leak.sum()),
    "sample_leak_rate": round(float(spm.leak.mean()), 5),
    "download_fail": int((~df.ok).sum()),
}
(OUT / "c1_audit_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2),
                                           encoding="utf-8")
print(json.dumps(summary, ensure_ascii=False, indent=2))
