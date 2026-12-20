"""下载 000752 复核清单里 18 条公告 PDF，并把本地路径写回 CSV。"""
from __future__ import annotations

import time
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
PDF = OUT / "pdf"
PDF.mkdir(parents=True, exist_ok=True)

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(
    total=3, backoff_factor=0.6, status_forcelist=[429, 500, 502, 503, 504])))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 Chrome/120 Safari/537.36"})

df = pd.read_csv(OUT / "review_000752.csv", dtype={"art_code": str})
paths, sizes = [], []
for i, r in enumerate(df.itertuples(index=False), 1):
    art = str(r.art_code).strip()
    p = PDF / f"{art}.pdf"
    if not p.exists() or p.stat().st_size < 1000:
        try:
            resp = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=180)
            if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                p.write_bytes(resp.content)
        except Exception as e:
            print(f"{i}/{len(df)} FAIL {art}: {str(e)[:60]}")
    ok = p.exists() and p.stat().st_size > 1000
    paths.append(str(p) if ok else "")
    sizes.append(p.stat().st_size if ok else 0)
    print(f"{i}/{len(df)} {r.notice_date} {art} {'OK' if ok else 'NG'} {sizes[-1]}")

df["pdf_path"] = paths
df["pdf_bytes"] = sizes
df.to_csv(OUT / "review_000752.csv", index=False, encoding="utf-8-sig")
print("\n成功:", int((df.pdf_bytes > 0).sum()), "/", len(df))
