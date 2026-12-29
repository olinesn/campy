from setuptools import setup, find_packages

setup(
	name='campy',
	version='2.14.0',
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
					# FLIR cameras through open-source Aravis (flirBackend "aravis") and the Windows driver tool
					# (aravis-cameras-winusb). Pure Python: Aravis itself is loaded only when it is used
					'aravis-cameras @ git+https://github.com/olinesn/aravis-cameras@v0.1.4',
					],
	extras_require={
		# campy-live's 3D step (campy/pose3d.py) and campy-ephys's template matching
		# (campy/ephyssort.py) in numba's compiled loops: the same numbers, faster; without it, numpy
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
			"campy-match = campy.match:Main",
			"campy-calibrate = campy.calibrate:Main",
			"campy-cage = campy.cagegrid:Main",
			"campy-synctest = campy.synctest:Main",
			"campy-syncmatch = campy.syncmatch:Main",
			"campy-labsync = campy.labsync:Main",
			"campy-flir-reset = campy.flirreset:Main",
			"campy-linux-setup = campy.linuxsetup:Main",
			"campy-live = campy.live:Main",
			"campy-live-view = campy.liveview:Main",
			"campy-live-export = campy.liveexport:Main",
			"campy-rules = campy.rules:Main",
			"campy-box = campy.box:Main",
			"campy-live-flag = campy.liveflag:Main",
			"campy-label-pack = campy.labelpack:Main",
			"campy-label-merge = campy.labelmerge:Main",
			"campy-session = campy.session:Main",
			"campy-model-eval = campy.modeleval:Main",
			"campy-model-fit = campy.modelfit:Main",
			"campy-notify = campy.notify:Main",
			"campy-watch = campy.livewatch:Main",
			"campy-infer = campy.infer:Main",
			"campy-update = campy.update:Main",
			"campy-train-check = campy.traincheck:Main",
			"campy-aim = campy.aim:Main",
			"campy-ephys = campy.ephyslive:Main",
			"iobox-d = campy.iobox.daemon:Main",
		]
	}
)
