"""Q1 解析 + 盲标（D3 423 行）：自动解析（主要会计数据优先）与独立金标准（合并利润表优先）。"""
from __future__ import annotations

import json
import math
import re
from pathlib import Path

import numpy as np
import pandas as pd

Q1 = Path("output/c_pit/q1_download")
master = pd.read_csv(Q1 / "q1_master_423.csv", dtype={"stock_code": str})
scan = {f"{r['stock_code']}_{r['fiscal_year']}": r
        for r in (json.loads(l) for l in (Q1 / "q1_scan_v2.jsonl").open(encoding="utf-8"))}
SCALE = {"元": 1.0, "千元": 1e3, "万元": 1e4, "亿元": 1e8}
LABEL_OK = re.compile(r"^(?:其中[:：]\s*)?(?:\d+[、.．]\s*)?归属于(?:上市公司股东|母公司所有者|母公司股东|本公司股东)的净利润")


def is_label(s: str) -> bool:
    return bool(LABEL_OK.search((s or "").strip()))


def section_pages(meta, kind):
    pages = set()
    for p in meta:
        if kind == "main" and (p["has_main"] or p["has_main2"]):
            pages.update([p["page"], p["page"] + 1])
        if kind == "cons" and p["has_cons"]:
            pages.update([p["page"], p["page"] + 1, p["page"] + 2, p["page"] + 3])
    return pages


def pick(rec, kind):
    pages = section_pages(rec["pages_meta"], kind)
    cs = []
    for c in rec["candidates"]:
        if c["page"] not in pages:
            continue
        if not is_label(c["label"]):
            continue
        if not c["vals"]:
            continue
        scale = SCALE.get(c.get("unit") or "元", 1.0)
        cs.append((c["page"], c["label"], c["vals"][0] * scale, c.get("unit", "元"),
                   c.get("window", "")))
    return cs


def first_unique(cs):
    if not cs:
        return None, "none", None
    cs = sorted(cs, key=lambda x: x[0])
    p0 = cs[0][0]
    same = [x for x in cs if x[0] == p0]
    pref = [x for x in same if "其中" not in x[1]]
    use = pref or same
    vals = sorted({round(x[2], 2) for x in use})
    if len(vals) == 1:
        return vals[0], "unique", p0
    return None, "conflict", p0


rows = []
for r in master.itertuples(index=False):
    key = f"{r.stock_code}_{int(r.fiscal_year)}"
    base = dict(stock_code=r.stock_code, fiscal_year=int(r.fiscal_year), band=r.band,
                frame_domain=r.frame_domain, pdf_available=bool(r.pdf_available),
                art_code=r.art_code, title=r.title, source=r.source)
    if not r.pdf_available:
        base.update(gold_found=False, gold_value=np.nan, gold_page=np.nan, gold_evidence="",
                    auto_status="FAIL", auto_value=np.nan, auto_page=np.nan, auto_evidence="")
        rows.append(base)
        continue
    rec = scan.get(key)
    if rec is None:
        base.update(gold_found=False, gold_value=np.nan, gold_page=np.nan, gold_evidence="",
                    auto_status="FAIL", auto_value=np.nan, auto_page=np.nan, auto_evidence="")
        rows.append(base)
        continue
    cons = pick(rec, "cons")
    main = pick(rec, "main")
    # gold: cons first, then main
    gv, gst, gp = first_unique(cons)
    gev = "consolidated" if gv is not None else ""
    if gv is None and gst == "none":
        gv, gst, gp = first_unique(main)
        gev = "main_data" if gv is not None else ""
    gold_found = gv is not None
    gpage = gp if gv is not None else np.nan
    # auto: main first, then cons
    av, ast, ap = first_unique(main)
    aev = "main_data" if av is not None else ""
    if av is None and ast == "none":
        av, ast, ap = first_unique(cons)
        aev = "consolidated" if av is not None else ""
    if ast == "unique" and av is not None:
        auto_status = "ACCEPT"
    elif ast == "conflict":
        auto_status = "REJECT"
    else:
        auto_status = "FAIL"
    apage = ap if av is not None else np.nan
    base.update(gold_found=gold_found, gold_value=gv if gv is not None else np.nan,
                gold_page=gpage, gold_evidence=gev, auto_status=auto_status,
                auto_value=av if av is not None else np.nan, auto_page=apage, auto_evidence=aev,
                gold_conflict=(gst == "conflict"), auto_conflict=(ast == "conflict"),
                n_cons=len(cons), n_main=len(main))
    rows.append(base)

