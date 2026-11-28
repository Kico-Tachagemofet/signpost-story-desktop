"""T062 isolated real Host with loopback ElevenLabs/translation HTTP fixtures.

The remote origin is never contacted: the TTS provider's private transport
forwards only to this process's loopback server. Translation configuration must
point at that same server. Narration/memory remain fixed, non-paid adapters.
"""
from __future__ import annotations

import importlib.util
import io
import json
import math
import os
from pathlib import Path
import struct
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
import wave

REPO = Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))
import httpx
from service import main as service_main, model_layer
from service.host import Host
from service.memory import MemoryService
from service.model_layer import FakeAdapter
from service.narrator import NarratorService
from service.voice_provider import ElevenLabsProvider
from service.voice_service import VoiceService
from service.voice_settings import VoiceError
from service.voice_translation import VoiceTranslator

spec = importlib.util.spec_from_file_location("t061_fixture", Path(__file__).with_name("speech-fixture-host.py"))
t061 = importlib.util.module_from_spec(spec)
spec.loader.exec_module(t061)


def audio_wave(seconds=2.4):
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as file:
        file.setnchannels(1); file.setsampwidth(2); file.setframerate(16000)
        file.writeframes(b"".join(struct.pack("<h", int(500 * math.sin(2 * math.pi * 330 * i / 16000))) for i in range(int(seconds * 16000))))
    return buffer.getvalue()


class Gateway:
    def __init__(self, root):
        self.root = Path(root); self.lock = threading.RLock()
        self.stats_path = self.root / "fixture-voice-stats.json"
        self.stats = json.loads(self.stats_path.read_text("utf-8")) if self.stats_path.exists() else {
            "tts_calls": 0, "translation_calls": 0, "voices_calls": 0, "models_calls": 0, "tts": [], "translations": []}
        self.control = {"fail_next_tts": False, "delay_tts": 0, "delay_translation": 0}
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_):
                pass

            def send(self, status, content, media="application/json"):
                raw = content if isinstance(content, bytes) else json.dumps(content).encode()
                self.send_response(status); self.send_header("Content-Type", media); self.send_header("Content-Length", str(len(raw))); self.end_headers()
                try: self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError): pass

            def do_GET(self):
                parsed = urlsplit(self.path)
                if parsed.path == "/fixture/stats":
                    with owner.lock: return self.send(200, owner.stats)
                if parsed.path == "/v1/models":
                    owner.record("models_calls"); return self.send(200, [{"model_id": "eleven_v4", "can_do_text_to_speech": True}])
                if parsed.path == "/v2/voices":
                    owner.record("voices_calls")
                    later = parse_qs(parsed.query).get("next_page_token") == ["page2"]
                    return self.send(200, {"voices": ([{"voice_id": "fixture-k", "name": "Ada · Test voice"}, {"voice_id": "fixture-n", "name": "Narrator · Test voice"}]
                        if later else [{"voice_id": "fixture-a", "name": "Leon · Test voice"}]), "has_more": not later, "next_page_token": None if later else "page2"})
                return self.send(404, {"error": "fixture route missing"})

            def do_POST(self):
                parsed = urlsplit(self.path)
                body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
                if parsed.path == "/fixture/control":
                    with owner.lock:
                        for key in owner.control:
                            if key in body: owner.control[key] = body[key]
                    return self.send(200, {"ok": True})
                if parsed.path.startswith("/v1/text-to-speech/"):
                    owner.record("tts_calls", "tts", {"voice_id": parsed.path.rsplit("/", 1)[-1], "body": body,
                        "credential_present": self.headers.get("xi-api-key") == "t062-fixture-voice-key"})
                    with owner.lock:
                        wait, fail = owner.control["delay_tts"], owner.control["fail_next_tts"]
                        owner.control["fail_next_tts"] = False
                    time.sleep(min(3, max(0, float(wait))))
                    if fail: return self.send(500, {"error": "controlled test failure"})
                    return self.send(200, audio_wave(), "audio/wav")
                if parsed.path == "/v1/chat/completions":
                    content = body.get("messages", [{}])[-1].get("content", "{}")
                    source = json.loads(content).get("source", "")
                    owner.record("translation_calls", "translations", {"model": body.get("model"), "source": source})
                    with owner.lock: wait = owner.control["delay_translation"]
                    time.sleep(min(3, max(0, float(wait))))
                    text = "Sea air drifts through the old doorway. A sign points north."
                    if body.get("stream"):
                        frames = [{"id": "fixture-translation", "model": body.get("model"), "choices": [{"index": 0, "delta": {"content": text}, "finish_reason": None}]},
                                  {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 12, "completion_tokens": 16}}]
                        return self.send(200, ("".join("data: " + json.dumps(frame) + "\n\n" for frame in frames) + "data: [DONE]\n\n").encode(), "text/event-stream")
                    return self.send(200, {"id": "fixture-translation", "model": body.get("model"),
                        "choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 12, "completion_tokens": 16}})
                return self.send(404, {"error": "fixture route missing"})

        self.server = ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("DND_FIXTURE_VOICE_UPSTREAM_PORT", "0"))), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True, name="voice-fixture-upstream").start()
        self.root.mkdir(parents=True, exist_ok=True)
        (self.root / "fixture-voice-info.json").write_text(json.dumps({"upstream_url": self.url, "translation_url": self.url + "/v1", "model": "fixture-small"}), "utf-8")

    def record(self, counter, field=None, value=None):
        with self.lock:
            self.stats[counter] += 1
            if field: self.stats[field].append(value)
            self.stats_path.write_text(json.dumps(self.stats, ensure_ascii=False, indent=2), "utf-8")


