"""方案 B：下载 1335 待审公告 PDF（并发），记录状态/sha256。"""
from __future__ import annotations

import hashlib
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
PDF.mkdir(parents=True, exist_ok=True)

need = pd.read_csv(OUT / "c1_audit_all_1335.csv", dtype={"art_code": str})
arts = sorted(set(need.art_code))
print("待审:", len(arts), flush=True)

_local = {}


def make_session():
    s = requests.Session()
    s.mount("https://", HTTPAdapter(max_retries=Retry(
        total=2, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504]),
        pool_maxsize=4))
    s.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                    "AppleWebKit/537.36 Chrome/120 Safari/537.36"})
    return s


_S = None


def init():
    global _S
    if _S is None:
        _S = make_session()


def dl(art):
    init()
    p = PDF / f"{art}.pdf"
    if p.exists() and p.stat().st_size > 1000:
        return art, "cached", p.stat().st_size, hashlib.sha256(p.read_bytes()).hexdigest(), ""
    try:
        r = _S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=90)
        if r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 1000:
            p.write_bytes(r.content)
            return art, "downloaded", p.stat().st_size, hashlib.sha256(r.content).hexdigest(), ""
        return art, "failed", 0, "", f"http={r.status_code} bytes={len(r.content)}"
    except Exception as e:
        return art, "failed", 0, "", f"{type(e).__name__}:{str(e)[:60]}"


recs = {}
t0 = time.time()
with ThreadPoolExecutor(max_workers=8) as ex:
    futs = [ex.submit(dl, a) for a in arts]
    for i, fu in enumerate(as_completed(futs), 1):
        a, st, sz, sha, err = fu.result()
        recs[a] = (st, sz, sha, err)
        if i % 100 == 0:
            print(f"  {i}/{len(arts)}  elapsed {time.time()-t0:.0f}s", flush=True)

df = pd.DataFrame([dict(art_code=a, status=s, bytes=z, sha256=h, error=e)
                   for a, (s, z, h, e) in recs.items()])
df.to_csv(OUT / "c1_download_result_1335.csv", index=False, encoding="utf-8-sig")
print("状态:", df.status.value_counts().to_dict(), "| 用时", round(time.time() - t0), "s")
