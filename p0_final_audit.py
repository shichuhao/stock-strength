"""P0 终审证据：日历一致性 + 结果一致性 + 超额差异归因。

1) calendar_check：修正后面板日期与交易日历逐行一致
2) consistency：B-R/G2/A1 结果文件与 bootstrap 参数一致
3) attribution：旧(未复权)与新(复权)超额差异，按除权日/非除权日拆解
输出 output/p0_final/
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

import p04_impact_recompute as P

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "output" / "p0_final"
PERIODS = {"2010_2014": ("2010-01-04", "2014-12-31"),
           "2015_2026": ("2015-01-05", "2026-08-07")}


def sha(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    Q = P.Q
    cal_all = pd.to_datetime([x.strip() for x in
                              (Q / "calendars/day.txt").read_text().splitlines() if x.strip()])
    syms = pd.read_csv(ROOT / "output" / "g2_universe_audit_gateA" / "universe_audit_by_stock.csv",
                       dtype={"symbol": str}).symbol.tolist()
    ind = P.load_industry()

    # ---- 1) 日历一致性 ----
    calchk = {}
    panels = {}
    for pname, (s0, e0) in PERIODS.items():
        cal = cal_all[(cal_all >= s0) & (cal_all <= e0)]
        panel = P.build(syms, cal, ind, cal_all)
        panels[pname] = panel
        dates = pd.to_datetime(sorted(panel.date.unique()))
        calchk[pname] = {
            "expected_days": int(len(cal)),
            "panel_days": int(len(dates)),
            "missing_days": [str(d.date()) for d in cal if d not in set(dates)][:5],
            "extra_days": [str(d.date()) for d in dates if d not in set(cal)][:5],
            "first_expected": str(cal[0].date()), "first_panel": str(dates[0].date()),
            "last_expected": str(cal[-1].date()), "last_panel": str(dates[-1].date()),
            "exact_match": bool(set(dates) == set(cal)),
        }
    (OUT / "calendar_check.json").write_text(json.dumps(calchk, ensure_ascii=False, indent=2),
                                             encoding="utf-8")
    print("日历检查:", json.dumps(calchk, ensure_ascii=False), flush=True)

    # ---- 3) 归因：除权缺口对超额差异的贡献 ----
    attr = {}
    for pname, (s0, e0) in PERIODS.items():
        panel = panels[pname]
        cal = pd.to_datetime(sorted(panel.date.unique()))
        bydate = {d: g.set_index("symbol") for d, g in panel.groupby("date")}
        for L, sig in ((20, "rev20"),):
            rows = []
            for d in cal[::L]:
                i = cal.get_loc(d)
                if i + L >= len(cal):
                    break
                ex_d, x_d = cal[i + 1], cal[i + L]
                sd, ed, xd = bydate.get(d), bydate.get(ex_d), bydate.get(x_d)
                if sd is None or ed is None or xd is None:
                    continue
                s = sd[sd[sig].notna() & sd.amt20.ge(P.MIN_AMT) & sd.adj_open.notna()]
                if len(s) < 100:
                    continue
                k = max(5, len(s) // 5)
                longs = [x for x in s.nlargest(k, sig).index
                         if x in ed.index and np.isfinite(ed.loc[x, "adj_open"])
                         and not ed.loc[x, "buy_blocked"]]
                if len(longs) < 10:
                    continue

                def gap(sym):
                    if sym not in xd.index or not np.isfinite(xd.loc[sym, "adj"]):
                        return np.nan
                    o_a = ed.loc[sym, "adj_open"]; o_r = ed.loc[sym, "raw_open"]
                    c_a = xd.loc[sym, "adj"]; c_r = xd.loc[sym, "raw"]
                    if not all(np.isfinite([o_a, o_r, c_a, c_r])) or o_a <= 0 or o_r <= 0:
                        return np.nan
                    ra = c_a / o_a - 1; rr = c_r / o_r - 1
                    return (1 + ra) / (1 + rr) - 1

                lg = [gap(x) for x in longs]
                lg = [x for x in lg if np.isfinite(x)]
                ball = list(sd[sd.amt20.ge(P.MIN_AMT)].index)
                bg = [gap(x) for x in ball]
                bg = [x for x in bg if np.isfinite(x)]
                if not lg or not bg:
                    continue
                rows.append({"long_gap": float(np.mean(lg)), "bench_gap": float(np.mean(bg))})
            df = pd.DataFrame(rows)
            if df.empty:
                continue
            attr[pname] = {"n": len(df),
                           "explained_excess_change_bp": float(
                               (df.long_gap.mean() - df.bench_gap.mean()) * 1e4),
                           "long_div_gap_bp": float(df.long_gap.mean() * 1e4),
                           "bench_div_gap_bp": float(df.bench_gap.mean() * 1e4)}
    (OUT / "attribution.json").write_text(json.dumps(attr, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print("归因:", json.dumps(attr, ensure_ascii=False), flush=True)

    # ---- 2) 结果一致性 ----
    def load(p):
        return json.loads(Path(p).read_text(encoding="utf-8")) if Path(p).exists() else None

    cons = {"br_r1_2": load(ROOT / "output/p04_impact/br_r1_2.json"),
            "g2": load(ROOT / "output/p04_impact/g2.json"),
            "a1": load(ROOT / "output/p04_impact/a1.json"),
            "params": {"reps": P.REPS, "block": P.BLOCK, "seed": P.SEED,
                       "cost_buy_bp": P.COST_BUY * 1e4, "cost_sell_bp": P.COST_SELL * 1e4,
                       "min_amt": P.MIN_AMT, "max_w": P.MAX_W}}
    cons["fingerprints"] = {
        "calendars_day_txt": sha(Q / "calendars/day.txt"),
        "stock_basic_csv": sha(Q / "stock_basic.csv"),
        "universe_audit_csv": sha(ROOT / "output/g2_universe_audit_gateA/universe_audit_by_stock.csv"),
        "sample_manifest": sha(ROOT / "output/c_ic/sample_manifest.json"),
    }
    (OUT / "consistency.json").write_text(json.dumps(cons, ensure_ascii=False, indent=2),
                                          encoding="utf-8")
    print("指纹:", json.dumps(cons["fingerprints"], ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