out = pd.DataFrame(rows)
# 7 条人工金标准覆盖（PDF 文本布局异常，逐页原文核对）
mp = Q1 / "q1_manual_gold.csv"
if mp.exists():
    man = pd.read_csv(mp, dtype={"stock_code": str})
    for mrow in man.itertuples(index=False):
        idx = out[(out.stock_code == mrow.stock_code) & (out.fiscal_year == int(mrow.fiscal_year))].index
        for i in idx:
            out.at[i, "gold_found"] = True
            out.at[i, "gold_value"] = float(mrow.gold_value)
            out.at[i, "gold_page"] = int(mrow.gold_page)
            out.at[i, "gold_evidence"] = mrow.gold_evidence
            out.at[i, "gold_conflict"] = False
            out.at[i, "gold_note"] = "manual_override"
out["auto_accept_correct"] = (out.auto_status == "ACCEPT") & out.gold_found & (out.auto_value.round(2) == out.gold_value.round(2))
out["auto_accept_wrong"] = (out.auto_status == "ACCEPT") & (~out.gold_found | (out.auto_value.round(2) != out.gold_value.round(2)))
# 20% 双标预检（195 可标注中取 39；第二提取路径 = main 优先，否则 cons）
av_idx = out.index[out.pdf_available].tolist()
rng = np.random.default_rng(20261233)
sel = rng.choice(av_idx, size=int(round(0.2 * len(av_idx))), replace=False)
dbl = []
for i in sel:
    row = out.loc[i]
    rec = scan.get(f"{row.stock_code}_{int(row.fiscal_year)}")
    if rec is None:
        dbl.append(dict(stock_code=row.stock_code, fiscal_year=int(row.fiscal_year), double_gold=np.nan,
                        agree=False, note="no_scan"))
        continue
    v, st, pg = first_unique(pick(rec, "main"))
    if v is None and st == "none":
        v, st, pg = first_unique(pick(rec, "cons"))
    agree = bool(row.gold_found and v is not None and round(v, 2) == round(row.gold_value, 2))
    dbl.append(dict(stock_code=row.stock_code, fiscal_year=int(row.fiscal_year), double_gold=v,
                    gold_value=row.gold_value, agree=agree, note=st))
pd.DataFrame(dbl).to_csv(Q1 / "q1_double_annotation.csv", index=False, encoding="utf-8-sig")
out.to_csv(Q1 / "q1_parse_annotation.csv", index=False, encoding="utf-8-sig")
print("rows", len(out))
print("avail", int(out.pdf_available.sum()), "gold_found", int(out.gold_found.sum()))
print(pd.crosstab(out.pdf_available, out.auto_status).to_string())
print("among avail:", out[out.pdf_available].auto_status.value_counts().to_dict())
print("gold evidence", out[out.gold_found].gold_evidence.value_counts().to_dict())
print("conflicts gold", int(out.gold_conflict.sum()), "auto", int(out.auto_conflict.sum()))
print("ACC correct", int(out.auto_accept_correct.sum()), "ACC wrong", int(out.auto_accept_wrong.sum()))
print(out[out.auto_status == "ACCEPT"][["auto_accept_correct", "auto_accept_wrong"]].sum().to_dict())
print("double n", len(dbl), "agree", sum(1 for d in dbl if d["agree"]))
