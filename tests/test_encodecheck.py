"""campy-encode-check (campy/encodecheck.py) and the launch check's colour-range line (preflight.CheckColorRange)."""

import os, json

import pytest

from campy import encodecheck, preflight, writer, configurator
from test_writer import cam


def check(tmp_path, color_range="full", **values):
	params = cam(**values)
	return encodecheck.CheckRange(params, color_range, str(tmp_path), encodecheck.FfmpegExe())


@pytest.mark.parametrize("codec", ["h264", "h265"])
@pytest.mark.parametrize("pix_fmt_in", ["gray", "rgb24", "bayer_rggb8"])
@pytest.mark.parametrize("color_range", ["full", "limited"])
def test_campys_cpu_encoders_pass(tmp_path, codec, pix_fmt_in, color_range):
	result = check(tmp_path, color_range, codec=codec, pixelFormatInput=pix_fmt_in)
	assert result["ok"], result["problems"]
	levels = result["levels"]
	# within the check's own tolerances (imageio-ffmpeg's Linux ffmpeg gave tints up to 1.7 levels in CI)
	assert levels["largest_error"] <= 1.5 and levels["tint"] <= encodecheck.TINT_TOLERANCE
	assert levels["black"] <= 1.5 and levels["white"] >= 253.5 # black as black, white as white
	assert result["tags"]["range"] == ("pc" if color_range == "full" else "tv")
	assert (result["colour"] is None) == (pix_fmt_in == "gray")


def test_levels_squeezed_in_a_video_tagged_full_range_fail(tmp_path, monkeypatch):
	# What ffmpeg before 7.1 did without campy's own conversion: the video tagged full range, its levels left in
	# 16-235 (newer ffmpeg converts to the tagged range itself, so the squeeze is made here)
	real = writer.EncoderArgs
	def squeezed(cam_params):
		enc = real(cam_params)
		params = enc["output_params"]
		vf = params.index("-vf") + 1
		params[vf] += ",lutyuv=y=16+val*219/255"
		return enc
	monkeypatch.setattr(writer, "EncoderArgs", squeezed)
	result = check(tmp_path)
	assert not result["ok"]
	assert any("squeezed into 16-235" in p for p in result["problems"]), result["problems"]
	assert result["levels"]["black"] > 10 and result["levels"]["white"] < 245


def test_a_green_tint_fails(tmp_path, monkeypatch):
	# What Quick Sync and VA-API did with ffmpeg before 8 in full range: chroma 0 instead of 128
	real = writer.EncoderArgs
	def green(cam_params):
		enc = real(cam_params)
		params = enc["output_params"]
		vf = params.index("-vf") + 1
		params[vf] += ",lutyuv=u=0:v=0"
		return enc
	monkeypatch.setattr(writer, "EncoderArgs", green)
	result = check(tmp_path)
	assert not result["ok"] and any("tinted" in p for p in result["problems"]), result["problems"]


def test_missing_tags_fail(tmp_path, monkeypatch):
	real = writer.EncoderArgs
	def untagged(cam_params):
		enc = real(cam_params)
		params = enc["output_params"]
		i = params.index("-colorspace")
		del params[i:i + 6]
		vf = params.index("-vf") + 1
		params[vf] = params[vf].replace("," + writer.COLOUR_FRAMES, "")
		return enc
	monkeypatch.setattr(writer, "EncoderArgs", untagged)
	result = check(tmp_path)
	assert not result["ok"] and any("is tagged" in p for p in result["problems"]), result["problems"]


def test_nvenc_given_rgb_has_no_full_range_to_check():
	# NVENC given RGB makes limited range whatever colorRange says; a Jetson is always full range
	nv = cam(gpuID=0, gpuMake="nvidia", pixelFormatOutput="rgb0")
	assert not encodecheck.RangeApplies(nv, "full") and encodecheck.RangeApplies(nv, "limited")
	assert encodecheck.RangeApplies(cam(gpuID=0, gpuMake="nvidia"), "full")
	jetson = cam(gpuID=0, gpuMake="jetson", codec="h265", frameWidth=1280, frameHeight=1024)
	assert encodecheck.RangeApplies(jetson, "full") and not encodecheck.RangeApplies(jetson, "limited")


def test_main_saves_a_table_the_launch_check_reads(tmp_path, capsys):
	out = tmp_path / "encodecheck.json"
	assert encodecheck.Main(["--encoder", "cpu", "--out", str(out)]) == 0
	said = capsys.readouterr().out
	assert "OK    libx264/fast (gray -> yuv420p), colorRange full" in said
	table = json.load(open(out))
	assert {(e["key"], e["colorRange"], e["ok"]) for e in table["entries"]} == \
		{("libx264/fast", "full", True), ("libx264/fast", "limited", True)}
	# Run again: the same encoder, range and ffmpeg replace their entries
	encodecheck.Main(["--encoder", "cpu", "--out", str(out), "--ranges", "full"])
	assert len(json.load(open(out))["entries"]) == 2


def test_a_table_from_another_computer_is_not_read(tmp_path):
	path = tmp_path / "encodecheck.json"
	path.write_text(json.dumps({"version": 1, "hostname": "elsewhere", "entries": []}))
	assert encodecheck.LoadTable(str(path)) is None


# ------------------------------------------------------------------ the launch check

def table_for(camera, ok=True, ffmpeg=None, problems=()):
	ffmpeg = ffmpeg or encodecheck.FfmpegExe()
	entry = encodecheck.Entry(camera, "full", {"ok": ok, "problems": list(problems)}, ffmpeg)
	return {"version": 1, "entries": [entry]}


