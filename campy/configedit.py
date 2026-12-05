"""
Changes one top-level setting in a campy config file, and nothing else: every
other line stays as it was, comments, blank lines, order and line endings
(CRLF on a Windows rig's file) included. The setting's own comment, at the
end of its line, stays too.

campy-aim's "save gains" writes cameraGain this way (campy/aim.py). A YAML
library that writes the whole file again would drop its comments, which in a
rig profile say why each value is what it is.

    SetValue(path, "cameraGain", "[3, 4.5, 0]")

A value written over several lines (a block list, "- 3" on each line, or a
[...] list that goes on to the next lines) is replaced by the one line. A key
the file doesn't have is added at its end. The file is read back with YAML
before it replaces the old one: if the key's value isn't the one asked for,
or any other key's value changed, nothing is written (EditError).
"""

import os, re, tempfile

import yaml


class EditError(ValueError):
	"""The setting could not be changed as asked; the file is as it was."""


def SplitComment(text):
	# (value, comment) of the text after a key's colon: the comment from the first " #" outside quotes, with the
	# spaces before it, so that it is written back as it was
	quote = None
	for i, c in enumerate(text):
		if quote:
			if c == quote:
				quote = None
		elif c in "'\"":
			quote = c
		elif c == "#" and (i == 0 or text[i - 1] in " \t"):
			j = i
			while j > 0 and text[j - 1] in " \t":
				j -= 1
			return text[:j], text[j:]
	return text, ""


def Open(text):
	# How many [ and { are still open at the end of text (outside quotes)
	depth, quote = 0, None
	for c in text:
		if quote:
			if c == quote:
				quote = None
		elif c in "'\"":
			quote = c
		elif c in "[{":
			depth += 1
		elif c in "]}":
			depth -= 1
	return depth


def Body(line):
	# A line without its line ending
	return line.rstrip("\r\n")


def Find(lines, key):
	# The index of the line that sets key at the top level, or None
	pattern = re.compile(r"^(?:{0}|'{0}'|\"{0}\")[ \t]*:(?:[ \t]|$)".format(re.escape(key)))
	for i, line in enumerate(lines):
		if pattern.match(Body(line)):
			return i
	return None


def ValueLines(lines, i, value):
	# The index after the last line of the value that starts on line i (its own line, a flow list that goes on to
	# the next lines, or a block under it). Blank and comment lines after the value stay, as the next key's.
	end = i + 1
	value = SplitComment(value.lstrip(" \t"))[0]
	if value.strip():
		depth = Open(value)
		while depth > 0 and end < len(lines):
			depth += Open(SplitComment(Body(lines[end]))[0])
			end += 1
		return end
	j, last = i + 1, i + 1
	while j < len(lines):
		body = Body(lines[j])
		if body.strip() == "" or body.lstrip().startswith("#"):
			j += 1
			continue
		if body[0] in " \t" or body.startswith("-"):
			j += 1
			last = j
			continue
		break
	return last


def Newline(text):
	return "\r\n" if "\r\n" in text else "\n"


def Edited(text, key, value):
	"""
	text (a config file's) with key set to value (YAML, on one line), and the
	line number it is on. Everything else as it was.
	"""
	nl = Newline(text)
	lines = text.splitlines(keepends=True)
	i = Find(lines, key)
	if i is None:
		if lines and not lines[-1].endswith(("\n", "\r")):
			lines[-1] += nl
		lines.append("{}: {}{}".format(key, value, nl))
		return "".join(lines), len(lines)
	body = Body(lines[i])
	colon = body.index(":")
	head, rest = body[:colon + 1], body[colon + 1:]
	end = ValueLines(lines, i, rest)
	spaces = rest[:len(rest) - len(rest.lstrip(" \t"))] or " "
	# The comment on the key's own line is kept; one on a later line of the value goes with it
	_, comment = SplitComment(rest.lstrip(" \t"))
	if comment and comment[0] not in " \t":
		comment = " " + comment
	ending = lines[end - 1][len(Body(lines[end - 1])):] or nl
	lines[i:end] = ["{}{}{}{}{}".format(head, spaces, value, comment, ending)]
	return "".join(lines), i + 1


def Check(before, after, key, value):
	# The edit changed key to value and nothing else, as YAML reads the two
	try:
		old = yaml.safe_load(before) or {}
		new = yaml.safe_load(after) or {}
		wanted = yaml.safe_load(value)
	except yaml.YAMLError as e:
		raise EditError("{} {} would not be YAML campy can read: {}".format(key, value, e))
	if not isinstance(old, dict) or not isinstance(new, dict):
		raise EditError("the file is not a list of key: value lines")
	if new.get(key) != wanted:
		raise EditError("{} would read as {!r}, not {}".format(key, new.get(key), value))
	others = {k: v for k, v in old.items() if k != key}
	if {k: v for k, v in new.items() if k != key} != others:
		changed = sorted(k for k in set(others) | set(new) if k != key and others.get(k) != new.get(k))
		raise EditError("the change would also change {}".format(", ".join(map(str, changed))))


def SetValue(path, key, value):
	"""
	Sets key to value (YAML text on one line, e.g. "[3, 4.5, 0]") in the
	config file at path, keeping every other line. Returns the line it is on.
	Raises EditError, with the file unchanged, if YAML would not read the
	result as asked; OSError if the file can't be read or written.
	"""
	with open(path, "rb") as f:
		raw = f.read()
	bom = raw.startswith(b"\xef\xbb\xbf")
	text = raw.decode("utf-8-sig")
	after, line = Edited(text, key, value)
	Check(text, after, key, value)
	folder = os.path.dirname(os.path.abspath(path))
	fd, tmp = tempfile.mkstemp(prefix=".campy-edit-", suffix=".yaml", dir=folder)
	try:
		with os.fdopen(fd, "wb") as f:
			f.write((b"\xef\xbb\xbf" if bom else b"") + after.encode("utf-8"))
		try:
			os.chmod(tmp, os.stat(path).st_mode & 0o7777)
		except OSError:
			pass
		os.replace(tmp, path)
	except BaseException:
		try:
			os.remove(tmp)
		except OSError:
			pass
		raise
	return line
