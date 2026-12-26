#!/usr/bin/env python3
"""Benchmark candidate lightweight SLEAP top-down models for live inference.

Builds a centroid model and a centered-instance model with random weights from
sleap-nn's own config and model code, wraps them in sleap-nn's inference
layers (TorchBackend -> CentroidLayer + CenteredInstanceLayer -> TopDownLayer),
and times ``TopDownLayer.predict`` the way live inference would call it on a
set of synchronized camera frames:

    3 uint8 mono 1280x1024 frames on the host
      -> upload to the device as (N, H, W, 1)
      -> centroid model + local peak finding
      -> K crops per frame, cut on the device
      -> centered-instance model + global peak finding (integral refinement)

Compute time does not depend on the weights, so this can be used to pick
model sizes before labelling and training. It is standalone: campy is
imported only for --fixed-crops and --cpus (campy-live's own code, below),
and nothing here is installed with campy.

What is measured
----------------
* Per-set latency (one set = the N frames of one synchronized trigger), with
  the device synchronized after every set: p50/p95/p99/max over --iters
  iterations after --warmup untimed iterations, and sets per second.
* The first and second call of each new shape, timed separately. On ROCm,
  MIOpen searches/tunes kernels for every new convolution shape on first use,
  so the first call can take seconds; it is reported, not mixed into the
  percentiles. (On MPS the first call also builds Metal kernels.)
* fp32 and fp16 autocast. On cuda/ROCm fp16 uses sleap-nn's own
  ``TorchBackend(use_fp16=True)`` (torch.autocast inside the backend); on MPS
  the script applies ``torch.autocast("mps", float16)`` itself,
  because TorchBackend only autocasts on cuda (the model is wrapped so that
  autocast runs inside the backend and fp32 confmaps come out, as on cuda).
  fp16 is skipped on CPU.
* Memory layout (--memory-format). sleap-nn's models are channels-first
  (NCHW); cuDNN runs its tensor-core convolutions channels-last and converts
  every activation to and from that layout, about a fifth of the forward time
  on an RTX 2000 Ada. channels_last converts the models' weights
  (model.to(memory_format=torch.channels_last)) so activations stay
  channels-last and the conversions go. On ROCm it changed nothing, and on
  Apple MPS it was slower. So the default, auto, runs channels_last on an
  Nvidia CUDA GPU and nchw everywhere else; nchw,channels_last times both.
* With --cuda-graphs (cuda only), each model's forward pass is captured as a
  CUDA graph on its first call and replayed after that, so its ~100-150 kernel
  launches cost one launch. sleap-nn's peak finding and cropping stay as they
  are: they make data-dependent decisions (nonzero, .item()) that a graph
  cannot record. A graph only replays the shapes it was captured with; a new
  shape (another crop count) is captured again, into one memory pool shared
  by all of that model's graphs (without it, 28 crop counts at 8 cameras held
  8.1 GB instead of 1.4 GB). bench/cuda_graph_crop_check.py checks graphs
  against the eager forward when the count changes every set. fp16 then
  runs under the wrapper's own autocast with its weight cache off, as graph capture requires.
  Each row records the largest difference between the graph's output and the
  eager forward on the capture input. torch.compile's reduce-overhead mode does
  the same automatically but needs Triton, which Windows lacks.
* The GPU's clock. An NVIDIA GPU chooses its clock from how busy it looks,
  and short bursts of work with gaps between them (a set, a sync, the next
  set) can look idle to it: on Windows an RTX 2000 Ada ran the light pairs at
  870-960 MHz of its 3105 (throttle reason "GPU idle"), and the same pairs
  took 1.8x as long as on a day it boosted. So every row logs the clock it
  ran at: nvidia-smi sampled every 200 ms through the timed sets (SM clock,
  power, P-state, throttle reasons), or on ROCm the GPU's sysfs clock
  (pp_dpm_sclk) and busy percent; --no-clock-log turns it off.
  --hold-clock on keeps one block of the GPU spinning (torch.cuda._sleep) on
  a stream of the lowest priority while a row runs, as campy-live's
  --hold-gpu-clock does (luc3d_live_pose/live.py, GpuClock): the GPU then looks busy
  and keeps its full clock, and the model's own work goes first.
  --hold-clock off,on times both.
* With --pace FPS, sets start on a frame cadence (one every 1/FPS s), as
  they would live, instead of back to back. A set that runs over its slot
  starts the next one at once, as live inference reads the newest set; the
  row counts those overruns. Between paced sets the GPU has nothing to do,
  which is when a GPU lowers its clock most: paced at 60 sets/s with 3
  cameras, the RTX 6000 Ada ran the light pairs at ~825 MHz of its 2730
  (back to back it stayed at 2505), and the EVO-X2's Radeon 8060S at
  2100-2500 of its 2900. Heavier pairs kept the GPU busier and got higher
  clocks, so without --hold-clock the sizes' order is scrambled. (The RTX
  2000 Ada, slow for two days, kept its full clock paced after a restart.)
  To compare sizes for live use, run --pace <fps> --hold-clock on, as
  campy-live runs. --hold-clock-blocks 2 held a slow RTX 2000 Ada better
  than 1 (default pair 12.2 vs 14.1 ms); 8 starved the model.
* With --stages, each stage alone as well: CentroidLayer.predict on the
  uploaded frames, and CenteredInstanceLayer.predict on a (N*K, 1, crop, crop)
  uint8 crop batch already on the device.
* GFLOP per set for each model (torch.utils.flop_counter, 2 FLOP per MAC) and
  parameter counts.

campy-live's own pipeline: --fixed-crops, --engine, --cpus
----------------------------------------------------------
By default each set is sleap-nn's TopDownLayer.predict, which waits for the
centroid model before it crops. campy-live runs a set differently by
default: --fixed-crops (luc3d_live_pose/live.py, FixedCrops) always cuts
max_instances crops per frame, finds the peaks with fixed shapes, and, with
--cuda-graphs, records the whole set, upload to results, as one CUDA graph;
--engine auto runs the two networks as compiled engines (FixedEngine:
TensorRT fp16 on NVIDIA, torch.compile where only Triton is, as on ROCm);
--cpus auto puts it on the performance cores at High priority and, on
Windows, off the CPU that handles its GPU's interrupts. This script's
--fixed-crops, --engine and --cpus time a set that way, with campy's own code
(campy must be importable: installed, or its folder on PYTHONPATH):

    python bench/sleap_infer_bench.py --sweep --fixed-crops --cuda-graphs --engine auto \
        --cpus auto --precision fp16 --pace 60 --hold-clock on

Each set is then live.FixedCrops' Upload and Predict: the frames into the
graph's input, the graph, the results back into pinned memory, one wait.
--crops-per-frame is then the layer's max_instances (each row's own), and the
centroid model's output is used as it is: fixed crops cost the same whatever
the model finds. --sweep then times the 32 pairs only (a stage alone isn't
a set of campy-live's), and --sweep-rows picks some of them (0-31, in the
order printed) to split a sweep into short jobs. Each model is made with
the same random weights every run (--seed), so an engine built once is read
back from --engine-cache (campy-live's own, ~/.cache/campy/engines, by
default) by the next row or run with the same size and camera count: a
TensorRT engine takes 10-40 s to build, timed as the row's first call.
--trained CENTROID INSTANCE times trained sleap-nn model folders instead
(with --fixed-crops), loaded as campy-live --model sleap loads them.

How random weights are made to behave like a trained centroid model
-------------------------------------------------------------------
A randomly initialised centroid model produces hundreds of local maxima, so
peak finding (and its integral refinement) would do far more work than with a
trained model, and the number of crops would change from set to set. The
centroid model is therefore wrapped: it still runs in full, but its output is
squashed to below the peak threshold (clamp to +-1, times 1e-3) and K Gaussian
peaks per frame are added at fixed positions. Peak finding then finds exactly
K centroids per frame, and the centered-instance model always gets N*K crops.
The centered-instance layer uses peak_threshold=-inf so every node of every
crop gets integral refinement, like a trained model with all nodes visible.

Crop counts and fixed shapes
----------------------------
sleap-nn's TopDownLayer drops empty (NaN) centroid slots before cropping, so
in live use the crop batch is N * (animals detected), not N * max_instances,
and each distinct count is a new shape for MIOpen and for torch.compile.
Benchmark every count you expect (``--crops-per-frame 1,2,3,4,5``) to see the
first-call cost of each, and warm all of them up at start-up in the live
pipeline. ``--max-instances`` (default 5) is the centroid layer's cap.

Running on this Mac (smoke test)
--------------------------------
    uv venv -p 3.12 .venv-bench && . .venv-bench/bin/activate
    uv pip install "sleap-nn==0.3.5" torch
    python bench/sleap_infer_bench.py --device cpu --iters 20 --warmup 3
    python bench/sleap_infer_bench.py --device mps --iters 50 --sweep

On an Intel GPU (--device xpu)
------------------------------
PyTorch's Intel build (torch==2.14.1+xpu from download.pytorch.org/whl/xpu)
in an environment of its own, sleap-nn 0.3.5, and for --engine openvino
openvino and onnx (docs/live-tracking.md, "On an Intel GPU"). With
--fixed-crops each set is one XPU graph (--cuda-graphs) and fp16 is campy's
own autocast; without it, fp16 is this script's autocast (sleap-nn's is
CUDA's only). --engine compile needs a C++ compiler (Windows: Visual
Studio's Build Tools, found by campy-live itself). The clock and power come
from Intel's Level Zero (ZesClockLog); there is no --hold-clock there.

Installing on the EVO-X2 (Ryzen AI Max+ 395, Radeon 8060S = gfx1151)
--------------------------------------------------------------------
sleap-nn has no ROCm extra. Its plain requirement is an unpinned torch plus
torchvision>=0.20, so install AMD's gfx1151 torch *and* torchvision first and
then sleap-nn with no extra (its torch-cuda*/gpu extras would pull CUDA
wheels), pinning torch/torchvision with a constraints file so pip cannot
swap them for PyPI's CUDA builds:

    python3.12 -m venv ~/venvs/sleap-rocm && . ~/venvs/sleap-rocm/bin/activate
    pip install --upgrade pip
    # Check AMD's "Install PyTorch for ROCm" page (Ryzen AI Max / gfx1151) for
    # the current versions; at the time of writing:
    pip install --index-url https://stable.repo.amd.com/rocm/whl-next/ \
        "torch[device-gfx1151]==2.14.0+rocm10.1.0" torchvision
    pip freeze | grep -E "^(torch|torchvision)==" > ~/venvs/rocm-constraints.txt
    pip install -c ~/venvs/rocm-constraints.txt "sleap-nn==0.3.5"
    python -c "import torch; print(torch.__version__, torch.version.hip, torch.cuda.is_available(), torch.cuda.get_device_name(0))"

The last line must print a +rocm version, a HIP version and True. If pip
reports a torch/torchvision conflict instead, it was about to replace the
ROCm build: fix the versions rather than dropping the constraints.

On ROCm, PyTorch's "cuda" device is the HIP device, so use --device cuda (or
the default --device auto).

Persist MIOpen's tuning database, so kernels tuned on the first call of each
shape are reused by the next process instead of being searched again:

    export MIOPEN_USER_DB_PATH=$HOME/.cache/miopen-sleap
    export MIOPEN_CUSTOM_CACHE_DIR=$HOME/.cache/miopen-sleap
    mkdir -p "$MIOPEN_USER_DB_PATH"

Run the script twice: the first call of each shape should drop sharply on the
second run. Use the same variables in the live pipeline.

Use fp16 only (not bf16) on gfx1151; bf16 has had NaN reports there:

    python bench/sleap_infer_bench.py --precision fp16 --sweep --iters 2000

(--precision fp32,fp16 is the default, to show what autocast buys.) The sweep
is 8 centroid + 4 centered-instance stage runs plus 32 pipeline pairs, per
precision and per crop count; at --iters 2000 and ~10-20 ms a set, budget
roughly 15-30 minutes per precision (--no-pipeline skips the 32 pairs).
torch.compile with mode="reduce-overhead" (--compile) is experimental on ROCm:
it compiles once per shape and may fail; compare it only after eager works.

Run it while campy records 3 cameras, so the GPU, memory bandwidth and CPU are
shared the way they will be live. In one terminal start the recording with the
real config, in another watch the kernel log, and in a third run the bench:

    campy-acquire ./configs/<your 3-camera config>.yaml
    sudo journalctl -k -f | grep -iE "amdgpu|fence|ring|mes|gpu reset|timeout"
    python bench/sleap_infer_bench.py --precision fp16 --iters 2000 --sweep

Any "Fence fallback timer expired on ring ...", "ring ... timeout", MES
("MES failed to respond", "failed to ... queue") or GPU reset message during
the run means the driver missed interrupts or hung; the run's p99/max will
usually show it as multi-millisecond stalls. Note the time and the line.

Optional A/B with HSA_ENABLE_INTERRUPT=0 (the ROCm runtime then polls for
completion instead of waiting for interrupts; this works around missed-fence
stalls at the cost of a busy CPU core). Same config, same load, compare p99/max
and the journal:

    python bench/sleap_infer_bench.py --precision fp16 --json a_interrupts.json
    HSA_ENABLE_INTERRUPT=0 python bench/sleap_infer_bench.py --precision fp16 --json b_polling.json

The JSON records the environment variables that matter (HSA_*, MIOPEN_*,
HIP_*, ROCR_*, AMD_*, PYTORCH_*), so the two files say which run was which.
"""

