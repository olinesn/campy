"""Check, without installing anything, that each platform's PyTorch lines in docs/quickstart.md still give a torch and
a torchvision of the same build.

    python3 tools/quickstart_retest/torch_check.py docs/quickstart.md [--platform linux-amd ...]

For each platform it takes step 1's PyTorch lines from the page (quickstart_commands.py) and resolves them one after
the other with `uv pip compile`, as pip would install them: each line from its own --index-url (PyPI when it has
none), with what the lines before it installed kept as they are. Then it compares the build of torch and torchvision:
plain (PyPI's), cuNNN, rocmN.N or cpu. A torch from PyTorch's ROCm index with PyPI's CUDA torchvision is what broke
the Quickstart on 20 December 2026 (pull request 762): campy-live then stops with "operator torchvision::nms does not
exist". The build families are compared, not the whole tags: PyTorch's own ROCm 10.2 pair is torch +rocm10.2 with
torchvision +rocm10.0.

Needs uv (https://docs.astral.sh/uv/) and the network. Exit 0: every platform passes; 1: a platform's pair differs or
lacks one of the two; 2: the page or uv failed.
"""
import argparse
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import quickstart_commands as qc  # noqa: E402

# uv's --python-platform for each of the page's platforms, and the Python the page's environments use
UV_PLATFORM = {
	"mac": "aarch64-apple-darwin",
	"windows-nvidia": "x86_64-pc-windows-msvc",
	"windows-cpu": "x86_64-pc-windows-msvc",
	"linux-nvidia": "x86_64-manylinux_2_28",
	"linux-amd": "x86_64-manylinux_2_28",
}
PYTHON = "3.12"
PYPI = "https://pypi.org/simple"


def PipLine(line):
	# `pip install <requirements> [--index-url URL]` -> (requirements, index URL or None)
	words = shlex.split(line)
	if words[:2] != ["pip", "install"]:
		raise qc.PageError("not a `pip install` line: %r" % line)
	reqs, index, i = [], None, 2
	while i < len(words):
		w = words[i]
		if w in ("--index-url", "-i"):
			index, i = words[i + 1], i + 2
		elif w.startswith("--index-url="):
			index, i = w.split("=", 1)[1], i + 1
		elif w.startswith("-"):
			raise qc.PageError("option %s in %r: the check doesn't know it" % (w, line))
		else:
			reqs.append(w)
			i += 1
	return reqs, index


def Name(name):
	return re.sub(r"[-_.]+", "-", name).lower()


def ParseCompiled(text):
	# uv pip compile's output -> {name: version}
	got = {}
	for line in text.splitlines():
		m = re.match(r"^([A-Za-z0-9][A-Za-z0-9._-]*)==(\S+)", line.strip())
		if m:
			got[Name(m.group(1))] = m.group(2)
	return got


def UvCompile(reqs, constraints, index, platform):
	# Resolves `reqs` from `index` alone, with `constraints` ({name: version}) kept; {name: version}
	cmd = ["uv", "pip", "compile", "-", "--python-version", PYTHON, "--python-platform", UV_PLATFORM[platform],
		"--index-url", index or PYPI, "--no-header", "--no-annotate", "--quiet"]
	stdin = "\n".join(reqs) + "\n"
	cfile = None
	if constraints:
		import tempfile
		cfile = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
		# Already installed: its public version (a local +tag matches any index's build of it, as pip sees it)
		cfile.write("".join("%s==%s\n" % (n, v.split("+")[0]) for n, v in constraints.items()))
		cfile.close()
		cmd += ["--constraint", cfile.name]
	env = dict(os.environ)
	if platform == "mac":
		env.setdefault("MACOSX_DEPLOYMENT_TARGET", "14.0")   # torch's macOS wheels need 14 or later
	try:
		out = subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=env, timeout=600)
	finally:
		if cfile:
			os.unlink(cfile.name)
	if out.returncode != 0:
		raise RuntimeError("uv pip compile failed for %s (%s):\n%s" % (reqs, index or "PyPI", out.stderr.strip()))
	return ParseCompiled(out.stdout)


def Installed(lines, platform, compile_fn=UvCompile):
	# Each line in turn, as pip would: new packages from the line's index, the earlier lines' packages kept
	installed = {}
	for line in lines:
		reqs, index = PipLine(line)
		got = compile_fn(reqs, dict(installed), index, platform)
		for name, version in got.items():
			installed.setdefault(name, version)
	return installed


def Build(version):
	# "2.14.1+rocm7.14" -> "rocm"; "0.26.0+cu128" -> "cu"; "2.16.0" -> "" (PyPI's own build)
	tag = version.split("+", 1)[1] if "+" in version else ""
	return re.match(r"[a-z]*", tag).group(0)


def Check(page_text, platform, compile_fn=UvCompile):
	# (ok, message) for one platform
	lines = qc.Commands(page_text, platform)["torch"]
	got = Installed(lines, platform, compile_fn)
	torch, vision = got.get("torch"), got.get("torchvision")
	if not torch or not vision:
		return False, "%s: torch %s, torchvision %s: one is missing" % (platform, torch, vision)
	what = "%s: torch %s, torchvision %s" % (platform, torch, vision)
	if Build(torch) != Build(vision):
		return False, what + ": different builds (%s and %s)" % (Build(torch) or "PyPI's", Build(vision) or "PyPI's")
	return True, what


def main(argv=None):
	ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
	ap.add_argument("page", help="the Quickstart page, docs/quickstart.md")
	ap.add_argument("--platform", action="append", choices=sorted(UV_PLATFORM), help="default: every platform")
	a = ap.parse_args(argv)
	with open(a.page, encoding="utf-8") as f:
		text = f.read()
	failed = False
	for platform in a.platform or sorted(UV_PLATFORM):
		try:
			ok, message = Check(text, platform)
		except (qc.PageError, RuntimeError, subprocess.TimeoutExpired) as e:
			print("ERROR  %s: %s" % (platform, e))
			return 2
		print(("ok     " if ok else "FAILED ") + message)
		failed |= not ok
	return 1 if failed else 0


if __name__ == "__main__":
	sys.exit(main())
