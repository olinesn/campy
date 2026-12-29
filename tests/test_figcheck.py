"""tools/figcheck.py: finds labels that overlap or run off a drawing. The checks that draw need Chrome and are
skipped without it."""
import importlib.util
import os

import pytest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_spec = importlib.util.spec_from_file_location("figcheck", os.path.join(REPO, "tools", "figcheck.py"))
figcheck = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(figcheck)

needs_chrome = pytest.mark.skipif(figcheck.find_chrome() is None, reason="no Chrome or Chromium on this computer")

STYLE = "<style>text{font:14px sans-serif}</style>"


def _svg(texts, w=300, h=100):
    body = "".join(f'<text x="{x}" y="{y}">{t}</text>' for x, y, t in texts)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {h}" width="{w}" height="{h}">{STYLE}{body}</svg>'


def _write(folder, **svgs):
    for name, text in svgs.items():
        (folder / f"{name}.svg").write_text(text, encoding="utf-8")


def test_names_pick_drawings_by_pattern(tmp_path):
    _write(tmp_path, **{"hardware-a": _svg([]), "hardware-b": _svg([]), "lens": _svg([])})
    assert [n for n, _ in figcheck.drawings(str(tmp_path), [])] == ["hardware-a", "hardware-b", "lens"]
    assert [n for n, _ in figcheck.drawings(str(tmp_path), ["hardware-*"])] == ["hardware-a", "hardware-b"]
    assert [n for n, _ in figcheck.drawings(str(tmp_path), ["lens"])] == ["lens"]


def test_height_when_shown_900_wide():
    assert figcheck._height(_svg([], 450, 100)) == 200
    assert figcheck._height('<svg viewBox="0 0 300 150"></svg>') == 450


@needs_chrome
def test_finds_overlapping_labels_and_labels_off_the_drawing(tmp_path, capsys):
    _write(tmp_path,
           clean=_svg([(10, 30, "signal rail"), (10, 70, "ground rail")]),
           clash=_svg([(10, 30, "BNC cable"), (20, 32, "breakout"), (250, 70, "runs off the right edge")]))
    assert figcheck.main(["--dir", str(tmp_path)]) == 1
    out = capsys.readouterr().out.splitlines()
    assert sorted(out) == ['clash: outside the drawing: "runs off the right edge"',
                           'clash: overlap: "BNC cable" / "breakout"']


@needs_chrome
def test_clean_drawings_pass_and_get_contact_sheets(tmp_path, capsys):
    _write(tmp_path, clean=_svg([(10, 30, "signal rail"), (10, 70, "ground rail")]))
    assert figcheck.main(["--dir", str(tmp_path), "--sheets", str(tmp_path / "sheets")]) == 0
    assert "1 drawing: no text overlaps" in capsys.readouterr().out
    for theme in ("light", "dark"):
        assert (tmp_path / "sheets" / f"sheet-{theme}.png").stat().st_size > 0


def test_chrome_is_started_without_the_macos_keychain(tmp_path, monkeypatch):
    # Every start (the two contact sheets and the check), with no real Chrome, so that CI runs this
    started = []

    def run(args, **kwargs):
        started.append(args)
        return figcheck.subprocess.CompletedProcess(args, 0, stdout="FIGCHECK\n\nEND", stderr="")

    monkeypatch.setattr(figcheck.subprocess, "run", run)
    assert figcheck.check("chrome", [("clean", _svg([]))], str(tmp_path / "sheets")) == []
    assert len(started) == 3
    for args in started:
        assert "--use-mock-keychain" in args


def test_no_match_is_an_error(tmp_path):
    assert figcheck.main(["--dir", str(tmp_path), "nothing"]) == 2


def test_a_chrome_that_will_not_start_is_an_error_not_a_pass(tmp_path, monkeypatch):
    _write(tmp_path, clean=_svg([(10, 30, "signal rail")]))
    monkeypatch.setenv("CHROME", str(tmp_path / "no-such-chrome"))
    assert figcheck.main(["--dir", str(tmp_path)]) == 2
