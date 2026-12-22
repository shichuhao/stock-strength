import importlib.util
import traceback

import numpy as np

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
emp = m.load_emp_counts()
setup = m.setup_scale(2606, emp, 50000)
for ci, (scen, q, rho, p, gamma) in enumerate([
    ("S1", 0.10, 0.10, 0.005, 0.0),
    ("S1", 0.10, 0.10, 0.01, 0.0),
    ("S2", 0.02, 0.25, 0.002, 0.0),
]):
    try:
        pc, diag, ok = m.calibrate(setup["M_c"], p, q, rho, gamma, seed=70000 + 5 + ci)
        print("calib", scen, p, rho, ok, diag.get("icc_pot"), flush=True)
        for n in [500, 1000, 2000, 5000]:
            rng = np.random.default_rng(np.random.SeedSequence(20270201, spawn_key=(0, 5 + ci, 2, [500, 1000, 2000, 5000].index(n))))
            r = m.run_d3(setup, pc, p, n, 4000, rng)
            print("d3", scen, p, rho, n, round(r["coverage"], 3), flush=True)
    except Exception:
        traceback.print_exc()
