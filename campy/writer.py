"""
Video writer: one ffmpeg process per camera, fed raw frames through a pipe.

EncoderArgs() turns a camera's parameters into ffmpeg encoder settings, and
OpenWriter() starts ffmpeg with them. campy-encode-sweep (campy/sweep.py)
calls EncoderArgs() too, so the capacity it measures is for the same ffmpeg
command a recording runs.
"""
from imageio_ffmpeg import write_frames
import os, re, sys, time, shutil, logging, tempfile, weakref, fractions, functools, threading, subprocess, collections
from campy import newfiles, status, segments, startup
from campy.cameras import unicam
from campy.utils.utils import QueueKeyboardInterrupt, Say, ErrorText, ExitCodeText


def EncoderArgs(cam_params):
	"""
	ffmpeg encoder settings for one camera, as a dict:
	  codec, pix_fmt_out, input_params, output_params, macro_block_size
	  key: short name of the encoder configuration ("libx264/fast",
	       "h264_vaapi", ...). The capacity table is indexed by it.
	  device: "cpu" or "gpu"
	  env: environment variables ffmpeg needs (OpenWriter sets them)
	"""
	# Load encoding parameters from cam_params
	pix_fmt_out = cam_params["pixelFormatOutput"]
	codec = str(cam_params["codec"])
	# quality is a CRF for libx264/libx265 (adapts to the picture), a constant
	# quantizer for NVENC, VA-API and AMF (spends bits on sensor noise too) and
	# -q for QSV, so one number gives very different files on different
	# encoders. For AV1 it is the quantizer index, 0-255, on every GPU path.
	# campy-encode-quality measures what each setting costs.
	quality = str(cam_params["quality"])
	preset = str(cam_params["preset"])
	gpuID = str(cam_params["gpuID"])

	# NVIDIA Jetson: GStreamer encodes, ffmpeg only puts the stream in the file
	if cam_params["gpuID"] != -1 and cam_params["gpuMake"] == "jetson":
		return JetsonEncoderArgs(cam_params)

	# Load defaults
	input_params = ["-an"] # "-an" no audio
	macro_block_size = 16 # imageio-ffmpeg pads frames up to a multiple of this
	gpu_params = []
	key_preset = None
	env = {}

	# CPU compression
	if cam_params["gpuID"] == -1:
		device = "cpu"
		if preset == "None":
			preset = "fast"
		key_preset = preset
		gpu_params = [
			"-preset", preset,
			"-tune", "fastdecode",
			"-crf", quality,
			"-bufsize", "20M",
			"-maxrate", "10M",
			"-bf:v", "4",
			]
		if pix_fmt_out == "rgb0" or pix_fmt_out == "bgr0":
			pix_fmt_out = "yuv420p"
		if cam_params["codec"] == "h264":
			codec = "libx264"
		elif cam_params["codec"] == "h265":
			codec = "libx265"
			# Closed GOP: every keyframe an IDR, like libx264's and the GPU
			# encoders'. libx265's default open GOP makes every keyframe after
			# the first a CRA frame, whose leading B-frames (shown before the
			# keyframe, decoded after it) predict from the frames before it.
			# Apple's decoder then fails ("Cannot Decode" in QuickTime), and a
			# reader that seeks to one of those B-frames starts at the keyframe
			# and gives the keyframe instead: imageio, PyAV, MATLAB and Chrome,
			# asked for frame 39, gave 40. Files are about 1% larger with
			# keyframeInterval 0.5.
			gpu_params += ["-x265-params", "open-gop=0"]

	# GPU compression
	else:
		device = "gpu"
		# Nvidia GPU (NVENC) encoder optimized parameters
		if cam_params["gpuMake"] == "nvidia":
			if preset == "None":
				preset = "fast"
			key_preset = preset
			gpu_params = [
				"-preset", preset, # "fast", or p1 (fastest) to p7 from ffmpeg 4.4; ffmpeg 9 dropped "llhp" and "llhq"
				"-qp", quality,
				"-bf:v", "0",
				"-gpu", gpuID,
				]
			if cam_params["codec"] == "h264":
				codec = "h264_nvenc"
			elif cam_params["codec"] == "h265":
				codec = "hevc_nvenc"
			elif cam_params["codec"] == "av1":
				codec = "av1_nvenc" # Ada (RTX 40) and newer; -qp is then AV1's quantizer index

		# AMD GPU (AMF/VCE) encoder optimized parameters. On Linux, AMF needs
		# AMD's proprietary runtime; "vaapi" below uses the open Mesa driver.
		# AMF has no option that picks a GPU, so gpuID only says "a GPU, not the
		# CPU": ffmpeg's AMF encoder opens the system's default adapter. (campy
		# passed -hwaccel_device here, which ffmpeg takes only before an input,
		# for decoding: it refused the whole command, "Option hwaccel_device ...
		# cannot be applied to output url", and no AMF camera could start.)
		elif cam_params["gpuMake"] == "amd":
			# Preset not supported by AMF
			gpu_params = [
				"-usage", "lowlatency",
				"-rc", "cqp", # constant quantization parameter
				"-qp_i", quality,
				"-qp_p", quality,
				"-qp_b", quality,
				"-bf:v", "0",]
			if pix_fmt_out == "rgb0" or pix_fmt_out == "bgr0":
				pix_fmt_out = "yuv420p"
			if cam_params["codec"] == "h264":
				codec = "h264_amf"
			elif cam_params["codec"] == "h265":
				codec = "hevc_amf"

		# Intel iGPU encoder (Quick Sync) optimized parameters
		elif cam_params["gpuMake"] == "intel":
			if preset == "None":
				preset = "faster"
			key_preset = preset
			# QSV's constant quantizer: quality + 1 for H.264 and H.265, as campy
			# always passed it; AV1's quantizer index (0-255) as it is, as on
			# NVENC and VA-API.
			gpu_params = [
					"-bf:v", "0",
					"-preset", preset,
					"-q", quality if cam_params["codec"] == "av1" else str(int(quality)+1),]
			# Quick Sync encodes 8-bit video from NV12 only: 4:2:0 like yuv420p,
			# with the two chroma planes interleaved. Asked for yuv420p, ffmpeg
			# switches to NV12 by itself and warns "Incompatible pixel format".
			if pix_fmt_out in ("rgb0", "bgr0", "yuv420p"):
				pix_fmt_out = "nv12"
			if cam_params["codec"] == "h264":
				codec = "h264_qsv"
			elif cam_params["codec"] == "h265":
				codec = "hevc_qsv"
			elif cam_params["codec"] == "av1":
				codec = "av1_qsv" # Arc GPUs and Core Ultra iGPUs

		# Linux VA-API: AMD GPUs through Mesa, Intel through its media driver.
		# The encoder takes NV12 surfaces, so ffmpeg converts each frame to NV12
		# on the CPU and uploads it to vaapiDevice. Frames are not padded: the
		# encoder handles sizes that are not a multiple of 16 itself.
		elif cam_params["gpuMake"] == "vaapi":
			input_params += [
				"-init_hw_device", "vaapi=va:{}".format(cam_params["vaapiDevice"]),
				"-filter_hw_device", "va",
				]
			# Constant quantization parameter. AV1 takes its quantizer index
			# (0-255, against H.264's and H.265's QP of 0-51) from -global_quality:
			# its VA-API encoder ignores -qp.
			quantizer = ["-global_quality" if cam_params["codec"] == "av1" else "-qp", quality]
			gpu_params = ["-vf", "format=nv12,hwupload", "-rc_mode", "CQP"] + quantizer + ["-bf", "0"]
			pix_fmt_out = "vaapi" # the encoder's input is the uploaded surface
			macro_block_size = 1
			# Mesa's AMD driver keeps video surfaces tiled, so every uploaded frame
			# is copied into place by a shader on the GPU's compute engine. On a
			# Ryzen AI Max (Strix Halo) that engine misses interrupts ("amdgpu:
			# Fence fallback timer expired on ring comp_..." in the kernel log), and
			# each miss stalls one camera's encoder for half a second: 20-70 times
			# an hour with 8 cameras. Linear surfaces take the frame straight from
			# the CPU, so the compute engine does nothing and the video is the same.
			# Intel's driver ignores AMD_DEBUG.
			if cam_params.get("vaapiLinearSurfaces", True):
				env["AMD_DEBUG"] = "novideotiling"
			if cam_params["codec"] == "h264":
				codec = "h264_vaapi"
			elif cam_params["codec"] == "h265":
				codec = "hevc_vaapi"
			elif cam_params["codec"] == "av1":
				codec = "av1_vaapi"

	# Keyframe (I-frame) interval in seconds, for any encoder. "None" keeps the
	# encoder's default (NVENC: a keyframe every 250 frames, ~4 s at 60 fps).
	# Every decoded frame depends on the frames back to its keyframe, so shorter
	# intervals make seeking and sparse frame sampling much cheaper (0.5 s: what
	# LUCID's image ID-switch check needs to decode only keyframes) at the cost of
	# larger files (~+50% for HEVC at a fixed QP).
	# imageio-ffmpeg rescales a frame whose sides are not multiples of
	# macro_block_size, which would stretch a RatCam's 160x120 to 160x128.
	# Even sides are all 4:2:0 needs, and every RatCam size is even.
	if cam_params.get("cameraMake") == "ratcam" and macro_block_size > 1:
		macro_block_size = 2

	keyframe_interval = str(cam_params.get("keyframeInterval", "None"))
	if keyframe_interval != "None":
		gop = max(1, int(round(float(cam_params["frameRate"]) * float(keyframe_interval))))
		gpu_params.extend(["-g", str(gop)])

	# Temporal denoising before encoding (denoise). "atadenoise" averages each
	# pixel with the same pixel in the 2 frames before and the 2 after (s=5),
	# but only while they differ from it by at most 4 gray levels (of 255,
	# ffmpeg's default thresholds), so no pixel moves by more than 4 and a
	# moving mouse's edges, which change by tens of levels, are left alone.
	# Measured (docs/encoding.md, "Denoising before encoding"): AV1 on Quick
	# Sync at quality 88 wrote 20-28% smaller files of mice, with no
	# measurable change in 2D keypoints or 3D. It runs on the CPU, first in
	# the chain, on the frames as the camera sent them (gray), before the
	# conversion to the encoder's format (ffmpeg's own, for -pix_fmt, or
	# VA-API's format=nv12,hwupload). -filter_threads 1: ffmpeg otherwise
	# starts one filter thread per CPU core for each camera, which cost ~1.5
	# more cores for 8 cameras at 60 fps; on one thread, about the CPU of no
	# filter. It is a global option: anywhere on the command line does.
	denoise = DenoiseFilters(cam_params)
	if denoise:
		input_params += ["-filter_threads", "1"]

	# Color range (colorRange). "limited" is video's usual range, 16-235, and
	# what campy wrote by default before 2.9.1: ffmpeg rescales every pixel of
	# a camera's 0-255 frame into it. "full", the default since 2.9.1
	# (campy/defaults.py), keeps 0-255: a mono frame goes into the video
	# as it is, with all 256 of its gray levels, ffmpeg does less work (Quick
	# Sync H.265 at 1280x1024: 1.7 ms of CPU a frame instead of 3.3), and the
	# video is marked full range, so readers decode the camera's own levels
	# back. The same quality number then spends ~20% more bits, on the extra
	# levels: for the same file size, raise it by about 2. Only where ffmpeg
	# makes the YUV frames: NVENC given RGB (pixelFormatOutput "rgb0") converts
	# them itself, to limited range.
	pre = BayerToRgb(cam_params, pix_fmt_out) + denoise
	full = FullRange(cam_params) and pix_fmt_out not in RGB_FORMATS
	if full:
		# ffmpeg before 8 converts gray frames to full-range NV12, what Quick
		# Sync and VA-API take, with both chroma planes 0 instead of 128: the
		# gray levels are right, but a reader that shows the video in colour
		# shows it green (MATLAB, QuickTime, Chrome: black as 28, white as
		# 109). Its full-range yuv420p is right, so the frames go through that,
		# then to NV12 with the range given on both sides (6.1 squeezes it back
		# to limited range otherwise). That costs 0.2-0.5 ms of CPU a 1280x1024
		# frame, so only where it is needed: 6.1, 7.0 and 7.1 do this; 8.0 and
		# 8.1 do not, and RGB and Bayer frames get their chroma right.
		to_nv12 = []
		if (pix_fmt_out in ("nv12", "vaapi") and cam_params.get("pixelFormatInput") == "gray"
				and (FfmpegVersion() or (0,)) < (8,)):
			to_nv12 = ["format=yuv420p", "scale=in_range=full:out_range=full"]
		if pix_fmt_out == "vaapi":
			vf = gpu_params.index("-vf") + 1
			gpu_params[vf] = ",".join(pre + ["scale=out_range=full"] + to_nv12 + [COLOUR_FRAMES, gpu_params[vf]])
		else:
			# imageio-ffmpeg pads a frame to macro_block_size with a -vf of its
			# own, which this one would replace (ffmpeg keeps the last -vf), so
			# the padding is done here instead
			size = PaddedSize(cam_params, macro_block_size)
			scale = "scale=out_range=full" if size is None else "scale={}:{}:out_range=full".format(*size)
			gpu_params.extend(["-vf", ",".join(pre + [scale] + to_nv12 + [COLOUR_FRAMES])])
			macro_block_size = 1
	elif "-vf" in gpu_params:
		# VA-API's format=nv12,hwupload: one chain (ffmpeg keeps only the last -vf)
		vf = gpu_params.index("-vf") + 1
		gpu_params[vf] = ",".join(pre + [COLOUR_FRAMES, gpu_params[vf]])
	else:
		# Not for NVENC given RGB (pixelFormatOutput "rgb0"): it tags its video
		# BT.601 and limited range itself, and with the frames labelled, ffmpeg
		# 8.1.2 gave it the RGB frames' own colour space and range instead, so
		# the video said RGB, full range (measured on the Precision 7875). Its
		# stream gets the primaries and transfer afterwards (NvencRgbFilter).
		frames = [] if pix_fmt_out in RGB_FORMATS else [COLOUR_FRAMES]
		if pix_fmt_out in RGB_FORMATS and codec.endswith("_nvenc"):
			gpu_params.extend(["-bsf:v", NvencRgbFilter(codec)])
		if pre or frames:
			# imageio-ffmpeg's padding -vf would be replaced by this one, as above
			size = PaddedSize(cam_params, macro_block_size)
			gpu_params.extend(["-vf", ",".join(pre + ([] if size is None else ["scale={}:{}".format(*size)])
				+ frames)])
			macro_block_size = 1

	# The video's colour tags (ColourTags), on every path: its range, and the
	# matrix it was made with. Without them each reader guesses, and a guess
	# of the wrong matrix shifts every colour of a colour camera's video
	# (Chrome on Linux decodes BT.709 on the GPU as BT.601). Every path's
	# filter chain above ends with COLOUR_FRAMES, which tags the frames too,
	# except NVENC's given RGB.
	gpu_params.extend(ColourTags(full))

	# Fragmented MP4 (fragmentedVideo, on by default), for .mp4 and .mov. A
	# plain MP4 keeps its index (the moov atom) in memory and writes it when
	# ffmpeg closes the file: if ffmpeg stops first (a power cut, an OS crash,
	# ffmpeg killed), none of the video can be read, however long it ran. A
	# fragmented MP4 indexes each fragment as it writes it, and stays readable
	# up to the last one. ffmpeg kill -9'd 4-20 s into a 1280x1024, 80 fps
	# recording (libx264, preset fast): the plain MP4 had no readable frame;
	# the fragmented one lost its last 0.7-1.5 s (0.9 s with keyframeInterval
	# 0.5), 0.7 s of which was still inside the encoder (55 frames).
	# - frag_keyframe starts a fragment at each keyframe, so with keyframeInterval
	#   up to 1 s every fragment starts with one, as fragmented MP4s usually do;
	#   -frag_duration starts one at least every second when keyframes are
	#   further apart (keyframeInterval "None": libx264 and NVENC every 250
	#   frames, 3 s at 80 fps). Such a fragment can end on a frame that the
	#   CPU path's libx264 encoded ahead of the B-frames shown before it, so a
	#   video cut off there lacks those: its last 5 frames read back need not
	#   be the last 5 sent (11 of 20 cuts at 10 fps). GPU paths have no B-frames.
	# - empty_moov writes the header before the first fragment, and delay_moov
	#   holds it until that fragment is cut, so that it gets an edit list for
	#   the B-frames' reordering delay, as a plain MP4's header does. Without
	#   one, the CPU path's video (-bf 4) starts 2 frames late, and ffmpeg -ss
	#   gave the keyframe for each of the 2 frames before every keyframe (122
	#   of 2401 frames with keyframeInterval 0.5)
	# - default_base_moof: offsets within a fragment count from the fragment
	# - -flush_packets 1: ffmpeg otherwise writes 256 KB at a time, so a
	#   fragment reached the disk only once later ones had filled the buffer:
	#   29 s of a simulated 160x120 RatCam's video
	# The header then has no frame count (ffprobe's nb_frames is N/A): readers
	# count the frames, or take them from the duration, which is exact. The
	# file is 0.2-0.6 KB a second larger (1-2 MB per camera-hour; 140 bytes
	# more for each keyframe the encoder adds itself, at a scene cut). Other
	# containers are left as they are.
	muxer_params = MuxerParams(cam_params, codec == "libx265" or codec.startswith("hevc"))

	return {
		"codec": codec,
		"pix_fmt_out": pix_fmt_out,
		"input_params": input_params,
		"output_params": muxer_params + gpu_params,
		"macro_block_size": macro_block_size,
		"key": codec if key_preset is None else "{}/{}".format(codec, key_preset),
		"device": device,
		"env": env,
		}


