import importlib.util

spec = importlib.util.spec_from_file_location("sim", "c_q2_sim_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)

emp = m.load_emp_counts()
for name, N, seed in [("big", 2606, 50000), ("small", 250, 50001)]:
    st = m.setup_scale(N, emp, seed)
    for scen, q, rho, p, g in [("S1", .1, .1, .002, 0), ("S2", .02, .25, .002, 0), ("S2", .02, .325, .002, 0),
                              ("S2", .02, .4, .002, 0), ("S2", .02, .4, .002, -.5), ("S2", .02, .4, .002, .5),
                              ("S2", .02, .25, .005, 0), ("S2", .02, .325, .005, 0)]:
        pc, diag, ok = m.calibrate(st["M_c"], p, q, rho, g, seed=70000 + (0 if name == "big" else 100))
        print(name, scen, rho, p, g, "ok", ok, "icc", round(diag.get("icc_pot", -1), 4),
              "share", round(diag.get("share", -1), 4), "p_ann", round(diag.get("p_ann", -1), 5),
              "kS", diag.get("kS"), "cost", diag.get("cost"))
