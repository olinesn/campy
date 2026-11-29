"""metadata.csv's text: written as UTF-8 on every computer, and one written before that on Windows (cp1252) still read."""

import csv

from campy import align, manifest, newfiles, post, segments
from campy.cameras import unicam

FOLDER_NAME = "Mäuse µ-scope"


def test_metadata_csv_is_written_as_utf8(tmp_path):
	# Windows' own encoding is cp1252: the file has to say é, ü and µ the same on every computer that reads it
	folder = tmp_path / FOLDER_NAME
	cam_params = {"videoFolder": str(folder), "cameraName": "Camera0", "frameRate": 30, "note": "Kühn's rig"}
	unicam.WriteMetadata(cam_params)
	text = (folder / "Camera0" / "metadata.csv").read_bytes().decode("utf-8")
	assert FOLDER_NAME in text and "Kühn's rig" in text


def old_windows_metadata(folder, closed=True):
	# As campy on Windows wrote it before: QUOTE_ALL rows, in cp1252
	folder.mkdir(parents=True)
	rows = [("videoFolder", "D:\\data\\" + FOLDER_NAME), ("cameraName", "Camera0"), ("frameRate", 30)]
	if closed:
		rows.append(("framesWritten", 120))
	with open(folder / "metadata.csv", "w", newline="", encoding="cp1252") as f:
		csv.writer(f, quoting=csv.QUOTE_ALL).writerows(rows)
	return folder


def test_an_old_windows_metadata_csv_is_read_by_every_reader(tmp_path):
	folder = old_windows_metadata(tmp_path / "rec" / "Camera0")
	path = str(folder / "metadata.csv")
	assert segments.Closed(str(folder)) is True
	assert segments.FrameRate(str(folder)) == 30.0
	assert not segments.Closed(str(old_windows_metadata(tmp_path / "rec2" / "Camera0", closed=False)))
	for read in (align.ReadMetadata, post.Metadata, manifest.ReadMetadata):
		meta = read(path)
		assert meta["videoFolder"] == "D:\\data\\" + FOLDER_NAME, read
		assert str(meta["frameRate"]) == "30", read


def test_a_utf8_metadata_csv_reads_back_the_same(tmp_path):
	folder = tmp_path / FOLDER_NAME
	unicam.WriteMetadata({"videoFolder": str(folder), "cameraName": "Camera0", "frameRate": 30})
	path = str(folder / "Camera0" / "metadata.csv")
	for read in (align.ReadMetadata, post.Metadata, manifest.ReadMetadata):
		assert read(path)["videoFolder"] == str(folder), read
	assert segments.FrameRate(str(folder / "Camera0")) == 30.0
	assert newfiles.ReadMetadataText(path).read().startswith('"videoFolder"')