RGB_FORMATS = ("rgb0", "bgr0", "rgb24", "bgr24", "rgba", "bgra")

# Colour tags. Every encoder path makes YUV from a colour camera's RGB with
# the BT.601 matrix: ffmpeg's own conversion (libx264, libx265, AMF, Quick
# Sync, VA-API, and NVENC given yuv420p) and NVENC given RGB, which also
# marks its video BT.601 itself (bt470bg, the same matrix). Measured with
# tools/colour_matrix_check.py (docs/encoding.md, "Colour tags"). The tags
# say so, so that every reader decodes with the matrix the video was made
# with; untagged, readers guess, and Chrome on Linux decodes BT.709 video on
# the GPU as BT.601 anyway (limited range, every version). No pixel changes:
# the tags say what the conversion already did.
# Primaries and transfer are sRGB's (BT.709's primaries, the sRGB curve),
# what a camera's RGB is, and what Chrome (so LUC3D) then draws as it is.
# Measured in Chrome 157 and 158 on the EVO-X2, hardware and software
# decode alike: with the transfer tagged BT.709 (or SMPTE 170M), Chrome
# drew every gray 7.4 levels brighter, mono video too; with either left
# unknown, it ignored the matrix and decoded colour as BT.709 in software.
# Tagged as here, gray came back exactly and colour as ffmpeg decodes it.
COLOUR_MATRIX = "smpte170m"
COLOUR_TRANSFER = "iec61966-2-1" # sRGB
COLOUR_TAGS = ["-colorspace", COLOUR_MATRIX, "-color_primaries", "bt709", "-color_trc", COLOUR_TRANSFER]
# ffmpeg 7.1 and 8.1.2 give the encoder the frames' primaries and transfer,
# not -color_primaries' and -color_trc's: the video came out with neither,
# and an MP4 then had no colr box at all. So the frames are tagged too, at
# the end of each path's filter chain. This only labels them: no pixel
# changes, and the matrix and range stay -colorspace's and -color_range's,
# which ffmpeg converts with. The chain is also why every path pads frames
# itself (PaddedSize), as imageio-ffmpeg's own -vf would be replaced.
COLOUR_FRAMES = "setparams=color_primaries=bt709:color_trc=" + COLOUR_TRANSFER
# The same as numbers in an H.264 or H.265 stream (Jetson: h264_metadata,
# hevc_metadata): primaries 1 (BT.709), transfer 13 (sRGB), matrix 6 (SMPTE 170M)
COLOUR_VUI = "colour_primaries=1:transfer_characteristics=13:matrix_coefficients=6"


