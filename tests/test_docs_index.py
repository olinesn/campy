"""
The docs' index (docs/README.md) lists every command campy installs, under
"## Commands", one bullet each with a link to its guide. The list in README.md
it replaced had silently lost 4 of the 29 commands in setup.py (campy-syncmatch,
campy-watch, campy-calibrate, campy-train-check): these tests keep the two in
step both ways, so a new command can't be left out and a renamed or removed one
can't stay listed. The live programs (campy-live, campy-live-view,
campy-live-flag, campy-watch, campy-ephys) are LUC3D-LIVE's: their entry points
are read from its installed packages, which campy's tests need anyway.
"""

import ast, importlib.metadata, os, re

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETUP = os.path.join(REPO, "setup.py")
INDEX = os.path.join(REPO, "docs", "README.md")


def read(path):
	with open(path, encoding="utf-8") as f:
		return f.read()


def installed_commands(setup_text):
	# The console_scripts names in setup.py's entry_points, read from the file itself (not from
	# importlib.metadata: that is only right when campy was installed from this checkout, and a fresh clone
	# hasn't been)
	for node in ast.walk(ast.parse(setup_text)):
		if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "setup":
			for keyword in node.keywords:
				if keyword.arg == "entry_points":
					scripts = ast.literal_eval(keyword.value)["console_scripts"]
					return {script.split("=")[0].strip() for script in scripts}
	raise AssertionError("setup.py has no setup(entry_points=...): has campy's packaging moved?")


def luc3d_live_commands():
	# The commands LUC3D-LIVE's installed packages (luc3d-live, luc3d-live-pose, luc3d-live-ephys) put on the path,
	# but its own luc3d-live (registering the modules), which its README covers
	return {ep.name for ep in importlib.metadata.entry_points(group="console_scripts")
		if ep.dist is not None and ep.dist.name.lower().replace("_", "-").startswith("luc3d-live")} - {"luc3d-live"}


def all_installed(setup_text):
	return installed_commands(setup_text) | luc3d_live_commands()


def commands_section(index_text):
	# From "## Commands" to the next "## " heading
	parts = re.split(r"^## Commands[ \t]*$", index_text, flags=re.M)
	assert len(parts) == 2, "docs/README.md should have one \"## Commands\" heading, the list of campy's commands"
	return re.split(r"^## ", parts[1], flags=re.M)[0]


def listed_commands(index_text):
	# A bullet's own commands are the backticked names before its first ": ", as in
	# "- `campy-align`, `campy-synctest`: put every camera on ...". Names further on are other commands the
	# line mentions (`campy-live` in campy-watch's line, `bench` in campy-ephys's), not commands it lists, so a
	# command only mentioned in another's line counts as missing
	listed = {}
	for line in commands_section(index_text).splitlines():
		if line.startswith("- ") and ": " in line:
			for name in re.findall(r"`([^`]+)`", line[2:line.index(": ")]):
				listed[name] = line
	return listed


def missing_from_index(setup_text, index_text):
	return sorted(all_installed(setup_text) - set(listed_commands(index_text)))


def not_installed(setup_text, index_text):
	return sorted(set(listed_commands(index_text)) - all_installed(setup_text))


def test_every_installed_command_is_in_the_docs_index():
	missing = missing_from_index(read(SETUP), read(INDEX))
	assert missing == [], ("setup.py installs {} but docs/README.md's \"## Commands\" list has no bullet for it: add "
		"one there, \"- `command`: what it does ([Its guide](page.md))\", beside the commands it goes with"
		.format(", ".join(missing)))


def test_every_listed_command_is_installed():
	gone = not_installed(read(SETUP), read(INDEX))
	assert gone == [], ("docs/README.md's \"## Commands\" list names {}, which setup.py's entry_points don't "
		"install: renamed or removed? Change or remove its bullet".format(", ".join(gone)))


def test_commands_are_read_from_the_real_files():
	# A check that read nothing would pass: both sides must hold the commands a beginner starts with
	assert {"campy-acquire", "campy-config"} <= installed_commands(read(SETUP))
	assert {"campy-live", "campy-live-view", "campy-ephys"} <= luc3d_live_commands()
	assert {"campy-acquire", "campy-config", "campy-live"} <= set(listed_commands(read(INDEX)))


# ------------------------------------------------------------------ the checks catch a broken copy

def without_bullet(index_text, command):
	# A copy of docs/README.md with the bullet that lists only this command removed
	lines = index_text.splitlines(keepends=True)
	kept = [line for line in lines if not line.startswith("- `{}`: ".format(command))]
	assert len(kept) == len(lines) - 1, "docs/README.md should have one bullet for {} alone".format(command)
	return "".join(kept)


@pytest.mark.parametrize("command", ["campy-acquire", "campy-syncmatch", "campy-ephys"])
def test_a_deleted_bullet_is_caught(command):
	broken = without_bullet(read(INDEX), command)
	assert missing_from_index(read(SETUP), broken) == [command]
	assert not_installed(read(SETUP), broken) == []


def test_a_command_named_only_in_another_line_is_caught():
	# campy-live is named in campy-watch's line too: that doesn't count as listing it
	broken = without_bullet(read(INDEX), "campy-live")
	assert "`campy-live`" in commands_section(broken)
	assert missing_from_index(read(SETUP), broken) == ["campy-live"]


def test_a_new_entry_point_is_caught():
	setup_text = read(SETUP)
	broken = setup_text.replace('"campy-acquire = campy.campy:Main",',
		'"campy-acquire = campy.campy:Main",\n\t\t\t"campy-made-up = campy.madeup:Main",', 1)
	assert broken != setup_text
	assert missing_from_index(broken, read(INDEX)) == ["campy-made-up"]


def test_a_removed_entry_point_is_caught():
	setup_text = read(SETUP)
	broken = setup_text.replace('\t\t\t"campy-syncmatch = campy.syncmatch:Main",\n', "", 1)
	assert broken != setup_text
	assert not_installed(broken, read(INDEX)) == ["campy-syncmatch"]
	assert missing_from_index(broken, read(INDEX)) == []