import argparse
import gc
import glob
import itertools
import json
import math
import os
import platform
import shutil
import subprocess
import sys
import threading
import time
import warnings
from datetime import datetime

# Before torch: importing sleap-nn sets TORCHINDUCTOR_CACHE_DIR (the temp folder's), and campy-live keeps
# torch.compile's kernels in --engine-cache unless it was set by whoever started it
_INDUCTOR_DIR = os.environ.get("TORCHINDUCTOR_CACHE_DIR")

import numpy as np
import torch
from omegaconf import OmegaConf

import sleap_nn
from sleap_nn.config.get_config import get_model_config
from sleap_nn.inference.layers.backends.torch_backend import TorchBackend
from sleap_nn.inference.layers.centered_instance import CenteredInstanceLayer
from sleap_nn.inference.layers.centroid import CentroidLayer
from sleap_nn.inference.layers.configs import PostprocessConfig, PreprocessConfig
from sleap_nn.inference.layers.topdown import TopDownLayer
from sleap_nn.training.lightning_modules import (
    CentroidLightningModule,
    TopDownCenteredInstanceLightningModule,
)

FRAME_H, FRAME_W = 1024, 1280

SWEEP_CENTROID = [
    dict(scale=s, filters=16, max_stride=ms, output_stride=os_)
    for s, ms, os_ in itertools.product((0.25, 0.5), (16, 32), (2, 4))
]
SWEEP_INSTANCE = [
    dict(crop=c, filters=16, max_stride=ms) for c, ms in itertools.product((192, 256), (16, 32))
]


def strict_json(data):
    # campy/strictjson.py's Strict (campy is not imported here): each infinite
    # or NaN number as the text "Infinity", "-Infinity" or "NaN", so the file
    # is JSON any program reads (Python's json writes bare words that are not)
    if isinstance(data, dict):
        return {k: strict_json(v) for k, v in data.items()}
    if isinstance(data, (list, tuple)):
        return [strict_json(v) for v in data]
    if isinstance(data, float) and not math.isfinite(data):
        return "NaN" if data != data else "Infinity" if data > 0 else "-Infinity"
    return data


def strict_json_dumps(data, **kw):
    default = kw.get("default")
    if default is not None:
        kw["default"] = lambda o: strict_json(default(o))
    return json.dumps(strict_json(data), allow_nan=False, **kw)


# --------------------------------------------------------------------------
# Models
# --------------------------------------------------------------------------

def unet_config(in_channels, filters, filters_rate, max_stride, output_stride):
    return {
        "unet": {
            "in_channels": in_channels,
            "filters": filters,
            "filters_rate": filters_rate,
            "max_stride": max_stride,
            "output_stride": output_stride,
        }
    }


def build_centroid_module(in_channels, filters, filters_rate, max_stride, output_stride):
    model_config = get_model_config(
        backbone_config=unet_config(in_channels, filters, filters_rate, max_stride, output_stride),
        head_configs={"centroid": {"confmaps": {"sigma": 2.5, "output_stride": output_stride}}},
    )
    cfg = OmegaConf.structured(model_config)
    return CentroidLightningModule(
        model_type="centroid",
        backbone_type="unet",
        backbone_config=cfg.backbone_config,
        head_configs=cfg.head_configs,
    ).eval()


def build_instance_module(in_channels, filters, filters_rate, max_stride, output_stride, n_nodes):
    model_config = get_model_config(
        backbone_config=unet_config(in_channels, filters, filters_rate, max_stride, output_stride),
        head_configs={
            "centered_instance": {
                "confmaps": {
                    "part_names": [f"node{i}" for i in range(n_nodes)],
                    "sigma": 2.5,
                    "output_stride": output_stride,
                }
            }
        },
    )
    cfg = OmegaConf.structured(model_config)
    return TopDownCenteredInstanceLightningModule(
        model_type="centered_instance",
        backbone_type="unet",
        backbone_config=cfg.backbone_config,
        head_configs=cfg.head_configs,
    ).eval()


