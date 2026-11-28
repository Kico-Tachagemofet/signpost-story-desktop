"""T-057 K3-B4 isolated runtime fixture host.

Boots the real service with a fixed dice source and a tiny fake round narrator.
The narrator is deliberately not a model: when a runtime round-read gate opens
it writes a `narration.rendered` event and then reports `narrative_ready`; the
first generation of the run can be made to fail once so the UI retry path is
exercised. Everything else (turns, advance, reactions, costs, victory) is the
production service.

Selected through the normal host entry:
  DND_HOST_ENTRY=app/testing/combat_v1/runtime_fixture_host.py
  DND_FIXTURE_RUNTIME_SCENARIO=fail_once|always_ok
No production source is modified, no real model is configured, and the data
directory is supplied by the launcher.
"""
from __future__ import annotations

import os
from pathlib import Path
import sys
import threading
import time
import traceback

REPO = Path(__file__).resolve().parents[3]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service import events as ev  # noqa: E402
from service import main as service_main  # noqa: E402
from service.host import Host  # noqa: E402

DEFAULT_PROSE = """第 {round} 轮的交锋在潮声里落下。剑锋与腐肉撞出沉闷的回响，浪沫混着铁锈味涌上脚踝。

{Leon} 收势后退半步，目光仍钉在僵尸身上。你们都知道，下一轮不会更轻松。"""


class ScriptRandom:
    """Fixed faces for the isolated fixture; never used by production dice."""

    def die(self, sides):
        return {4: 1, 6: 4, 8: 8, 20: 20}.get(sides, 1)

    def cup(self):
        return "HOLY_CUP"


def _names(state):
    try:
        names = state["resource_ledger"].get("party") or {}
    except Exception:
        names = {}
    return names


class RuntimeReadNarrator(threading.Thread):
    """Writes one fake narration per settled round; no model, no bookkeeping."""

    def __init__(self, host, *, scenario):
        super().__init__(name="runtime-read-narrator", daemon=True)
        self.host = host
        self.scenario = scenario
        self.failed_once = False
        self.handled = set()
        self.lock = threading.Lock()

    def _candidate(self):
        with self.host.lock:
            session = self.host.session
            if session is None:
                return None
            record = (session.state or {}).get("combat_runtime")
            if not isinstance(record, dict):
                return None
            state = record.get("state") or {}
            combat = state.get("combat") or {}
            if combat.get("phase") != "awaiting_round_read":
                return None
            gate = combat.get("round_read_gate") or {}
            if gate.get("presentation") != "generating":
                return None
            generation = state.get("narrative_generation_id")
            if not generation or generation in self.handled:
                return None
            return {"session": session, "state": state, "generation": generation,
                    "combat": combat, "gate": gate,
                    "combat_id": combat.get("combat_id"), "round": combat.get("round"),
                    "range": gate.get("settled_event_range")}

    def _base_data(self, candidate):
        return {"combat_id": candidate["combat_id"], "round": candidate["round"],
                "event_range": candidate["range"], "generation_id": candidate["generation"]}

    def _report(self, operation, data, request_id):
        try:
            self.host.runtime_narrative({"request_id": request_id, "operation": operation, "data": data})
            return True
        except Exception:
            # A retry can replace the generation between the read and the write.
            # Leave it unhandled so the next poll sees the new generation.
            traceback.print_exc()
            return False

    def _write_prose(self, candidate, event_id):
        names = _names(candidate["session"].state)
        leon = next((name for name in names.values() if name != "Ada"), "Leon")
        prose = DEFAULT_PROSE.format(round=candidate["round"], Leon=leon)
        payload = {"call_id": "fixture-read-%s" % candidate["generation"], "mode": "beat", "prose": prose,
                   "stop": {"reason": "none", "detail": "", "awaiting": "Ada", "ui_state": "awaiting_input",
                            "derived_by": "host"},
                   "materials": {"brief_id": None, "constraint_ids": [], "symbol_import_ids": []},
                   "register": {"occasion": "combat", "length": "short", "decided_by": "narrator", "mood_hint": "tense"},
                   "next_register": {"occasion": "combat", "length": "short", "mood": "tense"},
                   "options": [], "action_suggestions": {"ada": [], "leon": []},
                   "check_proposals": [], "time_skip_proposal": None, "encounter_proposal": None,
                   "npc_lines": [], "env_changes": [], "new_facts": [], "nothing_happened": False,
                   "sidequest_signal": None, "sidequest_trigger": None}
        draft = ev.draft("narration.rendered", payload, source="narrator")
        draft["event_id"] = event_id
        with self.host.lock:
            session = self.host.session
            if session is None:
                return False
            state = ((session.state or {}).get("combat_runtime") or {}).get("state") or {}
            combat = state.get("combat") or {}
            if (combat.get("phase") != "awaiting_round_read"
                    or (combat.get("round_read_gate") or {}).get("presentation") != "generating"
                    or state.get("narrative_generation_id") != candidate["generation"]):
                return False
            self.host._commit(session, [draft], request_id="fixture:narrative:%s" % candidate["generation"],
                              state_changed=False)
        return True

    def run(self):
        while True:
            time.sleep(0.1)
            candidate = self._candidate()
            if candidate is None:
                continue
            with self.lock:
                if candidate["generation"] in self.handled:
                    continue
                try:
                    fail = self.scenario == "fail_once" and not self.failed_once
                    if fail:
                        data = {**self._base_data(candidate),
                                "event_id": "fixture.narrative.failure.%s" % candidate["generation"]}
                        if self._report("narrative_failed", data, "fixture:narr-%s" % candidate["generation"]):
                            self.failed_once = True
                            self.handled.add(candidate["generation"])
                        continue
                    event_id = ev.new_ulid()
                    if not self._write_prose(candidate, event_id):
                        continue
                    data = {**self._base_data(candidate), "event_id": event_id}
                    if self._report("narrative_ready", data, "fixture:narr-%s" % candidate["generation"]):
                        self.handled.add(candidate["generation"])
                except Exception:
                    traceback.print_exc()


class RuntimeFixtureHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.runtime_random = ScriptRandom()
        scenario = os.environ.get("DND_FIXTURE_RUNTIME_SCENARIO", "fail_once")
        self.runtime_fixture_narrator = RuntimeReadNarrator(self, scenario=scenario)
        self.runtime_fixture_narrator.start()


def main(argv=None):
    # The production entry installs a model-backed narrator after constructing
    # Host. This fixture intentionally keeps the host narrator off.
    service_main.Host = RuntimeFixtureHost
    service_main.NarratorService = lambda host: None
    return service_main.main(argv)


if __name__ == "__main__":
    sys.exit(main())
