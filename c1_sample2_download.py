"""步骤3：独立第 2 批抽样（排除第1批500），下载。"""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"

uni = pd.read_csv(OUT / "c1_universe_15699.csv", dtype={"art_code": str})
s1 = pd.read_csv(OUT / "c1_audit_sample_500.csv", dtype={"art_code": str})
kw = pd.read_csv(OUT / "c1_audit_keyword_835.csv", dtype={"art_code": str})
excl = set(s1.art_code) | set(kw.art_code)
non = uni[~uni.is_keyword & ~uni.art_code.isin(excl)].sort_values(
    ["notice_date", "art_code"]).reset_index(drop=True)
print("可抽非关键词剩余:", len(non))

n = 500
step = len(non) / n
rng = np.random.default_rng(20261222)
start = rng.random() * step
idxs = sorted({int(start + k * step) % len(non) for k in range(n)})
s2 = non.iloc[idxs].copy()
s2["sample_batch"] = "2"
s2.to_csv(OUT / "c1_sample2_500.csv", index=False, encoding="utf-8-sig")
meta = {"n": len(s2), "seed": 20261222, "step": round(step, 2),
        "excluded": "batch1_500 + keyword_835", "available": len(non)}
(OUT / "c1_sample2_meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2),
                                         encoding="utf-8")
print("sample2:", len(s2))

# download (parallel)
arts = s2.art_code.tolist()
_s = {}

def init():
    if not _s:
        s = requests.Session()
        s.mount("https://", HTTPAdapter(max_retries=Retry(
            total=2, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504]),
            pool_maxsize=4))
        s.headers.update({"User-Agent": "Mozilla/5.0 Chrome/120"})
        _s["s"] = s
    return _s["s"]


def dl(art):
    p = PDF / f"{art}.pdf"
    if p.exists() and p.stat().st_size > 1000:
        return art, "cached"
    try:
        r = init().get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=90)
        if r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 1000:
            p.write_bytes(r.content)
            return art, "downloaded"
        return art, f"failed:{r.status_code}"
    except Exception as e:
        return art, f"failed:{type(e).__name__}"


recs = {}
with ThreadPoolExecutor(max_workers=8) as ex:
    futs = [ex.submit(dl, a) for a in arts]
    for i, fu in enumerate(as_completed(futs), 1):
        a, st = fu.result()
        recs[a] = st
        if i % 100 == 0:
            print(f"  {i}/{len(arts)}", flush=True)
print(pd.Series(recs).value_counts().to_dict())
s2["download_status"] = s2.art_code.map(recs)
s2.to_csv(OUT / "c1_sample2_500.csv", index=False, encoding="utf-8-sig")