class SyntheticCentroidPeaks(torch.nn.Module):
    """Run the centroid model, then replace its confmaps with K known peaks.

    The model still runs in full (its output feeds the result), so its cost
    is measured; peak finding then sees exactly K peaks per frame, as with a
    trained model, instead of hundreds of random local maxima.
    """

    def __init__(self, inner, n_frames, cm_h, cm_w, k, sigma=2.0):
        super().__init__()
        self.inner = inner
        yy, xx = torch.meshgrid(torch.arange(cm_h), torch.arange(cm_w), indexing="ij")
        blobs = torch.zeros(n_frames, 1, cm_h, cm_w)
        # K centres spread along a diagonal-ish grid, away from the borders.
        for b in range(n_frames):
            for i in range(k):
                cx = cm_w * (i + 1) / (k + 1)
                cy = cm_h * (0.3 + 0.4 * ((i + b) % 2))
                blobs[b, 0] += torch.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * sigma**2))
        self.register_buffer("blobs", blobs)

    def forward(self, img):
        cm = self.inner(img)
        return cm.clamp(-1, 1) * 1e-3 + self.blobs.to(cm.dtype)


def count_gflop_and_params(module, input_shape):
    """GFLOP of one forward at input_shape (uint8 input, as live), on CPU."""
    from torch.utils.flop_counter import FlopCounterMode

    x = torch.zeros(input_shape, dtype=torch.uint8)
    counter = FlopCounterMode(display=False)
    with torch.inference_mode(), counter:
        module(x)
    params = sum(p.numel() for p in module.parameters())
    return counter.get_total_flops() / 1e9, params


# --------------------------------------------------------------------------
# Device helpers
# --------------------------------------------------------------------------

def xpu_available():
    xpu = getattr(torch, "xpu", None)
    try:
        return bool(xpu is not None and xpu.is_available())
    except Exception:
        return False


def resolve_device(name):
    if name == "auto":
        if torch.cuda.is_available():
            return "cuda"
        if xpu_available():
            return "xpu"
        if torch.backends.mps.is_available():
            return "mps"
        return "cpu"
    if name == "cuda" and not torch.cuda.is_available():
        sys.exit("--device cuda: torch.cuda.is_available() is False (on ROCm, is this a ROCm torch build?)")
    if name == "mps" and not torch.backends.mps.is_available():
        sys.exit("--device mps: MPS is not available")
    if name == "xpu" and not xpu_available():
        sys.exit("--device xpu: torch.xpu.is_available() is False (PyTorch's Intel GPU build: "
                 "pip install torch --index-url https://download.pytorch.org/whl/xpu)")
    return name


def synchronize(device):
    if device.startswith("cuda"):
        # This stream only, as live inference waits for its results: a device-wide
        # sync would also wait for --hold-clock's spin on its own stream
        torch.cuda.current_stream().synchronize()
    elif device.startswith("xpu"):
        torch.xpu.current_stream().synchronize()
    elif device == "mps":
        torch.mps.synchronize()


def accelerator(device):
    """fp16 autocast's device type: cuda (NVIDIA, ROCm), xpu (Intel), or None."""
    return "cuda" if device.startswith("cuda") else "xpu" if device.startswith("xpu") else None


def default_memory_format(device):
    """channels_last on an Nvidia CUDA GPU (cuDNN's layout) and an Intel GPU (xpu); nchw on ROCm, MPS and CPU."""
    if (device.startswith("cuda") and torch.version.hip is None) or device.startswith("xpu"):
        return "channels_last"
    return "nchw"


def device_description(device):
    if device.startswith("cuda"):
        props = torch.cuda.get_device_properties(0)
        arch = getattr(props, "gcnArchName", "")
        backend = f"ROCm/HIP {torch.version.hip}" if torch.version.hip else f"CUDA {torch.version.cuda}"
        return f"{torch.cuda.get_device_name(0)} {arch} ({backend})".strip()
    if device.startswith("xpu"):
        props = torch.xpu.get_device_properties(0)
        driver = getattr(props, "driver_version", "")
        return f"{torch.xpu.get_device_name(0)} (Intel xpu, driver {driver}, {props.total_memory / 2**30:.1f} GiB)"
    if device == "mps":
        return f"Apple MPS ({platform.machine()}, macOS {platform.mac_ver()[0]})"
    return f"CPU {platform.processor() or platform.machine()} ({torch.get_num_threads()} threads)"


class MPSAutocast(torch.nn.Module):
    """fp16 autocast for MPS (or xpu), done the way TorchBackend does it on cuda.

    TorchBackend only autocasts on cuda. Like it, run the forward under
    autocast and hand fp32 confmaps to the layer's peak finding (sleap-nn's
    scatter into fp32 output tensors fails on fp16 values).
    """

    def __init__(self, inner, device_type="mps"):
        super().__init__()
        self.inner = inner
        self.device_type = device_type

    def forward(self, img):
        with torch.autocast(device_type=self.device_type, dtype=torch.float16):
            out = self.inner(img)
        return out.float()


class CUDAGraphed(torch.nn.Module):
    """Replay a model's forward pass as a CUDA graph, captured per input shape.

    Runs the inner forward under fp16 autocast when asked (with autocast's
    weight cache off, which graph capture needs) and returns fp32 outputs, as
    TorchBackend does. The returned tensor is the graph's static output, valid
    until that graph's next call: the layers read it before then.

    Each graph writes its output into a tensor of its own, made before the
    capture and so outside the pool the graphs share. In the pool, a graph
    captured later could be given, for its output, memory an earlier graph
    uses as scratch, and replaying the earlier graph would then overwrite it
    (luc3d_live_pose/live.py's CUDAGraphed does the same). With fp16 the copy is the
    cast to fp32 done anyway, so it adds no work there.
    """

    def __init__(self, inner, fp16):
        super().__init__()
        self.inner = inner
        self.fp16 = fp16
        self.graphs = {}  # (shape, dtype) -> (graph, static_in, static_out)
        self.pool = None  # memory pool shared by all of this model's graphs
        self.max_abs_diff = 0.0

    def _raw(self, x):
        with torch.autocast(device_type="cuda", dtype=torch.float16, enabled=self.fp16,
                            cache_enabled=False):
            return self.inner(x)

    def _eager(self, x):
        return self._raw(x).float()

    def _capture(self, x):
        static_in = x.clone()
        side = fixed_stream("capture warm-up")
        side.wait_stream(torch.cuda.current_stream())
        with torch.cuda.stream(side):
            for _ in range(3):  # warm up cuDNN/cuBLAS outside the capture
                warm = self._eager(static_in)
        torch.cuda.current_stream().wait_stream(side)
        static_out = torch.empty_like(warm)  # outside the pool (see the class's doc)
        del warm
        graph = torch.cuda.CUDAGraph()
        # One pool for every shape: the graphs never run at the same time, so
        # their intermediates can share memory (each output is kept apart).
        # thread_local: --hold-clock's threads may launch their spins
        # meanwhile, on streams of their own (fixed_stream)
        with torch.cuda.graph(graph, pool=self.pool, stream=fixed_stream("capture"),
                              capture_error_mode="thread_local"):
            static_out.copy_(self._raw(static_in))
        if self.pool is None:
            self.pool = graph.pool()
        graph.replay()
        diff = (static_out - self._eager(static_in)).abs().max().item()
        self.max_abs_diff = max(self.max_abs_diff, diff)
        return graph, static_in, static_out

    def forward(self, x):
        key = (tuple(x.shape), x.dtype)
        if key not in self.graphs:
            self.graphs[key] = self._capture(x)
        graph, static_in, static_out = self.graphs[key]
        static_in.copy_(x)
        graph.replay()
        return static_out


_STREAMS = {}
_LIVE = None  # luc3d_live_pose.live, with --fixed-crops


def fixed_stream(name, priority=0):
    """One CUDA stream per name for the whole run, distinct from the others.

    torch.cuda.Stream() hands out the pool's 32 streams per priority in turn,
    so streams made on demand (one per capture, one per --hold-clock block
    and row) came round to the same one: once the capture stream was a
    spinner's, the spinner's event sync failed (CUDA_ERROR_CAPTURED_EVENT)
    and the capture was invalidated (cudaErrorStreamCaptureInvalidated).
    With --fixed-crops, campy's FixedStream, which campy-live's graph is
    recorded on: one set of streams for both, so they stay apart.
    """
    if _LIVE is not None:
        return _LIVE.FixedStream(name, priority)
    key = (name, priority, torch.cuda.current_device())
    if key not in _STREAMS:
        taken = {s.cuda_stream for s in _STREAMS.values()}
        for _ in range(64):  # a pool's worth, twice
            stream = torch.cuda.Stream(priority=priority)
            if stream.cuda_stream not in taken:
                break
        _STREAMS[key] = stream
    return _STREAMS[key]


# --------------------------------------------------------------------------
# The GPU's clock
# --------------------------------------------------------------------------

THROTTLE_NAMES = ((0x1, "idle"), (0x2, "app clocks"), (0x4, "SW power cap"), (0x8, "HW slowdown"),
                  (0x10, "sync boost"), (0x20, "SW thermal"), (0x40, "HW thermal"),
                  (0x80, "HW power brake"), (0x100, "display clock"))