def NvencRgbFilter(codec):
	"""
	The bitstream filter that gives NVENC's video from RGB frames its
	primaries and transfer (COLOUR_VUI's): NVENC writes its own matrix
	(bt470bg, BT.601) and range (limited) but neither of those, whatever
	-color_primaries and -color_trc say, and Chrome ignores a matrix whose
	primaries or transfer are unknown. The frames themselves can't be
	labelled on this path (see EncoderArgs).
	"""
	if codec.startswith("av1"):
		return "av1_metadata=color_primaries=1:transfer_characteristics=13"
	return "{}_metadata=colour_primaries=1:transfer_characteristics=13".format("hevc" if codec.startswith("hevc") else "h264")


def ColourTags(full):
	"""ffmpeg's output options that tag a video's colour: its range (full: 0-255, "pc"; else 16-235, "tv") and matrix"""
	return ["-color_range", "pc" if full else "tv"] + COLOUR_TAGS


def BayerToRgb(cam_params, pix_fmt_out):
	"""
	The filter that makes a Bayer camera's frames RGB before ffmpeg makes them
	YUV. ffmpeg's direct Bayer-to-YUV conversion (6.1, 7.0, 7.1, 8.1 and 9.0
	checked) gets the colours wrong: saturated red came back as 203 of 255, blue with
	62 of green, 16 levels off on average and 65 at most (tools/
	colour_matrix_check.py --inputs bayer_rggb8). Through RGB they come back
	within a level. NVENC given RGB (pixelFormatOutput "rgb0") needs nothing.
	"""
	if str(cam_params.get("pixelFormatInput", "")).startswith("bayer_") and pix_fmt_out not in RGB_FORMATS:
		return ["format=rgb24"]
	return []


def TaggedRange(output_params):
	"""The range an encoder's output options tag the video with: "pc" (full), "tv" (limited), or None"""
	if "-color_range" in output_params:
		return output_params[output_params.index("-color_range") + 1]
	return None


def MuxerParams(cam_params, h265):
	# ffmpeg's options for the file itself: fragments (fragmentedVideo, see
	# EncoderArgs), and hvc1 for H.265 (h265)
	params = []
	if Fragmented(cam_params):
		params = [
			"-movflags", "+frag_keyframe+empty_moov+delay_moov+default_base_moof",
			"-frag_duration", "1000000", # microseconds
			"-flush_packets", "1",
			]
	# H.265 in an MP4 or MOV is tagged hvc1 rather than ffmpeg's hev1, which
	# Apple's decoder refuses: MATLAB R2023b's VideoReader on a Mac, QuickTime
	# and Safari would not open any hev1 video ("Cannot Decode"); Chrome opens
	# either. hvc1 keeps the parameter sets (VPS, SPS, PPS) in the file's
	# header, where ffmpeg puts them for every encoder. Quick Sync, VA-API and
	# the Jetson's encoder also repeat them before each keyframe: their video
	# decodes to the same frames either way. (.m4v takes no H.265.)
	if h265 and Extension(cam_params) in (".mp4", ".mov"):
		params += ["-tag:v", "hvc1"]
	return params


# ------------------------------------------------------------------ NVIDIA Jetson
#
# gpuMake "jetson": the hardware video encoder of an NVIDIA Jetson (measured
# on a Jetson AGX Orin 64GB, JetPack 7.2.1). ffmpeg cannot reach it: stock
# ffmpeg has no driver for it, and NVIDIA's own ffmpeg 8.0.1 (hevc_nvenc) is
# for the Jetson Thor ("OpenEncodeSessionEx failed: unsupported device" on
# the Orin). GStreamer can, so each camera's video is two processes:
#
#   campy --gray frames--> gst-launch-1.0 fdsrc ! rawvideoparse format=gray8
#     ! nvvidconv ! video/x-raw(memory:NVMM),format=I420 ! nvv4l2h265enc ...
#     ! h265parse ! fdsink --H.265--> ffmpeg -f hevc -i pipe:0 -c copy
#     -bsf:v hevc_metadata=video_full_range_flag=1 (campy's MP4 options) video.mp4
#
# - The frames go in as the camera sent them, gray (Mono8), one write each,
#   as to ffmpeg on the other paths. The Jetson's converter (nvvidconv, on
#   its VIC engine, not the CPU) makes them I420 in the encoder's memory: the
#   gray levels as the Y plane, unchanged (all 256 come back), both colour
#   planes 128. Not NV12: on JetPack 7.2.1 nvvidconv refuses GRAY8 to NV12
#   ("Transform not supported"), and I420 to NV12 clips the levels to
#   16-235. GStreamer's videoconvert would do it on the CPU, at 85% of a core
#   per camera.
# - Constant quantizer: quality is the QP of every frame, as on NVENC and
#   VA-API. The encoder's own constant-QP switch (ratecontrol-enable=0 with
#   quant-i-frames, quant-p-frames) is ignored on JetPack 7.2.1: every QP
#   gave the same file, at the default 4 Mbit/s. So rate control stays on,
#   variable bitrate, with a ceiling (JETSON_MAX_BITRATE), and the QP range
#   (qp-range) is that one QP: the files were then the same size whatever
#   the ceiling, from 200 Mbit/s to 4 Gbit/s, and 0.7-200 Mbit/s from QP 28
#   to QP 10. peak-bitrate is left at its default: set to the ceiling too,
#   the encoder held every file at the ceiling, whatever the QP.
# - Full range: the video holds the camera's own gray levels, 0-255, but the
#   encoder marks it limited range (its extended-colorformat property did not
#   change that), so a reader would stretch it: 31.7 dB against what was
#   sent instead of 41.8. ffmpeg marks it full range as it writes the file
#   (h264_metadata, hevc_metadata), without touching the frames. This path
#   is always full range, whatever colorRange says.
# - No B-frames (the Orin's encoder makes none), and the parameter sets
#   before every keyframe (insert-sps-pps), as on the other GPU paths.
# - Capacity (Jetson AGX Orin, MAXN power mode, 1280x1024 at 60 fps, with
#   campy-encode-sweep's noisy frames): H.264 at quality 21 keeps up with 8
#   cameras with 25% to spare; H.265 at 21 with 7 (8 reach 72 fps each), at
#   25 with 8. The encoder's speed falls as the bitrate rises. At most 8 at
#   once (JETSON_MAX_ENCODERS).
# Only H.264 and H.265: the Orin's AV1 encoder (nvv4l2av1enc) ignores the QP
# range (every QP gave the same file). Only gray frames: nvvidconv refuses
# RGB on the VIC ("use GPU instead"), and the GPU runs the live tracking.

# codec: (GStreamer encoder, its parser, ffmpeg's demuxer for the stream,
# ffmpeg's metadata filter). H.264 stays in nvv4l2h264enc's own profile,
# Baseline: High (profile=4) made files 11% smaller at QP 21, but 8 cameras
# then reached 53 fps each instead of 87.
JETSON_CODECS = {
	"h264": ("nvv4l2h264enc", "h264parse", "h264", "h264_metadata"),
	"h265": ("nvv4l2h265enc", "h265parse", "hevc", "hevc_metadata"),
	}
# preset: the encoder's preset-level (UltraFastPreset, its default, ... SlowPreset)
JETSON_PRESETS = {"ultrafast": 1, "fast": 2, "medium": 3, "slow": 4}
# The variable rate's ceiling, bits a second (4 Gbit/s, about the most the
# property takes): the QP alone sets the size
JETSON_MAX_BITRATE = 4000000000
# Most cameras the Jetson AGX Orin encodes at once: its video converter and
# encoder have memory for 8. With 9 or more open, the kernel logs "all memory
# contexts are busy", the encoders take turns (9 cameras reached 35 fps
# each, against 72 for 8), and gst-launch-1.0 sometimes crashes (SIGSEGV).
JETSON_MAX_ENCODERS = 8
# The command that runs a GStreamer pipeline; tests put a stand-in here
GST_LAUNCH = ["gst-launch-1.0"]


def JetsonError(text):
	return ValueError("gpuMake \"jetson\": {}".format(text))


