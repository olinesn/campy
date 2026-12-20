"""The Quickstart's pictures (docs/images/quickstart-*): each one the page links is there, each drawing reads in light
and dark, the drawing of campy-live's last line is what tools/quickstart_done_line.py makes and has the numbers
step 4 quotes, and no picture's text holds a path into someone's home folder."""
import importlib.util
import os
import re
import xml.etree.ElementTree as ET

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(REPO, "docs")
PAGE = os.path.join(DOCS, "quickstart.md")


def _read(path):
	with open(path, encoding="utf-8") as fh:  # universal newlines: a Windows checkout may have CRLF
		return fh.read()


def _images():
	return re.findall(r"!\[[^\]]+\]\((images/quickstart-[^)]+)\)", _read(PAGE))


def _drawings():
	return [rel for rel in _images() if rel.endswith(".svg")]


def test_every_picture_the_page_links_is_there():
	images = _images()
	assert len(images) >= 5, images
	missing = [rel for rel in images if not os.path.isfile(os.path.join(DOCS, rel))]
	assert not missing, missing
	on_disk = {"images/" + f for f in os.listdir(os.path.join(DOCS, "images")) if f.startswith("quickstart-")}
	assert on_disk == set(images), "a quickstart picture the page doesn't link, or links twice: {}".format(
		sorted(on_disk ^ set(images)))


def test_each_picture_has_alt_text_that_describes_it():
	for alt in re.findall(r"!\[([^\]]+)\]\(images/quickstart-", _read(PAGE)):
		assert len(alt) > 150, alt


def test_drawings_are_svg_with_a_label_and_a_dark_mode():
	for rel in _drawings():
		text = _read(os.path.join(DOCS, rel))
		root = ET.fromstring(text)
		assert root.tag.endswith("svg") and root.get("role") == "img", rel
		assert len(root.get("aria-label", "")) > 150, rel
		assert "prefers-color-scheme: dark" in text, rel


def _done_line_module():
	spec = importlib.util.spec_from_file_location("quickstart_done_line", os.path.join(REPO, "tools", "quickstart_done_line.py"))
	module = importlib.util.module_from_spec(spec)
	spec.loader.exec_module(module)
	return module


def test_done_line_drawing_is_what_the_script_makes():
	made = _done_line_module().Svg()
	assert made == _read(os.path.join(DOCS, "images", "quickstart-done-line.svg")), \
		"run python3 tools/quickstart_done_line.py and commit what it writes"


def test_done_line_drawing_has_the_numbers_step_4_quotes():
	# Step 4 quotes the start of the Windows run's line; the drawing shows the whole line, in three rows
	page = _read(PAGE)
	quoted = re.search(r"RTX 4000 Ada, without a compiled copy: `([^`]+)`", page)
	assert quoted, "step 4 no longer quotes the Windows machine's line: update the drawing and this test"
	svg = re.sub(r"<[^>]+>", "", _read(os.path.join(DOCS, "images", "quickstart-done-line.svg")))
	for part in re.split(r"[;,] ", quoted.group(1)):
		assert part in svg, part


def test_no_picture_text_holds_a_home_folder():
	for rel in _drawings():
		text = _read(os.path.join(DOCS, rel))
		assert not re.search(r"[A-Za-z]:\\Users\\|/Users/|/home/", text), rel
