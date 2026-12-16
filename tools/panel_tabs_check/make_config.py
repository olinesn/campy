# An emulated-camera config for a real panel, made with campy's own test helpers (for tabcheck.mjs)
#   python make_config.py <campy folder> <scratch folder>   prints the config's path
import pathlib
import sys

sys.path.insert(0, sys.argv[1] + "/tests")
import test_session # noqa: E402 (from the campy folder's tests)

out = pathlib.Path(sys.argv[2])
home = out / "home"
home.mkdir(parents=True, exist_ok=True)
config, clips = test_session.emu_session(out, home, 5)
print(config)
