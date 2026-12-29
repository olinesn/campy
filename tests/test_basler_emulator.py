"""
campy's Basler module through the real pypylon, on pylon's own emulated camera (PYLON_CAMEMU), with failed buffers that
pylon makes itself (ForceFailedBuffer): the module as campy's camera process uses it, and a whole campy-acquire
recording. tests/test_basler_frames_lost.py tests the same against a stand-in for pypylon, which can't catch a call the
real one refuses, or a failed grab that looks otherwise than we think. The emulated camera skips no block IDs, and its
frame rate estimate leaves the exposure out: those cases are only in the other file.

Skipped where pypylon isn't installed. One of CI's jobs installs it and sets CAMPY_TEST_PYLON=1, which makes a missing
pypylon fail, not skip.
"""

import csv
import os
import re
import subprocess
import sys

import numpy as np
import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

try:
	import pypylon.pylon # noqa: F401 (is it there, and does it load?)
except ImportError:
	if os.environ.get("CAMPY_TEST_PYLON"):
		raise
	pytest.skip("pypylon isn't installed", allow_module_level=True)

# In each process of a run (campy's camera processes are spawned): after its 20th grab the camera makes 3 failed buffers
SITECUSTOMIZE = """\
import pypylon.pylon as pylon
retrieve, grabs = pylon.InstantCamera.RetrieveResult, [0]
def RetrieveResult(self, *args):
	grabs[0] += 1
	if grabs[0] == 21:
		self.GetNodeMap().GetNode("ForceFailedBufferCount").SetValue(3)
		self.GetNodeMap().GetNode("ForceFailedBuffer").Execute()
	return retrieve(self, *args)
pylon.InstantCamera.RetrieveResult = RetrieveResult
"""

# The camera module alone: every image campy would save, against the emulated camera's own picture, a ramp whose sum
# steps by one gray level per frame
MODULE = """\
import json, sys
import numpy as np
from campy.cameras import basler
system = basler.LoadSystem({})
[device] = basler.GetDeviceList(system)
params = basler.LoadDevice({"basler": {"system": system}}, {}, dict(cameraName="Camera0", cameraSettings=sys.argv[1],
	bufferSize=20, cameraTrigger="None", frameWidth=64, frameHeight=48, device=device))
camera, params = basler.OpenCamera(params)
assert basler.StartGrabbing(camera)
images, failed = [], []
while len(images) < 60:
	try:
		grab = basler.GrabFrame(camera, len(images))
	except basler.GrabFailed as e:
		failed.append(str(e))
		continue
	images.append((int(grab.GetBlockID()), int(basler.GetImageArray(grab)[0, 0])))
	basler.ReleaseFrame(grab)
basler.CloseCamera(params, camera)
print("RESULT " + json.dumps(dict(images=images, failed=failed, **{k: v for k, v in params.items() if k.startswith("basler")})))
"""

# Exposure and frame rate of the emulated camera: its nodes' names and their order in a .pfs file
PFS = "# {05D8C294-F295-4dfb-9D01-096BD04049F4}\n# GenApi persistence file (version 3.5.0)\nWidth\t64\nHeight\t48\n" \
	"PixelFormat\tMono8\nTestImageSelector\tTestimage2\nExposureTime\tEXPOSURE\nExposureTimeAbs\tEXPOSURE\n" \
	"AcquisitionFrameRateEnable\t1\nAcquisitionFrameRateAbs\t50\n"


@pytest.fixture
def run(tmp_path):
	(tmp_path / "site").mkdir()
	(tmp_path / "site" / "sitecustomize.py").write_text(SITECUSTOMIZE)
	env = dict(os.environ, PYLON_CAMEMU="1", PYTHONPATH=os.pathsep.join([str(tmp_path / "site"), REPO] +
		[p for p in (os.environ.get("PYTHONPATH"),) if p]),
		HOME=str(tmp_path), USERPROFILE=str(tmp_path))

	def run(code, *args, exposure=2000):
		settings = tmp_path / "emulated.pfs"
		settings.write_text(PFS.replace("EXPOSURE", str(exposure)))
		done = subprocess.run([sys.executable, "-c", code] + [str(a) for a in (args or (settings,))], env=env,
			cwd=str(tmp_path), capture_output=True, text=True, timeout=120)
		return done, settings
	return run


