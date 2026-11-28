"""Explicit automatic acceptance entry; never used by the default eye launcher.

The product host manager intentionally strips arbitrary environment variables,
so the fixture's own entry selects its injection before loading the normal
test Host. No product environment allowlist or game state is changed.
"""
from pathlib import Path
import os
import runpy

os.environ["C7_UI_DELAY_FIRST_COMMIT_MS"] = "2500"
os.environ["C7_UI_DELAY_FIRST_PREVIEW_MS"] = "2000"
os.environ["C7_UI_POST_COMMIT_VIEW_FAULT_MS"] = "5000"
runpy.run_path(str(Path(__file__).with_name("c7-ship-host.py")), run_name="__main__")
