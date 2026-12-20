"""P2 下载执行：批量下载 + SHA-256 + 状态记录（隔离项不下载）。"""
from __future__ import annotations

import hashlib
import json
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
    total=3, backoff_factor=0.7, status_forcelist=[429, 500, 502, 503, 504])))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                                "AppleWebKit/537.36 Chrome/120 Safari/537.36"})

dl = pd.read_csv(OUT / "p2_download_list.csv", dtype={"stock_code": str, "art_code": str})
batch = dl[(dl.download_action == "batch_download") & (dl.art_code != "")].copy()
art_codes = sorted(batch.art_code.unique())
print("待下载唯一:", len(art_codes), flush=True)

recs = {}
for i, art in enumerate(art_codes, 1):
    p = PDF / f"{art}.pdf"
    status, err = "", ""
    if p.exists() and p.stat().st_size > 1000:
        status = "cached"
    else:
        try:
            r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=120)
            if r.status_code == 200 and r.content.startswith(b"%PDF") and len(r.content) > 1000:
                p.write_bytes(r.content)
                status = "downloaded"
            else:
                status = "failed"
                err = f"http={r.status_code}, head={r.content[:8]!r}, bytes={len(r.content)}"
        except Exception as e:
            status = "failed"
            err = f"{type(e).__name__}: {str(e)[:80]}"
        time.sleep(0.25)
    if status in ("cached", "downloaded"):
        sha = hashlib.sha256(p.read_bytes()).hexdigest()
        recs[art] = {"status": status, "path": str(p), "bytes": p.stat().st_size,
                     "sha256": sha, "error": ""}
    else:
        recs[art] = {"status": status, "path": "", "bytes": 0, "sha256": "", "error": err}
    if i % 10 == 0:
        print(f"  {i}/{len(art_codes)}", flush=True)

# 写回
for col in ("status", "path", "bytes", "sha256", "error"):
    dl[col] = pd.Series([""] * len(dl), dtype=object)
for i, r in enumerate(dl.itertuples(index=False)):
    if r.download_action != "batch_download" or not r.art_code:
        dl.at[i, "status"] = ("isolated_high_cost" if r.download_action == "isolated_high_cost"
                              else "no_art_code")
        continue
    rec = recs[r.art_code]
    for k in ("status", "path", "bytes", "sha256", "error"):
        dl.at[i, k] = rec[k]

dl.to_csv(OUT / "p2_download_result.csv", index=False, encoding="utf-8-sig")
print("\n状态分布:", dl.status.value_counts().to_dict())
print("唯一成功 PDF:", int((dl.status.isin(["cached", "downloaded"])).sum()),
      "| 失败:", int((dl.status == "failed").sum()))
if (dl.status == "failed").any():
    print(dl[dl.status == "failed"][["stock_code", "fiscal_year", "art_code", "title", "error"]]
          .to_string(index=False))
