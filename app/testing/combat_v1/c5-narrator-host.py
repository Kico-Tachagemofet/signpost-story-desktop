"""Electron-only test entry: production NarratorService, fixed adapter/dice.

There is no polling narrator or fake host narration writer. Host's production
runtime dispatch, NarratorService worker, validation and state/events commit run
unchanged. Only the random source and model adapter are deterministic fixtures.
This entry never constructs an external model adapter.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service import main as service_main
from service.host import Host
from service.model_layer import FakeAdapter
from service.narrator import NarratorService
from service.combat_runtime.probes.production_narrator_smoke import OUTPUT
from service.combat_runtime.probes.advance_flow_smoke import ScriptRandom


class FixedDiceHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runtime_random = ScriptRandom()


def attach_production_narrator(host):
    scenario = os.environ.get("DND_C5_NARRATOR_SCENARIO", "fail_once")
    if scenario not in ("fail_once", "always_ok"):
        raise ValueError("Unknown isolated narrator scenario")
    responses = []
    if scenario == "fail_once":
        responses.append({"status": "failed", "error": {"kind": "auth", "detail": "C5 isolated fixture: first call fails"}, "delay_ms": 500})
    responses.append({"output": OUTPUT, "delay_ms": 900})
    return NarratorService(host, FakeAdapter(responses=responses), repair_retries=0, transport_retries=0)


def main(argv=None):
    service_main.Host = FixedDiceHost
    service_main.NarratorService = attach_production_narrator
    return service_main.main(argv)


if __name__ == "__main__":
    sys.exit(main())