def JetsonEncoderArgs(cam_params):
	"""
	EncoderArgs for gpuMake "jetson" (see above). input_params and
	output_params are the muxing ffmpeg's; and, of this path only:
	  gst: gst-launch-1.0's arguments, up to the sink (GstPipeline adds it)
	  mux_input: what ffmpeg is told of the stream it reads
	"""
	codec = str(cam_params["codec"])
	if codec not in JETSON_CODECS:
		raise JetsonError("codec is \"h264\" or \"h265\", not \"{}\" (the Orin's AV1 encoder ignores the "
			"quality setting).".format(codec))
	pix_fmt_in = str(cam_params["pixelFormatInput"])
	if pix_fmt_in != "gray":
		raise JetsonError("takes gray frames only (pixelFormatInput \"gray\"; a colour FLIR camera can send "
			"Mono8 too), not \"{}\".".format(pix_fmt_in))
	if DenoiseFilters(cam_params):
		raise JetsonError("denoise \"{}\" is an ffmpeg filter, and here GStreamer encodes the frames, not "
			"ffmpeg: set denoise \"None\".".format(cam_params["denoise"]))
	width, height = int(cam_params["frameWidth"]), int(cam_params["frameHeight"])
	if width % 2 or height % 2:
		raise JetsonError("frames {}x{}: both sides must be even (4:2:0 video).".format(width, height))
	quality = int(cam_params["quality"])
	if not 0 <= quality <= 51:
		raise JetsonError("quality is the QP, 0-51, not {}.".format(quality))
	preset = str(cam_params["preset"])
	if preset == "None":
		preset = "ultrafast"
	if preset not in JETSON_PRESETS:
		raise JetsonError("preset is one of {}, not \"{}\".".format(", ".join(JETSON_PRESETS), preset))

	element, parser, demuxer, metadata = JETSON_CODECS[codec]
	fps = fractions.Fraction(float(cam_params["frameRate"])).limit_denominator()
	properties = [
		"control-rate=variable_bitrate",
		"bitrate={}".format(JETSON_MAX_BITRATE),
		"qp-range={0},{0}:{0},{0}:{0},{0}".format(quality), # P, I and B frames: min,max each
		"preset-level={}".format(JETSON_PRESETS[preset]),
		"insert-sps-pps=1",
		]
	# keyframeInterval, as on the other paths ("None": the encoder's own, an
	# I-frame every 30 frames and an IDR frame every 256)
	keyframe_interval = str(cam_params.get("keyframeInterval", "None"))
	if keyframe_interval != "None":
		gop = max(1, int(round(float(cam_params["frameRate"]) * float(keyframe_interval))))
		properties += ["iframeinterval={}".format(gop), "idrinterval={}".format(gop)]

	gst = ["-q", "-e",
		# blocksize: one frame per buffer; plane-strides: rows of exactly
		# width bytes (GStreamer would round a gray row up to 4 bytes)
		"fdsrc", "fd=0", "blocksize={}".format(width * height), "!",
		"rawvideoparse", "format=gray8", "width={}".format(width), "height={}".format(height),
		"framerate={}/{}".format(fps.numerator, fps.denominator), "plane-strides=<{}>".format(width), "!",
		"nvvidconv", "!", "video/x-raw(memory:NVMM),format=I420", "!",
		element] + properties + ["!", parser, "!"]
	# The stream's own colour fields, which the encoder leaves at limited
	# range and no matrix, set as ffmpeg copies it (its frames untouched), and
	# the file's (the MP4's colr box) from the same tags as the other paths
	output_params = ["-c", "copy", "-bsf:v", "{}=video_full_range_flag=1:{}".format(metadata, COLOUR_VUI)] \
		+ ColourTags(True) + MuxerParams(cam_params, codec == "h265")
	return {
		"codec": element,
		"pix_fmt_out": "yuv420p", # the video's: I420, full range
		"input_params": [],
		"output_params": output_params,
		"macro_block_size": 1,
		"key": "{}/{}".format(element, preset),
		"device": "gpu",
		"env": {},
		"gst": gst,
		# -r: each frame's time from the frame rate. A raw stream has none, and
		# -framerate alone gave the frames times that stopped advancing (a 4 s
		# video 0.2 s long)
		"mux_input": ["-f", demuxer, "-framerate", str(fps), "-r", str(fps)],
		}


# NVIDIA's libraries print these as every encoder opens, on gst-launch-1.0's
# stderr: not said ("Opening in BLOCKING MODE" goes to its stdout, which is
# not kept)
GST_CHATTER = re.compile(r"^\s*(NvMMLite|=+ NvVideo|NvVideo:|NVMEDIA:|H26[45]: (ext)?Profile|Opening in BLOCKING MODE|NvMapMemHandleFree)")
GST_LINES = 20 # gst-launch-1.0's last lines kept, for why it stopped


class GstPipeline:
	"""
	The two processes behind a gpuMake "jetson" camera's video, seen by
	campy as one, as an ffmpeg's subprocess.Popen is on the other paths
	(FfmpegProcess, ExitWatch): frames go into stdin (gst-launch-1.0's), and
	it has exited once both have. gst-launch-1.0 hands the encoded stream to
	the muxing ffmpeg through a pipe of their own: its stdout carries
	NVIDIA's messages. kill() kills both. Linux only (pass_fds).
	"""

	def __init__(self, gst, mux, log_level="quiet", mux_stderr=None):
		if os.name == "nt":
			raise OSError("gpuMake \"jetson\" runs on a Jetson (Linux), not on Windows")
		self.lines = collections.deque(maxlen=GST_LINES)
		self.say = str(log_level) not in ("quiet", "panic", "fatal")
		read, write = os.pipe()
		try:
			# Both in a session of their own, as imageio-ffmpeg starts ffmpeg:
			# Ctrl-C at the console stops the camera, which closes the video
			self.mux = subprocess.Popen(mux, stdin=read, stdout=subprocess.DEVNULL, stderr=mux_stderr,
				start_new_session=True)
		except BaseException:
			os.close(write)
			raise
		finally:
			os.close(read)
		try:
			self.gst = subprocess.Popen(gst + ["fdsink", "fd={}".format(write), "sync=false"],
				stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
				pass_fds=(write,), start_new_session=True)
		except BaseException:
			self.mux.kill()
			self.mux.wait()
			raise
		finally:
			os.close(write) # gst-launch-1.0's now: the muxer's input ends when it exits
		self.stdin = self.gst.stdin
		self.stdout = None
		self.pid = self.gst.pid
		self.args = (gst, mux)
		self.reader = threading.Thread(target=self.Read, daemon=True, name="gst-launch-1.0 stderr")
		self.reader.start()

	def Read(self):
		for raw in self.gst.stderr:
			line = raw.decode("utf-8", "replace").rstrip()
			if not line.strip() or GST_CHATTER.match(line):
				continue
			self.lines.append(line)
			if self.say:
				sys.stderr.write(line + "\n")

	def Said(self):
		# What gst-launch-1.0 said last (its error, when it stopped), on one line
		self.reader.join(1.0)
		lines = [l.strip() for l in self.lines]
		errors = [l for l in lines if l.startswith("ERROR")]
		return " ".join(errors[-1:] or lines[-2:])

	@property
	def returncode(self):
		gst, mux = self.gst.returncode, self.mux.returncode
		if gst is None or mux is None:
			return None
		return gst or mux

	def poll(self):
		self.gst.poll()
		self.mux.poll()
		return self.returncode

	def wait(self, timeout=None):
		deadline = None if timeout is None else time.monotonic() + timeout
		for p in (self.gst, self.mux):
			p.wait(None if deadline is None else max(0.0, deadline - time.monotonic()))
		return self.returncode

	def kill(self):
		for p in (self.gst, self.mux):
			try:
				p.kill()
			except OSError:
				pass


def MuxCommand(path, cam_params, enc):
	# The muxing ffmpeg's command, for gpuMake "jetson": campy's ffmpeg (ffmpegPath, or imageio-ffmpeg's)
	exe = cam_params.get("ffmpegPath", "None")
	if str(exe) == "None":
		import imageio_ffmpeg
		exe = imageio_ffmpeg.get_ffmpeg_exe()
	level = str(cam_params.get("ffmpegLogLevel", "quiet"))
	return [str(exe), "-hide_banner", "-nostdin", "-v", level, "-y"] + enc["mux_input"] + ["-i", "pipe:0"] \
		+ enc["output_params"] + [path]


JETSON_PROBE_FRAMES = 10
JETSON_PROBE_TIMEOUT = 60


def JetsonProbe(cam_params, folder, frames=JETSON_PROBE_FRAMES, timeout=JETSON_PROBE_TIMEOUT):
	"""
	Encodes a few gray frames as a gpuMake "jetson" camera's video would be,
	through the same two processes, into folder (the launch check's test of
	the encoder, as CheckNvenc's for NVENC). Returns None when the video
	holds them, else what went wrong.
	"""
	enc = EncoderArgs(cam_params)
	path = os.path.join(folder, "jetson_test" + (Extension(cam_params) or ".mp4"))
	mux = MuxCommand(path, dict(cam_params, ffmpegLogLevel="error"), enc)
	mux_said = tempfile.TemporaryFile()
	try:
		p = GstPipeline(GST_LAUNCH + enc["gst"], mux, "quiet", mux_stderr=mux_said)
	except OSError as e:
		mux_said.close()
		return "could not start {} ({}): is GStreamer installed (on a Jetson, nvidia-l4t-gstreamer)?".format(
			GST_LAUNCH[0], ErrorText(e))
	frame = bytes(int(cam_params["frameWidth"]) * int(cam_params["frameHeight"]))
	failed = []

	def Feed():
		try:
			for _ in range(frames):
				p.stdin.write(frame)
			p.stdin.close()
		except Exception as e:
			failed.append(ErrorText(e))

	feeder = threading.Thread(target=Feed, daemon=True)
	feeder.start()
	try:
		p.wait(timeout)
	except subprocess.TimeoutExpired:
		p.kill()
		return "did not finish {} frames in {} s".format(frames, timeout)
	finally:
		feeder.join(1.0)
	said = p.Said()
	mux_said.seek(0)
	mux_lines = [l.strip() for l in mux_said.read().decode("utf-8", "replace").splitlines() if l.strip()]
	mux_said.close()
	if mux_lines and not said:
		said = "ffmpeg said: " + mux_lines[-1]
	if p.returncode:
		return "gst-launch-1.0 exited with {}, ffmpeg with {}{}".format(ExitCodeText(p.gst.returncode),
			ExitCodeText(p.mux.returncode), ": " + said if said else "")
	if failed:
		return "the frames did not go in ({}){}".format(failed[0], ": " + said if said else "")
	if not os.path.isfile(path) or not os.path.getsize(path):
		return "wrote no video{}".format(": " + said if said else "")
	return None


