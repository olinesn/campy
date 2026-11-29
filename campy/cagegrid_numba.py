"""
campy/cagegrid.py's busiest step compiled with numba, when numba is installed (pip install numba, or
campy[fast3d]): where each world point lands in a camera's picture (Views.Project), which campy-cage
does for every point of every candidate plane it sweeps. cagegrid.py imports this only through
cagegrid.StartFast, in a thread of its own, and uses it once it is ready; without numba it does the
same in numpy.

The loop does the same arithmetic as cagegrid.Views.Project and pose3d.Camera.Distort, in the same
order, so it gives the same pixels and the same points in the picture, to the last bit
(tests/test_cagegrid.py holds it to that):
- no fastmath: numba then neither reorders nor fuses (no fused multiply-add) floating-point operations
- error_model="numpy": a point at the camera's own depth (z = 0) divides to inf or nan, as numpy's does,
  rather than raising an error
- the matrix product into the camera's coordinates (BLAS) stays in numpy: numba's could differ in the
  last bit
The loop releases Python's lock while it runs (nogil). cache=True keeps the compiled code beside this
file (numba's __pycache__), so it is compiled once per numba version, not at each start.
"""

import numba
import numpy as np

VERSION = numba.__version__

_JIT = dict(cache=True, nogil=True, error_model="numpy")


@numba.njit(**_JIT)
def Project(Xc, f0, f1, c0, c1, k1, k2, p1, p2, k3, fold, h, w, uv, ok):
	# cagegrid.Views.Project after its matrix product, one point at a time: Xc (n, 3) camera coordinates in, uv (n, 2)
	# pixels and ok (n,) out. A point not in front of the camera, or past where its lens model folds back, is
	# distorted from (0, 0), as numpy's np.where does there
	for i in range(Xc.shape[0]):
		z = Xc[i, 2]
		nx = Xc[i, 0] / z
		ny = Xc[i, 1] / z
		good = (z > 1e-3) and (nx * nx + ny * ny < fold)
		x = nx if good else 0.0
		y = ny if good else 0.0
		r2 = x * x + y * y
		radial = 1 + r2 * (k1 + r2 * (k2 + r2 * k3))
		xd = x * radial + 2 * p1 * x * y + p2 * (r2 + 2 * x * x)
		yd = y * radial + p1 * (r2 + 2 * y * y) + 2 * p2 * x * y
		u = xd * f0 + c0
		v = yd * f1 + c1
		uv[i, 0] = u
		uv[i, 1] = v
		ok[i] = good and np.isfinite(u) and np.isfinite(v) and u >= 2 and u <= w - 3 and v >= 2 and v <= h - 3


def WarmUp():
	# Compiles (or loads from numba's cache) the loop for the types campy-cage passes it
	Xc = np.array([[0.0, 0.0, 1.0], [10.0, -5.0, 400.0]])
	uv, ok = np.empty((2, 2)), np.empty(2, np.bool_)
	Project(Xc, 380.0, 380.0, 239.5, 191.5, -0.15, 0.0, 0.0, 0.0, 0.0, 1.0, 384, 480, uv, ok)
