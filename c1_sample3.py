"""第3批独立抽样（seed 20261223）：抽样 + 下载 + v2 扫描。"""
from __future__ import annotations

import json
import re
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import pdfplumber
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

uni = pd.read_csv(OUT / "c1_universe_15699.csv", dtype={"art_code": str})
s1 = pd.read_csv(OUT / "c1_audit_sample_500.csv", dtype={"art_code": str})
s2 = pd.read_csv(OUT / "c1_sample2_500.csv", dtype={"art_code": str})
kw = pd.read_csv(OUT / "c1_audit_keyword_835.csv", dtype={"art_code": str})
excl = set(s1.art_code) | set(s2.art_code) | set(kw.art_code)
non = uni[~uni.is_keyword & ~uni.art_code.isin(excl)].sort_values(
    ["notice_date", "art_code"]).reset_index(drop=True)
print("可抽剩余:", len(non))

n = 500
step = len(non) / n
rng = np.random.default_rng(20261223)
start = rng.random() * step
idxs = sorted({int(start + k * step) % len(non) for k in range(n)})
s3 = non.iloc[idxs].copy()
s3["sample_batch"] = "3"
s3.to_csv(OUT / "c1_sample3_500.csv", index=False, encoding="utf-8-sig")
(OUT / "c1_sample3_meta.json").write_text(json.dumps(
    {"n": len(s3), "seed": 20261223, "step": round(step, 2),
     "available": len(non), "excluded": "batch1+batch2+keyword"}, ensure_ascii=False, indent=2),
    encoding="utf-8")
print("sample3:", len(s3))

_S = {}


def sess():
    if not _S:
        s = requests.Session()
        s.mount("https://", HTTPAdapter(max_retries=Retry(total=2, backoff_factor=0.5)))
        s.headers.update({"User-Agent": "Mozilla/5.0 Chrome/120"})
        _S["s"] = s
    return _S["s"]


def dl(art):
    p = PDF / f"{art}.pdf"
    if p.exists() and p.stat().st_size > 1000:
        return "cached"
    try:
        r = sess().get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=90)
        if r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 1000:
            p.write_bytes(r.content); return "downloaded"
        return f"failed:{r.status_code}"
    except Exception as e:
        return f"failed:{type(e).__name__}"


with ThreadPoolExecutor(max_workers=8) as ex:
    res = list(ex.map(dl, s3.art_code.tolist()))
s3["download_status"] = res
print(pd.Series(res).value_counts().to_dict())

KW_TXT = ("会计差错", "前期差错", "追溯调整", "追溯重述", "重新编制", "重述", "更正")
LABEL = ("归属于上市公司股东的净利润", "归属于母公司所有者的净利润", "归属于母公司股东的净利润")
NUM = re.compile(r"-?[\d,]+\.\d{2}")


def scan(art):
    p = PDF / f"{art}.pdf"
    if not p.exists():
        return dict(art_code=art, ok=False)
    try:
        with pdfplumber.open(p) as doc:
            t = "\n".join((pg.extract_text() or "") for pg in doc.pages[:50])
        hits = [k for k in KW_TXT if k in t]
        has_np = any(lb in t for lb in LABEL) and bool(NUM.search(t))
        v2 = False
        for m in re.finditer(r"追溯调整或重述", t):
            seg = t[m.start():m.start() + 80]
            if "√ 是" in seg or "√是" in seg:
                v2 = True; break
        if "会计差错更正需追溯重述的情况说明" in t:
            i = t.find("会计差错更正需追溯重述的情况说明")
            seg = t[i:i + 80]
            if "适用" in seg and "不适用" not in seg[:len(seg)//2+10]:
                v2 = True
        return dict(art_code=art, ok=True, kw_hits=";".join(hits), has_np=has_np,
                    v2_candidate=v2,
                    v1_leak=bool(hits and has_np and any(k in hits for k in
                                ("会计差错", "前期差错", "追溯调整", "追溯重述"))))
    except Exception:
        return dict(art_code=art, ok=False)


with ThreadPoolExecutor(max_workers=4) as ex:
    r3 = list(ex.map(scan, s3.art_code.tolist()))
df = pd.DataFrame(r3).merge(s3[["art_code", "title", "notice_date"]], on="art_code")
df.to_csv(OUT / "c1_sample3_500_result.csv", index=False, encoding="utf-8-sig")
ok = df[df.ok == True]
print("扫描成功:", len(ok))
print("v1_leak:", int(ok.v1_leak.sum()), round(float(ok.v1_leak.mean()), 4))
print("v2_candidate:", int(ok.v2_candidate.sum()))
if ok.v2_candidate.any():
    print(ok[ok.v2_candidate][["notice_date", "title", "kw_hits"]].to_string(index=False))