def JetsonCommandText(cam_params):
	# The two commands, as a shell would run them (for the launch check to quote)
	import shlex
	enc = EncoderArgs(cam_params)
	gst = GST_LAUNCH + enc["gst"] + ["fdsink", "fd=1"]
	return "{} | {}".format(shlex.join(gst), shlex.join(MuxCommand("jetson_test.mp4", cam_params, enc)))


def GstWriteFrames(path, cam_params, enc):
	"""
	gpuMake "jetson"'s stand-in for imageio-ffmpeg's write_frames: a
	generator that takes each frame by send() and closes the video at
	close(), and keeps its processes as p (FfmpegProcess finds them there).
	"""
	p = GstPipeline(GST_LAUNCH + enc["gst"], MuxCommand(path, cam_params, enc), cam_params.get("ffmpegLogLevel", "quiet"))
	interrupted = False
	try:
		while True:
			frame = yield
			try:
				p.stdin.write(frame)
			except Exception as e:
				try:
					p.gst.wait(1.0) # for what it says as it exits
				except subprocess.TimeoutExpired:
					pass
				said = p.Said()
				raise IOError("{}{}".format(ErrorText(e), "; gst-launch-1.0 said: " + said if said else ""))
	except GeneratorExit:
		pass
	except Exception:
		raise
	except BaseException:
		interrupted = True # KeyboardInterrupt, SystemExit: no waiting for the video's end
		raise
	finally:
		if p.poll() is None:
			try:
				p.stdin.close() # the end of the frames: gst-launch-1.0 finishes the stream, then ffmpeg the file
			except Exception:
				pass
			if interrupted:
				p.kill()
			else:
				try:
					while p.poll() is None:
						time.sleep(0.01)
				finally:
					if p.poll() is None:
						p.kill()
		p.reader.join(1.0)


# denoise: the ffmpeg filters each setting runs before the encoder
DENOISE_FILTERS = {
	"None": [],
	"atadenoise": ["atadenoise=s=5"],
	}


def DenoiseFilters(cam_params):
	value = str(cam_params.get("denoise", "None"))
	if value not in DENOISE_FILTERS:
		raise ValueError('denoise is "None" or "atadenoise", not "{}".'.format(value))
	return list(DENOISE_FILTERS[value])


def FullRange(cam_params):
	# colorRange, "full" by default since 2.9.1 (campy/defaults.py)
	return str(cam_params.get("colorRange", "full")).lower() == "full"


def RangeChosen():
	# Whether the config or the command line set colorRange, rather than
	# leaving it to the default. Each camera's process reads the config
	# itself, so configurator knows; a tool without a config (campy-encode-
	# sweep) counts as not.
	from campy import configurator
	return configurator.Sources().get("colorRange", "default") != "default"


def Extension(cam_params):
	# The video file's extension, lower case: ".mp4", ".mov", ".mkv", ...
	return os.path.splitext(str(cam_params.get("videoFilename", "")))[1].lower()


@functools.lru_cache(maxsize=None)
def FfmpegVersion(exe=None):
	# (major, minor) of the ffmpeg campy records with (imageio-ffmpeg's, or
	# ffmpegPath); None if it would not run, or names no release (a build
	# from ffmpeg's master branch says "N-121234-g...")
	try:
		if exe is None:
			import imageio_ffmpeg
			exe = imageio_ffmpeg.get_ffmpeg_exe()
		out = subprocess.run([exe, "-version"], capture_output=True, text=True, timeout=30).stdout
	except Exception:
		return None
	m = re.match(r"ffmpeg version n?(\d+)\.(\d+)", out)
	return (int(m.group(1)), int(m.group(2))) if m else None


def Fragmented(cam_params):
	# Whether the video is written in fragments (fragmentedVideo: see EncoderArgs)
	return bool(cam_params.get("fragmentedVideo", True)) and Extension(cam_params) in (".mp4", ".m4v", ".mov")


def PaddedSize(cam_params, macro_block_size):
	# The size imageio-ffmpeg scales a frame up to, so that its sides are
	# multiples of macro_block_size; None when they already are
	width, height = int(cam_params["frameWidth"]), int(cam_params["frameHeight"])
	if macro_block_size <= 1 or (width % macro_block_size == 0 and height % macro_block_size == 0):
		return None
	return width + -width % macro_block_size, height + -height % macro_block_size


def SetEnvironment(env):
	# imageio-ffmpeg starts ffmpeg with this process's environment and takes no
	# env of its own. Each camera writes from its own process, so this reaches
	# only that camera's ffmpeg. AMD_DEBUG is a comma-separated list of Mesa
	# flags: add to it rather than replace what the user set.
	for key, value in env.items():
		if key == "AMD_DEBUG":
			flags = [f for f in os.environ.get(key, "").split(",") if f]
			value = ",".join(flags + [f for f in value.split(",") if f not in flags])
		if os.environ.get(key) != value:
			os.environ[key] = value


# imageio-ffmpeg leaves ffmpeg's stderr to the console and keeps none of it:
# the error the writer gets when ffmpeg stops ("Broken pipe") does not have
# ffmpeg's own words, and the disk's ("File too large", DISK_ERRORS) never
# reached Parts.NoRestart. So a recording's ffmpeg also writes its errors to
# a report file of its own (ffmpeg's FFREPORT, level 16: errors only), read
# when it stops (FfmpegSaid) and removed with its writer. What the console
# shows is as before.
REPORT_LEVEL = 16
REPORTS = weakref.WeakKeyDictionary() # a writer: its ffmpeg's report file


def NewReport():
	# An empty report file, and FFREPORT's value for it; None when none could be made
	try:
		fd, path = tempfile.mkstemp(prefix="campy-ffmpeg-", suffix=".log")
		os.close(fd)
	except OSError:
		return None, None
	# FFREPORT is key=value pairs split by ":", with \ escaping; ffmpeg expands % in the file name
	escaped = path.replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'").replace("%", "%%")
	return path, "file={}:level={}".format(escaped, REPORT_LEVEL)


def RemoveReport(path):
	try:
		os.remove(path)
	except OSError:
		pass


def FfmpegSaid(writer):
	"""What a recording's ffmpeg wrote to its report (NewReport): its errors, "" when there is none."""
	path = REPORTS.get(writer)
	if path is None:
		return ""
	try:
		with open(path, "rb") as f:
			lines = f.read().decode("utf-8", "replace").splitlines()
	except OSError:
		return ""
	if "Command line:" in lines:
		lines = lines[lines.index("Command line:") + 2:] # the report's header: the command, with the video's name
	return "\n".join(l.strip() for l in lines if l.strip())


def OpenWriter(cam_params, queue, new=False, path=None):
	# new: the video must be a new file (a recording's, WriteFrames). ffmpeg
	# opens its output with -y (imageio-ffmpeg), and would replace a video
	# already there: the file is made here first (newfiles.Take), or this
	# raises newfiles.WouldOverwrite. campy-encode-sweep and
	# campy-encode-quality write into folders of their own. path: another
	# file than videoFilename (a part after a restart: segments.PartName).
	try:
		writing = False
		# The camera's folder, or in a calibration session its calibration_images
		folder_name = newfiles.VideoFolder(cam_params)
		full_file_name = path or newfiles.VideoPath(cam_params)

		if not os.path.isdir(folder_name):
			os.makedirs(folder_name, exist_ok=True) # the grab thread may make it too (metadata.csv)
			startup.Step("Made directory {}.".format(folder_name))
		if new:
			newfiles.Take(full_file_name)

		enc = EncoderArgs(cam_params)
		SetEnvironment(enc["env"])
		# The recording's first open is in the camera's ready line (campy/startup.py)
		if enc["device"] == "cpu":
			startup.Video("Opened: {} using CPU to compress the stream.".format(full_file_name), cam_params,
				first=path is None)
		elif "gst" in enc:
			startup.Video("Opened: {} using the Jetson's video encoder ({}, through GStreamer) to compress the "
				"stream.".format(full_file_name, enc["codec"]), cam_params, first=path is None)
		else:
			startup.Video("Opened: {} using GPU {} to compress the stream.".format(full_file_name, cam_params["gpuID"]),
				cam_params, first=path is None)
		# Only when the config asks for full range: by default (full since
		# 2.9.1) such a camera simply records limited range, as before
		if FullRange(cam_params) and TaggedRange(enc["output_params"]) != "pc" and "gst" not in enc \
				and RangeChosen():
			Say("{}: colorRange \"full\" does nothing with pixelFormatOutput \"{}\": {} converts RGB to limited-range "
				"video itself. Use pixelFormatOutput \"yuv420p\" for full range.".format(
				cam_params["cameraName"], enc["pix_fmt_out"], enc["codec"]))

	except newfiles.WouldOverwrite:
		raise
	except Exception as e:
		logging.error("Caught exception at writer.py OpenWriter: {}".format(e))
		raise

	# Initialize writer object (imageio-ffmpeg)
	while(True):
		try:
			if "gst" in enc:
				# gpuMake "jetson": GStreamer encodes, ffmpeg writes the file
				writer = GstWriteFrames(full_file_name, cam_params, enc)
				writer.send(None)
				writing = True
				break
			report, value = NewReport() if new else (None, None)
			before = os.environ.get("FFREPORT")
			if value:
				os.environ["FFREPORT"] = value # for the ffmpeg write_frames starts, at its first send
			try:
				writer = write_frames(
					full_file_name,
					[cam_params["frameWidth"], cam_params["frameHeight"]], # size [W,H]
					fps=cam_params["frameRate"],
					quality=None,
					codec=enc["codec"],
					pix_fmt_in=cam_params["pixelFormatInput"], # "bayer_bggr8", "gray", "rgb24", "bgr0", "yuv420p"
					pix_fmt_out=enc["pix_fmt_out"],
					bitrate=None,
					ffmpeg_log_level=cam_params["ffmpegLogLevel"], # "warning", "quiet", "info"
					input_params=enc["input_params"],
					output_params=enc["output_params"],
					macro_block_size=enc["macro_block_size"],
					)
				writer.send(None) # Initialize the generator
			except BaseException:
				if report:
					RemoveReport(report)
				raise
			finally:
				if value:
					if before is None:
						os.environ.pop("FFREPORT", None)
					else:
						os.environ["FFREPORT"] = before
			if report:
				REPORTS[writer] = report
				weakref.finalize(writer, RemoveReport, report)
			writing = True
			break

		except Exception as e:
			logging.error("Caught exception at writer.py OpenWriter: {}".format(e))
			raise
			break

	# Initialize read queue object to signal interrupt
	readQueue = {}
	readQueue["queue"] = queue
	readQueue["message"] = "STOP"

	return writer, writing, readQueue

