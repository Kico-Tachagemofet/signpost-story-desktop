"""Isolated ship UI entry: production Host, fixed dice and no external model.

No game is created here and no state is patched during play. The launcher uses
the real surveyed-map preparation entry before starting this production host.
"""
from __future__ import annotations

from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service import main as service_main
from service.host import Host
from service.model_layer import FakeAdapter
from service.narrator import NarratorService
from service.combat_runtime.probes.advance_flow_smoke import ScriptRandom
from service.combat_runtime.probes.production_narrator_smoke import OUTPUT


class FixedDiceHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runtime_random = ScriptRandom()


def attach_production_narrator(host):
    return NarratorService(host, FakeAdapter(responses=[{"output": OUTPUT}]),
                           repair_retries=0, transport_retries=0)


def main(argv=None):
    service_main.Host = FixedDiceHost
    service_main.NarratorService = attach_production_narrator
    return service_main.main(argv)


if __name__ == "__main__":
    sys.exit(main())