class ClockKeeper:
    """--hold-clock on: one block of the GPU spinning on a lowest-priority stream.

    The same method as campy-live's --hold-gpu-clock (luc3d_live_pose/live.py,
    GpuClock, while sets come): torch.cuda._sleep spins one block for about
    2 ms at 2.5 GHz (ROCm_CYCLES on ROCm, whose _sleep counts a fixed 100 MHz
    clock: CYCLES there spun 50 ms on the EVO-X2), its thread waits on a
    blocking event (no CPU core spinning), and spins again until stopped. --hold-clock-blocks spins
    that many at once, each from its own thread and stream, the same
    streams for every row (fixed_stream).
    """

    CYCLES = 5000000
    ROCM_CYCLES = 200000  # 2 ms, as campy-live's GpuClock (pull request 152)

    def __init__(self, blocks=1):
        self.blocks = blocks
        if getattr(torch.version, "hip", None):
            self.CYCLES = self.ROCM_CYCLES
        self.stop = threading.Event()
        self.threads = []
        self.spins = 0

    def start(self):
        self.stop.clear()
        self.spins = 0
        streams = [fixed_stream(f"hold-clock {i}") for i in range(self.blocks)]  # 0: the lowest priority
        self.threads = [threading.Thread(target=self._run, args=(stream,), daemon=True,
                                         name=f"hold-clock {i}") for i, stream in enumerate(streams)]
        for thread in self.threads:
            thread.start()

    def _run(self, stream):
        done = torch.cuda.Event(blocking=True)
        while not self.stop.is_set():
            with torch.cuda.stream(stream):
                torch.cuda._sleep(self.CYCLES)
            done.record(stream)
            done.synchronize()
            self.spins += 1

    def end(self):
        self.stop.set()
        for thread in self.threads:
            thread.join()
        return self.spins


class NvidiaClockLog:
    """nvidia-smi -lms through the timed sets: SM clock, power, P-state, throttle reasons."""

    FIELDS = ["clocks.sm", "power.draw", "pstate", "utilization.gpu", "temperature.gpu"]
    REASONS = ["clocks_event_reasons.active", "clocks_throttle_reasons.active"]

    def __init__(self, gpu, period_ms=200):
        self.gpu, self.period_ms = gpu, period_ms
        self.smi = shutil.which("nvidia-smi")
        self.fields = None
        if self.smi:
            for reason in self.REASONS:  # older drivers name it throttle, newer event
                fields = self.FIELDS + [reason]
                try:
                    out = subprocess.run([self.smi, "-i", gpu, "--query-gpu=" + ",".join(fields),
                                          "--format=csv,noheader,nounits"], capture_output=True,
                                         text=True, timeout=20)
                except (OSError, subprocess.TimeoutExpired):
                    break
                if out.returncode == 0 and "Field" not in out.stdout:
                    self.fields = fields
                    break
        self.proc = None
        self.lines = []

    def ok(self):
        return self.fields is not None

    def start(self):
        self.lines = []
        self.proc = subprocess.Popen(
            [self.smi, "-i", self.gpu, "--query-gpu=" + ",".join(self.fields),
             "--format=csv,noheader,nounits", "-lms", str(self.period_ms)],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
            creationflags=0x08000000 if os.name == "nt" else 0)  # no console window
        self.reader = threading.Thread(target=lambda: self.lines.extend(self.proc.stdout), daemon=True)
        self.reader.start()

    def end(self):
        self.proc.terminate()
        try:
            self.proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.proc.kill()
        self.reader.join(timeout=5)
        mhz, watts, util, temp, pstates, masks = [], [], [], [], {}, []
        for line in self.lines:
            cells = [c.strip() for c in line.split(",")]
            if len(cells) != len(self.fields):
                continue
            try:
                mhz.append(float(cells[0]))
                watts.append(float(cells[1]))
                util.append(float(cells[3]))
                temp.append(float(cells[4]))
                masks.append(int(cells[5], 16))
            except ValueError:
                continue
            pstates[cells[2]] = pstates.get(cells[2], 0) + 1
        if not mhz:
            return None
        reasons = {}
        for bit, name in THROTTLE_NAMES:
            n = sum(1 for m in masks if m & bit)
            if n:
                reasons[name] = round(n / len(masks), 3)
        return {"source": "nvidia-smi", "samples": len(mhz),
                "sm_mhz_p50": float(np.median(mhz)), "sm_mhz_min": min(mhz), "sm_mhz_max": max(mhz),
                "power_w_p50": float(np.median(watts)), "util_pct_p50": float(np.median(util)),
                "temp_c_max": max(temp), "pstates": pstates, "throttle_fraction": reasons}


class SysfsClockLog:
    """ROCm (amdgpu): the GPU clock from pp_dpm_sclk (the line marked *) and gpu_busy_percent."""

    def __init__(self, period_s=0.2):
        self.period_s = period_s
        self.dev = None
        for path in sorted(glob.glob("/sys/class/drm/card*/device/pp_dpm_sclk")):
            self.dev = os.path.dirname(path)
            break
        self.stop = threading.Event()

    def ok(self):
        return self.dev is not None

    def _read(self):
        mhz = busy = None
        with open(os.path.join(self.dev, "pp_dpm_sclk")) as f:
            for line in f:
                if line.rstrip().endswith("*"):
                    mhz = float(line.split()[1].lower().rstrip("mhz"))
        try:
            with open(os.path.join(self.dev, "gpu_busy_percent")) as f:
                busy = float(f.read())
        except OSError:
            pass
        return mhz, busy

    def start(self):
        self.samples = []
        self.stop.clear()

        def run():
            while not self.stop.wait(self.period_s):
                try:
                    self.samples.append(self._read())
                except (OSError, ValueError, IndexError):
                    pass
        self.thread = threading.Thread(target=run, daemon=True, name="clock-log")
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join()
        mhz = [m for m, _ in self.samples if m is not None]
        busy = [b for _, b in self.samples if b is not None]
        if not mhz:
            return None
        return {"source": "sysfs pp_dpm_sclk", "samples": len(mhz), "sm_mhz_p50": float(np.median(mhz)),
                "sm_mhz_min": min(mhz), "sm_mhz_max": max(mhz),
                "util_pct_p50": float(np.median(busy)) if busy else None}


class ZesClockLog:
    """Intel GPUs (xpu): the GPU clock and power from Level Zero Sysman (ze_loader, which Intel's driver installs).

    zesFrequencyGetState's actual clock and its throttle reasons, and the power from the energy counter, read
    every period_s in a thread. Sysman works on Windows too; nothing here sets the clock (there is no Intel
    --hold-clock).
    """

    FREQ_PROPERTIES, FREQ_STATE = 0x9, 0x1b  # zes_structure_type_t
    THROTTLE = {1: "avg_power", 2: "burst_power", 4: "current", 8: "thermal", 16: "psu", 32: "sw_range",
                64: "hw_range"}

    def __init__(self, period_s=0.2):
        import ctypes
        self.period_s, self.ct = period_s, ctypes
        self.freq = self.power = None
        self.stop = threading.Event()

        class State(ctypes.Structure):
            _fields_ = [("stype", ctypes.c_uint32), ("pNext", ctypes.c_void_p), ("voltage", ctypes.c_double),
                        ("request", ctypes.c_double), ("tdp", ctypes.c_double), ("efficient", ctypes.c_double),
                        ("actual", ctypes.c_double), ("throttle", ctypes.c_uint32)]

        class Props(ctypes.Structure):
            _fields_ = [("stype", ctypes.c_uint32), ("pNext", ctypes.c_void_p), ("type", ctypes.c_uint32),
                        ("onSubdevice", ctypes.c_uint8), ("subdeviceId", ctypes.c_uint32),
                        ("canControl", ctypes.c_uint8), ("throttleEvents", ctypes.c_uint8),
                        ("min", ctypes.c_double), ("max", ctypes.c_double)]

        class Energy(ctypes.Structure):
            _fields_ = [("energy", ctypes.c_uint64), ("timestamp", ctypes.c_uint64)]
        self.State, self.Energy = State, Energy
        try:
            os.environ.setdefault("ZES_ENABLE_SYSMAN", "1")
            ze = self.ze = ctypes.CDLL("ze_loader.dll" if os.name == "nt" else "libze_loader.so.1")
            if ze.zesInit(ctypes.c_uint32(0)) != 0:
                return
            n = ctypes.c_uint32(0)
            ze.zesDriverGet(ctypes.byref(n), None)
            drivers = (ctypes.c_void_p * n.value)()
            ze.zesDriverGet(ctypes.byref(n), drivers)
            device = None
            for d in drivers:
                m = ctypes.c_uint32(0)
                ze.zesDeviceGet(ctypes.c_void_p(d), ctypes.byref(m), None)
                if m.value:
                    devs = (ctypes.c_void_p * m.value)()
                    ze.zesDeviceGet(ctypes.c_void_p(d), ctypes.byref(m), devs)
                    device = devs[0]
                    break
            if device is None:
                return
            for enum, slot in ((ze.zesDeviceEnumFrequencyDomains, "freq"), (ze.zesDeviceEnumPowerDomains, "power")):
                n = ctypes.c_uint32(0)
                if enum(ctypes.c_void_p(device), ctypes.byref(n), None) != 0 or not n.value:
                    continue
                handles = (ctypes.c_void_p * n.value)()
                enum(ctypes.c_void_p(device), ctypes.byref(n), handles)
                pick = handles[0]
                if slot == "freq":
                    for h in handles:
                        props = Props(stype=self.FREQ_PROPERTIES)
                        if ze.zesFrequencyGetProperties(ctypes.c_void_p(h), ctypes.byref(props)) == 0 and \
                                props.type == 0:  # ZES_FREQ_DOMAIN_GPU
                            pick = h
                            break
                setattr(self, slot, pick)
        except (OSError, AttributeError):
            self.freq = None

    def ok(self):
        return self.freq is not None and self._read() is not None

    def _read(self):
        ct = self.ct
        state = self.State(stype=self.FREQ_STATE)
        if self.ze.zesFrequencyGetState(ct.c_void_p(self.freq), ct.byref(state)) != 0:
            return None
        e = self.Energy()
        energy = None
        if self.power is not None and self.ze.zesPowerGetEnergyCounter(ct.c_void_p(self.power), ct.byref(e)) == 0:
            energy = (e.energy, e.timestamp)
        return state.actual, state.request, state.throttle, energy

    def start(self):
        self.samples = []
        self.stop.clear()

        def run():
            while not self.stop.wait(self.period_s):
                r = self._read()
                if r is not None:
                    self.samples.append(r)
        self.thread = threading.Thread(target=run, daemon=True, name="clock-log")
        self.thread.start()

    def end(self):
        self.stop.set()
        self.thread.join()
        mhz = [a for a, _, _, _ in self.samples if a > 0]
        if not mhz:
            return None
        watts = []
        energies = [e for _, _, _, e in self.samples if e is not None]
        for (e0, t0), (e1, t1) in zip(energies, energies[1:]):
            if t1 > t0:
                watts.append((e1 - e0) / (t1 - t0))  # microjoules per microsecond = W
        reasons = {}
        for bit, name in self.THROTTLE.items():
            n = sum(1 for _, _, t, _ in self.samples if t & bit)
            if n:
                reasons[name] = round(n / len(self.samples), 3)
        return {"source": "Level Zero Sysman", "samples": len(mhz), "sm_mhz_p50": float(np.median(mhz)),
                "sm_mhz_min": min(mhz), "sm_mhz_max": max(mhz),
                "request_mhz_p50": float(np.median([r for _, r, _, _ in self.samples])),
                "power_w_p50": float(np.median(watts)) if watts else None, "throttle_fraction": reasons}


