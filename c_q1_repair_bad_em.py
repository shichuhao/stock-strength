"""用东财公告列表修复剩余误匹配 Q1 PDF（仅取真实年报）。"""
import hashlib
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

Q1 = Path("output/c_pit/q1_download")
PDF = Path("output/c_pit/pdf")
S = requests.Session()
S.headers.update({"User-Agent": "Mozilla/5.0"})
EXCL = ("摘要", "取消", "英文", "更正", "修订", "说明会", "通知", "独立意见",
        "独立董事", "提示性", "专项意见", "审计机构", "进展", "变更", "补充公告", "问询")


def is_annual(title, year):
    t = re.sub(r"\s+", "", title or "")
    if f"{year}年年度报告" not in t:
        return False
    if any(k in t for k in EXCL):
        return False
    return bool(re.search(rf"{year}年年度报告(?:全文|（更新后）|\(更新后\))?$", t))


def fetch(code, year):
    out = []
    for p in range(1, 81):
        try:
            r = S.get("https://np-anotice-stock.eastmoney.com/api/security/ann",
                      params={"sr": -1, "page_size": 50, "page_index": p, "ann_type": "A",
                              "client_source": "web", "stock_list": code}, timeout=25)
            lst = (r.json().get("data") or {}).get("list") or []
        except Exception:
            lst = []
        if not lst:
            break
        out += lst
        if lst[-1].get("notice_date", "")[:4] <= str(year):
            break
        time.sleep(0.03)
    return out


def download(art):
    f = PDF / f"{art}.pdf"
    if f.exists():
        b = f.read_bytes()
        return "cached_em", len(b), hashlib.sha256(b).hexdigest()
    r = S.get(f"https://pdf.dfcfw.com/pdf/H2_{art}_1.pdf", timeout=60)
    if r.status_code != 200 or not r.content.startswith(b"%PDF"):
        return "failed_em", 0, ""
    f.write_bytes(r.content)
    return "downloaded_em", len(r.content), hashlib.sha256(r.content).hexdigest()


bad = pd.read_csv(Q1 / "repair_bad_annual.csv", dtype={"stock_code": str})
todo = bad[bad.pdf_status == "still_bad"].to_dict("records")
print("todo", len(todo), flush=True)
rows = []
for r in todo:
    code, y = r["stock_code"], int(r["fiscal_year"])
    lst = fetch(code, y)
    cand = [x for x in lst if is_annual(x.get("title", ""), y)]
    cand.sort(key=lambda x: x.get("notice_date", ""))
    if not cand:
        rows.append({**r, "em_status": "no_art_em", "em_title": "", "em_art": ""})
        print(code, y, "no_art", len(lst), flush=True)
        continue
    x = cand[0]
    art = x["art_code"]
    st, n, sha = download(art)
    rows.append({**r, "em_status": st, "em_title": x.get("title", ""), "em_art": art,
                 "em_notice_date": x.get("notice_date", "")[:10], "em_bytes": n, "em_sha256": sha})
    print(code, y, st, art, x.get("title", "")[:60], flush=True)
pd.DataFrame(rows).to_csv(Q1 / "repair_bad_em.csv", index=False, encoding="utf-8-sig")
print(pd.DataFrame(rows).em_status.value_counts().to_dict())
