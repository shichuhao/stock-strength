import importlib.util
import traceback

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
emp = m.load_emp_counts()
st = m.setup_scale(2606, emp, 50000)
ci = 7  # roughly S2 .25 .002 index
pc, diag, ok = m.calibrate(st["M_c"], 0.002, 0.02, 0.25, 0.0, seed=70000 + ci)
print("calib", ok, diag.get("icc_pot"), diag.get("share"))
import numpy as np
rng = np.random.default_rng(1)
for name, fn in [("D1_n500", lambda: m.run_d1(st, pc, 0.002, 500, 50, rng)),
                 ("D3_n500", lambda: m.run_d3(st, pc, 0.002, 500, 50, rng)),
                 ("D2_n500", lambda: m.run_d2(st, pc, 0.002, 500, 50, rng, True))]:
    try:
        r = fn()
        print(name, "ok", r if name != "D1_n500" else {k: (round(v.get("coverage", -1), 3) if isinstance(v, dict) else v) for k, v in r.items()})
    except Exception:
        print(name, "ERROR")
        traceback.print_exc()