def make_clock_log(device):
    """The clock log for this device, or None (no nvidia-smi / sysfs / Level Zero, or not a GPU)."""
    if device.startswith("xpu"):
        log = ZesClockLog()
        return log if log.ok() else None
    if not device.startswith("cuda"):
        return None
    if torch.version.hip:
        log = SysfsClockLog()
    else:
        # nvidia-smi's numbering can differ from CUDA's: name the GPU by its UUID
        props = torch.cuda.get_device_properties(torch.cuda.current_device())
        uuid = str(getattr(props, "uuid", "") or "")
        gpu = (uuid if uuid.startswith("GPU-") else "GPU-" + uuid) if uuid else "0"
        log = NvidiaClockLog(gpu)
    return log if log.ok() else None


def wait_until(t):
    """Sleep until time.perf_counter() reaches t: sleep to 2 ms before, then spin."""
    while True:
        left = t - time.perf_counter()
        if left <= 0:
            return
        if left > 0.002:
            time.sleep(left - 0.002)


# --------------------------------------------------------------------------
# Timing
# --------------------------------------------------------------------------

def time_calls(fn, device, iters, warmup, pace=0.0, clock_log=None):
    """Time fn() with a device sync after each call.

    Returns first/second call times (new-shape cost), the latency list of
    `iters` calls made after `warmup` further untimed calls, the output, the
    number of timed calls that overran their slot (with pace, sets per
    second, the warmup and timed calls start one every 1/pace s) and
    clock_log's summary of the timed calls.
    """
    t0 = time.perf_counter()
    fn()
    synchronize(device)
    first = time.perf_counter() - t0

    t0 = time.perf_counter()
    out = fn()
    synchronize(device)
    second = time.perf_counter() - t0

    period = 1.0 / pace if pace else 0.0
    slot = time.perf_counter()

    def paced():
        nonlocal slot
        if period:
            wait_until(slot)
        t0 = time.perf_counter()
        result = fn()
        synchronize(device)
        t1 = time.perf_counter()
        # Next slot; a set that ran over starts the next one at once
        slot = max(slot + period, t1)
        return t0, t1, result

    for _ in range(warmup):
        paced() if period else fn()
    synchronize(device)

    lat = np.empty(iters)
    overruns = 0
    if clock_log is not None:
        clock_log.start()
    slot = time.perf_counter()
    try:
        for i in range(iters):
            t0, t1, out = paced()
            lat[i] = t1 - t0
            if period and lat[i] > period:
                overruns += 1
    finally:
        clock = clock_log.end() if clock_log is not None else None
    return first, second, lat, out, overruns, clock


def summarize(first, second, lat):
    ms = lat * 1e3
    return {
        "first_call_ms": first * 1e3,
        "second_call_ms": second * 1e3,
        "iters": int(len(ms)),
        "mean_ms": float(ms.mean()),
        "p50_ms": float(np.percentile(ms, 50)),
        "p95_ms": float(np.percentile(ms, 95)),
        "p99_ms": float(np.percentile(ms, 99)),
        "max_ms": float(ms.max()),
        "sets_per_s": float(1e3 / ms.mean()),
    }


# --------------------------------------------------------------------------
# One benchmark run
# --------------------------------------------------------------------------

def make_layers(c, ci, args, device, precision, k, memory_format="nchw"):
    """Build fresh backends/layers (use_fp16/use_compile are construction-time)."""
    cm_h = math.ceil(FRAME_H * c["scale"] / c["max_stride"]) * c["max_stride"] // c["output_stride"]
    cm_w = math.ceil(FRAME_W * c["scale"] / c["max_stride"]) * c["max_stride"] // c["output_stride"]
    fixed = args.fixed_crops
    # The same weights for the same size every row and run, so --engine-cache
    # holds one engine per size (the time doesn't depend on the weights)
    torch.manual_seed(args.seed)
    centroid_module = build_centroid_module(
        args.in_channels, c["filters"], args.filters_rate, c["max_stride"], c["output_stride"]
    )
    torch.manual_seed(args.seed + 1)
    instance_module = build_instance_module(
        args.in_channels, ci["filters"], args.filters_rate, ci["max_stride"],
        ci["output_stride"], args.nodes,
    )
    # Move the Lightning modules themselves: their forward sends the input to
    # self.device, which Lightning only updates when .to() is called on the
    # module, not when a parent module (the wrappers below) is moved.
    centroid_module.to(device)
    instance_module.to(device)
    if memory_format == "channels_last":
        centroid_module.to(memory_format=torch.channels_last)
        instance_module.to(memory_format=torch.channels_last)
    # --fixed-crops: the model as it is (FixedCrops cuts k crops per frame
    # whatever it finds; a TensorRT engine is made from the model itself)
    centroid_net = centroid_module if fixed else SyntheticCentroidPeaks(centroid_module, args.frames, cm_h, cm_w, k)
    instance_net = instance_module
    if precision == "fp16" and (device == "mps" or (device.startswith("xpu") and not fixed)):
        # (with --fixed-crops, FixedCrops autocasts on xpu itself, from use_fp16)
        kind = "mps" if device == "mps" else "xpu"
        centroid_net, instance_net = MPSAutocast(centroid_net, kind), MPSAutocast(instance_net, kind)
    # --fixed-crops records its own graph, of the whole set
    graphed = args.cuda_graphs and device.startswith("cuda") and not fixed
    if graphed:
        centroid_net = CUDAGraphed(centroid_net, precision == "fp16")
        instance_net = CUDAGraphed(instance_net, precision == "fp16")

    use_fp16 = precision == "fp16" and not graphed and (device.startswith("cuda") or (device.startswith("xpu") and fixed))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)  # TorchBackend's fp16/compile notices
        centroid_backend = TorchBackend(
            model=centroid_net, device=device, use_fp16=use_fp16,
            use_compile=args.compile, compile_mode="reduce-overhead",
        )
        instance_backend = TorchBackend(
            model=instance_net, device=device, use_fp16=use_fp16,
            use_compile=args.compile, compile_mode="reduce-overhead",
        )

    most = k if fixed else args.max_instances  # --fixed-crops: k crops per frame
    centroid_layer = CentroidLayer(
        backend=centroid_backend,
        output_stride=c["output_stride"],
        max_instances=most,
        max_stride=c["max_stride"],
        preprocess_config=PreprocessConfig(scale=c["scale"]),
        postprocess_config=PostprocessConfig(
            peak_threshold=0.2, refinement="integral", max_instances=most
        ),
    )
    instance_layer = CenteredInstanceLayer(
        backend=instance_backend,
        output_stride=ci["output_stride"],
        max_stride=ci["max_stride"],
        preprocess_config=PreprocessConfig(scale=1.0),
        postprocess_config=PostprocessConfig(peak_threshold=float("-inf"), refinement="integral"),
    )
    topdown = TopDownLayer(
        centroid_layer=centroid_layer,
        centered_instance_layer=instance_layer,
        crop_size=(ci["crop"], ci["crop"]),
    )
    return topdown, centroid_layer, instance_layer, centroid_module, instance_module


