import numpy as np
import importlib.util

spec = importlib.util.spec_from_file_location("cal", "c_q2_calib_v12.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)
mprime, M_c = m.load_M(2606, 50000)
print("M_c stats", M_c.min(), M_c.max(), M_c.mean())
N = len(M_c)
p, q, rho, gamma = 0.002, 0.10, 0.10, 0.0
t = np.ones(N)
tM = M_c * t
Mtot = M_c.sum()
qN = int(round(q * N))
pLf = 0.2 * p / (1 - q)
pVf = (rho * p * (1 - p) + p * p - 0.2 * p * pLf) / (0.8 * p)
alpha_f = 0.8 * p / (q * pVf)
kS0 = max(1, int(round(q * alpha_f * N)))
print("qN", qN, "kS0", kS0, "pVf", pVf, "pLf", pLf)
rng = np.random.default_rng(7)
perm = rng.permutation(N)
kS = kS0
kZ = 0
H = perm[:kS]
Z = perm[kS:kS + kZ]
R = perm[kS + kZ:]
nT = qN - kS
orderR = R[np.argsort(-tM[R])]
T = orderR[:nT]
denom = tM[R].sum() - tM[T].sum()
pL = 0.2 * p * Mtot / denom
SHt = tM[H].sum()
pV = (p * Mtot - pL * tM[R].sum()) / SHt
print("pL", pL, "pV", pV, "SHt frac", SHt / Mtot, "denom frac", denom / Mtot)
print("cond rank", pV * tM[H].min(), pL * tM[T].max(), pL * tM[orderR[nT]].max())
print("pV<=1", pV <= 1, "0<pL<pV", 0 < pL < pV)
print("tM H min", tM[H].min(), "T max", tM[T].max(), "M max", M_c.max(), "M min", M_c.min())
