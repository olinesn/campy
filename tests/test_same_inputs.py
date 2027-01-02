"""
The property tests' inputs under the ci profile (tests/conftest.py) are the same every run, whatever else of campy is loaded
in the process: a required check never goes red because other test files shared its worker, or a number changed elsewhere.
"""

import os, subprocess, sys

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

DRAWS = """
import hashlib, importlib, sys
for name in sys.argv[1:]:
	importlib.import_module(name)
import conftest
from hypothesis import given, strategies as st
seen = []
@given(st.integers(0, 10 ** 6), st.floats(0, 1000), st.text(max_size=8))
def draw(whole, number, text):
	seen.append((whole, number, text))
draw()
print(len(seen), hashlib.sha256(repr(seen).encode()).hexdigest())
"""


def drawn(*modules):
	env = dict(os.environ, PYTHONPATH=os.pathsep.join([REPO, os.path.join(REPO, "tests")]), HYPOTHESIS_PROFILE="ci")
	out = subprocess.run([sys.executable, "-c", DRAWS, *modules], env=env, cwd=REPO, capture_output=True, text=True, timeout=120)
	assert out.returncode == 0, out.stderr
	return out.stdout.split()


def test_the_inputs_dont_depend_on_what_else_is_loaded():
	alone = drawn()
	assert int(alone[0]) == 100
	assert drawn("campy.align", "campy.calibrate") == alone
