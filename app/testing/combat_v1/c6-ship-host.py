"""C6 isolated UI fixture: real Host, installed scenes, fixed dice/FakeAdapter.

With the explicit delay flag, only the first mechanical commit in a process is
held for 65 seconds. The production worker/status path handles it; no save, resource,
position, request result or response is altered by the fixture.
"""
from __future__ import annotations
from pathlib import Path
import sys
import time
import os

REPO = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(REPO))
from service import main as service_main
from service.host import Host, HostError
from service.model_layer import FakeAdapter
from service.narrator import NarratorService
from service.combat_runtime.probes.advance_flow_smoke import ScriptRandom
from service.combat_runtime.probes.production_narrator_smoke import OUTPUT


class FixedDiceDelayedHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runtime_random = ScriptRandom()
        self.c6_delayed_request = None
        self.c6_delay_ms = int(os.environ.get("C6_UI_DELAY_FIRST_COMMIT_MS", "0"))
        self.c6_fault_ms = int(os.environ.get("C6_UI_POST_COMMIT_VIEW_FAULT_MS", "0"))
        self.c6_view_fault_until = 0
        if self.c6_delay_ms not in (0, 65000):
            raise ValueError("C6 fixture delay must be disabled or exactly 65000 ms")
        if self.c6_fault_ms not in (0, 12000) or self.c6_fault_ms and not self.c6_delay_ms:
            raise ValueError("C6 view fault requires the explicit delayed automatic fixture")

    def runtime_commit(self, body):
        delayed = bool(self.c6_delay_ms and self.c6_delayed_request is None)
        if delayed:
            self.c6_delayed_request = body.get("request_id")
            print("C6_FIXTURE_DELAY_BEGIN " + str(self.c6_delayed_request), flush=True)
            time.sleep(self.c6_delay_ms / 1000)
            print("C6_FIXTURE_DELAY_END " + str(self.c6_delayed_request), flush=True)
        result = super().runtime_commit(body)
        if delayed and self.c6_fault_ms:
            self.c6_view_fault_until = time.monotonic() + self.c6_fault_ms / 1000
            print("C6_FIXTURE_COMMITTED_FOLLOWUP_FAILURE " + str(self.c6_delayed_request), flush=True)
            raise RuntimeError("C6 explicit fixture: follow-up failure after real successful commit")
        return result

    def _runtime_view(self, *args, **kwargs):
        if time.monotonic() < self.c6_view_fault_until:
            raise HostError("C6_FIXTURE_VIEW", 500, "隔离测试：已提交后的画面暂时不可读")
        return super()._runtime_view(*args, **kwargs)


def prepare(root):
    root = Path(root).resolve()
    if not root.is_relative_to(REPO / "app") or not root.name.startswith(".testdata-c6-ship-"):
        raise ValueError("Preparation requires a new app/.testdata-c6-ship-* directory")
    if root.exists():
        raise ValueError("Existing data is never reset")
    host = Host(str(root), "c6-ui-prepare-token", host_config={"rules": {"memory_auto": False}})
    host.runtime_random = ScriptRandom()
    host.runtime_training_scenarios_enabled = True
    try:
        for game, scenario in [("g-c6-layered-ship", "compass_rose_layered_2d_training"),
                               ("g-c6-mechanism", "layered_2d_mechanism_training")]:
            host.game_create({"module_id": "stormwreck", "game_id": game, "request_id": game + ":create"})
            host.game_open({"game_id": game})
            if game == "g-c6-layered-ship":
                for location in ("dragons_rest", "cursed_shipwreck"):
                    host.dnd_op("move", {"request_id": game + ":travel:" + location,
                        "expected_revision": host.session.revision, "loc": location})
            built = host.runtime_begin({"request_id": game + ":begin", "scenario_id": scenario})
            assert built["ok"]
            host.game_close()
    finally:
        host.shutdown()
    print("PREPARED " + str(root), flush=True)


def attach_production_narrator(host):
    return NarratorService(host, FakeAdapter(responses=[{"output": OUTPUT}]), repair_retries=0, transport_retries=0)


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "--prepare-app-dir":
        prepare(sys.argv[2])
    else:
        service_main.Host = FixedDiceDelayedHost
        service_main.NarratorService = attach_production_narrator
        sys.exit(service_main.main())