def trained_layers(c, ci, args, device, precision, k, memory_format="nchw"):
    """--trained: the model folders' TopDownLayer, as campy-live --model sleap makes it (TrainedTopDown)."""
    from sleap_nn.inference.predictor import Predictor

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        predictor = Predictor.from_model_paths([c["trained"], ci["trained"]], device=device, max_instances=k,
                                               peak_threshold=[0.2, 0.2])
    topdown = predictor.layer
    backends = (topdown.centroid_layer.backend, topdown.centered_instance_layer.backend)
    for backend in backends:
        backend.use_fp16 = precision == "fp16" and accelerator(device) is not None
        if memory_format == "channels_last":
            backend.model.to(memory_format=torch.channels_last)
    return (topdown, topdown.centroid_layer, topdown.centered_instance_layer) + tuple(b.model for b in backends)


def run_fixed(topdown, args, device, k, frames_host):
    """--fixed-crops: campy-live's FixedCrops on the layer, and a set as campy-live runs it."""
    fixed = _LIVE.FixedCrops(topdown, args.frames, device, k, graph=args.cuda_graphs and accelerator(device) is not None,
                             engine=args.engine, cache=args.engine_cache)

    def fn():
        return fixed.Predict(fixed.Upload(frames_host))
    return fixed, fn


def run_one(c, ci, args, device, precision, k, frames_host, what, memory_format="nchw",
            hold_clock=False, clock_log=None):
    """what: 'pipeline', 'centroid' or 'instance'. Returns a result dict."""
    make = trained_layers if "trained" in c else make_layers
    topdown, centroid_layer, instance_layer, centroid_module, instance_module = make(
        c, ci, args, device, precision, k, memory_format
    )
    n = args.frames
    fixed = None

    if args.fixed_crops:
        fixed, fn = run_fixed(topdown, args, device, k, frames_host)
    elif what == "instance":
        crops = torch.randint(0, 256, (n * k, 1, ci["crop"], ci["crop"]), dtype=torch.uint8).to(device)

        def fn():
            return instance_layer.predict(crops)  # noqa: F821 (deleted below, after the runs)
    else:
        layer = topdown if what == "pipeline" else centroid_layer

        def fn():
            x = frames_host.to(device, non_blocking=True)  # (N, H, W, 1) uint8
            return layer.predict(x)

    keeper = ClockKeeper(args.hold_clock_blocks) if hold_clock else None
    if keeper is not None:
        keeper.start()
    try:
        first, second, lat, out, overruns, clock = time_calls(
            fn, device, args.iters, args.warmup, args.pace, clock_log)
    finally:
        spins = keeper.end() if keeper is not None else None
    result = {"stage": what, "precision": precision, "memory_format": memory_format,
              "cuda_graphs": False, "crops_per_frame": k, "hold_clock": hold_clock,
              "pace_fps": args.pace or None}
    result.update(summarize(first, second, lat))
    if args.pace:
        result["overruns"] = overruns
    if clock is not None:
        result["gpu_clock"] = clock
    if keeper is not None:
        result["hold_clock_blocks"] = args.hold_clock_blocks
        result["hold_clock_spins"] = spins
    graphed = [m for m in (centroid_layer.backend.model, instance_layer.backend.model)
               if isinstance(m, CUDAGraphed) and m.graphs]
    if graphed:
        result["cuda_graphs"] = True
        result["cuda_graph_max_abs_diff"] = max(m.max_abs_diff for m in graphed)

    if fixed is not None:
        # campy-live's set: its graph and engines as made, and the crops each set ran
        result.update(fixed_crops=True, engine=fixed.engine, describe=fixed.Describe(),
                      crops_per_set=int(out["found_mask"].size), keypoints_shape=list(out["keypoints"].shape))
        if fixed.graph:
            result["cuda_graphs"] = True
            result["cuda_graph_max_abs_diff"] = fixed.max_abs_diff
        if fixed.engines:
            result["engines"] = [e.text for e in fixed.engines.values()]
            result["engine_made_s"] = sum(e.seconds for e in fixed.engines.values())
    else:
        # Check the shapes really were what we meant to time.
        if what in ("pipeline", "centroid"):
            n_centroids = int((~torch.isnan(out.pred_centroids).any(-1)).sum())
            result["centroids_found"] = n_centroids
            if n_centroids != n * k:
                result["warning"] = f"expected {n * k} centroids, found {n_centroids}"
        if what in ("pipeline", "instance"):
            result["keypoints_shape"] = list(out.pred_keypoints.shape)

    del topdown, centroid_layer, instance_layer, centroid_module, instance_module, fixed, fn, out
    if args.fixed_crops:
        if result.get("engine") == "compile":
            torch._dynamo.reset()  # each row's networks are new ones: keep clear of dynamo's recompile limit
        gc.collect()
        if device.startswith("cuda"):
            torch.cuda.empty_cache()  # the row's engines and graph pool, before the next row's
        elif device.startswith("xpu"):
            torch.xpu.empty_cache()
    return result


def model_stats(c, ci, args, k):
    """GFLOP per set and params for both models, counted on CPU."""
    stats = {}
    if c is not None:
        h = math.ceil(FRAME_H * c["scale"] / c["max_stride"]) * c["max_stride"]
        w = math.ceil(FRAME_W * c["scale"] / c["max_stride"]) * c["max_stride"]
        m = build_centroid_module(
            args.in_channels, c["filters"], args.filters_rate, c["max_stride"], c["output_stride"]
        )
        g, p = count_gflop_and_params(m, (args.frames, 1, args.in_channels, h, w))
        stats.update(centroid_input_hw=[h, w], centroid_gflop_per_set=g,
                     centroid_gflop_per_frame=g / args.frames, centroid_params=p)
    if ci is not None:
        m = build_instance_module(
            args.in_channels, ci["filters"], args.filters_rate, ci["max_stride"],
            ci["output_stride"], args.nodes,
        )
        g, p = count_gflop_and_params(m, (args.frames * k, 1, args.in_channels, ci["crop"], ci["crop"]))
        stats.update(instance_gflop_per_set=g, instance_gflop_per_crop=g / (args.frames * k),
                     instance_params=p)
    return stats


def centroid_label(c):
    if "trained" in c:
        return "trained " + os.path.basename(os.path.normpath(c["trained"]))
    return f"s{c['scale']:g} f{c['filters']} ms{c['max_stride']} os{c['output_stride']}"


def instance_label(ci):
    if "trained" in ci:
        return "trained " + os.path.basename(os.path.normpath(ci["trained"]))
    return f"crop{ci['crop']} f{ci['filters']} ms{ci['max_stride']} os{ci['output_stride']}"


def parse_rows(text, count):
    """--sweep-rows '0-15' or '3,7,20-23' -> sorted pair indices, each under count."""
    rows = set()
    for part in str(text).replace(" ", "").split(","):
        if not part:
            continue
        a, _, b = part.partition("-")
        try:
            first, last = int(a), int(b or a)
        except ValueError:
            sys.exit(f"--sweep-rows: not a list of rows: {text!r} (e.g. 0-15 or 3,7,20-23)")
        if first < 0 or last < first or last >= count:
            sys.exit(f"--sweep-rows: {part} is not within 0-{count - 1}")
        rows.update(range(first, last + 1))
    return sorted(rows)


# --------------------------------------------------------------------------
# Main
# --------------------------------------------------------------------------