def FfmpegProcess(writer):
	"""
	The ffmpeg process (its subprocess.Popen) behind imageio-ffmpeg's writer,
	for its exit code. write_frames keeps it to itself, as p in the generator
	it returns (imageio-ffmpeg 0.6); None where it is not there, as in a
	stand-in for write_frames.
	"""
	frame = getattr(writer, "gi_frame", None)
	process = frame.f_locals.get("p") if frame is not None else None
	return process if hasattr(process, "poll") else None


# A camera's ffmpeg that stops taking frames has closed its input (ffmpeg
# 8.1 closes its video file first, then its input, then exits), and exits
# within a fraction of a second: 0.05-0.2 s after the frame it refused
# (ffmpeg 8.1 on a Mac, libx264 and VideoToolbox, in 1280x1024 frames).
# imageio-ffmpeg then waits for it to exit, with no limit, inside the
# writer's send(): one stuck on its way out (a GPU driver call that does not
# return) held up the restart (restartFfmpeg), or the camera's stop, for as
# long as it lived, while the camera's frames filled writeQueueMaxSec and
# were dropped. So ExitWatch kills it when it has not exited EXIT_WAIT_S
# after it stopped taking frames. Its video file is closed by then, so the
# kill costs it nothing. 3 s, and the second a new ffmpeg takes to start,
# fit in writeQueueMaxSec's default 5 s, so the restart can come before the
# first frame is dropped.
EXIT_WAIT_S = 3.0
EXIT_CHECK_S = 0.5 # how often ExitWatch looks
KILLED_WAIT_S = 10.0 # an ffmpeg still there this long after it was killed is said


class ExitWatch:
	"""
	Kills a camera's ffmpeg that has stopped taking frames but has not
	exited EXIT_WAIT_S later (see there), from a thread of its own: the
	writer's is waiting for it, inside imageio-ffmpeg. When a frame cannot
	be written, imageio-ffmpeg closes ffmpeg's input and waits for it to
	exit, so its input closed while the process is still there is that
	wait. An ffmpeg that still takes frames, however slowly (a disk stall),
	is never killed: its input is open, and campy's recording watch only
	says it (campy/watch.py). Nor is one finishing its video as the
	recording ends (Closing): that is the video's end, however long it takes.
	"""

	def __init__(self, name):
		self.name = name
		self.watched = {} # each ffmpeg (a Popen): since when it has been stopped and not exited, or None
		self.killed = {} # the ffmpegs it killed: when
		self.stuck = set() # the killed ones said to be still there
		self.closing = False
		self.lock = threading.Lock()
		self.done = threading.Event()
		self.thread = threading.Thread(target=self.Run, daemon=True, name="ffmpeg exit watch " + name)
		self.thread.start()

	def Add(self, ffmpeg):
		# A new ffmpeg. None (FfmpegProcess found none: a stand-in for write_frames) is not watched.
		if all(hasattr(ffmpeg, a) for a in ("poll", "kill", "stdin", "returncode")):
			with self.lock:
				self.watched[ffmpeg] = None

	def Closing(self):
		# The recording's end: its ffmpeg is told so, and finishes the video
		self.closing = True

	def Stop(self):
		self.done.set()

	def Killed(self, ffmpeg):
		# What to add to why the video stopped, when this killed its ffmpeg
		if ffmpeg in self.killed:
			return "and did not exit within {:g} s, so campy killed it".format(EXIT_WAIT_S)
		return None

	def Run(self):
		while not self.done.wait(EXIT_CHECK_S) and not self.closing:
			with self.lock:
				watched = list(self.watched.items())
			for ffmpeg, since in watched:
				try:
					self.Check(ffmpeg, since)
				except Exception as e:
					logging.error("Caught exception at writer.py ExitWatch, {}'s ffmpeg: {}".format(self.name, e))

	def Check(self, ffmpeg, since):
		if ffmpeg.returncode is not None:
			self.Forget(ffmpeg) # it has exited
			return
		stdin = ffmpeg.stdin
		if stdin is None or not stdin.closed:
			return # it takes frames, or is waiting for the next
		if ffmpeg.poll() is not None:
			self.Forget(ffmpeg)
			return
		now = time.monotonic()
		if ffmpeg in self.killed:
			if now - self.killed[ffmpeg] >= KILLED_WAIT_S and ffmpeg not in self.stuck:
				self.stuck.add(ffmpeg)
				Say("{}: its ffmpeg (pid {}) is still there {:g} s after it was killed: it is stuck in the operating "
					"system, in a driver perhaps. campy can neither restart it nor stop the camera until it goes; "
					"meanwhile the camera's frames wait, and are dropped once they fill writeQueueMaxSec.".format(
					self.name, ffmpeg.pid, KILLED_WAIT_S))
			return
		if since is None:
			with self.lock:
				self.watched[ffmpeg] = now
		elif now - since >= EXIT_WAIT_S:
			self.killed[ffmpeg] = now # before the kill: the writer reads it as soon as ffmpeg has gone
			try:
				ffmpeg.kill()
			except OSError:
				pass # it went just now
			Say("{}: ffmpeg stopped taking frames and did not exit within {:g} s, stuck on its way out: killed it "
				"(pid {}).".format(self.name, EXIT_WAIT_S, ffmpeg.pid))

	def Forget(self, ffmpeg):
		with self.lock:
			self.watched.pop(ffmpeg, None)


def FfmpegStopped(ffmpeg, error, frames, into=None, watch=None):
	# Why the video took no more frames, with ffmpeg's exit code where it can be read. into: the file it was
	# writing, after a restart (its frames are that file's, not the camera's). watch: the writer's ExitWatch,
	# which may have killed it.
	killed = watch.Killed(ffmpeg) if watch is not None else None
	code = None
	if ffmpeg is not None and not killed:
		try:
			code = ffmpeg.wait(timeout=5) # imageio-ffmpeg has waited for it to exit (ExitWatch kills it if it does not)
		except Exception:
			code = ffmpeg.poll()
	why = "ffmpeg stopped after taking {} frames{}".format(frames, " into {}".format(into) if into else "")
	if killed:
		why += ", {}".format(killed)
	elif code is not None:
		why += ", with {}".format(ExitCodeText(code))
	return "{}: {}".format(why, ErrorText(error).splitlines()[0])


def VideoFailed(cam_params, recording, stopReadQueue, why, stopping=True, path=None):
	# The video takes no more frames: said at once, and the camera is stopped
	# (stopReadQueue), so that it is closed and its metadata saved, rather
	# than recording on into nothing
	name = cam_params["cameraName"]
	recording.videoError = why # before the stop: the camera thread reads it as it stops
	status.This().State(status.VIDEO_FAILED)
	if stopping:
		stopReadQueue.append("STOP")
	# A fragmented video can be read up to the last fragment ffmpeg wrote; a
	# plain MP4 only once ffmpeg has closed it (writes its index). One that
	# holds nothing (ffmpeg never started, or its encoder never opened) has
	# nothing to read: path, the file this ffmpeg wrote
	empty = path is not None and (not os.path.isfile(path) or not os.path.getsize(path))
	later = path is not None and os.path.normcase(os.path.abspath(path)) != \
		os.path.normcase(os.path.abspath(newfiles.VideoPath(cam_params)))
	if empty and later:
		video = "Its last file, {}, holds no frames (the earlier ones can be read)".format(os.path.basename(path))
	elif empty:
		video = "Its video holds no frames"
	else:
		video = "Its video {}".format("can be read up to its last fragment" if Fragmented(cam_params) else
			"may be unreadable")
	said = "{}: {}. {}{}, and its metadata.csv and frametimes.npy count only the frames " \
		"in it.".format(name, why, "Stopping {}. ".format(name) if stopping else "", video)
	if str(cam_params.get("ffmpegLogLevel")) == "quiet":
		said += " ffmpegLogLevel is \"quiet\", so ffmpeg did not say why: \"warning\" shows its errors."
	Say(said)


