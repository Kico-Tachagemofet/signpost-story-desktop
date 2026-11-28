"""T061 isolated application fixture: real Host/HTTP/storage, fixed text only.

The narrator and memory extractor are explicitly fixed adapters. Automatic
memory extraction is disabled even when the settings UI resends its config.
Nothing in this entry can select the user's production narration adapter.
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
    parts = [
        "海风🌊穿过旧门，木牌上留着 [north]。",
        '“You remembered.” “你还记得。”',
        '“You remembered.” “你还记得。”',
        "他轻笑。",
    ]
    if (packet.get("rules") or {}).get("voice_performance") is True:
        # Deliberate raw-model placement mistakes exercise the production
        # normalizer and the streaming display, not only an already-clean DTO.
        parts[0] = parts[0].replace("穿过", "[calm]穿过")
        parts[1] = parts[1].replace("“You", "“[amused]You", 1)
    prose = "\n\n".join(parts)
    spans, at = [], 0
    for part in parts:
        spans.append({"start": at, "end": at + len(part)})
        at += len(part) + 2
    output = {
        "narrator_contract": "narrator/1", "call_id": packet.get("call_id"), "mode": "beat",
        "prose": prose, "stop": {"reason": "new_info", "detail": "等你回应眼前的人。", "awaiting": "ada"},
        "check_proposals": [], "time_skip_proposal": None, "encounter_proposal": None,
        "options": [], "action_suggestions": {"ada": [], "leon": []},
        "next_register": {"occasion": "dialogue", "length": "long", "mood": "轻松的闲谈。"},
        "npc_lines": [{"npc_ref": speaker, "text": parts[index], "prose_span": spans[index]}
                      for index, speaker in [(1, "Leon"), (2, "Ada"), (3, "Leon")]],
        "env_changes": [], "new_facts": [], "nothing_happened": False,
        "sidequest_signal": None, "sidequest_trigger": None,
    }
    if (packet.get("rules") or {}).get("voice_performance") is True:
        segments = [
            {"kind": "narration", "speaker": "narrator", "text": "[calm] Sea air drifts through the old doorway. A sign points north.", "prose_span": spans[0]},
            {"kind": "dialogue", "speaker": "Leon", "text": "[amused] You remembered.", "prose_span": spans[1]},
            {"kind": "dialogue", "speaker": "Ada", "text": "You remembered.", "prose_span": spans[2]},
            {"kind": "dialogue", "speaker": "Leon", "text": "[light chuckle]", "prose_span": spans[3]},
        ]
        if "测试缺稿" in str((packet.get("input") or {}).get("text") or ""):
            segments[0]["text"] = "这是一段没有翻译的旁白。"
        output["speech"] = {"version": "speech/1", "language": "en", "segments": segments}
    return output


class SpeechFixtureAdapter(FakeAdapter):
    model = "fake-t061-english-script"

    def __init__(self):
        super().__init__(responses=[], chunk_chars=20)

    def _pick(self, request):
        packet = json.loads(request.user.split("```json\n", 1)[1].split("\n```", 1)[0])
        return {"output": output_for(packet), "delay_ms": int(os.environ.get("DND_SPEECH_DELAY_MS", "500"))}


class SpeechFixtureHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        NarratorService(self, SpeechFixtureAdapter(), repair_retries=0, transport_retries=0)
        MemoryService(self, FakeAdapter(responses=[]), repair_retries=0, transport_retries=0)

    def rule(self, name):
        if name == "memory_auto":
            return False
        return super().rule(name)


def existing_fixture_narrator(host):
    if not isinstance(host.narrator.current_adapter(), SpeechFixtureAdapter):
        raise RuntimeError("T061 fixture refused a non-fixture narrator")
    if not isinstance(host.memory.current_adapter(), FakeAdapter) or host.memory.auto_enabled():
        raise RuntimeError("T061 fixture memory must stay fixed and automatic extraction disabled")
    return host.narrator


if __name__ == "__main__":
    service_main.Host = SpeechFixtureHost
    service_main.NarratorService = existing_fixture_narrator
    sys.exit(service_main.main())
