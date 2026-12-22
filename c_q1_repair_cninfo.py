"""Q1 补抓：用巨潮公告查询修复东财 567 导致的 no_art（仅下载，不标注）。

- 输入 sample_500_download.csv 中 pdf_status=no_art 的记录；
- 按公司-年从巨潮 category_ndbg_szsh 查询年报，排除摘要/取消/英文/更正/修订；
- 取公告时间最早者作为首披；下载 PDF 到 output/c_pit/pdf/{cninfo_id}.pdf；
- 输出 output/c_pit/q1_download/repair_cninfo.csv；缺数据仍留分母，不替换样本。
"""
from __future__ import annotations

import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

OUT = Path("output/c_pit")
Q1 = OUT / "q1_download"
PDF = OUT / "pdf"
S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=3, backoff_factor=0.5,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=6))
S.headers.update({"User-Agent": "Mozilla/5.0", "Referer": "https://www.cninfo.com.cn/"})
U = "https://www.cninfo.com.cn/new/hisAnnouncement/query"


def org_id(code: str) -> str:
    if code.startswith(("60", "68", "9")):
        return f"gssh0{code}"
    if code.startswith(("00", "30", "20")):
        return f"gssz0{code}"
    return f"gssz0{code}"


def find_annual(code: str, year: int):
    data = {"stock": f"{code},{org_id(code)}", "tabName": "fulltext", "pageNum": 1,
            "pageSize": 30, "column": "szse" if code.startswith(("00", "30")) else "sse",
            "category": "category_ndbg_szsh;", "seDate": f"{year}-01-01~{year + 1}-12-31",
            "isHLtitle": "true"}
    try:
        r = S.post(U, data=data, timeout=25)
        js = r.json()
    except Exception:
        return None, "query_fail"
    anns = js.get("announcements") or []
    cand = []
    for x in anns:
        title = (x.get("announcementTitle") or "").replace("<em>", "").replace("</em>", "")
        if f"{year}年年度报告" not in title:
            continue
        if any(k in title for k in ("摘要", "取消", "英文", "更正", "修订")):
            continue
        cand.append((x.get("announcementTime"), x))
    if not cand:
        return None, "no_art_cninfo"
    cand.sort(key=lambda z: z[0] if z[0] else 10 ** 15)
    x = cand[0][1]
    return dict(art_code=f"CN{x['announcementId']}",
                notice_date=pd.to_datetime(x["announcementTime"], unit="ms").strftime("%Y-%m-%d"),
                title=x.get("announcementTitle", ""),
                adjunct_url=x.get("adjunctUrl", "")), "ok"


def download(rec):
    if not rec or not isinstance(rec.get("adjunct_url"), str) or not rec.get("adjunct_url"):
        return dict(rec or {}, pdf_status="no_art_cninfo")
    art = rec["art_code"]
    f = PDF / f"{art}.pdf"
    if f.exists():
        b = f.read_bytes()
        return {**rec, "pdf_status": "cached_cninfo", "bytes": len(b),
                "sha256": hashlib.sha256(b).hexdigest(), "pdf_path": str(f)}
    url = "https://static.cninfo.com.cn/" + rec["adjunct_url"]
    try:
        r = S.get(url, timeout=60)
        if r.status_code != 200 or not r.content.startswith(b"%PDF"):
            return {**rec, "pdf_status": "failed_cninfo", "http": r.status_code}
        f.write_bytes(r.content)
        return {**rec, "pdf_status": "downloaded_cninfo", "bytes": len(r.content),
                "sha256": hashlib.sha256(r.content).hexdigest(), "pdf_path": str(f)}
    except Exception as e:
        return {**rec, "pdf_status": "failed_cninfo", "error": str(e)[:80]}


def main():
    d = pd.read_csv(Q1 / "sample_500_download.csv", dtype={"stock_code": str})
    todo = d[d.pdf_status == "no_art"].to_dict("records")
    print("todo", len(todo), flush=True)
    qf = Q1 / "repair_cninfo_query.csv"
    if qf.exists():
        qdf = pd.read_csv(qf, dtype={"stock_code": str})
    else:
        rows = []
        with ThreadPoolExecutor(max_workers=6) as ex:
            futs = {ex.submit(find_annual, r["stock_code"], int(r["fiscal_year"])): r for r in todo}
            for i, f in enumerate(as_completed(futs), 1):
                r = futs[f]
                art, status = f.result()
                rows.append({**r, **(art or {}), "find_status": status})
                if i % 50 == 0:
                    print("query", i, flush=True)
        qdf = pd.DataFrame(rows)
        qdf.to_csv(Q1 / "repair_cninfo_query.csv", index=False, encoding="utf-8-sig")
    with ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(download, r) for r in qdf.to_dict("records")]
        out = []
        for i, f in enumerate(as_completed(futs), 1):
            out.append(f.result())
            if i % 50 == 0:
                print("pdf", i, flush=True)
    rdf = pd.DataFrame(out)
    rdf.to_csv(Q1 / "repair_cninfo.csv", index=False, encoding="utf-8-sig")
    print(rdf.get("pdf_status", pd.Series(dtype=str)).value_counts().to_dict(), flush=True)


if __name__ == "__main__":
    main()