# Restarting a camera's ffmpeg that stops mid-recording (restartFfmpeg, off
# by default): at most RESTARTS_PER_HOUR times per camera within an hour, and
# never when the disk is the cause
RESTARTS_PER_HOUR = 3
RESTART_WINDOW_S = 3600.0
RESTART_DISK_MIN_GB = 1.0 # less free than this (or stopAtFreeGB, if more): the disk is taken to be the cause
DISK_ERRORS = ("no space left", "input/output error", "read-only file system", "disk quota", "file too large")
RESTART_RETRY_S = 1.0 # between tries, when a new ffmpeg does not start
COUNT_WAIT_S = 900.0 # how long the end waits for the stopped files' frames to be counted


# An ffmpeg whose encoder will not open stops at the first frame and writes
# nothing: on Windows, Quick Sync refused to open for all four cameras of
# the Dell Pro Max Slim FCS1250 as Remote Desktop moved the session campy
# ran in to another computer, and opened 40 s later. Its file is then still
# empty, so a new ffmpeg on it replaces nothing: it is started again, up to
# OPEN_RETRIES times OPEN_RETRY_S apart, and given the same frames, the
# camera never stopping, whether or not restartFfmpeg is on. Frames are held
# for that until the file holds something, or for OPEN_HOLD_FRAMES at most.
OPEN_HOLD_FRAMES = 24
OPEN_RETRIES = 3
OPEN_RETRY_S = 1.0


class FirstFrames:
	"""
	The frames given to the ffmpeg of one of a camera's video files (path)
	while that file is still empty, to give a new ffmpeg (Reopen) if this
	one stops before it wrote anything.
	"""

	def __init__(self, cam_params, path, recording, watch=None):
		self.cam_params, self.path, self.recording = cam_params, path, recording
		self.watch = watch # the writer's ExitWatch, given each new ffmpeg
		self.frames = [] # None once the file holds something, or past OPEN_HOLD_FRAMES
		self.retries = 0

	def Sent(self, frame):
		# A frame ffmpeg took
		if self.frames is None:
			return
		self.frames.append(frame.copy() if hasattr(frame, "copy") else frame) # may outlive the camera's buffer
		if newfiles.Size(self.path):
			# Its encoder opened: nothing more is held. After a retry, only now
			# is it known that no frame was lost
			if self.retries:
				Say("{}: its encoder opened on retry {}, and its video holds every frame from the first: no frame "
					"lost.".format(self.cam_params["cameraName"], self.retries))
			self.frames = None
		elif len(self.frames) > OPEN_HOLD_FRAMES:
			self.frames = None

	def Empty(self):
		# Its ffmpeg has stopped, and wrote nothing
		return self.frames is not None and not newfiles.Size(self.path)

	def Reopen(self, why, stopReadQueue):
		"""
		After ffmpeg stopped (why): a new ffmpeg on the same, empty file, given
		the frames held. Returns its writer and its ffmpeg (FfmpegProcess), or
		None: the file holds something, or OPEN_RETRIES tries have been made.
		"""
		name = self.cam_params["cameraName"]
		while self.Empty() and self.retries < OPEN_RETRIES:
			self.retries += 1
			self.recording.ffmpegRetries += 1
			Say("{}: {}, and wrote nothing: its encoder did not open. Starting ffmpeg again in {:g} s "
				"(retry {} of {}), with the same {} frames; the camera goes on.".format(
				name, why, OPEN_RETRY_S, self.retries, OPEN_RETRIES, len(self.frames)))
			time.sleep(OPEN_RETRY_S)
			if not self.Empty():
				return None
			ffmpeg = None
			try:
				# The empty file is this process's: newfiles.Take takes it again
				writer, _, _ = OpenWriter(self.cam_params, stopReadQueue, new=True, path=self.path)
				ffmpeg = FfmpegProcess(writer)
				if self.watch is not None:
					self.watch.Add(ffmpeg)
				for frame in self.frames:
					writer.send(frame)
			except Exception as e:
				killed = self.watch.Killed(ffmpeg) if self.watch is not None else None
				why = "ffmpeg stopped again{}: {}".format(", " + killed if killed else "", ErrorText(e).splitlines()[0])
				continue
			return writer, ffmpeg
		return None

	def Failed(self, why):
		# Why the video failed, when it never opened
		if not self.Empty():
			return why
		return "{} did not open in {} tries, {:g} s apart (ffmpeg wrote nothing): {}".format(
			EncoderArgs(self.cam_params)["codec"], self.retries + 1, OPEN_RETRY_S, why)


class Part:
	"""
	One file of a camera's video, and its ffmpeg: the frames given to it, by
	frame number, and, once its ffmpeg has stopped and the file is counted
	(Parts.CountNow), the ones the file holds.
	"""

	def __init__(self, number, name, path, first_row):
		self.number, self.name, self.path = number, name, path
		self.firstRow = first_row # frametimes.npy's row of its first frame
		self.frames = segments.FrameRuns() # the frame number of each frame given to its ffmpeg
		self.sent = 0 # frames its ffmpeg took (the last one given may not have reached it)
		self.ended = None # why its ffmpeg stopped
		self.closed = False # its ffmpeg was closed as the recording ended
		self.held = None # once counted: one byte per frame given to its ffmpeg, 1 where its file holds it
		self.uncounted = None # why they could not be counted
		self.counting = None # the thread counting them

	def Lost(self):
		# The places of the frames given to its ffmpeg that its file does not hold
		if self.held is not None:
			return segments.Missing(self.held)
		if self.ended is not None:
			# Not counted: the file is taken to hold the frames ffmpeg took, as campy took it to before it counted
			return list(range(self.sent, self.frames.count))
		return []

	def Row(self):
		# Its row of segments.csv
		row = {"file": self.name, "first_frame": self.frames.first, "last_frame": self.frames.last,
			"ended": self.ended or ""}
		if self.closed:
			row.update(frames=self.frames.count, lost=0, lost_frames="", ended=self.ended or "the recording ended")
		elif self.ended is not None and (self.held is not None or self.uncounted is not None):
			lost = self.Lost()
			row.update(frames=self.frames.count - len(lost) if self.held is not None else None, lost=len(lost),
				lost_frames=segments.Ranges(self.frames.Number(i) for i in lost))
			if self.uncounted is not None:
				row["ended"] += "; its frames could not be counted ({}), so it is taken to hold the {} ffmpeg " \
					"took".format(self.uncounted, self.sent)
		elif self.ended is not None:
			row["ended"] += "; counting its frames"
		return row