class LoopbackTransport(httpx.BaseTransport):
    def __init__(self, gateway):
        self.gateway = gateway

    def handle_request(self, request):
        if request.url.host != "api.elevenlabs.io":
            raise RuntimeError("T062 fixture refuses a different TTS origin")
        with httpx.Client(trust_env=False, timeout=10) as client:
            result = client.request(request.method, self.gateway.url + request.url.raw_path.decode(),
                headers={"xi-api-key": request.headers.get("xi-api-key", ""), "Content-Type": "application/json"}, content=request.content)
            return httpx.Response(result.status_code, headers=result.headers, content=result.content, request=request)


class VoiceNarrator(FakeAdapter):
    model = "fake-t062-dialogue-only"

    def __init__(self):
        super().__init__(responses=[], chunk_chars=32)

    def _pick(self, request):
        packet = json.loads(request.user.split("```json\n", 1)[1].split("\n```", 1)[0])
        output = t061.output_for(packet)
        if packet.get("runtime_round"):
            output["stop"] = {"reason": "none", "awaiting": "ada", "detail": "本轮已结算，等你阅读。"}
        if output.get("speech"):
            output["speech"]["coverage"] = "dialogue"
            output["speech"]["segments"] = [item for item in output["speech"]["segments"] if item["kind"] == "dialogue"]
        return {"output": output, "delay_ms": 250}


class VoiceFixtureHost(Host):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        path = Path(self.data_dir).resolve()
        app = (REPO / "app").resolve()
        relative = path.relative_to(app)
        if not (str(relative).startswith(".testdata-t062") or tuple(relative.parts[:2]) == ("evidence", "t062-voice")):
            raise RuntimeError("T062 fixture requires its own isolated app data directory")
        self.gateway = Gateway(path)
        NarratorService(self, VoiceNarrator(), repair_retries=0, transport_retries=0)
        MemoryService(self, FakeAdapter(responses=[]), repair_retries=0, transport_retries=0)

        def translator_factory(config, **options):
            providers = config.get("providers") or []
            if len(providers) != 1 or providers[0].get("base_url") != self.gateway.url + "/v1" or providers[0].get("kind") != "openai-compatible":
                raise VoiceError("TRANSLATION_FAILED", "测试入口只允许本机固定翻译服务。")
            return model_layer.adapter_from_config(config, **options)

        VoiceService(self, provider=ElevenLabsProvider(self.secret_lookup, transport=LoopbackTransport(self.gateway), timeout_s=8),
            translator=VoiceTranslator(self.secret_lookup, adapter_factory=translator_factory))
        if os.environ.get("DND_FIXTURE_VOICE_SCENARIO") == "runtime":
            from service.combat_runtime.probes.advance_flow_smoke import ScriptRandom
            from service.combat_runtime.probes.production_narrator_smoke import reach_gate
            self.runtime_random = ScriptRandom()
            game_id = "voice-runtime"
            if not (path / "games" / game_id).exists():
                self.game_create({"module_id": "stormwreck", "game_id": game_id, "request_id": "voice-runtime-create"})
                self.game_open({"game_id": game_id})
                reach_gate(self)
                if not self.narrator.wait_idle(30) or self.runtime_view()["view"]["read_gate"]["presentation"] != "narrative_ready":
                    raise RuntimeError("T062 runtime fixture did not finish its production narration gate")
            else:
                self.game_open({"game_id": game_id})

    def rule(self, name):
        return False if name == "memory_auto" else super().rule(name)


def existing_fixture_narrator(host):
    if not isinstance(host.narrator.current_adapter(), VoiceNarrator) or not isinstance(host.memory.current_adapter(), FakeAdapter) or host.memory.auto_enabled():
        raise RuntimeError("T062 fixture adapters are not isolated")
    return host.narrator


if __name__ == "__main__":
    service_main.Host = VoiceFixtureHost
    service_main.NarratorService = existing_fixture_narrator
    sys.exit(service_main.main())
