"""C 方向 PIT 可行性原型：公告披露日 + 当时披露数值（免费公开源）。

只验证三件事：
1) 公告列表能否回溯到 2010（含退市股）
2) 年报公告能否取到正文
3) 能否从正文解析出"归母净利润"这一数值

不跑回归、不构造因子；仅输出可行性与覆盖统计。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(
    total=4, backoff_factor=0.5, status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET"])))
S.headers.update({"User-Agent": "Mozilla/5.0"})

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
H = {"User-Agent": "Mozilla/5.0"}
TESTS = {"600519": "常规", "600005": "退市", "000010": "ST"}


def anns(code: str, page: int, size: int = 50):
    try:
        r = S.get("https://np-anotice-stock.eastmoney.com/api/security/ann",
                  params={"sr": -1, "page_size": size, "page_index": page,
                          "ann_type": "A", "client_source": "web", "stock_list": code},
                  timeout=30)
        return (r.json().get("data") or {}).get("list") or []
    except Exception:
        return []


def collect(code: str, maxpage: int = 40):
    out = []
    for p in range(1, maxpage + 1):
        l = anns(code, p)
        if not l:
            break
        out += l
        if l[-1]["notice_date"][:4] <= "2010":
            break
        time.sleep(0.2)
    return out


def content(art: str, maxpage: int = 10) -> str:
    buf = []
    for pg in range(1, maxpage + 1):
        try:
            r = S.get("https://np-cnotice-stock.eastmoney.com/api/content/ann",
                      params={"art_code": art, "client_source": "web", "page_index": pg},
                      timeout=30)
            t = ((r.json().get("data") or {}).get("notice_content") or "")
        except Exception:
            break
        if not t:
            break
        buf.append(t)
        if any(k in t for k in ("归属于上市公司股东的净利润", "净利润")):
            break
        time.sleep(0.15)
    return "\n".join(buf)


NUM = r"(-?[\d,]+\.\d{2})"


def parse_profit(txt: str):
    for kw in ("归属于上市公司股东的净利润", "归母净利润", "净利润"):
        i = txt.find(kw)
        if i < 0:
            continue
        m = re.search(NUM, txt[i:i + 200])
        if m:
            return kw, float(m.group(1).replace(",", ""))
    return None, None


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    res = {}
    for code, label in TESTS.items():
        lst = collect(code)
        years = sorted({x["notice_date"][:4] for x in lst})
        ars = [x for x in lst
               if "年度报告" in (x.get("title") or "")
               and "半年度" not in (x.get("title") or "")
               and "摘要" not in (x.get("title") or "")
               and "英文" not in (x.get("title") or "")
               and "已取消" not in (x.get("title") or "")]
        rec = {"label": label, "n_ann": len(lst),
               "year_min": years[0] if years else None,
               "year_max": years[-1] if years else None,
               "n_annual_reports": len(ars), "parsed": []}
        for x in ars[:3]:
            txt = content(x["art_code"])
            kw, val = parse_profit(txt)
            rec["parsed"].append({"notice_date": x["notice_date"][:10],
                                  "title": (x.get("title") or "")[:36],
                                  "text_len": len(txt), "metric": kw, "value": val})
            time.sleep(0.2)
        rec["coverage_to_2010"] = bool(years and years[0] <= "2010")
        rec["parse_ok"] = sum(1 for p in rec["parsed"] if p["value"] is not None)
        res[code] = rec
        print(f"{code} {label}: ann={len(lst)} years={rec['year_min']}~{rec['year_max']} "
              f"annual={len(ars)} parse_ok={rec['parse_ok']}/{len(rec['parsed'])}", flush=True)
    (OUT / "feasibility_notice.json").write_text(
        json.dumps(res, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