class Parts:
	"""
	A camera's video files (Part), and its segments.csv once there is more
	than one. The writer thread and the threads counting stopped files'
	frames both update it, under its lock.
	"""

	def __init__(self, cam_params, recording):
		self.cam_params, self.recording = cam_params, recording
		self.name = cam_params["cameraName"]
		self.items = []
		self.restarts = collections.deque() # when each restart was (time.monotonic)
		self.lock = threading.Lock()
		self.counted = 0 # stopped files counted (status: for the watch's message)

	def Add(self, number, name, path):
		first = self.items[-1].firstRow + self.items[-1].frames.count if self.items else 0
		part = Part(number, name, path, first)
		self.items.append(part)
		self.Write()
		return part

	def Count(self, part, wait=False):
		# Counts the frames in a stopped ffmpeg's file: in a thread of its own,
		# at low priority, while the camera records on; or now (wait), as the
		# recording ends
		if wait:
			self.CountNow(part)
		else:
			part.counting = threading.Thread(target=self.CountNow, args=(part,), daemon=True,
				name="count " + part.name)
			part.counting.start()

	def CountNow(self, part):
		try:
			# corrupt: the frame the file was cut in the middle of (ffmpeg killed as it wrote it) is not held
			part.held = segments.CountFrames(part.path, self.cam_params["frameRate"], part.frames.count, corrupt=[])
		except Exception as e:
			part.uncounted = ErrorText(e)
		with self.lock:
			self.counted += 1
			lost = part.Lost()
			status.This().Counted(self.counted, sum(len(p.Lost()) for p in self.items if p.ended is not None))
		if part.held is not None:
			said = "{}: {} holds {} of the {} frames given to its ffmpeg".format(self.name, part.name,
				part.frames.count - len(lost), part.frames.count)
		else:
			said = "{}: could not count the frames in {} ({}); taken to hold the {} its ffmpeg took".format(
				self.name, part.name, part.uncounted, part.sent)
		if lost:
			said += ". Lost with that ffmpeg: {} frame{} ({})".format(len(lost), "" if len(lost) == 1 else "s",
				segments.Ranges(part.frames.Number(i) for i in lost))
		Say(said + ".")
		self.Write()

	def Write(self):
		# segments.csv, when the video is in more than one file
		with self.lock:
			if len(self.items) < 2:
				return
			try:
				segments.Write(newfiles.CameraFolder(self.cam_params), [p.Row() for p in self.items],
					open_file=newfiles.Open)
			except Exception as e:
				logging.error("Could not write {}'s segments.csv: {}".format(self.name, e))

	def Finish(self, failed):
		"""
		Waits for the counts still running, and tells the camera thread which
		of frametimes.npy's rows the videos hold (recording.keepRows,
		lostRows). failed: the last ffmpeg stopped, and was not restarted, or
		failed as it finished the video.
		"""
		deadline = time.monotonic() + COUNT_WAIT_S
		for part in self.items:
			if part.counting is not None:
				part.counting.join(max(0.0, deadline - time.monotonic()))
				if part.counting.is_alive():
					part.uncounted = "still counting after {:g} s".format(COUNT_WAIT_S)
		recording = self.recording
		recording.lostRows = [p.firstRow + i for p in self.items for i in p.Lost()]
		recording.framesLost = len(recording.lostRows)
		if failed and self.items:
			# The frames still queued when it stopped reached no video
			recording.keepRows = self.items[-1].firstRow + self.items[-1].frames.count
		if len(self.items) > 1:
			recording.videoFiles = [p.name for p in self.items]
		self.Write()

	def NoRestart(self, error_text):
		"""Why a stopped ffmpeg is not restarted: "" when restartFfmpeg is off, None when it is restarted."""
		cam_params = self.cam_params
		if not cam_params.get("restartFfmpeg", False):
			return ""
		if newfiles.Calibration(cam_params):
			return "a calibration video is not restarted"
		if unicam.StopRequested():
			return "campy is stopping the recording"
		text = error_text.lower()
		for words in DISK_ERRORS:
			if words in text:
				return "the disk is the cause (\"{}\")".format(words)
		try:
			free = shutil.disk_usage(newfiles.VideoFolder(cam_params)).free
		except Exception as e:
			return "could not read the disk's free space ({})".format(ErrorText(e))
		limit = max(float(cam_params.get("stopAtFreeGB", 2) or 0), RESTART_DISK_MIN_GB)
		if free < limit * 1e9:
			return "the disk is nearly full ({:.2f} GB free)".format(free / 1e9)
		now = time.monotonic()
		while self.restarts and now - self.restarts[0] >= RESTART_WINDOW_S:
			self.restarts.popleft()
		if len(self.restarts) >= RESTARTS_PER_HOUR:
			return "it was restarted {} times in the last hour, the most allowed".format(len(self.restarts))
		return None

	def Restart(self, error_text):
		"""
		After the last part's ffmpeg stopped: a new ffmpeg, on the next file.
		Returns (writer, ffmpeg, part), or None and why not.
		"""
		old = self.items[-1]
		video = os.path.basename(str(self.cam_params["videoFilename"]))
		while True:
			why = self.NoRestart(error_text)
			if why is not None:
				return None, why
			if old.counting is None:
				self.Count(old) # in the background: the camera records on
			self.restarts.append(time.monotonic()) # every try counts towards the hour's
			name = segments.PartName(video, old.number + 1)
			path = os.path.join(newfiles.VideoFolder(self.cam_params), name)
			try:
				writer, _, _ = OpenWriter(self.cam_params, None, new=True, path=path)
			except Exception as e:
				error_text = "ffmpeg did not start again: {}".format(ErrorText(e))
				Say("{}: {}".format(self.name, error_text))
				try:
					if os.path.isfile(path) and not os.path.getsize(path):
						os.remove(path) # the empty file made for it (newfiles.Take): tried again, or not
				except OSError:
					pass
				time.sleep(RESTART_RETRY_S)
				continue
			part = self.Add(old.number + 1, name, path)
			self.recording.restarts += 1
			status.This().Restarted(self.recording.restarts)
			Say("{}: ffmpeg restarted (restart {} of {} allowed in an hour). The camera never stopped; its video goes "
				"on in {}, from frame {}.".format(self.name, len(self.restarts), RESTARTS_PER_HOUR, name,
				old.frames.last + 1 if old.frames.last is not None else 1))
			return (writer, FfmpegProcess(writer), part), None


def WriteFrames(cam_params, writeQueue, stopReadQueue, stopWriteQueue, openQueue=None, recording=None):
	# recording: what the writer and the camera thread tell each other
	# (unicam.Recording): how many frames ffmpeg was given, and why the video
	# failed, if it did. The camera thread saves metadata once the writer is
	# done (recording.written).
	if recording is None:
		recording = unicam.Recording()
	mine = status.This() # this camera's counters, for campy's recording watch (campy/watch.py)
	ffmpeg = None
	parts = Parts(cam_params, recording)
	failed = False
	watch = None # kills an ffmpeg that stopped taking frames but does not exit (ExitWatch)
	try:
		# Ctrl-C from here on stops the camera (stopReadQueue), which then stops
		# the writer, instead of ending the camera process
		with QueueKeyboardInterrupt({"queue": stopReadQueue, "message": "STOP"}):
			# Wait for the camera thread to open the camera (openQueue: whether it
			# opened). Opening it can set frameWidth and frameHeight (a Basler's
			# cameraSettings file, an emu clip), and ffmpeg takes every frame as the
			# size it was started with: opened before, the video was scrambled. A
			# camera that did not open gets no video.
			if openQueue is not None:
				while not openQueue:
					time.sleep(0.01)
				if not openQueue[0]:
					return

			# Start ffmpeg video writer
			try:
				writer, writing, _ = OpenWriter(cam_params, stopReadQueue, new=True)
			except newfiles.WouldOverwrite as e:
				# Its video is there already (a recording campy-acquire's own check
				# did not see): no ffmpeg, and the camera is stopped
				recording.videoError = "not recording: {}".format(e)
				mine.State(status.VIDEO_FAILED)
				stopReadQueue.append("STOP")
				Say("{}: {}".format(cam_params["cameraName"], recording.videoError))
				return
			except Exception as e:
				VideoFailed(cam_params, recording, stopReadQueue, "ffmpeg did not start: {}".format(ErrorText(e)),
					path=newfiles.VideoPath(cam_params))
				return
			part = parts.Add(1, os.path.basename(str(cam_params["videoFilename"])), newfiles.VideoPath(cam_params))
			ffmpeg = FfmpegProcess(writer)
			if ffmpeg is not None:
				# campy's main process says it, if it has to stop this process at a
				# second Ctrl-C while ffmpeg still runs
				unicam.TellMain(("ffmpeg", ffmpeg.pid))
			watch = ExitWatch(cam_params["cameraName"])
			watch.Add(ffmpeg)

			# Write until interrupted and/or stop message received
			number = 0 # the frame's number (the camera thread's, in recording.queuedFrames)
			first = FirstFrames(cam_params, part.path, recording, watch)
			frame = None # the next frame for ffmpeg
			while(writing):
				if frame is None and writeQueue:
					frame = writeQueue.popleft()
					number = recording.queuedFrames.popleft() if recording.queuedFrames else number + 1
					part.frames.Add(number)
				if frame is not None:
					try:
						writer.send(frame)
					except Exception as e:
						# ffmpeg has exited, or was killed by watch when it did not
						why = FfmpegStopped(ffmpeg, e, part.sent, part.name if part.number > 1 else None, watch)
						# Stopped before it wrote anything: a new ffmpeg on the same
						# file, given the same frames, then this one (FirstFrames)
						reopened = first.Reopen(why, stopReadQueue)
						if reopened is not None:
							writer, ffmpeg = reopened
							if ffmpeg is not None:
								unicam.TellMain(("ffmpeg", ffmpeg.pid))
							Say("{}: ffmpeg started again (retry {}), and given the same {} frames.".format(
								cam_params["cameraName"], first.retries, len(first.frames)))
							continue
						# ffmpeg has stopped (killed, crashed, or an encoder error). With
						# restartFfmpeg, a new one goes on into the next file
						# (Parts.Restart), the camera never stopping. Otherwise the
						# frames still queued will not reach the video, and the camera
						# is stopped, unless it already has (stopWriteQueue).
						why = first.Failed(why)
						part.ended = why
						restarted, whynot = parts.Restart("{}\n{}".format(ErrorText(e), FfmpegSaid(writer)))
						if restarted is None:
							if whynot:
								why += ". It was not restarted: {}".format(whynot)
							VideoFailed(cam_params, recording, stopReadQueue, why, stopping=not stopWriteQueue,
								path=part.path)
							failed = True
							break
						writer, ffmpeg, part = restarted
						if ffmpeg is not None:
							unicam.TellMain(("ffmpeg", ffmpeg.pid))
						watch.Add(ffmpeg)
						first = FirstFrames(cam_params, part.path, recording, watch)
						frame = None # the old file's: given to the ffmpeg that stopped
						continue
					first.Sent(frame)
					frame = None
					part.sent += 1
					recording.framesSent += 1
					mine.Sent(recording.framesSent)
				else:
					# Once queue is depleted and grabber stops, then stop writing
					if stopWriteQueue:
						writing = False
					# Otherwise continue writing
					time.sleep(0.01)

		if failed:
			# What its file holds, now its ffmpeg has gone: frametimes.npy then
			# keeps only those frames' rows (Parts.Finish). Counted in the
			# background already, when it was to be restarted, but not.
			if part.counting is None:
				parts.Count(part, wait=True)
			return

		# Close up... ffmpeg then finishes the video, however long that takes: not watched
		watch.Closing()
		Say("Closing video writer for {}. Please wait...".format(cam_params["cameraName"]))
		time.sleep(1)
		writer.close()

		# ffmpeg finishes the video as it closes: an error there can leave it
		# unfinished. Its file is then counted, as for an ffmpeg that stopped,
		# so that frametimes.npy keeps only the rows of the frames it holds
		# (Parts.Finish).
		code = ffmpeg.returncode if ffmpeg is not None else None
		if code:
			part.ended = "ffmpeg ended with {} as it finished the video".format(ExitCodeText(code))
			VideoFailed(cam_params, recording, stopReadQueue, part.ended, stopping=False, path=part.path)
			parts.Count(part, wait=True)
			failed = True
		else:
			part.closed = True

	finally:
		if watch is not None:
			watch.Stop()
		try:
			parts.Finish(failed)
		except Exception as e:
			logging.error("Caught exception at writer.py WriteFrames, counting the video's frames: {}".format(e))
		if ffmpeg is not None:
			unicam.TellMain(("ffmpeg", None))
		recording.written.set()
