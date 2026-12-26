from setuptools import setup, find_packages

setup(
	name='campy',
	version='2.13.0',
	packages=find_packages(),
	python_requires='>=3.12',
	install_requires=[
					'imageio',
					'imageio-ffmpeg',
					'numpy',
					'pyserial',
					'pyyaml',
					'scipy',
					'psutil',
					'scikit-image',
					# Not 5.15.12 (22 December 2026): campy-aim crashed as it ran on Linux and Windows (a segfault, an access
					# violation; tests/test_aim.py in CI), with the same Qt and sip as 5.15.11, which works
					'PyQt5!=5.15.12',
					# campy-live-view, the one window campy-acquire shows its cameras in (displayFrameRate): it
					# draws with OpenCV, in Qt's window (PyQt5, above). Headless: no GUI of its own, whose Qt
					# would clash with PyQt5's
					'opencv-python-headless',
					# LUC3D-LIVE's contract (github.com/olinesn/LUC3D-LIVE, packages/feeds): the cameras' live feed,
					# the results ring, their health checks and the host clock, which campy.livefeed, campy.liveresults,
					# campy.livehealth, campy.clock and campy.strictjson are. campy needs nothing else of LUC3D-LIVE.
					# Not on PyPI: install it first (docs/install.md)
					'luc3d-live-feeds>=1.1', # 1.1: livefeed's RingReader.Region (campy-rules' light conditions)
					# FLIR cameras through open-source Aravis (flirBackend "aravis") and the Windows driver tool
					# (aravis-cameras-winusb). Pure Python: Aravis itself is loaded only when it is used
					'aravis-cameras @ git+https://github.com/olinesn/aravis-cameras@v0.1.4',
					],
	# Live tracking and live ephys (campy-live, campy-live-view, campy-live-flag, campy-watch, campy-ephys) are
	# LUC3D-LIVE's, installed in the environments that run them (docs/install.md)
	extras_require={
		# The 3D step (campy/pose3d.py, which campy-live runs) in numba's compiled loops: the same numbers, faster;
		# without it, numpy
		"fast3d": ["numba"],
		# RatCam (cameraMake "ratcam"): the host package of nir-eye-cam
		"ratcam": ["nireyecam @ git+https://github.com/olinesn/nir-eye-cam.git#subdirectory=host"],
	},
	entry_points={
		"console_scripts": [
			"campy-acquire = campy.campy:Main",
			"campy-config = campy.configtool:Main",
			"campy-encode-sweep = campy.sweep:Main",
			"campy-encode-quality = campy.quality:Main",
			"campy-encode-check = campy.encodecheck:Main",
			"campy-align = campy.align:Main",
			"campy-calibrate = campy.calibrate:Main",
			"campy-cage = campy.cagegrid:Main",
			"campy-synctest = campy.synctest:Main",
			"campy-syncmatch = campy.syncmatch:Main",
			"campy-labsync = campy.labsync:Main",
			"campy-flir-reset = campy.flirreset:Main",
			"campy-linux-setup = campy.linuxsetup:Main",
			"campy-live-export = campy.liveexport:Main",
			"campy-rules = campy.rules:Main",
			"campy-box = campy.box:Main",
			"campy-label-pack = campy.labelpack:Main",
			"campy-label-merge = campy.labelmerge:Main",
			"campy-session = campy.session:Main",
			"campy-model-eval = campy.modeleval:Main",
			"campy-model-fit = campy.modelfit:Main",
			"campy-notify = campy.notify:Main",
			"campy-infer = campy.infer:Main",
			"campy-train-check = campy.traincheck:Main",
			"campy-aim = campy.aim:Main",
		]
	}
)
