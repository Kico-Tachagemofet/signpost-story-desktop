"""T063 isolated UI fixture: production Host, storage and narrator; fixed text.

No user provider is selected, memory auto is disabled, and no paid call occurs.
The fixed response is test evidence of mode routing, not a literary evaluation.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import sys

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from service import main as service_main
from service.host import Host
from service.memory import MemoryService
from service.model_layer import FakeAdapter
from service.narrator import NarratorService


def output_for(packet):
    style = (packet.get("rules") or {}).get("narrative_style", "default")
    # Deliberately plain fixed fixture text. Real style quality is a separate gate.
    parts = ["海风穿过旧门，木牌仍挂在原处。" if style == "default" else "木牌仍挂在原处，海风穿过旧门。",
             '“The door is open. We can wait here.” “门开着。我们可以在这里等。”',
             '“I will wait here.” “我会在这里等。”']
    spans, offset = [], 0
    for part in parts:
        spans.append({"start": offset, "end": offset + len(part)})
        offset += len(part) + 2
    output = {
        "narrator_contract": "narrator/1", "call_id": packet.get("call_id"), "mode": "beat",
        "prose": "\n\n".join(parts),
        "stop": {"reason": "new_info", "detail": "等你回应眼前的人。", "awaiting": "ada"},
        "check_proposals": [], "time_skip_proposal": None, "encounter_proposal": None,
        "options": [], "action_suggestions": {"ada": [], "leon": []},
        "next_register": {"occasion": "dialogue", "length": "long", "mood": "轻松的闲谈。"},
        "npc_lines": [{"npc_ref": speaker, "text": parts[index], "prose_span": spans[index]}
                      for index, speaker in [(1, "Leon"), (2, "Ada")]],
        "env_changes": [], "new_facts": [], "nothing_happened": False,
        "sidequest_signal": None, "sidequest_trigger": None,
    }
    if (packet.get("rules") or {}).get("voice_performance") is True:
        output["speech"] = {"version": "speech/1", "language": "en", "segments": [
            {"kind": "dialogue", "speaker": "Leon", "text": "[calm] The door is open. We can wait here.", "prose_span": spans[1]},
            {"kind": "dialogue", "speaker": "Ada", "text": "I will wait here.", "prose_span": spans[2]},
        ]}
    return output


class StyleFixtureAdapter(FakeAdapter):
    model = "fake-t063-style"

    def __init__(self):
        super().__init__(responses=[], chunk_chars=18)

    def _pick(self, request):
        packet = json.loads(request.user.split("```json\n", 1)[1].split("\n```", 1)[0])
        return {"output": output_for(packet), "delay_ms": int(os.environ.get("DND_STYLE_DELAY_MS", "700"))}


class StyleFixtureHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        NarratorService(self, StyleFixtureAdapter(), repair_retries=0, transport_retries=0)
        MemoryService(self, FakeAdapter(responses=[]), repair_retries=0, transport_retries=0)

    def rule(self, name):
        return False if name == "memory_auto" else super().rule(name)


def existing_fixture_narrator(host):
    if not isinstance(host.narrator.current_adapter(), StyleFixtureAdapter):
        raise RuntimeError("T063 fixture refused a non-fixture narrator")
    if not isinstance(host.memory.current_adapter(), FakeAdapter) or host.memory.auto_enabled():
        raise RuntimeError("T063 fixture requires fixed memory and disabled automatic extraction")
    return host.narrator


if __name__ == "__main__":
    service_main.Host = StyleFixtureHost
    service_main.NarratorService = existing_fixture_narrator
    sys.exit(service_main.main())