def parse_args():
    p = argparse.ArgumentParser(
        description="Time random-weight SLEAP top-down models (sleap-nn) for live inference.",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("--device", default="auto", choices=["auto", "cuda", "xpu", "mps", "cpu"],
                   help="cuda is also the ROCm/HIP device; xpu an Intel GPU (PyTorch's xpu build)")
    p.add_argument("--precision", default="fp32,fp16",
                   help="comma list of fp32, fp16 (fp16 = autocast; skipped on cpu)")
    p.add_argument("--memory-format", default="auto",
                   help="auto (channels_last on Nvidia CUDA, nchw elsewhere), or a comma list "
                        "of nchw, channels_last (model weights and activations)")
    p.add_argument("--cuda-graphs", action="store_true",
                   help="cuda: replay each model's forward pass as a CUDA graph")
    p.add_argument("--hold-clock", default="off",
                   help="off, on, or off,on: keep one GPU block spinning at the lowest priority "
                        "so an NVIDIA GPU keeps its full clock (campy-live's --hold-gpu-clock)")
    p.add_argument("--hold-clock-blocks", type=int, default=1,
                   help="GPU blocks --hold-clock keeps spinning (campy-live: 4 while waiting; while sets come, 0-2 as the clock needs)")
    p.add_argument("--pace", type=float, default=0.0,
                   help="sets per second: start sets on this cadence, as live (0: back to back)")
    p.add_argument("--no-clock-log", action="store_true",
                   help="don't log the GPU's clock (nvidia-smi / sysfs) through each row")
    p.add_argument("--compile", action="store_true",
                   help="experimental: TorchBackend(use_compile=True, compile_mode='reduce-overhead')")
    p.add_argument("--fixed-crops", action="store_true",
                   help="time campy-live's own set (luc3d_live_pose/live.py FixedCrops): crops-per-frame crops per frame "
                        "whatever is found, fixed-shape peaks, with --cuda-graphs one graph per set; needs campy")
    p.add_argument("--engine", default="off", choices=["off", "auto", "compile", "tensorrt", "openvino"],
                   help="with --fixed-crops: the networks as compiled engines, as campy-live --engine (auto: "
                        "TensorRT on NVIDIA, torch.compile where only Triton is, OpenVINO on an Intel GPU)")
    p.add_argument("--engine-cache", default="",
                   help="--engine's built engines (default: campy-live's, ~/.cache/campy/engines)")
    p.add_argument("--cpus", default="none",
                   help="as campy-live --cpus (needs campy): auto puts this process on the performance cores and, "
                        "on Windows, off its GPU's interrupt CPU; or a list, e.g. 4-11; none leaves it")
    p.add_argument("--priority", default="auto", choices=["auto", "normal", "above_normal", "high"],
                   help="with --cpus, as campy-live --priority")
    p.add_argument("--trained", nargs=2, metavar=("CENTROID", "INSTANCE"), default=None,
                   help="with --fixed-crops: time these trained sleap-nn model folders instead of random sizes")
    p.add_argument("--iters", type=int, default=2000, help="timed sets per measurement")
    p.add_argument("--warmup", type=int, default=50,
                   help="untimed sets after the first two calls of each shape")
    p.add_argument("--frames", type=int, default=3, help="frames per set (cameras)")
    p.add_argument("--crops-per-frame", default="5",
                   help="comma list: centroids found (= crops) per frame, e.g. 1,2,3,4,5")
    p.add_argument("--max-instances", type=int, default=5, help="centroid layer cap")
    p.add_argument("--nodes", type=int, default=15, help="skeleton nodes")
    p.add_argument("--in-channels", type=int, default=1)
    p.add_argument("--filters-rate", type=float, default=2.0, help="both models")
    g = p.add_argument_group("centroid model (single-config mode)")
    g.add_argument("--centroid-scale", type=float, default=0.25, help="input scale")
    g.add_argument("--centroid-filters", type=int, default=16)
    g.add_argument("--centroid-max-stride", type=int, default=16)
    g.add_argument("--centroid-output-stride", type=int, default=4)
    g = p.add_argument_group("centered-instance model (single-config mode)")
    g.add_argument("--crop", type=int, default=192, help="crop size (square)")
    g.add_argument("--instance-filters", type=int, default=16)
    g.add_argument("--instance-max-stride", type=int, default=16)
    g.add_argument("--instance-output-stride", type=int, default=2)
    p.add_argument("--sweep", action="store_true",
                   help="preset sweep: centroid scale {0.25,0.5} x max_stride {16,32} x "
                        "output_stride {2,4}; centered-instance crop {192,256} x max_stride {16,32} "
                        "at --instance-output-stride; filters 16")
    p.add_argument("--stages", action="store_true",
                   help="also time each stage alone (implied by --sweep)")
    p.add_argument("--no-pipeline", action="store_true",
                   help="with --sweep: time stages only, skip the full pipeline for every pair")
    p.add_argument("--sweep-rows", default=None,
                   help="with --sweep: only these of the 32 pairs (0-31 in sweep order), e.g. 0-15")
    p.add_argument("--json", default=None, help="output JSON path (default: timestamped in cwd)")
    p.add_argument("--seed", type=int, default=0)
    return p.parse_args()


def main():
    global _LIVE
    args = parse_args()
    device = resolve_device(args.device)
    if args.engine != "off" and not args.fixed_crops:
        sys.exit("--engine: with --fixed-crops only (an engine is made for one input shape, as in campy-live)")
    if args.trained and not args.fixed_crops:
        sys.exit("--trained: with --fixed-crops only (a trained model's crop count follows the frames otherwise)")
    if args.trained and args.sweep:
        sys.exit("--trained or --sweep, not both")
    if args.fixed_crops and args.compile:
        sys.exit("--compile is sleap-nn's; with --fixed-crops use --engine compile")
    placed, skipped = None, []
    if args.fixed_crops or args.cpus != "none":
        try:
            from luc3d_live_pose import live as _LIVE
        except ImportError as e:
            sys.exit(f"--fixed-crops and --cpus use campy's own code: campy must be importable ({e})")
    if args.fixed_crops:
        asked = args.engine
        args.engine = _LIVE.FixedEngine.Choose(asked, device)  # eager, compile or tensorrt
        why = _LIVE.FixedEngine.Pick(device)[1] if asked == "auto" else None
        if why:
            skipped.append(f"--engine auto: {why}; so the networks run in torch")
        if args.engine == "compile" and not _INDUCTOR_DIR:
            os.environ["TORCHINDUCTOR_CACHE_DIR"] = os.path.join(_LIVE.FixedEngine.CacheDir(args.engine_cache),
                                                                 "inductor")
    if args.cpus != "none":
        placed, _ = _LIVE.PlaceSelf(argparse.Namespace(cpus=args.cpus, priority=args.priority, model="random",
                                                       device=device))
    torch.manual_seed(args.seed)
    precisions = [s.strip() for s in args.precision.split(",") if s.strip()]
    for prec in precisions:
        if prec not in ("fp32", "fp16"):
            sys.exit(f"--precision: unknown {prec!r} (use fp32 and/or fp16; bf16 is deliberately not offered)")
    memory_formats = [s.strip() for s in args.memory_format.split(",") if s.strip()]
    if memory_formats == ["auto"]:
        memory_formats = [default_memory_format(device)]
    for mf in memory_formats:
        if mf not in ("nchw", "channels_last"):
            sys.exit(f"--memory-format: unknown {mf!r} (use nchw and/or channels_last)")
    if device == "cpu" and "fp16" in precisions:
        precisions.remove("fp16")
        skipped.append("fp16 skipped on cpu")
    if args.cuda_graphs and args.compile:
        sys.exit("--cuda-graphs and --compile both capture graphs: choose one")
    if args.cuda_graphs and not (device.startswith("cuda") or (device.startswith("xpu") and args.fixed_crops)):
        skipped.append("--cuda-graphs ignored: cuda only (xpu: with --fixed-crops, one XPU graph per set)")
    if args.compile and device == "mps":
        skipped.append("--compile ignored on mps (sleap-nn's TorchBackend disables it)")
    holds = []
    for h in (s.strip() for s in args.hold_clock.split(",") if s.strip()):
        if h not in ("off", "on"):
            sys.exit(f"--hold-clock: unknown {h!r} (use off and/or on)")
        holds.append(h == "on")
    if True in holds and not (device.startswith("cuda") and hasattr(torch.cuda, "_sleep")):
        holds = [False]
        skipped.append("--hold-clock ignored: cuda only")
    clock_log = None if args.no_clock_log else make_clock_log(device)
    if clock_log is None and not args.no_clock_log and accelerator(device):
        skipped.append("GPU clock not logged: no nvidia-smi / pp_dpm_sclk / Level Zero Sysman found")
    ks = [int(s) for s in args.crops_per_frame.split(",")]
    if max(ks) > args.max_instances:
        sys.exit("--crops-per-frame cannot exceed --max-instances")

    pairs = None
    if args.trained:
        centroids, instances = [{"trained": args.trained[0]}], [{"trained": args.trained[1]}]
        stages, pipeline = False, True
    elif args.sweep:
        centroids = SWEEP_CENTROID
        instances = [dict(ci, output_stride=args.instance_output_stride) for ci in SWEEP_INSTANCE]
        # --fixed-crops: the whole set only (a stage alone isn't one of campy-live's sets)
        stages, pipeline = not args.fixed_crops, not args.no_pipeline
        if args.sweep_rows is not None:
            pairs = parse_rows(args.sweep_rows, len(centroids) * len(instances))
    else:
        centroids = [dict(scale=args.centroid_scale, filters=args.centroid_filters,
                          max_stride=args.centroid_max_stride,
                          output_stride=args.centroid_output_stride)]
        instances = [dict(crop=args.crop, filters=args.instance_filters,
                          max_stride=args.instance_max_stride,
                          output_stride=args.instance_output_stride)]
        stages, pipeline = args.stages, True

    env = {k: v for k, v in os.environ.items()
           if k.startswith(("HSA_", "MIOPEN_", "HIP_", "ROCR_", "AMD_", "PYTORCH_"))}
    header = {
        "date": datetime.now().isoformat(timespec="seconds"),
        "host": platform.node(),
        "python": sys.version.split()[0],
        "torch": torch.__version__,
        "torch_hip": torch.version.hip,
        "sleap_nn": sleap_nn.__version__,
        "device": device,
        "device_name": device_description(device),
        "env": env,
        "args": vars(args),
        "method": ("campy-live's FixedCrops (luc3d_live_pose/live.py) on sleap-nn's TopDownLayer: Upload and Predict, "
                   "K crops per frame whatever the centroid model finds, one CUDA graph per set with "
                   "--cuda-graphs, networks as --engine; results back in one copy and one wait"
                   if args.fixed_crops else
                   "sleap-nn TopDownLayer.predict (CentroidLayer + CenteredInstanceLayer on "
                   "TorchBackend) with random-weight models built from sleap-nn configs; centroid "
                   "confmaps replaced by K synthetic peaks per frame after the model runs, so the "
                   "crop count is fixed; device synchronized after every set"),
        "notes": skipped,
        "fixed_crops": args.fixed_crops,
        "engine": args.engine if args.fixed_crops else None,
        "cpus": placed,
    }
    print(f"sleap-nn {sleap_nn.__version__}, torch {torch.__version__}, device {device}: "
          f"{header['device_name']}")
    if env:
        print("env: " + " ".join(f"{k}={v}" for k, v in sorted(env.items())))
    for note in skipped:
        print(f"note: {note}")
    print(f"{args.frames} frames {FRAME_W}x{FRAME_H} uint8 per set, {args.nodes} nodes, "
          f"iters {args.iters}, warmup {args.warmup}, compile {args.compile}, "
          f"CUDA graphs {args.cuda_graphs and (device.startswith('cuda') or (device.startswith('xpu') and args.fixed_crops))}, "
          f"memory format {','.join(memory_formats)}, "
          f"hold clock {','.join('on' if h else 'off' for h in holds)}, "
          f"pace {f'{args.pace:g} sets/s' if args.pace else 'back to back'}, "
          f"clock log {clock_log.__class__.__name__ if clock_log else 'off'}"
          + (f", campy-live's fixed crops, engine {args.engine}" if args.fixed_crops else "")
          + (f", {placed}" if placed else ""))
    if args.fixed_crops:
        print("timing: campy-live's FixedCrops (upload, the set, results back); K crops per frame whatever is found")
    else:
        print("timing: sleap-nn TopDownLayer.predict; centroid confmaps -> K synthetic peaks/frame "
              "(model still runs) so crops are fixed")

    rng = np.random.default_rng(args.seed)
    frames_np = rng.integers(0, 256, (args.frames, FRAME_H, FRAME_W, 1), dtype=np.uint8)
    frames_host = torch.from_numpy(frames_np)
    if device.startswith("cuda"):
        frames_host = frames_host.pin_memory()
    elif device.startswith("xpu"):
        try:
            frames_host = frames_host.pin_memory()  # torch's xpu build pins for its own device
        except RuntimeError as e:
            skipped.append(f"frames not pinned on xpu ({e})")

    # (kind, centroid cfg or None, instance cfg or None)
    jobs = []
    if stages:
        jobs += [("centroid", c, instances[0]) for c in centroids]
        jobs += [("instance", centroids[0], ci) for ci in instances]
    if pipeline:
        every = [(c, ci) for c in centroids for ci in instances]
        jobs += [("pipeline", c, ci) for i, (c, ci) in enumerate(every) if pairs is None or i in pairs]

    results, failed = [], []
    stats_cache = {}
    t_start = time.perf_counter()
    for kind, c, ci in jobs:
        for k in ks:
            key = (centroid_label(c) if kind != "instance" else None,
                   instance_label(ci) if kind != "centroid" else None, k)
            if key not in stats_cache and "trained" in c:
                stats_cache[key] = {}
            if key not in stats_cache:
                stats_cache[key] = model_stats(
                    c if kind != "instance" else None, ci if kind != "centroid" else None, args, k
                )
            for prec in precisions:
                for mf in memory_formats:
                    for hold in holds:
                        try:
                            r = run_one(c, ci, args, device, prec, k, frames_host, kind, mf, hold, clock_log)
                        except (Exception, SystemExit) as e:
                            if not args.fixed_crops:
                                raise
                            # an engine that couldn't be made for this size: said, and the sweep goes on
                            failed.append({"centroid": dict(c), "instance": dict(ci), "crops_per_frame": k,
                                           "precision": prec, "error": f"{type(e).__name__}: {e}"})
                            print(f"!! {centroid_label(c)} + {instance_label(ci)}: {failed[-1]['error']}",
                                  flush=True)
                            continue
                        r["centroid"] = dict(c) if kind != "instance" else None
                        r["instance"] = dict(ci) if kind != "centroid" else None
                        r.update(stats_cache[key])
                        results.append(r)
                        print_row(r, header_needed=len(results) == 1)

    print(f"\ndone in {time.perf_counter() - t_start:.1f} s")
    print_table(results)

    out_path = args.json or f"sleap_infer_bench_{device}_{datetime.now():%Y%m%d_%H%M%S}.json"
    with open(out_path, "w") as f:
        f.write(strict_json_dumps({"header": header, "results": results, "failed": failed}, indent=2))
    print(f"wrote {out_path}")


COLUMNS = [
    ("stage", 8), ("centroid", 20), ("instance", 21), ("prec", 4), ("mem", 4), ("cg", 2), ("eng", 3), ("hc", 2),
    ("K", 2),
    ("GFLOP", 6), ("1st ms", 8), ("2nd ms", 7), ("p50", 7), ("p95", 7), ("p99", 7), ("max", 7), ("sets/s", 7),
    ("MHz", 5), ("W", 4), ("over", 4),
]


def row_cells(r):
    clock = r.get("gpu_clock")
    gflop = r.get("centroid_gflop_per_set", 0.0) * (r["stage"] != "instance") + \
        r.get("instance_gflop_per_set", 0.0) * (r["stage"] != "centroid")
    return [
        r["stage"],
        centroid_label(r["centroid"]) if r["centroid"] else "-",
        instance_label(r["instance"]) if r["instance"] else "-",
        r["precision"], "cl" if r.get("memory_format") == "channels_last" else "nchw",
        "y" if r.get("cuda_graphs") else "-",
        {"tensorrt": "trt", "compile": "cmp", "openvino": "ov", "eager": "fc"}.get(r.get("engine"), "-"),
        "y" if r.get("hold_clock") else "-",
        str(r["crops_per_frame"]), f"{gflop:.1f}",
        f"{r['first_call_ms']:.0f}", f"{r['second_call_ms']:.1f}",
        f"{r['p50_ms']:.2f}", f"{r['p95_ms']:.2f}", f"{r['p99_ms']:.2f}", f"{r['max_ms']:.2f}",
        f"{r['sets_per_s']:.1f}",
        f"{clock['sm_mhz_p50']:.0f}" if clock else "-",
        f"{clock['power_w_p50']:.0f}" if clock and clock.get("power_w_p50") is not None else "-",
        str(r["overruns"]) if "overruns" in r else "-",
    ]


def format_row(cells):
    return "  ".join(str(c).rjust(w) if i >= 3 else str(c).ljust(w)
                     for i, (c, (_, w)) in enumerate(zip(cells, COLUMNS)))


def print_row(r, header_needed):
    if header_needed:
        print()
        print(format_row([name for name, _ in COLUMNS]))
    print(format_row(row_cells(r)) + (f"  !! {r['warning']}" if "warning" in r else ""), flush=True)


def print_table(results):
    print("\nSummary (latency per set in ms; GFLOP per set; mem = memory format, cl = "
          "channels_last; cg = CUDA graphs; eng = --fixed-crops with an engine (trt TensorRT, cmp torch.compile) or "
          "OpenVINO (ov) or none (fc); hc = --hold-clock; K = crops per frame; 1st/2nd = "
          "first calls of the shape; MHz / W = median GPU clock and power over the timed sets; "
          "over = paced sets that ran over their slot):")
    print(format_row([name for name, _ in COLUMNS]))
    print("-" * (sum(w for _, w in COLUMNS) + 2 * (len(COLUMNS) - 1)))
    order = {"centroid": 0, "instance": 1, "pipeline": 2}
    for r in sorted(results, key=lambda r: (order[r["stage"]], r["p50_ms"])):
        print(format_row(row_cells(r)) + (f"  !! {r['warning']}" if "warning" in r else ""))


if __name__ == "__main__":
    main()
