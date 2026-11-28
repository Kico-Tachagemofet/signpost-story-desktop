"""C7 isolated UI fixture: real Host, installed scenes, fixed dice/FakeAdapter.

With the explicit delay flag, only the first mechanical commit in a process is
held for 2.5 seconds and the first preview for 2 seconds. The production worker/status path handles it; no save, resource,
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
        self.c7_delayed_request = None
        self.c7_delayed_preview = None
        self.c7_preview_delay_ms = int(os.environ.get("C7_UI_DELAY_FIRST_PREVIEW_MS", "0"))
        self.c7_delay_ms = int(os.environ.get("C7_UI_DELAY_FIRST_COMMIT_MS", "0"))
        self.c7_fault_ms = int(os.environ.get("C7_UI_POST_COMMIT_VIEW_FAULT_MS", "0"))
        self.c7_view_fault_until = 0
        if self.c7_delay_ms not in (0, 2500):
            raise ValueError("C7 fixture delay must be disabled or exactly 2500 ms")
        if self.c7_preview_delay_ms not in (0, 2000):
            raise ValueError("C7 preview delay must be disabled or exactly 2000 ms")
        if self.c7_fault_ms not in (0, 5000) or self.c7_fault_ms and not self.c7_delay_ms:
            raise ValueError("C7 view fault requires the explicit delayed automatic fixture")

    def runtime_preview(self, body):
        if self.c7_preview_delay_ms and self.c7_delayed_preview is None:
            self.c7_delayed_preview = body.get("request_id")
            print("C7_FIXTURE_PREVIEW_DELAY " + str(self.c7_delayed_preview), flush=True)
            time.sleep(self.c7_preview_delay_ms / 1000)
        return super().runtime_preview(body)

    def runtime_commit(self, body):
        delayed = bool(self.c7_delay_ms and self.c7_delayed_request is None)
        if delayed:
            self.c7_delayed_request = body.get("request_id")
            print("C7_FIXTURE_DELAY_BEGIN " + str(self.c7_delayed_request), flush=True)
            time.sleep(self.c7_delay_ms / 1000)
            print("C7_FIXTURE_DELAY_END " + str(self.c7_delayed_request), flush=True)
        result = super().runtime_commit(body)
        if delayed and self.c7_fault_ms:
            self.c7_view_fault_until = time.monotonic() + self.c7_fault_ms / 1000
            print("C7_FIXTURE_COMMITTED_FOLLOWUP_FAILURE " + str(self.c7_delayed_request), flush=True)
            raise RuntimeError("C7 explicit fixture: follow-up failure after real successful commit")
        return result

    def _runtime_view(self, *args, **kwargs):
        if time.monotonic() < self.c7_view_fault_until:
            raise HostError("C7_FIXTURE_VIEW", 500, "隔离测试：已提交后的画面暂时不可读")
        return super()._runtime_view(*args, **kwargs)


def prepare(root):
    root = Path(root).resolve()
    if not root.is_relative_to(REPO / "app") or not root.name.startswith(".testdata-c7-ship-"):
        raise ValueError("Preparation requires a new app/.testdata-c7-ship-* directory")
    if root.exists():
        raise ValueError("Existing data is never reset")
    host = Host(str(root), "c7-ui-prepare-token", host_config={"rules": {"memory_auto": False}})
    host.runtime_random = ScriptRandom()
    host.runtime_training_scenarios_enabled = True
    try:
        for game, scenario in [("g-c7-layered-ship", "compass_rose_layered_2d_training"),
                               ("g-c7-mechanism", "layered_2d_mechanism_training")]:
            host.game_create({"module_id": "stormwreck", "game_id": game, "request_id": game + ":create"})
            host.game_open({"game_id": game})
            if game == "g-c7-layered-ship":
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