def test_pylons_own_failed_buffers_are_left_out(run):
	import json
	done, _ = run(MODULE)
	assert done.returncode == 0, done.stdout + done.stderr
	result = json.loads(done.stdout.split("RESULT ")[1])
	ids = [block for block, _ in result["images"]]
	assert ids == [i for i in range(63) if i not in (20, 21, 22)], done.stdout
	# Each picture is its block ID's: the ramp one gray level on, 256 levels
	first = result["images"][0][1]
	assert [gray for _, gray in result["images"]] == [(first + i) % 256 for i in ids]
	assert (result["baslerFramesIncomplete"], result["baslerFramesLost"]) == (3, 3)
	assert len(result["failed"]) == 3 and "The buffer was incompletely grabbed" in result["failed"][0]
	assert "a frame arrived incomplete (pylon error 0x" in done.stdout


# The tick frequency's way from the camera to each grab result, through pylon's own camera context. The emulated camera
# has no GevTimestampTickFrequency, and timestamps of 0: another whole number of its own stands in for the feature
CONTEXT = MODULE[:MODULE.index("images, failed")].replace("system = ", 'basler.TICK_FREQUENCY = "PayloadSize"\nsystem = ', 1) + """\
grab = basler.GrabFrame(camera, 0)
print("RESULT", params["timestampTickFrequency"], grab.GetCameraContext(), basler.GetTimeStamp(grab))
basler.ReleaseFrame(grab)
basler.CloseCamera(params, camera)
"""


def test_pylon_hands_the_tick_frequency_on_with_each_grab(run):
	done, _ = run(CONTEXT)
	assert done.returncode == 0, done.stdout + done.stderr
	assert "RESULT 3072 3072 0.0" in done.stdout, done.stdout # 64 x 48 bytes


ACQUIRE = "import sys; sys.argv = ['campy-acquire', sys.argv[1]]; from campy.campy import Main; Main()"


def config(tmp_path, settings, name="rec"):
	path = tmp_path / (name + ".yaml")
	path.write_text("\n".join(["numCams: 1", 'cameraMake: "basler"', 'cameraNames: ["Camera0"]', "cameraSelection: [0]",
		"cameraSettings: '{}'".format(settings), 'cameraTrigger: "None"', "frameRate: 50", "recTimeInSec: 2",
		"videoFolder: '{}'".format(tmp_path / name), 'pixelFormatInput: "gray"', "frameWidth: 64", "frameHeight: 48",
		"gpuID: -1", 'codec: "h264"', "sessionFolder: False",
		"liveFeed: False", "displayFrameRate: 0", ""]))
	return path


def test_a_whole_recording_of_the_emulated_camera(run, tmp_path):
	import imageio_ffmpeg
	settings = tmp_path / "emulated.pfs"
	done, _ = run(ACQUIRE, config(tmp_path, settings))
	out = done.stdout + done.stderr
	assert done.returncode == 0, out
	# The launch check opened the camera, and the camera process then opened it again
	assert re.search(r"camera +Camera0 \(0815-0000\): up to 50\.0 fps with campy's settings; frameRate 50 is close", out), out
	assert "Camera0: the camera's block ID skipped 3 frames: they were lost before reaching campy. 3 arrived incomplete" \
		in out, out
	with open(tmp_path / "rec" / "Camera0" / "metadata.csv", newline="") as f:
		meta = {row[0]: row[1] for row in csv.reader(f) if row}
	assert (meta["framesWritten"], meta["baslerFramesIncomplete"], meta["baslerFramesLost"]) == ("100", "3", "3")
	times = np.load(tmp_path / "rec" / "Camera0" / "frametimes.npy")
	frames, _ = imageio_ffmpeg.count_frames_and_secs(str(tmp_path / "rec" / "Camera0" / "0.mp4"))
	assert times[0].tolist() == list(range(1, 101)) and frames == 100


def test_a_long_exposure_stops_campy_before_it_records(run, tmp_path):
	settings = tmp_path / "emulated.pfs"
	done, _ = run(ACQUIRE, config(tmp_path, settings), exposure=30000)
	out = done.stdout + done.stderr
	assert done.returncode != 0 and "Stopped before recording: 1 check failed" in out, out
	assert "its exposure, 30000 us (ExposureTime in emulated.pfs), is longer than a frame at 50 fps (20000 us)" in out, out
	assert not os.path.exists(str(tmp_path / "rec" / "Camera0" / "0.mp4"))
