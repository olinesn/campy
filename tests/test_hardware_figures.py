"""tools/hardware_figures.py: the drawings in docs/images/hardware-*.svg, their alt text in docs/hardware.md and
the copies inside docs/hardware-guide.html are what the script makes. After changing the script, run it
(python3 tools/hardware_figures.py) and commit what it writes; never edit its output by hand."""
import glob
import os
import shutil
import subprocess
import sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(REPO, "docs")


def _read(path):
    with open(path, encoding="utf-8") as fh:  # universal newlines: a Windows checkout may have CRLF
        return fh.read()


def _copy(tmp_path):
    """The script and the files it writes, in a copy of the repo's layout; returns those files, relative to docs."""
    (tmp_path / "tools").mkdir()
    (tmp_path / "docs" / "images").mkdir(parents=True)
    shutil.copy(os.path.join(REPO, "tools", "hardware_figures.py"), tmp_path / "tools")
    files = ["hardware.md", "hardware-guide.html"] + sorted(
        os.path.join("images", os.path.basename(p)) for p in glob.glob(os.path.join(DOCS, "images", "hardware-*.svg")))
    for rel in files:
        shutil.copy(os.path.join(DOCS, rel), tmp_path / "docs" / rel)
    return files


def _run(tmp_path):
    return subprocess.run([sys.executable, str(tmp_path / "tools" / "hardware_figures.py")],
                          capture_output=True, text=True)


def test_pages_are_what_the_script_makes(tmp_path):
    files = _copy(tmp_path)
    r = _run(tmp_path)
    assert r.returncode == 0, r.stderr
    made = sorted(os.path.join("images", os.path.basename(p))
                  for p in glob.glob(str(tmp_path / "docs" / "images" / "hardware-*.svg")))
    assert made == files[2:], "the script makes other drawings than docs/images holds: run it and commit them"
    stale = [rel for rel in files if _read(tmp_path / "docs" / rel) != _read(os.path.join(DOCS, rel))]
    assert not stale, f"not what tools/hardware_figures.py makes (run it and commit): {stale}"


def test_a_lost_guide_comment_stops_the_script(tmp_path):
    _copy(tmp_path)
    guide = tmp_path / "docs" / "hardware-guide.html"
    guide.write_text(_read(guide).replace("<!-- /hardware_figures.py: rig -->", ""), encoding="utf-8")
    r = _run(tmp_path)
    assert r.returncode != 0 and "hardware_figures.py: rig" in r.stderr


def test_a_lost_image_stops_the_script(tmp_path):
    _copy(tmp_path)
    md = tmp_path / "docs" / "hardware.md"
    md.write_text(_read(md).replace("(images/hardware-usb.svg)", "(images/other.svg)"), encoding="utf-8")
    r = _run(tmp_path)
    assert r.returncode != 0 and "hardware-usb.svg" in r.stderr
