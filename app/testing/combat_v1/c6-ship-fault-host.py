"""Explicit automatic acceptance entry; never used by the default eye launcher.

The product host manager intentionally strips arbitrary environment variables,
so the fixture's own entry selects its injection before loading the normal
test Host. No product environment allowlist or game state is changed.
"""
from pathlib import Path
import os
import runpy

os.environ["C6_UI_DELAY_FIRST_COMMIT_MS"] = "65000"
os.environ["C6_UI_POST_COMMIT_VIEW_FAULT_MS"] = "12000"
runpy.run_path(str(Path(__file__).with_name("c6-ship-host.py")), run_name="__main__")
