from setuptools import setup, find_packages

setup(
	name='campy',
	version='2.9.0',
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
					'PyQt5',
					# campy-live-view, the one window campy-acquire shows its cameras in (displayFrameRate): it
					# draws with OpenCV, in Qt's window (PyQt5, above). Headless: no GUI of its own, whose Qt
					# would clash with PyQt5's
					'opencv-python-headless',
					],
	extras_require={
		# The 3D step (campy/pose3d.py, which campy-live runs) in numba's compiled loops: the same numbers, faster;
		# without it, numpy
		"fast3d": ["numba"],
		# Live tracking, live ephys and the camera window: campy-live, campy-live-view, campy-live-flag, campy-watch
		# and campy-ephys are LUC3D-LIVE's (github.com/olinesn/LUC3D-LIVE), which runs on campy. Install it in
		# each environment that runs them (docs/install.md): campy-acquire's, for its camera window
		# (displayFrameRate), and campy-live's
		"live": ["luc3d-live @ git+https://github.com/olinesn/LUC3D-LIVE.git"],
		# RatCam (cameraMake "ratcam"): the host package of nir-eye-cam
		"ratcam": ["nireyecam @ git+https://github.com/olinesn/nir-eye-cam.git#subdirectory=host"],
	},
	entry_points={
		"console_scripts": [
			"campy-acquire = campy.campy:Main",
			"campy-config = campy.configtool:Main",
			"campy-encode-sweep = campy.sweep:Main",
			"campy-encode-quality = campy.quality:Main",
			"campy-align = campy.align:Main",
			"campy-calibrate = campy.calibrate:Main",
			"campy-cage = campy.cagegrid:Main",
			"campy-synctest = campy.synctest:Main",
			"campy-syncmatch = campy.syncmatch:Main",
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
		]
	}
)
