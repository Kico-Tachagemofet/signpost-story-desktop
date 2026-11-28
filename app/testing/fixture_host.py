"""Isolated UI fixture. The transport, journal and checks are the real service.

Start through the normal stdin boot packet, for example with DND_HOST_ENTRY set
to app/testing/fixture_host.py. Only model output comes from recorded fixtures.
DND_FIXTURE_SCENARIO selects beats, slow or error; DND_FIXTURE_DELAY_MS controls
the duration of a call. No production service source is changed.
"""

from __future__ import annotations

import argparse
import copy
import os
from pathlib import Path
import sys


REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service import main as service_main  # noqa: E402
from service.host import Host  # noqa: E402
from service.model_layer import FakeAdapter  # noqa: E402
from service.narrator import NarratorService  # noqa: E402

FAILURE_DETAIL = "验收连接没有回应，请重试这一拍。"


class JournalFixtureAdapter(FakeAdapter):
    """Pick from the effective journal, so a process restart keeps its place."""

    def __init__(self, host, *, scenario="beats", delay_ms=2600):
        super().__init__()
        self.host = host
        self.scenario = scenario
        self.delay_ms = delay_ms

    def _pick(self, request):
        with self.host.lock:
            session = self.host.session
            view = session.effective_view() if session is not None else []
            completed = sum(event.get("type") == "narration.rendered" for event in view)
            had_failure = any(
                event.get("type") == "beat.failed"
                and (event.get("payload") or {}).get("detail") == FAILURE_DETAIL
                for event in view
            )
            last_narration = next(
                (event for event in reversed(view) if event.get("type") == "narration.rendered"),
                None,
            )
        if self.scenario == "error" and not had_failure:
            return {
                "status": "failed",
                "delay_ms": self.delay_ms,
                "error": {"kind": "auth", "detail": FAILURE_DETAIL},
            }
        spec = copy.deepcopy(self.responses[min(completed, len(self.responses) - 1)])
        spec["delay_ms"] = self.delay_ms
        # The third recorded beat followed an import in its original demo. This
        # standalone three-beat path instead attributes that suggestion to the
        # previous beat; materials still come from the real packet builder.
        if completed >= 2:
            for suggestion in spec["output"]["action_suggestions"].get("leon", []):
                if suggestion.get("source", {}).get("kind") == "active_material":
                    suggestion["source"] = {
                        "kind": "recent_event",
                        "ref": last_narration["event_id"] if last_narration else None,
                    }
        return spec


class FixtureHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        scenario = os.environ.get("DND_FIXTURE_SCENARIO", "beats")
        delay_ms = int(os.environ.get("DND_FIXTURE_DELAY_MS", "12000" if scenario == "slow" else "2600"))
        NarratorService(self, JournalFixtureAdapter(self, scenario=scenario, delay_ms=delay_ms))


def main(argv=None):
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--scenario", choices=("beats", "slow", "error"))
    parser.add_argument("--delay-ms", type=int)
    fixture, remaining = parser.parse_known_args(sys.argv[1:] if argv is None else argv)
    if fixture.scenario:
        os.environ["DND_FIXTURE_SCENARIO"] = fixture.scenario
    if fixture.delay_ms is not None:
        if fixture.delay_ms < 0:
            parser.error("--delay-ms must be zero or greater")
        os.environ["DND_FIXTURE_DELAY_MS"] = str(fixture.delay_ms)
    service_main.Host = FixtureHost
    # The production entry now attaches its narrator after constructing Host.
    # Keep this entry's explicitly installed fixture instead of replacing it
    # with the production config resolver (whose default is a real CLI call).
    def existing_fixture_narrator(host):
        if not isinstance(getattr(host, "narrator", None), NarratorService):
            raise RuntimeError("固定回复叙述服务尚未装好")
        if not isinstance(host.narrator.current_adapter(), JournalFixtureAdapter):
            raise RuntimeError("固定回复入口的适配器需要检查")
        return host.narrator
    service_main.NarratorService = existing_fixture_narrator
    return service_main.main(remaining)


if __name__ == "__main__":
    sys.exit(main())
