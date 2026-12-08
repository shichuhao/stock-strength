"""A1 补跑：仅处理 cannot_compare 的 20 条（重试正文下载与解析）。"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

import pandas as pd
import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "c_pit"
PDFDIR = OUT / "pdf"
CACHE = OUT / "cache"
NUM = re.compile(r"-?[\d,]+\.\d{2}")

S = requests.Session()
S.mount("https://", HTTPAdapter(max_retries=Retry(total=4, backoff_factor=1.0,
                                                  status_forcelist=[429, 500, 502, 503, 504]),
                                pool_maxsize=4))
S.headers.update({"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                                "Chrome/120 Safari/537.36"})


def num(s: str):
    s = (s or "").replace("\n", "").replace(" ", "")
    return float(s.replace(",", "")) if NUM.fullmatch(s) else None


def grab(pdf: Path):
    try:
        import pdfplumber
        with pdfplumber.open(pdf) as doc:
            for pi, page in enumerate(doc.pages[:30]):
                for tb in page.extract_tables():
                    for row in tb:
                        cells = [(c or "").replace("\n", "").replace(" ", "") for c in row]
                        for i, c in enumerate(cells):
                            if "归属于上市公司股东的净利润" in c and "扣除" not in c:
                                for c2 in cells[i + 1:]:
                                    v = num(c2)
                                    if v is not None:
                                        return v, pi + 1
        return None, None
    except Exception:
        return None, None


def main() -> int:
    d = pd.read_csv(OUT / "a1_dual_doc.csv", dtype={"symbol": str})
    todo = d[d.verdict == "cannot_compare"]
    print("补跑:", len(todo), flush=True)
    for i, r in todo.iterrows():
        lst = json.loads((CACHE / f"ann_{r.symbol}.json").read_text(encoding="utf-8"))
        full = [x for x in lst
                if "年度报告" in (x.get("title") or "")
                and f"{int(r.year)}年年度报告" in (x.get("title") or "")
                and "半年度" not in (x.get("title") or "")
                and "英文" not in (x.get("title") or "")
                and "摘要" not in (x.get("title") or "")]
        if not full:
            continue
        f = PDFDIR / f"{full[0]['art_code']}.pdf"
        if not f.exists() or f.stat().st_size < 10000:
            try:
                resp = S.get(f"https://pdf.dfcfw.com/pdf/H2_{full[0]['art_code']}_1.pdf",
                             timeout=120)
                if resp.status_code == 200 and resp.content.startswith(b"%PDF"):
                    f.write_bytes(resp.content)
                else:
                    continue
            except Exception:
                continue
            time.sleep(0.5)
        v, pg = grab(f)
        if v is None:
            continue
        d.at[i, "full_value"] = v
        d.at[i, "full_page"] = pg
        a = r.parsed_abstract
        if pd.notna(a) and abs(a) > 1000:
            same = abs(a - v) / max(abs(a), 1) < 1e-6
            d.at[i, "docs_agree"] = bool(same)
            d.at[i, "verdict"] = ("consistent_parse_restated_ref" if same
                                  else "docs_differ")
    d.to_csv(OUT / "a1_dual_doc.csv", index=False, encoding="utf-8-sig")
    vc = d.verdict.value_counts().to_dict()
    print(json.dumps({"verdict_counts": vc}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
