import time
import numpy as np

rng = np.random.default_rng(0)
for C in (50, 200, 500):
    R = 100
    B = 1000
    leaks = rng.integers(0, 3, size=(R, C)).astype(np.float32)
    W = rng.uniform(5000, 20000, size=(R, C)).astype(np.float32)
    t0 = time.time()
    for r in range(R):
        idx = rng.integers(0, C, size=(B, C), dtype=np.int16)
        y = np.take_along_axis(leaks[r][None, :], idx, axis=1)
        w = np.take_along_axis(W[r][None, :], idx, axis=1)
        num = (y * w).sum(1)
        den = w.sum(1)
    dt = time.time() - t0
    print(C, "per 100 reps", round(dt, 2), "-> 4000 reps", round(dt * 40, 1), "s")
