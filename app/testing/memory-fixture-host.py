"""M3d isolated Host: real memory routes/state, synthetic games, fixed models only."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import sys
import threading
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from fastapi import Request
from service import main as service_main
from service.app import _json_body
from service.host import Host, HostError
from service.memory import MemoryService
from service.model_layer import FakeAdapter
from service.narrator import NarratorService

FIX = json.loads((REPO / "service/fixtures/narrator/01_beat_proposal.json").read_text("utf-8"))["output"]
FAIL = {"status": "failed", "error": {"kind": "auth", "detail": "M3d固定失败，显式重试后成功"}}
GAMES = [
    ("m3d-ready", "待修复 · 正常完成"), ("m3d-empty", "空项 · 零模型清理"),
    ("m3d-awaiting", "等待替换正文"), ("m3d-review", "来源不确定 · 待核对"),
    ("m3d-clean", "无待办"), ("m3d-retry", "固定失败 · 显式重试"),
    ("m3d-no-model-empty", "未配模型 · 空项仍可清理"), ("m3d-mixed", "可修复与待核对并存"),
]


def beat(text):
    out = copy.deepcopy(FIX)
    out.update(prose="【M3d隔离测试】" + text, check_proposals=[], npc_lines=[], env_changes=[],
               stop={"reason": "none", "detail": "", "awaiting": "ada"},
               action_suggestions={"ada": [], "leon": []}, encounter_proposal=None)
    return {"output": out}


def page(text, uncertain=False):
    facts = [{"text": "测试中的待核承诺", "kind": "promise", "subjects": ["Leon"],
              "conditions": "来源尚未核清", "status": "open", "known_by": ["Ada", "Leon"],
              "source_seqs": []}] if uncertain else []
    return {"output": {"summary": "【M3d隔离测试】" + text, "facts": facts, "entities": []}}


def packet(req):
    return json.loads(req.user.split("```json\n", 1)[1].split("\n```", 1)[0])


class MemoryFixtureAdapter(FakeAdapter):
    model = "fake-m3d-memory"

    def __init__(self, owner):
        super().__init__(responses=[])
        self.owner = owner

    def _pick(self, req):
        p = packet(req)
        with self.owner.fixture_lock:
            game_id = p.get("game_id")
            fail = self.owner.controls.pop("fail_next", False)
            if game_id == "m3d-retry" and not self.owner.stats.get("retry_failed"):
                self.owner.stats["retry_failed"] = True
                fail = True
            self.owner.stats.setdefault("calls", []).append({"game_id": game_id,
                "kind": (p.get("trigger") or {}).get("kind"), "call_id": p.get("call_id"),
                "attempt": req.attempt, "planned_result": "failed" if fail else "ok"})
            delay = self.owner.controls["delay_ms"]
            self.owner.write_fixture_files()
        deadline = time.monotonic() + 60
        while not self.owner.release_gate.wait(0.05):
            if req.cancel_token.cancelled:
                return {"status": "cancelled", "error": {"kind": "cancelled", "detail": "测试调用已取消"}}
            if time.monotonic() >= deadline:
                return {"status": "failed", "error": {"kind": "timeout", "detail": "测试门控超时"}}
        return {**copy.deepcopy(FAIL if fail else page("按当前有效正文完成修复")), "delay_ms": delay}


class NarratorFixtureAdapter(FakeAdapter):
    model = "fake-m3d-narrator"

    def __init__(self):
        super().__init__(responses=[])

    def _pick(self, req):
        return {**beat("海风穿过门缝，他等你决定下一步。"), "delay_ms": 100}


class DisabledFixtureSpirit:
    """Memory-only fixture never initializes unrelated sidebar packages/profiles."""
    def shutdown(self):
        pass

    def status(self):
        return {"ok": True, "ready": False, "tools": [], "reason": "M3d隔离测试未启用符号侧栏"}

    def __getattr__(self, name):
        def disabled(*args, **kwargs):
            raise HostError("NOT_IMPLEMENTED", 501, "M3d隔离测试未启用符号侧栏")
        return disabled


class MemoryFixtureHost(Host):
    def __init__(self, data_dir, token, **kwargs):
        if os.environ.get("DND_APP_TESTING") != "1" and os.environ.get("DND_FIXTURE_MEMORY") != "1":
            raise RuntimeError("M3d fixture requires its explicit testing flag")
        data = Path(data_dir).resolve()
        if not any(part.lower().startswith(".testdata-m3d") for part in data.parts):
            raise RuntimeError("M3d fixture requires an isolated .testdata-m3d directory")
        kwargs.update(secrets={}, host_config={"rules": {"memory_auto": False}, "providers": [], "roles": {}})
        super().__init__(str(data), token, **kwargs)
        self.spirit = DisabledFixtureSpirit()
        self.fixture_lock = threading.RLock()
        self.release_gate = threading.Event(); self.release_gate.set()
        delay = int(os.environ.get("DND_FIXTURE_MEMORY_DELAY_MS", os.environ.get("DND_M3D_DELAY_MS", "12000")))
        self.controls = {"delay_ms": min(30000, max(0, delay))}
        self.stats_path = data / "fixture-memory-stats.json"
        self.stats = json.loads(self.stats_path.read_text("utf-8")) if self.stats_path.exists() else {"calls": [], "retry_failed": False}
        self.seeding = True
        for game_id, label in GAMES:
            if not (Path(self.games_root) / game_id / "game.json").is_file():
                self.seed_game(game_id)
        self.seeding = False
        self.fixed_memory = MemoryFixtureAdapter(self)
        self.fixed_narrator = NarratorFixtureAdapter()
        NarratorService(self, self.fixed_narrator, repair_retries=0, transport_retries=0)
        MemoryService(self, self.fixed_memory, repair_retries=0, transport_retries=0)
        self.write_fixture_files()

    def rule(self, name):
        return False if name == "memory_auto" else super().rule(name)

    def set_config(self, body):
        return super().set_config({"providers": [], "roles": {}, "rules": {"memory_auto": False}})

    def set_secrets(self, body):
        self.secrets = {}
        return {"ok": True, "names": []}

    def game_open(self, body):
        with self.lock:
            result = super().game_open(body)
            if not self.seeding:
                self.memory.adapter = None if self.session.game_id == "m3d-no-model-empty" else self.fixed_memory
                self.write_fixture_files()
            return result

    def health(self):
        result = super().health()
        result["memory_fixture"] = self.fixture_info()
        return result

    def fixture_info(self):
        return {"kind": "m3d-memory", "version": 1, "seeded": not self.seeding,
                "narrator": "fake", "memory": "none" if self.memory and self.memory.adapter is None else "fake",
                "games": [{"game_id": gid, "label": label} for gid, label in GAMES],
                "stats": copy.deepcopy(self.stats), "controls": {"delay_ms": self.controls["delay_ms"],
                    "held": not self.release_gate.is_set()},
                "private_endpoint_file": str(Path(self.data_dir) / "fixture-memory-private.json")}

    def write_fixture_files(self):
        with self.fixture_lock:
            self.stats_path.write_text(json.dumps(self.stats, ensure_ascii=False, indent=2), "utf-8")
            (Path(self.data_dir) / "fixture-memory-info.json").write_text(
                json.dumps(self.fixture_info(), ensure_ascii=False, indent=2), "utf-8")

    def seed_game(self, game_id):
        mixed = game_id == "m3d-mixed"
        uncertain = game_id == "m3d-review" or mixed
        empty = game_id in ("m3d-empty", "m3d-no-model-empty", "m3d-review") or mixed
        awaiting = game_id == "m3d-awaiting"
        clean = game_id == "m3d-clean"
        responses = [beat("旧场景的原始正文。")]
        if not clean:
            responses.append(copy.deepcopy(FAIL) if empty or awaiting else beat("按你要求改写后的正文。"))
        if empty:
            responses.append(beat("放弃重写，继续当前场景。"))
        if mixed:
            responses.extend([beat("第二场原始正文。"), beat("第二场替换正文。")])
        narrator = NarratorService(self, FakeAdapter(responses=responses), run_in_thread=False,
                                   repair_retries=0, transport_retries=0)
        mem = MemoryService(self, FakeAdapter(responses=[page("已写入的旧页", uncertain), page("第二场旧页")]),
                            run_in_thread=False, repair_retries=0, transport_retries=0)
        self.game_create({"module_id": "stormwreck", "game_id": game_id, "request_id": "seed-create"})
        self.game_open({"game_id": game_id})
        self.input_event({"request_id": "seed-input", "kind": "act", "text": "查看周围。"})
        target = [e for e in self.session.effective_view() if e["type"] == "narration.rendered"][-1]
        self.memory_extract({"request_id": "seed-page"})
        if not clean:
            self.regenerate({"request_id": "seed-regenerate", "target_event_id": target["event_id"]})
        if empty:
            self.input_event({"request_id": "seed-continue", "kind": "act", "text": "放弃重写，继续。"})
        if mixed:
            self.dnd_op("move", {"request_id": "seed-move", "expected_revision": self.session.revision, "loc": "seagrow_caves"})
            self.input_event({"request_id": "seed-second", "kind": "act", "text": "查看第二场。"})
            target = [e for e in self.session.effective_view() if e["type"] == "narration.rendered"][-1]
            self.memory_extract({"request_id": "seed-second-page", "scene_id": self.session.scene["scene_id"]})
            self.regenerate({"request_id": "seed-second-regenerate", "target_event_id": target["event_id"]})
        self.game_close({})


REAL_CREATE = service_main.create_app
REAL_START = service_main.start_server


def fixture_app(host):
    app = REAL_CREATE(host)

    @app.get("/fixture/memory/stats")
    def fixture_stats():
        with host.fixture_lock:
            return {"ok": True, **host.fixture_info()}

    @app.post("/fixture/memory/control")
    async def fixture_control(request: Request):
        body = await _json_body(request)
        with host.fixture_lock:
            if "delay_ms" in body:
                if type(body["delay_ms"]) is not int or not 0 <= body["delay_ms"] <= 30000:
                    raise HostError("VALIDATION", 422, "测试延迟范围0–30000ms")
                host.controls["delay_ms"] = body["delay_ms"]
            if body.get("hold") is True:
                host.release_gate.clear()
            if body.get("release") is True or body.get("hold") is False:
                host.release_gate.set()
            if body.get("fail_next") is True:
                host.controls["fail_next"] = True
            host.write_fixture_files()
            return {"ok": True, **host.fixture_info()}
    return app


def fixture_start(host, **kwargs):
    result = REAL_START(host, **kwargs)
    private = {"kind": "m3d-memory-private", "port": result[1], "token": host.token, "pid": os.getpid()}
    (Path(host.data_dir) / "fixture-memory-private.json").write_text(json.dumps(private), "utf-8")
    return result


def existing_narrator(host):
    if not isinstance(host.narrator.adapter, NarratorFixtureAdapter) or host.memory.auto_enabled():
        raise RuntimeError("M3d fixture refused a non-fixture model")
    return host.narrator


if __name__ == "__main__":
    service_main.Host = MemoryFixtureHost
    service_main.NarratorService = existing_narrator
    service_main.create_app = fixture_app
    service_main.start_server = fixture_start
    sys.exit(service_main.main())