def lines(cams, table):
	report = preflight.Report()
	preflight.CheckColorRange(cams, report, table, config="rig.yaml")
	return report.lines


def test_full_range_unchecked_warns_and_says_how():
	full = cam(colorRange="full")
	[(status, check, text)] = lines([full], None)
	assert (status, check) == (preflight.WARN, "range")
	assert "not checked on this computer" in text and "campy-encode-check --config rig.yaml" in text
	assert 'colorRange: "limited"' in text


def test_full_range_checked_is_ok_and_a_failed_check_fails():
	full = cam(colorRange="full")
	[(status, _, text)] = lines([full], table_for(full))
	assert status == preflight.OK and "every gray level came back" in text
	[(status, _, text)] = lines([full], table_for(full, ok=False, problems=["gray came back tinted"]))
	assert status == preflight.FAIL and "gray came back tinted" in text


def test_another_ffmpeg_needs_its_own_check(monkeypatch):
	full = cam(colorRange="full")
	table = table_for(full)
	table["entries"][0]["ffmpeg_version"] = "ffmpeg version 6.0"
	[(status, _, _)] = lines([full], table)
	assert status == preflight.WARN


def test_limited_range_needs_no_check():
	# campy's default: nothing to say, checked or not
	assert lines([cam(colorRange="limited"), cam(gpuID=0, gpuMake="intel")], None) == []
	# nor NVENC given RGB, whose video is limited range whatever colorRange says
	assert lines([cam(gpuID=0, gpuMake="nvidia", pixelFormatOutput="rgb0", colorRange="full")], None) == []


def test_cameras_with_one_encoder_share_a_line():
	a, b = cam(colorRange="full", cameraName="Camera0"), cam(colorRange="full", cameraName="Camera1")
	[(status, _, text)] = lines([a, b], None)
	assert "Camera0, Camera1" in text


def test_the_table_sits_beside_the_capacity_table(tmp_path):
	params = dict(configurator.DefaultParams(), capacityFile=str(tmp_path / "capacity.json"))
	assert encodecheck.TablePath(params) == str(tmp_path / "encodecheck.json")
	default = encodecheck.TablePath(configurator.DefaultParams())
	assert default == os.path.join(os.path.expanduser("~"), ".campy", "encodecheck.json")


# ------------------------------------------------------------------ the graphics driver

def test_another_graphics_driver_needs_its_own_check(monkeypatch):
	# A check made with another driver no longer counts: a driver update can change what the encoder writes
	full = cam(colorRange="full", gpuID=0, gpuMake="nvidia")
	monkeypatch.setattr(encodecheck, "CameraDriver", lambda camera: "NVIDIA 590.10")
	table = table_for(full)
	[(status, _, _)] = lines([full], table)
	assert status == preflight.OK
	monkeypatch.setattr(encodecheck, "CameraDriver", lambda camera: "NVIDIA 596.71")
	[(status, _, text)] = lines([full], table)
	assert status == preflight.WARN and "graphics driver (NVIDIA 596.71)" in text


def test_a_check_saved_before_drivers_were_recorded_is_run_again(tmp_path, monkeypatch):
	full = cam(colorRange="full")
	table = table_for(full)
	del table["entries"][0]["driver"] # as campy-encode-check wrote it before
	[(status, _, _)] = lines([full], table)
	assert status == preflight.WARN
	# and a new check replaces it in the table
	path = tmp_path / "encodecheck.json"
	encodecheck.SaveEntries(str(path), table["entries"])
	saved = encodecheck.SaveEntries(str(path), table_for(full)["entries"])
	assert len(saved["entries"]) == 1 and "driver" in saved["entries"][0]


@pytest.fixture
def driver(monkeypatch):
	encodecheck.DriverVersion.cache_clear()
	yield lambda outputs: monkeypatch.setattr(encodecheck, "Run", lambda cmd, timeout=15: outputs.get(cmd[0], ""))
	encodecheck.DriverVersion.cache_clear()


def test_driver_on_windows(driver):
	driver({"powershell": "Intel(R) Graphics | 32.0.101.8991\r\nNVIDIA RTX A2000 12GB | 32.0.15.9671\r\n"})
	assert encodecheck.DriverVersion("intel", True, "win32") == "Intel(R) Graphics 32.0.101.8991"
	assert encodecheck.DriverVersion("nvidia", True, "win32") == "NVIDIA RTX A2000 12GB 32.0.15.9671"
	assert encodecheck.DriverVersion("amd", True, "win32") is None # no AMD GPU listed


def test_driver_on_linux(driver):
	driver({"nvidia-smi": "580.95.05\n",
		"dpkg-query": "ii  mesa-va-drivers 25.0.7-0ubuntu0.24.04.2\nun  intel-media-va-driver <none>\n"
			"ii  mesa-va-drivers 25.0.7-0ubuntu0.24.04.2\n"}) # once per architecture, as on the GMKtec EVO-X2
	assert encodecheck.DriverVersion("nvidia", True, "linux") == "NVIDIA 580.95.05"
	vaapi = encodecheck.DriverVersion("vaapi", True, "linux")
	assert vaapi.startswith("kernel ") and vaapi.endswith("; mesa-va-drivers 25.0.7-0ubuntu0.24.04.2")
	# the CPU's encoders have no driver
	assert encodecheck.DriverVersion("nvidia", False, "linux") is None
	assert encodecheck.CameraDriver(cam()) is None
