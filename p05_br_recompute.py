"""P0.5 续：B-R.1.1（1,753 样本，2015–2026）在修正口径下重算 rev20/rev60。"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pandas as pd

import p04_impact_recompute as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "p04_impact"
SYMS = json.loads((ROOT / "output" / "c_ic" / "sample_manifest.json").read_text())["symbols"]
S0, E0 = "2015-01-05", "2026-08-07"


def main() -> int:
    Q = P.Q
    cal_all = np.array([x.strip() for x in (Q / "calendars/day.txt").read_text().splitlines()
                        if x.strip()])
    cal = pd.to_datetime(cal_all[(cal_all >= S0) & (cal_all <= E0)])
    ind = P.load_industry()
    panel = P.build(SYMS, cal, ind, cal_all)
    print(f"面板 {len(panel):,}", flush=True)
    cal_dt = pd.to_datetime(sorted(panel.date.unique()))
    bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
    res = {}
    for L, sig in ((20, "rev20"), (60, "rev60")):
        rows = []
        for d in cal_dt[::L]:
            i = cal_dt.get_loc(d)
            if i + L >= len(cal_dt):
                break
            ex_d, x_d = cal_dt[i + 1], cal_dt[i + L]
            sd, ed, xd = bydate.get(d), bydate.get(ex_d), bydate.get(x_d)
            if sd is None or ed is None or xd is None:
                continue
            s = sd[sd[sig].notna() & sd.amt20.ge(P.MIN_AMT) & sd.adj_open.notna()]
            if len(s) < 100:
                continue
            k = max(5, len(s) // 5)
            ln, sn = list(s.nlargest(k, sig).index), list(s.nsmallest(k, sig).index)

            def enter(names):
                return [x for x in names if x in ed.index and np.isfinite(ed.loc[x, "adj_open"])
                        and not ed.loc[x, "buy_blocked"]]

            def val(names):
                return [float(xd.loc[x, "adj"] / ed.loc[x, "adj_open"] - 1)
                        if (x in xd.index and np.isfinite(xd.loc[x, "adj"])) else 0.0
                        for x in names]

            lo_, so_ = enter(ln), enter(sn)
            lv, sv = val(lo_), val(so_)
            if len(lv) < 10 or len(sv) < 10:
                continue
            wl, ws = min(1 / len(lo_), P.MAX_W), min(1 / len(so_), P.MAX_W)
            nl = float(np.mean(lv)) * len(lo_) * wl - len(lo_) * wl * (P.COST_BUY + P.COST_SELL)
            ns = float(np.mean(sv)) * len(so_) * ws - len(so_) * ws * (P.COST_BUY + P.COST_SELL)
            ball = list(sd[sd.amt20.ge(P.MIN_AMT)].index)
            bo = enter(ball); bv = val(bo)
            nb = (float(np.mean(bv)) * len(bo) * min(1 / len(bo), P.MAX_W)
                  - len(bo) * min(1 / len(bo), P.MAX_W) * (P.COST_BUY + P.COST_SELL)) if bv else np.nan
            rows.append({"net_long": nl, "net_ls": (nl - ns) / 2, "bench": nb,
                         "excess": nl - nb})
        df = pd.DataFrame(rows)
        if df.empty:
            continue
        lo95, hi95, p = P.boot(df.excess.to_numpy(float), block=L)
        res[sig] = {"n": len(df), "net_long_bp": float(df.net_long.mean() * 1e4),
                    "net_ls_bp": float(df.net_ls.mean() * 1e4),
                    "bench_bp": float(df.bench.mean() * 1e4),
                    "excess_bp": float(df.excess.mean() * 1e4),
                    "ci95_bp": [lo95 * 1e4, hi95 * 1e4], "p": p}
    (OUT / "br_r1_2.json").write_text(json.dumps(res, ensure_ascii=False, indent=2),
                                      encoding="utf-8")
    print(json.dumps(res, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
