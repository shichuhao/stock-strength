import importlib.util
import time

import numpy as np

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
emp = m.load_emp_counts()
st = m.setup_scale(2606, emp, 50000)
pc, diag, ok = m.calibrate(st["M_c"], 0.002, 0.02, 0.25, 0.0, seed=70007)
print("calib", ok, flush=True)
reps = 4000
for dname, fn, kw in [("D1", m.run_d1, {}), ("D2", m.run_d2, {"do_boot": True}), ("D3", m.run_d3, {})]:
    for n in [500, 1000, 2000, 5000]:
        t0 = time.time()
        rng = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(0, 7, dname == "D2", n)))
        try:
            if dname == "D1":
                r = fn(st, pc, 0.002, n, reps, rng)
                print(dname, n, "ok", {k: round(v.get("coverage", -1), 3) for k, v in r.items() if isinstance(v, dict)}, round(time.time() - t0, 1), flush=True)
            elif dname == "D2":
                r = fn(st, pc, 0.002, n, reps, rng, True)
                print(dname, n, "ok" if r else "skip", r.get("coverage") if r else "", round(time.time() - t0, 1), flush=True)
            else:
                r = fn(st, pc, 0.002, n, reps, rng)
                print(dname, n, "ok", round(r["coverage"], 3), round(time.time() - t0, 1), flush=True)
        except Exception as e:
            print(dname, n, "ERR", type(e).__name__, e, flush=True)
