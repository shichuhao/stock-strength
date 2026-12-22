"""Q1 首批执行：仅生成 500 公司-年样本并下载首次披露年报 PDF（不标注、不解析、不写资格字段）。

冻结规则（v1.1 §3.1）：
- 500 公司-年；4 个年段各 125：2010-2013 / 2014-2017 / 2018-2021 / 2022-2025
- 双框：A=2,606（gateA audit）、B=1,753（c_ic manifest）；按 U=A∪B 去重，域内不放回抽样
- 种子 PCG64(20261231)；缺数据不替换（ITT），记录 missing
- 首次披露年报：标题含“YYYY年年度报告”且排除摘要/取消/英文，取 notice_date 最早者
"""
from __future__ import annotations

import hashlib
import json
import re
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
Q1 = OUT / "q1_download"
CACHE = OUT / "cache"
PDF = OUT / "pdf"
Q1.mkdir(parents=True, exist_ok=True)
PDF.mkdir(parents=True, exist_ok=True)

BANDS = [(2010, 2013), (2014, 2017), (2018, 2021), (2022, 2025)]
SEED = 20261231
KW_EXCLUDE = ("摘要", "取消", "英文", "更正", "修订")

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.4,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=12))
S.headers.update({"User-Agent": "Mozilla/5.0"})


def load_frames():
    a = pd.read_csv(Path("output/g2_universe_audit_gateA/universe_audit_by_stock.csv"), dtype={"symbol": str})
    a_codes = set(a["symbol"].str.zfill(6))
    b = json.loads(Path("output/c_ic/sample_manifest.json").read_text(encoding="utf-8"))
    b_codes = set(str(x).zfill(6) for x in b["symbols"])
    meta = {c: dict(status_a=(a.loc[a.symbol == c, "status_a"].iloc[0] if (a.symbol == c).any() else ""),
                    listing_a=(a.loc[a.symbol == c, "listing_a"].iloc[0] if (a.symbol == c).any() else ""),
                    delisting_a=(a.loc[a.symbol == c, "delisting_a"].iloc[0] if (a.symbol == c).any() else ""),
                    in_a=c in a_codes, in_b=c in b_codes) for c in (a_codes | b_codes)}
    return a_codes, b_codes, meta


def anns(code, start_year, cache=True):
    f = CACHE / f"ann_{code}.json"
    if cache and f.exists():
        return json.loads(f.read_text(encoding="utf-8"))
    out = []
    for p in range(1, 41):
        try:
            r = S.get("https://np-anotice-stock.eastmoney.com/api/security/ann",
                      params={"sr": -1, "page_size": 50, "page_index": p,
                              "ann_type": "A", "client_source": "web", "stock_list": code}, timeout=25)
            lst = (r.json().get("data") or {}).get("list") or []
        except Exception:
            lst = []
        if not lst:
            break
        out += lst
        if lst[-1].get("notice_date", "")[:4] <= str(start_year):
            break
        time.sleep(0.05)
    f.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def first_annual(lst, year):
    pat = re.compile(rf"{year}\s*年年度报告")
    cand = []
    for x in lst:
        t = (x.get("title") or "").replace("\n", " ")
        if pat.search(t) and not any(k in t for k in KW_EXCLUDE):
            cand.append(x)
    if not cand:
        return None
    cand.sort(key=lambda x: x.get("notice_date", ""))
    return cand[0]


def sample_500():
    a_codes, b_codes, meta = load_frames()
    rng = np.random.default_rng(SEED)
    # 分层：按框域比例分配（A∩B / A only / B only），层内不放回，约简为按总 U 无放回分层抽取
    domains = {
        "AB": sorted(a_codes & b_codes),
        "A": sorted(a_codes - b_codes),
        "B": sorted(b_codes - a_codes),
    }
    U = sorted(a_codes | b_codes)
    counts = {k: len(v) for k, v in domains.items()}
    print("frames", counts, "union", len(U), flush=True)
    rows = []
    used = set()
    for band_i, (y0, y1) in enumerate(BANDS):
        # 公司-年对：从 U × 年段随机抽，去重（公司-年）；不做可得性替换，missing 留分母
        pairs = [(c, y) for c in U for y in range(y0, y1 + 1)]
        idx = rng.choice(len(pairs), size=125, replace=False)
        got = 0
        for i in idx:
            c, y = pairs[i]
            if (c, y) in used:
                # 理论上不会重复（idx 不重复），保险
                continue
            used.add((c, y))
            m = meta[c]
            rows.append(dict(stock_code=c, fiscal_year=y, band=f"{y0}-{y1}",
                             frame_domain=("AB" if m["in_a"] and m["in_b"] else "A" if m["in_a"] else "B"),
                             listing_a=m["listing_a"], delisting_a=m["delisting_a"]))
            got += 1
        print("band", y0, y1, got, flush=True)
    df = pd.DataFrame(rows)
    df.to_csv(Q1 / "sample_500.csv", index=False, encoding="utf-8-sig")
    return df


def fetch_art(row):
    c, y = row.stock_code, int(row.fiscal_year)
    lst = anns(c, y)
    x = first_annual(lst, y)
    if x is None:
        return dict(stock_code=c, fiscal_year=y, art_code="", notice_date="", status="announcement_missing")
    return dict(stock_code=c, fiscal_year=y, art_code=x.get("art_code", ""),
                notice_date=x.get("notice_date", "")[:10], title=x.get("title", ""), status="ok")


def download_one(rec):
    art = rec["art_code"]
    if not art:
        return dict(**rec, pdf_status="no_art")
    f = PDF / f"{art}.pdf"
    if f.exists():
        b = f.read_bytes()
        return dict(**rec, pdf_status="cached", bytes=len(b), sha256=hashlib.sha256(b).hexdigest(),
                    pdf_path=str(f))
    try:
        r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=40)
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            return dict(**rec, pdf_status="failed", http=r.status_code)
        f.write_bytes(r.content)
        return dict(**rec, pdf_status="downloaded", bytes=len(r.content),
                    sha256=hashlib.sha256(r.content).hexdigest(), pdf_path=str(f))
    except Exception as e:
        return dict(**rec, pdf_status="failed", error=str(e)[:80])


def main():
    sf = Q1 / "sample_500.csv"
    df = pd.read_csv(sf, dtype={"stock_code": str}) if sf.exists() else sample_500()
    print("sample", len(df), flush=True)
    t0 = time.time()
    arts = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(fetch_art, r) for r in df.itertuples(index=False)]
        for i, f in enumerate(as_completed(futs), 1):
            arts.append(f.result())
            if i % 100 == 0:
                print("ann", i, "elapsed", round(time.time() - t0), flush=True)
    ad = pd.DataFrame(arts)
    ad.to_csv(Q1 / "sample_500_art.csv", index=False, encoding="utf-8-sig")

    t0 = time.time()
    res = []
    with ThreadPoolExecutor(max_workers=8) as ex:
        futs = [ex.submit(download_one, r) for r in ad.to_dict("records")]
        for i, f in enumerate(as_completed(futs), 1):
            res.append(f.result())
            if i % 100 == 0:
                print("pdf", i, "elapsed", round(time.time() - t0), flush=True)
    rd = pd.DataFrame(res)
    rd.to_csv(Q1 / "sample_500_download.csv", index=False, encoding="utf-8-sig")
    print(rd["pdf_status"].value_counts().to_dict(), flush=True)


if __name__ == "__main__":
    main()
