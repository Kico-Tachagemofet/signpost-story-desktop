"""T-059 director/2 lifecycle: actor requests, reading rounds, notes, guidance,
main-director handoff, optional probe and recovery.

The Host remains the only writer.  A task freezes identity, notes/guidance
revisions and actual source refs under ``Host.lock``, calls the model without
that lock, then commits its receipt + notes + guidance in one Host transaction.
GET/open/recovery never call a model.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import traceback
from urllib.parse import quote

from . import action_story, config, events as ev, narrative_style
from .director_methods import DirectorMethods
from .agent_materials import (FileRoot, MaterialError, RecordMaterial, TaskScope,
                              TEXT_SUFFIXES, tool_definitions)
from .agent_materials_host import HostMaterialAccess, related_refs
from .director_v2_contract import (ACTOR_REQUEST_METHOD, CONTRACT, FOLLOWUP_KINDS,
                                   NARRATOR_CONTRACT, PROBE_CONTRACT, V2ContractError,
                                   actor_guidance, apply_notes_ops, effective_notes,
                                   director_output_constraints, empty_notes, parse_director_output, parse_probe_output,
                                   validate_actor_request)
from .model_layer import (CancelToken, ModelRequest, ModelResult, adapter_from_config, prepare_request,
                          delivery_info, delivery_of)
from .model_roles import resolve_role
from .scene_opening import ACTOR_TRIGGERS, REQUEST as OPENING_REQUEST

PURPOSE_LIGHT = "director_light"
PURPOSE_MAIN = "director"
PURPOSE_PROBE = "director_probe"
TERMINAL_TASK = {"answered", "continued_without_direction", "insufficient_context",
                 "awaiting_main_director", "failed", "invalid_output", "cancelled",
                 "outcome_unknown", "interrupted", "stale", "save_pending"}
SUCCESS_TASK = {"answered"}
BLOCKED_TASK = {"insufficient_context", "awaiting_main_director", "failed", "invalid_output",
                "cancelled", "outcome_unknown", "interrupted", "stale", "save_pending"}
PROBE_REVIEW = ("director_review", "insufficient_context")
PACK_EXTS = (".md", ".json", ".txt")
PACK_FILES = ("manifest.json", "hooks.json", "map.json", "track.md", "world.md",
              "npcs.md", "scene-view.json", "worldbook.json", "encounters.json")

_TASK_EXCLUDE = ("model.call_recorded", "director.task_opened", "director.task_recorded",
                 "director.read_result", "director.notes_changed", "director.guidance_changed",
                 "director.probe_recorded", "director.probe_handled", "director.feedback_recorded",
                 "director.request_saved", "director.handoff_recorded", "director.request_closed")


def _sha(value):
    try:
        raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                         allow_nan=False).encode("utf-8")
    except (TypeError, ValueError):
        raw = repr(value).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _text_sha(text):
    return hashlib.sha256(str(text).encode("utf-8")).hexdigest()


def _error(code, detail, status=409, **extra):
    from .host import HostError
    return HostError(code, status, detail, **extra)


def _module_id(s):
    return (s.state.get("campaign") or {}).get("module_id") or s.meta.get("module_id")


def _scene_id(s):
    return (s.scene or {}).get("scene_id")


def _location_id(s):
    return ((s.scene or {}).get("location_id")
            or (s.state.get("campaign") or {}).get("location"))


def _event_ref(event):
    return "event:" + str(event.get("event_id"))


def _clip(text, limit=config.DIRECTOR_READ_TEXT_MAX):
    text = str(text or "")
    return text if len(text) <= limit else text[:limit] + "\n…（已截断）"


def _event_text(event):
    payload = event.get("payload") or {}
    kind = event.get("type")
    if kind == "narration.rendered":
        return str(payload.get("prose") or "")
    if kind == "player.action":
        return str(payload.get("text") or json.dumps(payload, ensure_ascii=False))
    if kind == action_story.REQUEST:
        return str(payload.get("text") or "已结算行动等待叙述承接")
    if kind == action_story.RECEIPT:
        return json.dumps(action_story.public_result(event), ensure_ascii=False, indent=1, sort_keys=True)
    if kind == "npc.line":
        return str(payload.get("text") or "")
    return json.dumps(payload, ensure_ascii=False, indent=1, sort_keys=True)


class V2Projection:
    """Event-sourced v2 work projection; sibling branch state never leaks."""

    def __init__(self, service, s):
        self.requests = {}
        self.request_order = []
        self.tasks = {}
        self.task_order = []
        self.reads = {}
        self.notes = service.initial_notes(s)
        self.notes_revision = int(self.notes.get("notes_revision") or 0)
        self.guidance = None
        self.guidance_revision = 0
        self.guidance_history = []
        self.followups = {}                 # guidance_id -> [{text, ...}]
        self.probes = {}
        self.probe_order = []
        self.probe_handled = {}
        self.feedback = []
        self.feedback_consumed = {}
        self.handoffs = {}
        self.closed = []
        for event in s.effective_view():
            kind, payload = event.get("type"), event.get("payload") or {}
            if kind == "director.request_saved":
                rid = payload.get("request_id")
                if not isinstance(rid, str):
                    continue
                if rid not in self.requests:
                    self.request_order.append(rid)
                row = self.requests.get(rid) or {}
                row.update(deepcopy(payload))
                row["request_event_id"] = event.get("event_id")
                self.requests[rid] = row
            elif kind == "director.task_opened":
                tid = payload.get("task_id")
                if not isinstance(tid, str):
                    continue
                if tid not in self.tasks:
                    self.task_order.append(tid)
                row = self.tasks.get(tid) or {"records": []}
                preserved = {"records": row["records"], "opened_event_id": row.get("opened_event_id") or event.get("event_id")}
                row.update(deepcopy(payload), **preserved)
                self.tasks[tid] = row
            elif kind == "director.task_recorded":
                tid = payload.get("task_id")
                if not isinstance(tid, str):
                    continue
                row = self.tasks.setdefault(tid, {"task_id": tid, "records": [],
                                                  "task_order": len(self.task_order)})
                if tid not in self.task_order:
                    self.task_order.append(tid)
                row["records"].append(deepcopy(payload))
                for key, value in payload.items():
                    if key != "task_id":
                        row[key] = deepcopy(value)
                row["receipt_event_id"] = event.get("event_id")
                if payload.get('status') == 'answered' and payload.get('feedback_consumed') is True:
                    for feedback_id in payload.get('used_feedback_ids') or []:
                        self.feedback_consumed[feedback_id] = tid
            elif kind == "director.read_result":
                tid = payload.get("task_id")
                if isinstance(tid, str):
                    self.reads.setdefault(tid, []).append(deepcopy(payload))
            elif kind == "director.notes_changed":
                notes = payload.get("notes")
                if isinstance(notes, dict):
                    self.notes = deepcopy(notes)
                    self.notes_revision = max(self.notes_revision, int(notes.get("notes_revision") or 0))
            elif kind == "director.guidance_changed":
                action = payload.get("action")
                if action == "keep":
                    gid = payload.get("guidance_id")
                    if gid and payload.get("followup_conditions"):
                        bucket = self.followups.setdefault(gid, [])
                        bucket.extend(deepcopy(payload["followup_conditions"]))
                    continue
                stream = int(payload.get("guidance_stream_revision") or 0)
                previous = payload.get("superseded_guidance")
                if isinstance(previous, dict):
                    old = deepcopy(previous)
                    old["status"] = "superseded"
                    self.guidance_history.append(old)
                guidance = payload.get("guidance")
                if isinstance(guidance, dict):
                    current = deepcopy(guidance)
                    current["effective_branch_id"] = s.branch_id
                    current["inherited"] = event.get("branch_id") != s.branch_id
                    self.guidance = current
                    self.guidance_revision = max(self.guidance_revision, stream,
                                                 int(current.get("guidance_revision") or 0))
                    self.guidance_history.append(deepcopy(current))
                else:
                    self.guidance = None
                    self.guidance_revision = max(self.guidance_revision, stream)
            elif kind == "director.probe_recorded":
                pid = payload.get("probe_id")
                if not isinstance(pid, str):
                    continue
                if pid not in self.probes:
                    self.probe_order.append(pid)
                row = self.probes.get(pid) or {}
                row.update(deepcopy(payload))
                row["probe_event_id"] = event.get("event_id")
                row["probe_event_seq"] = int(event.get("seq") or 0)
                self.probes[pid] = row
            elif kind == "director.probe_handled":
                pid = payload.get("probe_id")
                self.probe_handled[pid] = (int(event.get("seq") or 0),
                                           deepcopy(payload.get("handled") or {"kind": "skipped"}))
                row = self.probes.get(pid)
                if row is not None:
                    row["handled"] = deepcopy(payload.get("handled") or {"kind": "skipped"})
                    row["handled_event_id"] = event.get("event_id")
                for rid in payload.get("close_request_ids") or []:
                    request = self.requests.get(rid)
                    if request is not None:
                        request["closed_by"] = "probe_handled"
            elif kind == "director.feedback_recorded":
                self.feedback.append({**deepcopy(payload), "event_id": event.get("event_id"),
                                      "seq": event.get("seq")})
            elif kind == "director.handoff_recorded":
                tid = payload.get("task_id")
                if isinstance(tid, str):
                    self.handoffs[tid] = deepcopy(payload)
            elif kind == "director.request_closed":
                rid = payload.get("request_id")
                request = self.requests.get(rid)
                if request is not None:
                    request["closed_by"] = payload.get("reason") or "closed"
                    request["reused_task_id"] = payload.get("reused_task_id")
                self.closed.append({**deepcopy(payload), "seq": event.get("seq")})
        # A skip/retry decision recorded while a probe was still running wins
        # over the later terminal record's default handled marker.
        for pid, (handled_seq, handled) in self.probe_handled.items():
            row = self.probes.get(pid)
            if row is not None and handled_seq > int(row.get("probe_event_seq") or 0):
                row["handled"] = deepcopy(handled)
        # Merge follow-ups attached through keep actions.
        if isinstance(self.guidance, dict) and self.guidance.get("guidance_id") in self.followups:
            merged = list(self.guidance.get("followup_conditions") or [])
            merged.extend(self.followups[self.guidance["guidance_id"]])
            self.guidance["followup_conditions"] = merged

    def consumed_request_ids(self):
        out = set()
        for task in self.tasks.values():
            out.update(task.get("request_ids") or [])
        return out


class DirectorV2Service:
    def __init__(self, host, adapter=None, *, methods=None, run_in_thread=True):
        self.host = host
        self.adapter = adapter
        self.methods = methods or DirectorMethods()
        self.run_in_thread = run_in_thread
        self.log = host.log
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self.task_current = None
        self.probe_current = None
        self.last_result = None
        self._cfg_adapter = None
        self._cfg_sig = None
        self.adapter_info = None
        self._prep_error = {}
        self._runtime_waiters = set()
        self._material_sessions = {}
        host.director_v2 = self

    # ── configuration and roles ──
    def mode(self):
        value = (self.host.host_config or {}).get("director") or {}
        mode = value.get("mode")
        return mode if mode in ("off", "shadow", "pre_beat", "on") else "off"

    def probe_enabled(self):
        value = (self.host.host_config or {}).get("director") or {}
        probe = value.get("probe") if isinstance(value.get("probe"), dict) else {}
        return self.mode() == "on" and probe.get("enabled") is True

    def probe_role(self):
        role = resolve_role(self.host.host_config or {}, PURPOSE_PROBE)
        kind = (role.get("provider") or {}).get("kind")
        cli = kind in ("claude_cli", "codex_cli", "kimi_cli")
        if kind == "codex_cli":
            options, policy = {"reasoning_effort": config.DIRECTOR_PROBE_REASONING_EFFORT}, "explicit_max"
        elif kind == "kimi_cli":
            effort = role.get("reasoning_effort")
            options, policy = {"reasoning_effort": effort}, "saved_cli_option" if effort is not None else "cli_current_config"
        elif kind == "claude_cli":
            options, policy = {}, "cli_current_config"
        else:
            options = {"thinking": deepcopy(config.DIRECTOR_PROBE_THINKING),
                       "reasoning_effort": config.DIRECTOR_PROBE_REASONING_EFFORT}
            policy = "http_probe_contract"
        options.update(max_output_tokens=None)
        if cli:
            options.setdefault("thinking", None)
            options.setdefault("reasoning_effort", None)
            options["output_config"] = None
        role["probe_execution"] = {"provider_kind": kind, "effort_policy": policy,
                                   "explicit_max": kind in ("codex_cli", "openai-compatible", "anthropic", "fake",
                                                            "google_vertex", "google_gemini", "openai_responses", "azure_openai"),
                                   "request_options": options}
        return role

    def probe_ready(self):
        """The selected backend carries its own supported probe parameters."""
        role = self.probe_role()
        if role["state"] != "ready":
            return False, (role["issues"][0]["detail"] if role["issues"]
                           else "请在模型用途里显式保存 director_probe。")
        kind = (role.get("provider") or {}).get("kind")
        if kind not in ("openai-compatible", "anthropic", "fake", "claude_cli", "codex_cli", "kimi_cli",
                        "google_vertex", "google_gemini", "openai_responses", "azure_openai"):
            return False, "当前探针连接尚无可用的调用适配器。"
        return True, None

    def _role(self, purpose):
        return resolve_role(self.host.host_config or {}, purpose)

    def assert_mode_change_allowed(self, new_mode):
        """A suspended current beat cannot be dropped by turning director off."""
        if new_mode == "on" or self.host.session is None:
            return
        s = self.host.session
        proj = self.project(s)
        suspended = self._suspended_before_current(s, proj)
        if suspended is not None:
            raise _error("DIRECTOR_CURRENT_BEAT_BLOCKED",
                         "当前拍仍在等待导演；请先查询、明确重试或无指导继续这一拍，再切换导演模式。",
                         409, director_task_id=(suspended.get("task") or {}).get("task_id"))

    def set_config(self, body):
        body = body if isinstance(body, dict) else {}
        if set(body) - {"mode", "probe"}:
            raise _error("VALIDATION", "导演配置只接受 mode 与 probe。", 422)
        with self.host.lock:
            self.host._require_game()
            current = deepcopy((self.host.host_config or {}).get("director") or {})
            mode = body.get("mode", current.get("mode") or "off")
            if mode not in ("off", "shadow", "pre_beat", "on"):
                raise _error("VALIDATION", "导演模式必须是 off / shadow / pre_beat / on。", 422)
            probe = deepcopy(current.get("probe") or {}) if isinstance(current.get("probe"), dict) else {}
            if "probe" in body:
                patch = body["probe"]
                if not isinstance(patch, dict) or set(patch) - {"enabled"} or not isinstance(patch.get("enabled"), bool):
                    raise _error("VALIDATION", "probe 只接受 {enabled: true/false}。", 422)
                probe.update(patch)
            if not isinstance(probe.get("enabled"), bool):
                probe["enabled"] = False
            if probe["enabled"] and mode != "on":
                raise _error("DIRECTOR_PROBE_REQUIRES_ON",
                             "探针需要按需导演模式：请先把导演模式设为按需，再开启探针；本次没有暗改开关。", 422)
            if probe["enabled"] and not self.probe_role()["state"] == "ready":
                role = self.probe_role()
                raise _error("DIRECTOR_PROBE_UNCONFIGURED",
                             "探针模型尚未配置：" + (role["issues"][0]["detail"] if role["issues"] else "请在模型用途里显式保存 director_probe。"),
                             422)
            if probe["enabled"]:
                ready, why = self.probe_ready()
                if not ready:
                    raise _error("DIRECTOR_PROBE_BACKEND_UNSUPPORTED", "探针模型配置不可用：" + str(why), 422)
            config_next = deepcopy(self.host.host_config or {})
            config_next["director"] = {"mode": mode, "probe": {"enabled": probe["enabled"]}}
            self.host.set_config(config_next)
        return {"ok": True, "mode": mode, "probe": {"enabled": bool(probe["enabled"])},
                "probe_role": self.probe_role(), "model_purposes": {
                    "director": self._role(PURPOSE_MAIN), "director_light": self._role(PURPOSE_LIGHT),
                    "director_probe": self.probe_role()}}

    def set_probe(self, body):
        enabled = (body or {}).get("enabled")
        if not isinstance(enabled, bool):
            raise _error("VALIDATION", "probe.enabled 需要 true/false。", 422)
        return self.set_config({"probe": {"enabled": enabled}})

    def on_config_changed(self, previous, current):
        old = (previous or {}).get("director") or {}
        new = (current or {}).get("director") or {}
        if old.get("mode") != new.get("mode"):
            with self._lock:
                for slot in ("task_current", "probe_current"):
                    cur = getattr(self, slot)
                    if cur is not None and not cur.get("settled"):
                        cur["token"].cancel()
        old_probe = (old.get("probe") or {}).get("enabled") if isinstance(old.get("probe"), dict) else False
        new_probe = (new.get("probe") or {}).get("enabled") if isinstance(new.get("probe"), dict) else False
        if old_probe and not new_probe:
            with self._lock:
                cur = self.probe_current
                if cur is not None and not cur.get("settled"):
                    cur["token"].cancel()

    # ── prep / notes seed ──
    def _packs_dir(self) -> Path:
        custom = getattr(self.host, "packs_builtin_dir", None)
        return Path(custom) if custom else (Path(config.REPO_DIR) / "packs")

    def _prep(self, s):
        director = getattr(self.host, "director", None)
        if director is None:
            return None, None
        try:
            return director.prep_for(_module_id(s)) or (None, None)
        except Exception as exc:
            self._prep_error[_module_id(s)] = str(exc)
            return None, None

    def initial_notes(self, s):
        prep, old = self._prep(s)
        notes = empty_notes()
        notes.update(game_id=s.game_id, branch_id=s.branch_id, prep_id=(prep or {}).get("prep_id"),
                     prep_version=(prep or {}).get("prep_version"))
        entries = []
        for row in (old or {}).get("judgment_entries") or []:
            if not isinstance(row, dict) or not row.get("text"):
                continue
            entries.append({"note_id": row.get("entry_id") or f"seed-{len(entries) + 1}",
                            "kind": row.get("kind") if row.get("kind") in ("judgment", "expectation", "pace", "style", "promise", "unknown") else "judgment",
                            "text": row["text"], "status": "active", "scope": None,
                            "evidence_refs": list(row.get("evidence_refs") or []),
                            "revision": 1, "created_task_id": "prep", "updated_task_id": "prep",
                            "history": []})
        notes["entries"] = entries
        return notes

    def project(self, s):
        return V2Projection(self, s)

    def _applied_config(self, s):
        toolbox = getattr(self.host, "prompt_toolbox", None)
        return deepcopy(toolbox.get_applied_config(s)) if toolbox is not None else None

    def _task_catalog(self, s, applied):
        if applied is not None:
            return self.host.prompt_toolbox.director_catalog(applied)
        return self.host.style_presets.freeze_catalog()

    def _prompt_change(self, previous, current):
        if previous is None and current is None:
            return {"kind": "unchanged", "affected_package_ids": [], "guidance_needs_review": False}
        toolbox = getattr(self.host, "prompt_toolbox", None)
        if toolbox is None:
            return {"kind": "structural", "affected_package_ids": [], "guidance_needs_review": True}
        return toolbox.compare_applied_configs(previous, current)

    @staticmethod
    def _configuration_metadata(applied):
        if not isinstance(applied, dict):
            return None
        return {name: deepcopy(applied.get(name)) for name in ("schema", "binding", "config")}

    @classmethod
    def _director_prompt_packet(cls, packet):
        """Audit snapshots retain full versions; the model reads bodies through its tools."""
        def project(value):
            if isinstance(value, dict):
                return {key: (cls._configuration_metadata(child)
                              if key in ("applied_prompt_config", "prompt_config_basis") else project(child))
                        for key, child in value.items()}
            if isinstance(value, list):
                return [project(child) for child in value]
            return deepcopy(value)
        result = project(packet)
        if isinstance(result.get("style_presets"), dict):
            result["style_presets"].pop("applied_prompt_config", None)
        return result

    # ── guidance validity and actor-facing surface ──
    def _guidance_invalid_reason(self, s, proj, *, beat_id=None, runtime_binding=None):
        guidance = proj.guidance
        if not isinstance(guidance, dict) or guidance.get("status") != "active":
            return None if guidance is None else "withdrawn"
        applied = self._applied_config(s)
        prior = guidance.get("prompt_config_basis")
        if applied is not None and prior is None:
            return "prompt_toolbox_adopted"
        if prior is not None:
            change = self._prompt_change(prior, applied)
            if change.get("kind") == "structural":
                affected = set(change.get("affected_package_ids") or [])
                selected = set(guidance.get("package_ids") or (guidance.get("presentation") or {}).get("blocks") or [])
                if change.get("guidance_needs_review") and (not affected or bool(affected & selected)):
                    return "prompt_package_changed"
        prep, _ = self._prep(s)
        basis = guidance.get("basis") or {}
        if prep is not None and basis.get("prep_version") != prep.get("prep_version"):
            return "prep_mismatch"
        # The optional presentation extension follows its guidance's declared
        # scope even when the director omits a redundant invalidate_on row.
        # Legacy guidance without the extension keeps its original semantics.
        current_beat = s.meta.get("current_beat")
        if "presentation" in guidance:
            scope = guidance.get("scope") or {}
            if scope.get("kind") == "beat" and runtime_binding is not None and beat_id is not None:
                current_beat = beat_id
                # A runtime continuation allocates a new render beat while
                # consuming the answer for the same suspended settled round.
                # Reuse that task's logical beat only for its actual binding.
                task = proj.tasks.get((guidance.get("provenance") or {}).get("task_id")) or {}
                if (task.get("runtime_binding") == runtime_binding and task.get("status") in SUCCESS_TASK
                        and task.get("beat_id") == scope.get("beat_id")):
                    current_beat = task["beat_id"]
            if scope.get("kind") == "scene" and scope.get("scene_id") != _scene_id(s):
                return "scene_exit"
            if scope.get("kind") == "beat" and scope.get("beat_id") != current_beat:
                return "beat_end"
        checks = set()
        for row in guidance.get("invalidate_on") or []:
            if isinstance(row, dict):
                checks.add(row.get("kind"))
        for row in guidance.get("followup_conditions") or []:
            if isinstance(row, dict):
                checks.add(row.get("kind"))
        if "beat_end" in checks and (guidance.get("scope") or {}).get("kind") == "beat" \
                and (guidance.get("scope") or {}).get("beat_id") != current_beat:
            return "beat_end"
        if "scene_exit" in checks:
            scope = guidance.get("scope") or {}
            if scope.get("kind") == "beat" and scope.get("beat_id") != current_beat:
                return "beat_end"
            if scope.get("kind") == "scene" and scope.get("scene_id") != _scene_id(s):
                return "scene_exit"
        effective = {e.get("event_id") for e in s.effective_view()}
        for ref in (guidance.get("basis") or {}).get("source_refs") or []:
            if isinstance(ref, str) and ref.startswith("event:") and ref[6:] not in effective:
                return "source_voided"
        return None

    def current_guidance(self, s, proj=None, *, beat_id=None, runtime_binding=None):
        proj = proj or self.project(s)
        if self._guidance_invalid_reason(s, proj, beat_id=beat_id, runtime_binding=runtime_binding) is not None:
            return None
        return deepcopy(proj.guidance) if isinstance(proj.guidance, dict) and proj.guidance.get("status") == "active" else None

    def actor_guidance_for(self, s):
        if self.mode() != "on":
            return None
        return actor_guidance(self.current_guidance(s))

    # ── task/receipt lookup for actor continuation ──
    @staticmethod
    def _manual_successor(proj, task):
        rows = [row for row in proj.tasks.values() if row.get('auto_continue') is False
                and int(row.get('opened_seq') or 0) > int(task.get('opened_seq') or 0)
                and (row.get('user_target') or {}).get('phase') == 'suspended'
                and (row['user_target'].get('actor_request_id') in (task.get('request_ids') or [])
                     or (task.get('runtime_binding') is not None
                         and row['user_target'].get('runtime_binding') == task.get('runtime_binding')))]
        return max(rows, key=lambda row: int(row.get('opened_seq') or 0)) if rows else None

    def actor_reply_for(self, s, trigger, proj=None, *, runtime_binding=None):
        if self.mode() != "on" or not isinstance(trigger, dict):
            return None
        proj = proj or self.project(s)
        beat = trigger.get("beat_id")
        candidates = []
        for task in proj.tasks.values():
            if task.get("status") not in SUCCESS_TASK:
                continue
            if task.get("runtime_binding") != runtime_binding:
                continue
            if task.get("timing") == "before_current" and task.get("trigger_event_id") == trigger.get("event_id"):
                candidates.append(task)
            elif task.get("timing") == "after_beat" and task.get("new_input_event_id") == trigger.get("event_id"):
                candidates.append(task)
        if not candidates:
            for row in reversed(proj.closed):
                if (row.get("deduped_at_runtime_binding") == runtime_binding
                        and row.get("deduped_at_trigger_event_id") == trigger.get("event_id")
                        and row.get("reused_task_id")):
                    task = proj.tasks.get(row["reused_task_id"])
                    reply = (task or {}).get("reply") if isinstance((task or {}).get("reply"), dict) else None
                    if reply is not None:
                        return {"task_id": task["task_id"], "beat_id": beat,
                                "reused": True,
                                "reply": {"text": reply.get("text") or "",
                                          "evidence_refs": list(reply.get("evidence_refs") or []),
                                          "gap": reply.get("gap") or ""},
                                "followup_conditions": deepcopy(task.get("followup_conditions") or []),
                                "unresolved": deepcopy(task.get("unresolved") or [])}
            return None
        # A new discussion is a new task. An older task's retry generation must
        # not outrank the later question for this same suspended input.
        task = max(candidates, key=lambda row: (int(row.get("opened_seq") or 0), int(row.get("generation") or 0)))
        reply = task.get("reply") if isinstance(task.get("reply"), dict) else None
        if reply is None:
            return None
        return {"task_id": task["task_id"], "beat_id": beat,
                "reply": {"text": reply.get("text") or "", "evidence_refs": list(reply.get("evidence_refs") or []),
                          "gap": reply.get("gap") or ""},
                "followup_conditions": deepcopy(task.get("followup_conditions") or []),
                "unresolved": deepcopy(task.get("unresolved") or [])}

    def answered_questions(self, s, proj=None):
        proj = proj or self.project(s)
        out = []
        for task in sorted(proj.tasks.values(), key=lambda row: int(row.get("opened_seq") or 0)):
            if task.get("status") not in SUCCESS_TASK:
                continue
            questions = task.get("questions") or []
            reply = task.get("reply") or {}
            for question in questions:
                out.append({"task_id": task["task_id"], "question": question,
                            "answer": reply.get("text") or ""})
        return out[-16:]

    # ── packet decoration for the actor ──
    def decorate_packet(self, packet, s, trigger):
        if self.mode() != "on":
            return packet
        proj = self.project(s)
        guidance = actor_guidance(self.current_guidance(
            s, proj, beat_id=(trigger or {}).get("beat_id"), runtime_binding=packet.get("runtime_round")))
        packet["narrator_contract"] = config.NARRATOR_CONTRACT_V2
        packet["director_contract"] = CONTRACT
        packet["engine_direction_source"] = "director/2"
        packet["direction"] = None
        packet["director_guidance"] = guidance
        packet["director_reply"] = self.actor_reply_for(s, trigger, proj, runtime_binding=packet.get("runtime_round"))
        packet["director_request_method"] = ACTOR_REQUEST_METHOD
        packet["answered_questions"] = self.answered_questions(s, proj)
        packet["director_followups"] = deepcopy((guidance or {}).get("followup_conditions") or [])
        packet["director_request_port"] = {
            "schema": "actor-director-request-port/2",
            "timings": ["after_beat", "before_current"],
            "guidance_ref": (guidance or {}).get("guidance_id"),
            "allowed_refs": self._actor_allowed_refs(s, proj, trigger, runtime_binding=packet.get("runtime_round")),
            "max_refs": 8,
        }
        packet["director_request_example"] = {
            "timing": "after_beat", "issue": "当前指导与已经提交的事实冲突",
            "change_refs": [], "guidance_ref": (guidance or {}).get("guidance_id"),
            "question": "下一拍应该沿用哪一项安排？"}
        return packet

    def _actor_allowed_refs(self, s, proj, trigger, *, runtime_binding=None):
        refs = set()
        if trigger and trigger.get("event_id"):
            refs.add("event:" + str(trigger["event_id"]))
        view = s.effective_view()
        for event in view[-40:]:
            refs.add(_event_ref(event))
        for row in (self.current_guidance(s, proj, beat_id=(trigger or {}).get("beat_id"),
                                         runtime_binding=runtime_binding) or {}).get("basis", {}).get("source_refs") or []:
            refs.add(row)
        if isinstance(proj.guidance, dict):
            refs.add("direction:" + str(proj.guidance.get("guidance_id")))
        for note in effective_notes(proj.notes)[-24:]:
            refs.add("note:" + str(note.get("note_id")))
        for method in self.methods.load()["basic"]:
            refs.add(method["ref"])
        return sorted(refs)[:64]

    # ── task/material packet ──
    def _relevant_prep(self, s, prep):
        location = _location_id(s)
        rows = []
        for section in ("causal_view", "entry_points"):
            for row in (prep or {}).get(section) or []:
                if row.get("location_id") in (None, location):
                    rows.append({"kind": section, **deepcopy(row)})
        return rows[:24]

    def _effective_delta(self, s, proj, limit=None):
        limit = limit or config.DIRECTOR_EVENT_DELTA_MAX
        out = []
        for event in s.effective_view()[-limit * 4:]:
            if event.get("type") in _TASK_EXCLUDE:
                continue
            out.append({"event_ref": _event_ref(event), "seq": event.get("seq"), "type": event.get("type"),
                        "beat_id": event.get("beat_id"), "payload": deepcopy(event.get("payload") or {})})
        return out[-limit:]

    def _open_requests(self, proj):
        consumed = proj.consumed_request_ids()
        rows = []
        for rid in proj.request_order:
            row = proj.requests[rid]
            if rid in consumed or row.get("closed_by"):
                continue
            rows.append(deepcopy(row))
        return rows

    def _dedupe_requests(self, s, proj, trigger, requests):
        """Same question + no new basis reuses the answered task; no new call."""
        remaining, duplicates = [], []
        for request in requests:
            if request.get("needs_material"):
                remaining.append(request)
                continue
            refs = {ref for ref in request.get("change_refs") or [] if isinstance(ref, str)}
            match = None
            for task in sorted(proj.tasks.values(), key=lambda row: int(row.get("opened_seq") or 0),
                               reverse=True):
                if task.get("status") not in SUCCESS_TASK:
                    continue
                questions = [str(q).strip() for q in task.get("questions") or [] if q]
                if not questions or str(request.get("question") or "").strip() not in questions:
                    continue
                known = set(task.get("material_refs") or []) | set((task.get("baseline") or {}).get("source_refs") or [])
                if refs - known:
                    continue
                match = task
                break
            if match is None:
                remaining.append(request)
            else:
                duplicates.append((request, match))
        return remaining, duplicates

    def _build_task_packet(self, s, task, proj, read_results):
        prep, _ = self._prep(s)
        methods = self.methods.load()
        seams = self.methods.technical_seams() if hasattr(self.methods, "technical_seams") else []
        guidance = self.current_guidance(s, proj, beat_id=task.get("beat_id"),
                                         runtime_binding=task.get("runtime_binding"))
        notes = effective_notes(proj.notes)
        request_rows = [deepcopy(proj.requests.get(rid) or {"request_id": rid})
                        for rid in task.get("request_ids") or []]
        probe_rows = []
        for row in request_rows:
            if row.get("requested_by") == "probe" and row.get("probe_id"):
                probe_rows.append(deepcopy(proj.probes.get(row["probe_id"]) or {}))
        source_refs = set()
        if prep:
            source_refs.add("prep:current")
            if isinstance(prep.get("prep_id"), str) and prep["prep_id"]:
                source_refs.add(f"prep:{prep['prep_id']}")
            source_refs.update(prep.get("source_refs") or [])
        for row in self._relevant_prep(s, prep):
            source_refs.update(row.get("source_refs") or [])
        for row in notes:
            if row.get("note_id"):
                source_refs.add(f"note:{row['note_id']}")
            source_refs.update(row.get("evidence_refs") or [])
        if isinstance(guidance, dict):
            if guidance.get("guidance_id"):
                source_refs.add(f"direction:{guidance['guidance_id']}")
            source_refs.update((guidance.get("basis") or {}).get("source_refs") or [])
        for request in request_rows:
            source_refs.update(request.get("change_refs") or [])
        feedback = self._relevant_feedback(proj, task=task)
        for row in feedback:
            source_refs.add('feedback:' + row['feedback_id'])
            if row.get('event_id'):
                source_refs.add('event:' + row['event_id'])
        for row in task.get('discussion_context') or []:
            if row.get('receipt_event_id'):
                source_refs.add('event:' + row['receipt_event_id'])
        source_refs.update((task.get('conversation_coverage') or {}).get('earlier_event_refs') or [])
        for probe in probe_rows:
            source_refs.update(row.get("source_id") for row in probe.get("evidence") or []
                               if isinstance(row, dict))
        for method in methods["basic"]:
            source_refs.add(method["ref"])
        for seam in seams:
            source_refs.add(seam["ref"])
        for row in self._effective_delta(s, proj):
            source_refs.add(row["event_ref"])
        source_refs = {ref for ref in source_refs if isinstance(ref, str)}
        baseline = task["baseline"]
        packet = {
            "director_contract": CONTRACT,
            "output_constraints": director_output_constraints(),
            "role": task.get("purpose") or PURPOSE_LIGHT,
            "task": {"task_id": task["task_id"], "generation": task.get("generation") or 1,
                     "timing": task.get("timing"), "reasons": list(task.get("reasons") or []),
                     "request_ids": list(task.get("request_ids") or []),
                     "trigger_event_id": task.get("trigger_event_id"), "beat_id": task.get("beat_id"),
                     "scene_id": task.get("scene_id"),
                     "new_input_event_id": task.get("new_input_event_id")},
            "identity": {"game_id": s.game_id, "branch_id": s.branch_id, "module_id": _module_id(s),
                         "at_seq": s.last_seq(), "engine_revision": s.revision,
                         "beat_id": task.get("beat_id")},
            "baseline": {"prep_id": (prep or {}).get("prep_id"), "prep_version": (prep or {}).get("prep_version"),
                         "notes_revision": int(proj.notes_revision),
                         "guidance_revision": int(proj.guidance_revision),
                         "source_refs": sorted(source_refs)[:512]},
            "methods": {"technical_seams": deepcopy(seams),
                        "version": methods["version"], "basic": deepcopy(methods["basic"]),
                        "index": deepcopy(methods["index"]), "coverage": deepcopy(methods["coverage"]),
                        "missing": deepcopy(methods["missing"])},
            "read_port": {"schema": "agent-materials/1", "transport": "read_request.operations",
                          "refs": ["event", "module_source", "memory_page", "prep", "direction", "note",
                                   "sidequest", "feedback", "method", "file", "prompt_source", "prompt_package"],
                          "tools": tool_definitions(),
                          "coverage": "Actual source versions, Unicode ranges, cursors and task-bound read coverage"},
            "read_results": deepcopy(read_results),
            "read_round": len(read_results),
            "requests": request_rows,
            "probe_findings": probe_rows,
            "materials": {
                "relevant_prep": self._relevant_prep(s, prep),
                "notes": notes,
                "notes_history": deepcopy(proj.notes.get("history") or [])[-40:],
                "current_guidance": narrative_style.guidance_summary(guidance),
                "recent_events": self._effective_delta(s, proj),
                "event_coverage": {"window": config.DIRECTOR_EVENT_DELTA_MAX,
                                   "note": "此处只带最近相关事件；完整历史按 read_request 的 event: 引用补读，不能把窗口当全史。"},
                "recent_player_inputs": self._recent_inputs(s),
                "previous_menu": self._previous_menu(s),
                "actual_guidance_used": self._actual_guidance_used(s, proj),
                "confirmed_adaptations": deepcopy((prep or {}).get("authorship") or {}),
                "feedback": feedback,
                "sidequests": self._sidequest_state(s),
                "previous_probes": self._previous_probes(proj),
                "previous_tasks": [self._public_task(proj.tasks[tid]) for tid in proj.task_order[-6:]],
            },
            "effective_note_ids": [row.get("note_id") for row in notes if row.get("note_id")],
            "answered_questions": self.answered_questions(s, proj),
            "handoff": deepcopy(task.get("handoff")),
            "local_judgment": deepcopy(task.get("local_judgment")),
            "requirements": {"notes_ops": True, "guidance_keep_replace_withdraw": True,
                             "read_request": True, "main_director_handoff": True,
                             "do_not_write_mechanics": True, "learned": "new player input is pending, not accomplished fact"},
        }
        if _module_id(s) == "stormwreck":
            from . import stormwreck_source
            packet["materials"]["module_source_status"] = stormwreck_source.attach_to_director_packet(
                packet, s, config.REPO_DIR)
        catalog = task.get('style_catalog')
        if catalog is not None:
            if catalog.get("schema") == "prompt-package-catalog/1":
                packet["style_presets"] = deepcopy(catalog)
                packet["applied_prompt_config"] = deepcopy(task.get("applied_prompt_config"))
                for row in catalog.get("entries") or []:
                    if row.get("ref"):
                        source_refs.add(row.get("ref"))
                    for sub in row.get("source_refs") or []:
                        if isinstance(sub, dict) and sub.get("ref"):
                            source_refs.add(sub["ref"])
                packet["baseline"]["source_refs"] = sorted(source_refs)
            else:
                from .style_presets import director_catalog
                packet['style_presets'] = {'catalog_revision': catalog['revision'],
                    'entries': director_catalog(catalog), 'scales': deepcopy(catalog['scales']),
                    'length_bands': deepcopy(catalog['length_bands'])}
        for previous in packet['materials']['previous_tasks']:
            if isinstance(previous.get('guidance'), dict):
                previous['guidance'] = narrative_style.guidance_summary(previous['guidance'])
        user_target = task.get('user_target')
        if isinstance(user_target, dict):
            source = next((e for e in s.effective_view() if e.get('event_id') == user_target.get('event_id')), None)
            packet['user_discussion'] = {
                'source': deepcopy(user_target), 'question': task.get('user_text') or '',
                'reply_to_task_id': task.get('reply_to_task_id'),
                'previous_turns': deepcopy(task.get('discussion_context') or []),
                'coverage': deepcopy(task.get('conversation_coverage') or {}),
                'target_prose': _event_text(source) if source is not None else None,
                'actor_continuation': 'await_explicit' if user_target['phase'] == 'suspended' else 'not_applicable'}
            packet['requirements']['learned'] = (
                '用户是在场外就已正式发表正文向导演提问；原输入已经演过，不是待演输入。答复、笔记和后续指导沿原合同交付，'
                '不重写旧文、不执行动作；如需指导后续，使用当前scene或persistent范围。'
                if user_target['phase'] == 'published' else
                '用户给真实挂起的当前拍补充导演问题；原输入和已结算结果保留。导演只答复和交指导；演员等待用户明确继续。')
        # Baseline revisions frozen at open; a changed revision is stale, not silently rebased.
        packet["baseline"]["notes_revision"] = int(baseline.get("notes_revision") or 0)
        packet["baseline"]["guidance_revision"] = int(baseline.get("guidance_revision") or 0)
        packet["baseline"]["prep_version"] = baseline.get("prep_version")
        trigger = next((event for event in s.effective_view() if event.get("event_id") == task.get("trigger_event_id")), None)
        if trigger is not None and trigger.get('type') == OPENING_REQUEST:
            packet['materials']['system_opening'] = deepcopy(trigger.get('payload') or {})
            packet['requirements']['learned'] = '本次是系统明确载入已保存首场景，没有玩家行动；指导演员呈现场景和在场人物，行动、资源和时间均保持权威状态。'
        if trigger is not None and trigger.get("type") == action_story.REQUEST:
            settled_results = action_story.packet_results(s, trigger)
            packet["materials"]["settled_action_results"] = settled_results
            packet["baseline"]["source_refs"] = sorted(set(packet["baseline"]["source_refs"])
                                                       | {_event_ref(row) for row in settled_results})
            packet["requirements"]["learned"] += " 本次动作已经正式结算；只承接公开结果，不重执行、扣资源或推进时间。"
        if isinstance(task.get("runtime_binding"), dict):
            binding = task["runtime_binding"]
            public = self.host._runtime_view(s)
            span = binding["event_range"]
            packet["task"]["runtime_round"] = deepcopy(binding)
            packet["materials"]["settled_combat"] = {
                "binding": deepcopy(binding), "phase": public["phase"],
                "observer_id": public["observer_id"], "participants": deepcopy(public["participants"]),
                "facts": [deepcopy(row) for row in public["mechanical_log"]
                          if span["first_seq"] <= row.get("seq", 0) <= span["last_seq"]]}
        return packet

    def _recent_inputs(self, s):
        rows = [{"event_ref": _event_ref(e), "seq": e.get("seq"), "beat_id": e.get("beat_id"),
                 **deepcopy(e.get("payload") or {})}
                for e in s.effective_view() if e.get("type") == "player.action"][-4:]
        return rows

    def _previous_menu(self, s):
        narrations = [e for e in s.effective_view() if e.get("type") == "narration.rendered"]
        if not narrations:
            return {"state": "none_recorded", "coverage": "还没有已提交正文可选择。"}
        last = narrations[-1]
        payload = last.get("payload") or {}
        players = [e for e in s.effective_view() if e.get("type") == "player.action"
                   and int(e.get("seq") or 0) > int(last.get("seq") or 0)]
        choice = players[0].get("payload") if players else None
        return {"source_event_id": last.get("event_id"), "beat_id": last.get("beat_id"),
                "options": deepcopy(payload.get("options") or []),
                "action_suggestions": deepcopy(payload.get("action_suggestions") or {}),
                "player_choice_after_menu": deepcopy(choice),
                "coverage": "上一份实际菜单与之后第一句玩家输入分开保存。"}

    def _actual_guidance_used(self, s, proj):
        narrations = [e for e in s.effective_view() if e.get("type") == "narration.rendered"]
        if not narrations:
            return {"state": "none_recorded"}
        payload = narrations[-1].get("payload") or {}
        materials = payload.get("materials") or {}
        return {"source_event_id": narrations[-1].get("event_id"),
                "director_guidance_id": materials.get("director_guidance_id"),
                "director_guidance_revision": materials.get("director_guidance_revision"),
                "direction_id": materials.get("direction_id"),
                "direction_revision": materials.get("direction_revision"),
                "current_guidance_id": (proj.guidance or {}).get("guidance_id"),
                "coverage": "上面是上一拍正文实际记录的版本；current 只表示现在的有效版本。"}

    def _relevant_feedback(self, proj, *, task=None):
        s = self.host.session
        scene = _scene_id(s)
        frozen = set((task or {}).get('used_feedback_ids') or []) if task is not None else None
        out = []
        for row in proj.feedback:
            feedback_id = row.get('feedback_id')
            if frozen is not None and feedback_id not in frozen:
                continue
            if frozen is None and (row.get('delivery') != 'once' or feedback_id in proj.feedback_consumed):
                continue
            if frozen is not None and proj.feedback_consumed.get(feedback_id) not in (None, (task or {}).get('task_id')):
                continue
            scope = row.get("scope") or {}
            if scope.get("kind") == "scene" and scope.get("scene_id") != scene:
                continue
            if row.get('game_id') != s.game_id or row.get('branch_id') != s.branch_id:
                continue
            target = row.get('target') or {}
            if not target and frozen is not None:
                # Old records are only admitted through an explicit association.
                # Their original scope remains intact, not rewritten to this beat.
                if scope.get('kind') == 'beat':
                    old = next((e for e in s.effective_view() if e.get('type') == 'narration.rendered'
                                and e.get('beat_id') == scope.get('beat_id') and e.get('scene_id') == scene), None)
                    target = {'event_id': old['event_id'], 'phase': 'legacy_reference'} if old else {}
                elif scope.get('kind') in ('scene', 'branch'):
                    target = {'event_id': row.get('event_id'), 'phase': 'legacy_reference'}
            if scope.get('kind') == 'beat' and (scope.get('scene_id') != scene or not target.get('event_id')):
                continue
            if target.get('event_id') and not any(e.get('event_id') == target['event_id'] for e in s.effective_view()):
                continue
            if not target and scope.get('kind') != 'branch':
                continue
            out.append({"feedback_id": row.get("feedback_id"), "text": row.get("text"),
                        'event_id': row.get('event_id'), 'target': deepcopy(target),
                        "scope": deepcopy(scope), "source": "out_of_character"})
        return out if frozen is not None else out[-12:]

    def _sidequest_state(self, s, *, include_secret_vault=False):
        rows = [e for e in s.effective_view() if str(e.get("type") or "").startswith("sidequest.")]
        svc = getattr(self.host, "sidequest", None)
        if svc is None:
            dview = None
        elif include_secret_vault:
            dview = svc.director_view(s)
        else:
            dview = svc.player_view(s)
        if not rows:
            return {"state": "no_records", "generator": "connected" if svc is not None else "not_connected",
                    "coverage": "支线生成器已就绪；当前分支还没有已生成的支线记录。",
                    "frameworks": [], "vault": dview}
        return {"state": "records_present", "generator": "connected" if svc is not None else "not_connected",
                "coverage": "已接入单盲盖牌支线生成器（含待用/进行中/已收束的完整幕后底牌供导演查阅）。",
                "frameworks": [{"event_ref": _event_ref(e), "type": e.get("type"),
                                "payload": deepcopy(e.get("payload") or {})} for e in rows[-12:]],
                "vault": dview}

    def _previous_probes(self, proj):
        out = []
        for pid in proj.probe_order[-6:]:
            row = proj.probes[pid]
            out.append({"probe_id": pid, "target_event_id": (row.get("target") or {}).get("event_id"),
                        "decision": row.get("decision"), "status": row.get("status"),
                        "issue": row.get("issue"), "director_question": row.get("director_question"),
                        "handled": deepcopy(row.get("handled") or {})})
        return out

    # ── task-bound, full-source material access ──
    def _material_records(self, s, task):
        proj = self.project(s)
        rows, seen = [], set()

        def add(ref, value, title, text=None, domain="director"):
            if ref in seen:
                return
            seen.add(ref)
            original = deepcopy(value)
            rows.append(RecordMaterial(ref, domain, title, title,
                json.dumps(original, ensure_ascii=False, indent=1) if text is None else text,
                original, related_refs(original)))

        prep, _ = self._prep(s)
        if prep:
            add("prep:current", prep, "当前完整模组底稿")
            if prep.get("prep_id"):
                add("prep:" + str(prep["prep_id"]), prep, "完整模组底稿")

            def prep_entries(value):
                if isinstance(value, dict):
                    identity = value.get("id") or value.get("entry_id") or value.get("review_point_id")
                    if identity:
                        add("prep:" + str(identity), value, "模组底稿原条目")
                    for child in value.values():
                        prep_entries(child)
                elif isinstance(value, list):
                    for child in value:
                        prep_entries(child)
            prep_entries(prep)
        add("note:state", proj.notes, "完整导演笔记及历史")
        for row in proj.notes.get("entries") or []:
            if row.get("note_id"):
                add("note:" + str(row["note_id"]), row, "导演笔记原条目及历史")
        for row in [proj.guidance, *proj.guidance_history]:
            if isinstance(row, dict) and row.get("guidance_id"):
                add("direction:" + str(row["guidance_id"]), row, "导演指导原版本")
        for row in proj.feedback:
            if row.get("feedback_id"):
                add("feedback:" + str(row["feedback_id"]), row, "完整场外反馈及来源")
        side = self._sidequest_state(s)
        add("sidequest:state", side, "当前支线状态及完整来源")
        for row in side.get("frameworks") or []:
            event_ref = row.get("event_ref") or ""
            if event_ref.startswith("event:"):
                add("sidequest:" + event_ref[6:], row, "支线框架原记录")
        for seam in self.methods.technical_seams() if hasattr(self.methods, "technical_seams") else []:
            add(seam["ref"], seam, "当前导演职责独立说明", seam["text"], "methods")
        applied = task.get("applied_prompt_config")
        if applied is not None:
            toolbox = self.host.prompt_toolbox
            for source in applied.get("sources") or []:
                source_id = source["source_id"]
                actual = toolbox.read_applied_material(applied, source_id)
                add("prompt_source:" + source_id, actual, source_id, actual["text"], "prompts")
            for entry in (task.get("style_catalog") or {}).get("entries") or []:
                package_id = entry.get("package_id") or entry["id"]
                actual = toolbox.read_applied_package(applied, package_id)
                add("prompt_package:" + package_id, actual, entry.get("name") or package_id,
                    actual["text"], "prompts")
        return rows

    def _material_aliases(self, s):
        aliases = self.methods.aliases() if hasattr(self.methods, "aliases") else {}
        root = self._packs_dir() / str(_module_id(s) or "")
        if root.is_dir():
            for path in root.rglob("*"):
                if path.is_file() and path.suffix.lower() in TEXT_SUFFIXES:
                    relative = path.relative_to(root).as_posix()
                    aliases[f"module_source:packs/{_module_id(s)}/{relative}"] = (
                        "file:module/" + quote(relative, safe="/-._~"))
        return aliases

    def _material_task_guard(self, s, scope, task):
        current = self.task_current
        if (current is None or current.get("session") is not s or current.get("settled")
                or current.get("task_id") != scope.task_id
                or int(current.get("generation") or 1) != scope.generation
                or (current.get("purpose") or PURPOSE_LIGHT) != scope.purpose
                or current.get("token") is None or current["token"].cancelled):
            raise MaterialError("task_stale", "资料请求不属于当前正在执行的导演任务和代次。")
        why = self._baseline_stale(task, s)
        if why is None:
            why = self._baseline_stale({**task, "baseline": scope.baseline}, s)
        if why:
            raise MaterialError("task_stale", "导演任务的事实或选材依据已变化。", reason=why)
        return {"task_id": scope.task_id, "generation": scope.generation,
                "purpose": scope.purpose, "status": "running", "baseline": deepcopy(scope.baseline)}

    def _material_session(self, s, task):
        key = (task["task_id"], int(task.get("generation") or 1), task.get("purpose") or PURPOSE_LIGHT)
        cached = self._material_sessions.get(key)
        if cached is not None:
            return cached
        prior_states = [row["material_session"]
                        for row in reversed(self.reads_for(s, task["task_id"], generation=key[1]))
                        if isinstance(row.get("material_session"), dict)]
        frozen_baseline = task.get("material_scope_baseline")
        if frozen_baseline is None:
            # Older receipts stored a display/evidence baseline over the task
            # baseline. Recover the existing same-task scope rather than bind
            # its saved cursors to a freshly assembled scope.
            for candidate in prior_states:
                binding = candidate.get("binding") or {}
                original = binding.get("baseline") or {}
                if (binding.get("task_id") == key[0] and binding.get("generation") == key[1]
                        and binding.get("purpose") == key[2]
                        and binding.get("game_id") == s.game_id and binding.get("branch_id") == s.branch_id
                        and binding.get("module_id") == _module_id(s)
                        and all(original.get(name) == task["baseline"].get(name)
                                for name in ("prep_version", "notes_revision", "guidance_revision"))):
                    frozen_baseline = original
                    break
        frozen_baseline = deepcopy(frozen_baseline if frozen_baseline is not None else task["baseline"])
        task["material_scope_baseline"] = frozen_baseline
        scope = TaskScope(task["task_id"], key[2], s.game_id, s.branch_id, _module_id(s),
            ("methods", "module", "party", "events", "memory", "director", "prompts"),
            generation=key[1], allowed_refs=None, baseline=frozen_baseline)
        method_root = FileRoot("director_methods", getattr(self.methods, "root", Path(config.REPO_DIR) / ".agents" / "skills" / "module-director"),
                               "methods", "完整导演方法及原文引用")
        repo = Path(config.REPO_DIR)
        extra_roots = (
            method_root,
            FileRoot("npc_methods", repo / "handoffs" / "style-tool-tests" / "2026-10-27-npc-shaping-v0.1",
                     "methods", "已采用 NPC 塑造技法原文"),
            FileRoot("director_architecture", repo / "brainstorms" / "2026-10-19-独立文游软件研究",
                     "methods", "导演运行职责与来源接口"),
            FileRoot("director_protocols", repo / "docs" / "director", "methods", "导演与探针正式协议原文"),
        )
        source_dir = repo / "private" / "stormwreck-source" / "canonical-units"
        source_roots = ((FileRoot("module_source", source_dir, "module", "私有原书保真单元"),)
                        if _module_id(s) == "stormwreck" and source_dir.is_dir() else ())
        access = HostMaterialAccess(self.host, config.REPO_DIR, method_roots=extra_roots,
            source_roots=source_roots,
            event_text_reader=_event_text, extra_records=lambda session: self._material_records(session, task),
            aliases=self._material_aliases(s),
            task_guard=lambda session, binding: self._material_task_guard(session, binding, task))
        saved = None
        for candidate in prior_states:
            if candidate.get("binding") == scope.binding():
                saved = candidate
                break
        session = access.open_task(scope, saved)
        self._material_sessions[key] = session
        return session

    def _execute_material_request(self, s, task, request, previous_results):
        session = self._material_session(s, task)
        explicit_ops = deepcopy(request.get("operations") or [])
        explicit_read_refs = {
            op.get("arguments", {}).get("ref")
            for op in explicit_ops
            if isinstance(op, dict)
            and op.get("operation") == "materials_read"
            and isinstance(op.get("arguments"), dict)
            and isinstance(op.get("arguments", {}).get("ref"), str)
        }
        seen_refs = set()
        operations = []
        for ref in request.get("refs") or []:
            if ref in explicit_read_refs or ref in seen_refs:
                continue
            seen_refs.add(ref)
            operations.append({"operation": "materials_read", "arguments": {"ref": ref}})
        operations.extend(explicit_ops)
        seen = set()
        for row in previous_results:
            seen.update((row.get("coverage") or {}).get("progress_keys") or [])
        results, progress_keys = [], []
        for operation in operations:
            result = session.dispatch(operation["operation"], operation["arguments"])
            requested_ref = operation["arguments"].get("ref")
            if isinstance(result.get("text"), str) and requested_ref and requested_ref != result.get("ref"):
                result["requested_ref"] = requested_ref
            if result.get("read_id"):
                progress_key = "read:" + result["read_id"]
            else:
                stable = {name: value for name, value in result.items() if name not in ("new_material", "coverage")}
                progress_key = "result:" + _sha({"operation": operation, "result": stable})
            progress_keys.append(progress_key)
            results.append({"operation": operation["operation"], "arguments": operation["arguments"], **result})
        coverage = {"schema": "agent-materials/1", "requested": len(results),
                    "read": sum(isinstance(row.get("text"), str) and row.get("status") in ("read", "ok") for row in results),
                    "new_material": any(key not in seen for key in progress_keys),
                    "progress_keys": progress_keys, "results": results}
        return coverage, session.export_state()

    # ── legacy standalone ref reader (old recordings retain their format) ──
    def _read_material(self, ref, s, proj):
        if not isinstance(ref, str) or ":" not in ref:
            return {"ref": ref, "status": "out_of_scope", "detail": "不是可读来源"}
        kind, value = ref.split(":", 1)
        if kind == "event":
            event = next((e for e in s.effective_view() if e.get("event_id") == value), None)
            if event is None:
                return {"ref": ref, "status": "missing", "detail": "这个事件不在当前有效分支"}
            if event.get("type") in ("model.call_recorded", "director.read_result"):
                return {"ref": ref, "status": "out_of_scope",
                        "detail": "模型调用录制与内部补读不进入导演可读材料"}
            text = _event_text(event)
            return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text),
                    "source_type": event.get("type"), "seq": event.get("seq")}
        if kind == "module_source":
            return self._read_module_source(ref, value, s)
        if kind == "prep":
            prep, _ = self._prep(s)
            row = self._find_by_id(prep, value)
            if row is None:
                return {"ref": ref, "status": "missing", "detail": "手写底稿没有这个条目"}
            text = json.dumps(row, ensure_ascii=False, indent=1, sort_keys=True)
            return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text),
                    "path": "service/fixtures/director"}
        if kind == "direction":
            for row in [proj.guidance] + list(proj.guidance_history):
                if isinstance(row, dict) and str(row.get("guidance_id")) == value:
                    text = json.dumps(row, ensure_ascii=False, indent=1, sort_keys=True)
                    return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text)}
            return {"ref": ref, "status": "missing", "detail": "这个指导版本不在当前分支"}
        if kind == "note":
            for row in proj.notes.get("entries") or []:
                if str(row.get("note_id")) == value:
                    text = json.dumps(row, ensure_ascii=False, indent=1, sort_keys=True)
                    return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text)}
            for row in (proj.notes.get("history") or []):
                pass
            return {"ref": ref, "status": "missing", "detail": "这个笔记条目不在当前有效集合"}
        if kind == "feedback":
            for row in proj.feedback:
                if str(row.get("feedback_id")) == value:
                    text = str(row.get("text") or "")
                    return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text)}
            return {"ref": ref, "status": "missing", "detail": "没有这条场外反馈"}
        if kind == "sidequest":
            state = self._sidequest_state(s)
            if value == "state":
                text = json.dumps(state, ensure_ascii=False, indent=1, sort_keys=True)
                return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text),
                        "coverage": state["coverage"]}
            hit = next((row for row in state["frameworks"] if row["event_ref"] == _event_ref({"event_id": value})), None)
            if hit is None:
                return {"ref": ref, "status": "missing",
                        "detail": "没有可读取的支线框架记录；支线生成器本批未接入",
                        "coverage": state["coverage"]}
            text = json.dumps(hit, ensure_ascii=False, indent=1, sort_keys=True)
            return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text)}
        if kind == "memory_page":
            return self._read_memory_page(ref, value, s)
        if kind == "method":
            result = self.methods.read(ref)
            if result.get("status") == "read":
                result["text"] = _clip(result["text"])
            return result
        return {"ref": ref, "status": "out_of_scope", "detail": f"不开放读取来源类别：{kind}"}

    def _find_by_id(self, value, wanted):
        if isinstance(value, dict):
            if str(value.get("id") or value.get("entry_id") or value.get("review_point_id") or "") == str(wanted):
                return value
            for item in value.values():
                hit = self._find_by_id(item, wanted)
                if hit is not None:
                    return hit
        elif isinstance(value, list):
            for item in value:
                hit = self._find_by_id(item, wanted)
                if hit is not None:
                    return hit
        return None

    def _read_module_source(self, ref, value, s):
        module_id = _module_id(s) or ""
        match = re.fullmatch(r"packs/([^/]+)/([^/]+)", str(value))
        if not match or match.group(1) != module_id or match.group(2) not in PACK_FILES:
            return {"ref": ref, "status": "out_of_scope",
                    "detail": "模组来源只开放当前模组包内已列出的场景材料"}
        path = str(self._packs_dir() / module_id / match.group(2))
        try:
            if not os.path.isfile(path) or os.path.getsize(path) > 512 * 1024:
                return {"ref": ref, "status": "missing", "detail": "模组来源不存在或超过读取上限"}
            with open(path, encoding="utf-8") as stream:
                text = stream.read()
        except OSError as exc:
            return {"ref": ref, "status": "missing", "detail": f"模组来源暂未读到：{type(exc).__name__}"}
        return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text),
                "path": "packs/" + module_id + "/" + match.group(2)}

    def _read_memory_page(self, ref, value, s):
        try:
            from . import memory as mem
            page = next((p for p in mem.pages(s) if str(p.get("page_id")) == str(value)), None)
        except Exception:
            page = None
        if page is None:
            return {"ref": ref, "status": "missing", "detail": "没有这一页记忆；摘要缺失不等于事实不存在"}
        text = json.dumps({k: page.get(k) for k in ("page_id", "scene_id", "summary", "facts", "source_event_ids")},
                          ensure_ascii=False, indent=1, sort_keys=True)
        return {"ref": ref, "status": "read", "text": _clip(text), "sha256": _text_sha(text),
                "active": page.get("active")}

    def read_refs(self, refs, s, proj=None, already=None):
        proj = proj or self.project(s)
        already = already or {}
        results, total = [], 0
        for ref in refs or []:
            row = self._read_material(ref, s, proj)
            sha = row.get("sha256") or (row.get("ref") + ":" + row.get("status"))
            row["new_material"] = already.get(ref) != sha
            if row.get("status") == "read":
                total += len(row.get("text") or "")
                if total > config.DIRECTOR_READ_TOTAL_MAX:
                    row = {**row, "text": _clip(row.get("text"), max(0, config.DIRECTOR_READ_TOTAL_MAX - (total - len(row["text"])))),
                           "truncated": True}
            results.append(row)
        coverage = {"requested": len(results),
                    "read": sum(1 for r in results if r.get("status") == "read"),
                    "missing": sum(1 for r in results if r.get("status") == "missing"),
                    "out_of_scope": sum(1 for r in results if r.get("status") == "out_of_scope"),
                    "new_material": any(r.get("new_material") for r in results),
                    "results": results}
        return coverage

    # ── input lifecycle ──
    def _suspended_before_current(self, s, proj, trigger=None):
        view = s.effective_view()
        players = [e for e in view if e.get("type") in ACTOR_TRIGGERS]
        if not players:
            return None
        latest = players[-1]
        if trigger is not None and latest.get("event_id") != trigger.get("event_id"):
            return None
        rows = [row for row in proj.requests.values()
                if row.get("timing") == "before_current"
                and row.get("trigger_event_id") == latest.get("event_id")
                and not row.get("closed_by")]
        if not rows:
            return None
        request = rows[-1]
        if any(e.get("type") == "narration.rendered" and e.get("beat_id") == latest.get("beat_id") for e in view):
            return None
        consumed = proj.consumed_request_ids()
        task = next((t for t in proj.tasks.values()
                     if request["request_id"] in (t.get("request_ids") or [])), None)
        if task is not None and task.get("status") == "continued_without_direction":
            # The explicit continue itself starts the actor; until a narration
            # exists it is still the current-beat continuation.
            return {"request": request, "task": task, "status": "continuing"}
        return {"request": request, "task": task,
                "status": task.get("status") if task else "requested"}

    def before_input(self, s, body):
        """Called before committing a new player.action; never commits itself."""
        if self.mode() != "on":
            return None
        proj = self.project(s)
        suspended = self._suspended_before_current(s, proj)
        if suspended is not None:
            raise _error("DIRECTOR_CURRENT_BEAT_BLOCKED",
                         "当前拍仍在等待导演答复；请先查询、明确重试或无指导继续这一拍。", 409,
                         request_id=(body or {}).get("request_id"),
                         director_task_id=(suspended.get("task") or {}).get("task_id"),
                         director_request_id=(suspended.get("request") or {}).get("request_id"))
        with self._lock:
            cur = self.task_current
            if cur is not None and not cur.get("settled"):
                latest = next((e for e in reversed(s.effective_view()) if e.get("type") in ACTOR_TRIGGERS), None)
                if latest is not None and cur.get("new_input_event_id") == latest.get("event_id"):
                    raise _error("DIRECTOR_TASK_IN_PROGRESS",
                                 "导演正在处理这条输入；请等待答复或先查询原任务。", 409,
                                 request_id=(body or {}).get("request_id"),
                                 director_task_id=cur.get("task_id"))
        probe = self._active_probe()
        if probe is not None and probe.get("input_saved"):
            latest = next((e for e in reversed(s.effective_view()) if e.get("type") in ACTOR_TRIGGERS), None)
            target_seq = int((probe.get("target") or {}).get("narration_seq") or 0)
            if latest is not None and int(latest.get("seq") or 0) > target_seq:
                raise _error("DIRECTOR_PROBE_WAIT",
                             "这张输入已保存，正在等本次探针检查完成；不会先用旧指导生成下一拍。", 409,
                             request_id=(body or {}).get("request_id"), probe_id=probe.get("probe_id"))
        latest_player = next((e for e in reversed(s.effective_view()) if e.get("type") in ACTOR_TRIGGERS), None)
        for pid in reversed(proj.probe_order):
            row = proj.probes[pid]
            if (row.get("input_saved") and row.get("status") in
                    ("failed", "outcome_unknown", "invalid_output", "cancelled", "unconfigured",
                     "interrupted", "stale", "save_pending")
                    and (row.get("handled") or {}).get("kind") not in ("skipped", "saved_request")
                    and latest_player is not None
                    and int(latest_player.get("seq") or 0) > int((row.get("target") or {}).get("narration_seq") or 0)):
                raise _error("DIRECTOR_PROBE_FAILED_WAIT",
                             "这张输入仍在等探针处理：请查询原探针，明确重试或跳过后再继续。", 409,
                             request_id=(body or {}).get("request_id"), probe_id=pid)
        return None

    def prepare_input(self, s, trigger, *, runtime_binding=None):
        """Called with Host.lock after player.action and before the actor."""
        if self.mode() != "on":
            return {"action": "proceed", "status": self.mode(), "review_request_id": None}
        if runtime_binding is not None:
            return self._prepare_runtime_input(s, trigger, runtime_binding)
        proj = self.project(s)
        suspended = self._suspended_before_current(s, proj, trigger)
        if suspended is not None:
            task_status = (suspended.get("task") or {}).get("status") or "requested"
            return {"action": "wait", "status": "current_beat_blocked",
                    "review_request_id": (suspended.get("task") or {}).get("task_id") or
                                          suspended["request"]["request_id"],
                    "director_task_id": (suspended.get("task") or {}).get("task_id"),
                    "director_request_id": suspended["request"]["request_id"],
                    "timing": "before_current", "blocking": True,
                    "v2_phase": "continuation_pending" if task_status in SUCCESS_TASK else "current_beat_blocked"}
        probe = self._active_probe()
        if probe is not None and not probe.get("settled"):
            with self._lock:
                if self.probe_current is not None and self.probe_current.get("probe_id") == probe.get("probe_id"):
                    self.probe_current["input_saved"] = True
                    self.probe_current["waiter"] = True
            return {"action": "wait", "status": "waiting_probe", "probe_id": probe.get("probe_id"),
                    "review_request_id": None, "blocking": True, "v2_phase": "waiting_probe",
                    "director_task_id": probe.get("task_id")}
        requests = self._open_requests(proj)
        invalidation = self._guidance_invalid_reason(s, proj)
        if requests and invalidation is None:
            requests, duplicates = self._dedupe_requests(s, proj, trigger, requests)
            for request, task in duplicates:
                self.host._commit(s, [ev.draft("director.request_closed", {
                    "request_id": request["request_id"], "reason": "answered_duplicate",
                    "reused_task_id": task["task_id"],
                    "reply": deepcopy(task.get("reply")),
                    "deduped_at_trigger_event_id": trigger.get("event_id")}, source="author")],
                    request_id=f"director-v2-dedupe:{request['request_id']}:{trigger.get('event_id')}",
                    state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)
            if duplicates:
                proj = self.project(s)
        reasons = []
        if requests:
            reasons.append("actor_request" if any(r.get("requested_by") == "actor" for r in requests) else "probe_review")
        if invalidation:
            # Deterministic source failure is executed by the Host: the old
            # guidance is withdrawn before it can be injected into a new beat.
            self._expire_guidance(s, proj, invalidation)
            proj = self.project(s)
            reasons.append("direction_invalidated")
        if trigger.get("type") == OPENING_REQUEST:
            previous = [row for row in proj.tasks.values()
                        if row.get("trigger_event_id") == trigger.get("event_id")]
            latest = max(previous, key=lambda row: (int(row.get("opened_seq") or 0),
                         int(row.get("generation") or 1))) if previous else None
            if latest is None:
                reasons.append("opening_scene")
            elif latest.get("status") not in SUCCESS_TASK:
                return {"action": "wait", "status": latest.get("status") or "queued",
                        "review_request_id": latest["task_id"], "director_task_id": latest["task_id"],
                        "blocking": True, "v2_phase": "director_running"}
        if not reasons:
            return {"action": "proceed", "status": "idle", "review_request_id": None}
        task = self.open_task(s, proj, trigger, requests, reasons=reasons,
                              invalidation=invalidation)
        return {"action": "run", "status": "queued", "review_request_id": task["task_id"],
                "director_task_id": task["task_id"], "timing": task["timing"],
                "blocking": True, "v2_phase": "director_running"}

    def _prepare_runtime_input(self, s, trigger, binding):
        """The next settled text consumes pending after_beat work, not a new round trigger."""
        proj = self.project(s)
        requests = [row for row in self._open_requests(proj) if row.get("timing") == "after_beat"]
        if not requests:
            return {"action": "proceed", "status": "idle", "review_request_id": None}
        invalidation = self._guidance_invalid_reason(s, proj, beat_id=trigger.get("beat_id"), runtime_binding=binding)
        if invalidation is None:
            requests, duplicates = self._dedupe_requests(s, proj, trigger, requests)
            for request, task in duplicates:
                self.host._commit(s, [ev.draft("director.request_closed", {
                    "request_id": request["request_id"], "reason": "answered_duplicate",
                    "reused_task_id": task["task_id"], "reply": deepcopy(task.get("reply")),
                    "deduped_at_trigger_event_id": trigger.get("event_id"),
                    "deduped_at_runtime_binding": deepcopy(binding)}, source="author")],
                    request_id=f"director-v2-dedupe:{request['request_id']}:{binding['generation_id']}",
                    state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)
            if not requests:
                return {"action": "proceed", "status": "answered_duplicate", "review_request_id": None}
            if duplicates:
                proj = self.project(s)
        reasons = ["actor_request" if any(row.get("requested_by") == "actor" for row in requests) else "probe_review"]
        if invalidation:
            self._expire_guidance(s, proj, invalidation)
            proj = self.project(s)
            reasons.append("direction_invalidated")
        task = self.open_task(s, proj, trigger, requests, reasons=reasons,
                              invalidation=invalidation, runtime_binding=binding)
        return {"action": "run", "status": "queued", "review_request_id": task["task_id"],
                "director_task_id": task["task_id"], "timing": task["timing"],
                "blocking": True, "v2_phase": "director_running"}

    def _expire_guidance(self, s, proj, reason):
        guidance = proj.guidance
        if not isinstance(guidance, dict) or guidance.get("status") != "active":
            return None
        revision = int(proj.guidance_revision) + 1
        self.host._commit(s, [ev.draft("director.guidance_changed", {
            "task_id": "host-invalidation", "action": "withdraw", "guidance": None,
            "guidance_stream_revision": revision, "reason": reason,
            "superseded_guidance": deepcopy(guidance),
            "expected_guidance_revision": proj.guidance_revision}, source="author")],
            request_id=f"director-v2-expire:{guidance.get('guidance_id')}:{reason}:{revision}",
            state_changed=False, snapshot=False)
        return guidance

    def open_task(self, s, proj, trigger, requests, *, reasons=None, invalidation=None,
                  handoff=None, purpose=PURPOSE_LIGHT, generation=1, local_judgment=None,
                  runtime_binding=None, task_id=None, prelude=(), user_context=None,
                  used_feedback_ids=None):
        request_rows = [r for r in requests if not r.get("closed_by")]
        timings = {row.get("timing") for row in request_rows}
        timing = "before_current" if "before_current" in timings else "after_beat"
        task_id = task_id or s.next_id("dt")
        prep, _ = self._prep(s)
        applied = self._applied_config(s)
        baseline = {"prep_id": (prep or {}).get("prep_id"),
                    "prep_version": (prep or {}).get("prep_version"),
                    "engine_revision": s.revision,
                    "notes_revision": int(proj.notes_revision),
                    "guidance_revision": int(proj.guidance_revision),
                    "source_refs": sorted({ref for row in request_rows for ref in row.get("change_refs") or []
                                           if isinstance(ref, str)})}
        opened_seq = s.last_seq() + len(prelude) + 1
        payload = {"schema": "director-task/2", "task_id": task_id, "generation": generation,
                   "request_ids": [row["request_id"] for row in request_rows],
                   "questions": [row.get("question") for row in request_rows],
                   "timing": timing, "reasons": list(reasons or ["actor_request"]),
                   "requested_by": "probe" if any(r.get("requested_by") == "probe" for r in request_rows) else "actor",
                   "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
                   "new_input_event_id": trigger.get("event_id"),
                   "scene_id": _scene_id(s), "baseline": baseline,
                   "guidance_id": (proj.guidance or {}).get("guidance_id"),
                   "invalidation_reason": invalidation, "handoff": deepcopy(handoff),
                   "purpose": purpose, "status": "queued", "opened_seq": opened_seq,
                   "runtime_binding": deepcopy(runtime_binding),
                   "actor_continuation": "await_director",
                   "style_catalog": self._task_catalog(s, applied),
                   "applied_prompt_config": applied}
        selected_feedback = self._relevant_feedback(proj)
        payload['used_feedback_ids'] = (list(used_feedback_ids) if used_feedback_ids is not None
                                        else [row['feedback_id'] for row in selected_feedback])
        feedback_events = {row.get('feedback_id'): row.get('event_id') for row in proj.feedback}
        baseline['source_refs'] = sorted(set(baseline['source_refs']) | {
            'event:' + feedback_events[fid] for fid in payload['used_feedback_ids'] if feedback_events.get(fid)})
        if user_context:
            payload.update(deepcopy(user_context), requested_by='ada', auto_continue=False,
                           actor_continuation='await_explicit' if user_context['user_target']['phase'] == 'suspended' else 'not_applicable')
            baseline['source_refs'] = sorted(set(baseline['source_refs']) | {
                'event:' + row['receipt_event_id'] for row in payload.get('discussion_context') or []
                if row.get('receipt_event_id')})
            baseline['source_refs'] = sorted(set(baseline['source_refs']) |
                set((payload.get('conversation_coverage') or {}).get('earlier_event_refs') or []))
        payload["material_scope_baseline"] = deepcopy(baseline)
        self.host._commit(s, [*prelude, ev.draft("director.task_opened", payload, source="author",
                                       causation_id=trigger.get("event_id"))],
                          request_id=f"director-v2-open:{task_id}:g:{generation}",
                          state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)
        task = {**payload, "session": s, "branch_id": s.branch_id,
                "operation_key": f"upstream:{task_id}:g:{generation}",
                "request_id": f"director-v2:{task_id}:g:{generation}",
                "local_judgment": deepcopy(local_judgment)}
        self._start_task(task)
        return task

    def _start_task(self, task):
        token = CancelToken()
        with self._lock:
            if self.task_current is not None and not self.task_current.get("settled"):
                raise _error("DIRECTOR_TASK_IN_PROGRESS", "另一次导演任务仍在进行。")
            cur = {**task, "token": token, "started_at": time.time(), "thread": None, "settled": False}
            self.task_current = cur
            if self.run_in_thread:
                thread = threading.Thread(target=self._run_task, args=(cur,),
                                          name=f"director-v2-{task['task_id']}", daemon=True)
                cur["thread"] = thread
                thread.start()
        self.host._push_frame({"frame": "director.status", "protocol": CONTRACT,
                               "task_id": task["task_id"], "status": "running",
                               "phase": "director_running"})

    def _finish_task(self, task_id, status, error=None, *, publish=True):
        with self._idle:
            if publish:
                self.last_result = {"task_id": task_id, "status": status, "error": deepcopy(error)}
            if self.task_current is not None and self.task_current.get("task_id") == task_id:
                self.task_current = None
            for key in [key for key in self._material_sessions if key[0] == task_id]:
                self._material_sessions.pop(key, None)
            self._idle.notify_all()
        if publish:
            self.host._push_frame({"frame": "director.status", "protocol": CONTRACT, "task_id": task_id,
                                   "status": status, "error": deepcopy(error)})

    def busy(self):
        with self._lock:
            return self.task_current is not None or self.probe_current is not None

    def wait_idle(self, timeout=180.0):
        with self._idle:
            deadline = time.time() + timeout
            while self.task_current is not None or self.probe_current is not None:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._idle.wait(left)
            return True

    def wait_for(self, plan):
        """Host calls outside its lock; sync fixtures release Host.lock here."""
        with self._lock:
            cur = self.task_current if plan.get("status") != "waiting_probe" else self.probe_current
            sync = cur is not None and not self.run_in_thread and cur.get("thread") is None
        if sync:
            cur["thread"] = threading.current_thread()
            if plan.get("status") == "waiting_probe":
                self._run_probe(cur)
            else:
                self._run_task(cur)
            return True
        return self.wait_idle()

    def after_wait(self, s, trigger, plan):
        if self.host.session is not s:
            raise _error("DIRECTOR_CONTEXT_CHANGED", "导演等待期间手札已切换；请查询原任务。")
        proj = self.project(s)
        task_id = plan.get("director_task_id") or plan.get("review_request_id")
        task = proj.tasks.get(task_id) or {}
        if task.get('auto_continue') is not False:
            # A prior automatic waiter may have been scheduled just before the
            # manual request acquired Host.lock. It cannot release the actor
            # after the user has taken this same suspension into discussion.
            manual = self._manual_successor(proj, task)
            if manual is not None:
                task = manual
                task_id = task['task_id']
        if task.get('auto_continue') is False:
            return {'action': 'blocked', 'status': task.get('status'), 'review_request_id': task_id,
                    'director_task_id': task_id, 'blocking': (task.get('user_target') or {}).get('phase') == 'suspended',
                    'actor_continuation': 'await_explicit',
                    'v2_phase': 'continuation_pending' if task.get('status') == 'answered' else 'awaiting_user'}
        runtime_task = isinstance(task.get("runtime_binding"), dict)
        if not runtime_task and not self._is_latest_trigger(s, trigger):
            return {"action": "blocked", "status": "stale", "review_request_id": plan.get("review_request_id"),
                    "error": {"code": "DIRECTOR_BASELINE_STALE",
                              "detail": "已有更新玩家输入；旧触发不会继续生成正文。"},
                    "actor_continuation": "await_explicit", "blocking": True,
                    "v2_phase": "current_beat_blocked"}
        if plan.get("status") == "waiting_probe":
            probe = proj.probes.get(plan.get("probe_id")) or {}
            if probe.get("status") in ("failed", "outcome_unknown", "invalid_output", "cancelled",
                                       "unconfigured", "interrupted", "stale", "save_pending") \
                    and (probe.get("handled") or {}).get("kind") not in ("skipped", "saved_request"):
                return {"action": "blocked", "status": "probe_failed", "review_request_id": None,
                        "probe_id": plan.get("probe_id"), "blocking": True,
                        "error": deepcopy(probe.get("error")),
                        "actor_continuation": "await_explicit", "v2_phase": "awaiting_user"}
            return self.prepare_input(s, trigger)
        status = task.get("status")
        same_trigger = task.get("timing") == "before_current"
        if same_trigger and any(e.get("type") == "narration.rendered"
                                and e.get("beat_id") == task.get("beat_id")
                                for e in s.effective_view()):
            return {"action": "blocked", "status": "already_continued",
                    "review_request_id": task_id, "director_task_id": task_id,
                    "error": {"code": "DIRECTOR_TASK_ALREADY_CONTINUED",
                              "detail": "这一拍已有正文；before_current 续接不会重复生成。"},
                    "actor_continuation": "await_explicit", "blocking": True,
                    "v2_phase": "awaiting_user"}
        if status in SUCCESS_TASK:
            return {"action": "proceed", "status": status, "review_request_id": task_id,
                    "director_task_id": task_id, "actor_continuation": "proceed",
                    "same_trigger": same_trigger}
        if status == "continued_without_direction":
            return {"action": "proceed", "status": status, "review_request_id": task_id,
                    "director_task_id": task_id, "actor_continuation": "continue_without_direction",
                    "same_trigger": same_trigger}
        if status in BLOCKED_TASK or status is None:
            return {"action": "blocked", "status": status or "queued", "review_request_id": task_id,
                    "director_task_id": task_id, "error": deepcopy((task or {}).get("error")),
                    "actor_continuation": "await_explicit", "blocking": True,
                    "v2_phase": "current_beat_blocked"}
        return {"action": "wait", "status": status, "review_request_id": task_id,
                "director_task_id": task_id, "blocking": True, "v2_phase": "director_running"}

    @staticmethod
    def _is_latest_trigger(s, trigger):
        players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
        return bool(players and players[-1].get("event_id") == trigger.get("event_id"))

    # ── actor suspension / formal beat hooks ──
    def on_actor_suspended(self, s, trigger, request_payload):
        """Narrator committed a legal before_current request; start its task once."""
        if self.mode() != "on" or not isinstance(request_payload, dict):
            return None
        with self.host.lock:
            if self.host.session is not s:
                return None
            proj = self.project(s)
            request = proj.requests.get(request_payload.get("request_id"))
            if request is None:
                return None
            task = next((t for t in proj.tasks.values()
                         if request["request_id"] in (t.get("request_ids") or [])), None)
            if task is not None:
                return task["task_id"]
            opened = self.open_task(s, proj, trigger, [request], reasons=["actor_request"])
        self.host._launch_upstream_continuation(s, trigger, {"action": "run", "status": "queued",
                                                             "director_task_id": opened["task_id"]})
        return opened["task_id"]

    def runtime_task_for(self, s, binding):
        proj = self.project(s)
        latest = None
        for task in proj.tasks.values():
            if task.get("runtime_binding") != binding:
                continue
            if task.get("status") in SUCCESS_TASK:
                narrated = any(e.get("type") == "narration.rendered"
                               and (e.get("payload") or {}).get("runtime_round") == binding
                               for e in s.effective_view())
                if narrated:
                    continue
            latest = task
        return latest

    def on_runtime_suspended(self, service, s, binding, trigger, request_payload, *, launch=True):
        """A settled round asked upstream before writing prose; only text waits."""
        if self.mode() != "on" or not isinstance(request_payload, dict):
            return None
        with self.host.lock:
            if self.host.session is not s:
                return None
            proj = self.project(s)
            request = proj.requests.get(request_payload.get("request_id"))
            if request is None:
                return None
            task = next((t for t in proj.tasks.values()
                         if request["request_id"] in (t.get("request_ids") or [])), None)
            if task is None:
                opened = self.open_task(s, proj, trigger, [request], reasons=["actor_request"],
                                        runtime_binding=binding)
                task_id = opened["task_id"]
            else:
                task_id = task["task_id"]
        if launch:
            self.launch_runtime_task(service, s, binding, trigger, task_id)
        return task_id

    def launch_runtime_task(self, service, s, binding, trigger, task_id):
        thread = threading.Thread(
            target=self._runtime_wait_and_resume,
            args=(service, s, binding, trigger, task_id),
            name=f"director-runtime-resume-{task_id}", daemon=True)
        with self._lock:
            self._runtime_waiters.add(thread)
        try:
            thread.start()
        except Exception:
            with self._lock:
                self._runtime_waiters.discard(thread)
            raise
        return task_id

    def _runtime_wait_and_resume(self, service, s, binding, trigger, task_id):
        plan = {"action": "run", "status": "queued", "director_task_id": task_id}
        try:
            if not self.wait_for(plan):
                return
            with self.host.lock:
                if self.host.session is not s or self.host.closing or self.host.shutting_down:
                    return
                plan = self.after_wait(s, trigger, plan)
            if plan.get("action") == "proceed":
                from . import runtime_narrator
                runtime_narrator.resume_after_director(service, s, binding)
        except Exception:
            self.log.error("runtime director continuation %s failed\n%s", task_id, traceback.format_exc())
        finally:
            with self._lock:
                self._runtime_waiters.discard(threading.current_thread())

    def note_formal_beat(self, s, trigger, packet, rendered_event, runtime_binding=None):
        """At most one optional probe per committed formal prose; drafts never reach here."""
        if not self.probe_enabled() or not isinstance(rendered_event, dict):
            return None
        target_event = rendered_event.get("event_id")
        with self.host.lock:
            proj = self.project(s)
            if any((row.get("target") or {}).get("event_id") == target_event for row in proj.probes.values()):
                return None
            with self._lock:
                cur = self.probe_current
                if cur is not None and (cur.get("target") or {}).get("event_id") == target_event:
                    return None
            role = self.probe_role()
            probe_id = s.next_id("pr")
            target = {"event_id": target_event, "call_id": rendered_event.get("call_id"),
                      "beat_id": rendered_event.get("beat_id"), "narration_seq": rendered_event.get("seq"),
                      "runtime_round": deepcopy(runtime_binding),
                      "actor_packet_materials": {
                          "guidance": deepcopy(packet.get("director_guidance")),
                          "applied_prompt_config": deepcopy(packet.get("applied_prompt_config")),
                          "style_selection": deepcopy(packet.get("style_selection")),
                          "status": "recorded_packet"}}
            ready, why = self.probe_ready()
            if not ready:
                error = {"kind": "unconfigured" if role["state"] != "ready" else "unsupported",
                         "detail": "探针模型尚未可用：" + str(why) + "；本次没有调用，也没有回退到其他用途。"}
                self._record_probe(s, {"probe_id": probe_id, "target": target, "status": "unconfigured",
                                       "error": error, "decision": None, "source_coverage": None,
                                       "handled": {"kind": "none"}}, [])
                return None
            probe = {**target, "target": deepcopy(target), "probe_id": probe_id, "session": s, "branch_id": s.branch_id,
                     "attempt": 1,
                     "operation_key": f"probe:{probe_id}:g:1", "request_id": f"director-probe:{probe_id}",
                     "trigger": deepcopy(trigger), "packet_materials": {
                         "guidance": deepcopy(packet.get("director_guidance")),
                         "direction_id": ((packet.get("direction") or {}).get("direction_id")
                                          if isinstance(packet.get("direction"), dict) else None)},
                     "input_saved": False}
            started = self._start_probe(probe)
            if started is False:
                self._defer_probe(s, target, probe_id)
        return probe_id

    def _defer_probe(self, s, target, probe_id):
        """A second formal beat committed while one check is still running."""
        self._record_probe(s, {"probe_id": probe_id, "target": target, "status": "deferred",
            "decision": None, "input_saved": False,
            "error": {"code": "DIRECTOR_PROBE_BUSY",
                      "detail": "另一张正式正文的探针检查仍在进行；本次没有自动并发检查，保留目标可明确重试。"},
            "handled": {"kind": "none"}}, [])

    def _start_probe(self, probe):
        token = CancelToken()
        with self._lock:
            if self.probe_current is not None and not self.probe_current.get("settled"):
                return False
            cur = {**probe, "token": token, "started_at": time.time(), "thread": None, "settled": False}
            self.probe_current = cur
            # A probe is triggered after a commit, not from a Host wait loop, so
            # it always runs on its own worker; fixed tests simply wait_idle().
            thread = threading.Thread(target=self._run_probe, args=(cur,),
                                      name=f"director-probe-{probe['probe_id']}", daemon=True)
            cur["thread"] = thread
            thread.start()
        self.host._push_frame({"frame": "director.status", "protocol": PROBE_CONTRACT,
                               "probe_id": probe["probe_id"], "status": "running", "phase": "probe_running"})
        return True

    def _finish_probe(self, probe_id, status, error=None):
        with self._idle:
            self.last_result = {"probe_id": probe_id, "status": status, "error": deepcopy(error)}
            if self.probe_current is not None and self.probe_current.get("probe_id") == probe_id:
                self.probe_current = None
            self._idle.notify_all()
        self.host._push_frame({"frame": "director.status", "protocol": PROBE_CONTRACT,
                               "probe_id": probe_id, "status": status, "error": deepcopy(error)})

    def _active_probe(self):
        with self._lock:
            cur = self.probe_current
            return dict(cur) if cur is not None and not cur.get("settled") else None

    # ── model adapter and baseline ──
    def current_adapter(self, purpose=PURPOSE_LIGHT):
        if self.adapter is not None:
            return self.adapter
        cfg = self.host.host_config or {}
        sig = json.dumps({"providers": cfg.get("providers"), "roles": cfg.get("roles"), "purpose": purpose},
                         sort_keys=True, ensure_ascii=False, default=str)
        if sig != self._cfg_sig or self._cfg_adapter is None:
            self._cfg_adapter, self.adapter_info = adapter_from_config(
                cfg, log=self.log, secrets_lookup=self.host.secret_lookup, purpose=purpose)
            self._cfg_sig = sig
        return self._cfg_adapter

    def _baseline_stale(self, task, s):
        if self.host.session is not s or s.branch_id != task["branch_id"]:
            return "DIRECTOR_BASELINE_STALE"
        if "applied_prompt_config" in task:
            change = self._prompt_change(task.get("applied_prompt_config"), self._applied_config(s))
            if change.get("kind") == "structural":
                return "DIRECTOR_PROMPT_CONFIG_CHANGED"
        if task.get('user_target'):
            if self._user_target_error(s, task['user_target']) is not None or s.revision != task.get('user_engine_revision'):
                return 'DIRECTOR_USER_TARGET_STALE'
        proj = self.project(s)
        if any(proj.feedback_consumed.get(fid) not in (None, task['task_id'])
               for fid in task.get('used_feedback_ids') or []):
            return 'DIRECTOR_BASELINE_STALE'
        baseline = task["baseline"]
        if "engine_revision" in baseline and s.revision != baseline["engine_revision"]:
            return "DIRECTOR_BASELINE_STALE"
        prep, _ = self._prep(s)
        if (prep or {}).get("prep_version") != baseline.get("prep_version"):
            return "DIRECTOR_BASELINE_STALE"
        if int(proj.notes_revision) != int(baseline.get("notes_revision") or 0):
            return "DIRECTOR_BASELINE_STALE"
        if int(proj.guidance_revision) != int(baseline.get("guidance_revision") or 0):
            return "DIRECTOR_BASELINE_STALE"
        effective = {e.get("event_id") for e in s.effective_view()}
        source_refs = baseline.get("source_refs") or []
        for ref in source_refs:
            if isinstance(ref, str) and ref.startswith("event:") and ref[6:] not in effective:
                return "DIRECTOR_BASELINE_STALE"
        return None

    def _automatic_retry_block(self, s, task, context=None):
        """Explain only baselines that retry_task cannot legally refresh."""
        if task.get('user_target') or task.get('status') not in BLOCKED_TASK:
            return None
        baseline = task.get('baseline') or {}
        if 'engine_revision' in baseline and s.revision != baseline['engine_revision']:
            reason, detail = 'engine_revision_changed', '原任务之后规则状态已经变化。'
        else:
            if context is None:
                prep, _ = self._prep(s)
                context = (prep, {event.get('event_id') for event in s.effective_view()})
            prep, effective = context
            if (prep or {}).get('prep_version') != baseline.get('prep_version'):
                reason, detail = 'prep_version_changed', '原任务采用的模组底稿版本已经变化。'
            elif any(ref[6:] not in effective for ref in baseline.get('source_refs') or []
                     if isinstance(ref, str) and ref.startswith('event:')):
                reason, detail = 'source_voided', '原任务采用的实际来源已经失效。'
            else:
                return None
        return {'code': 'DIRECTOR_BASELINE_STALE', 'reason': reason,
                'detail': detail + '请打开导演聊天，选择当前有效正文或真实挂起拍，发起新判断。',
                'next_action': 'open_director_discussion'}

    @staticmethod
    def _adapter_call(adapter, request):
        try:
            return adapter.call(request)
        except Exception as exc:
            return ModelResult(status="failed", attempt=request.attempt, model=request.model,
                               error={"kind": "transport", "detail": "导演适配器未能确认原结果。"},
                               provider_meta={"adapter_exception": type(exc).__name__},
                               delivery=delivery_info("outcome_unknown", "adapter_exception"))

    # ── task worker ──
    def _record_task(self, s, task, receipt, drafts=()):
        payload = {"schema": "director-task/2", "task_id": task["task_id"],
                   "generation": task.get("generation") or 1, **deepcopy(receipt)}
        envs = self.host._commit(s, list(drafts) + [ev.draft("director.task_recorded", payload,
                                                              source="author",
                                                              causation_id=task.get("trigger_event_id"))],
                                 request_id=f"{task.get('request_id')}:receipt", state_changed=False,
                                 beat_id=task.get("beat_id"), snapshot=False)
        return envs

    def _task_failure(self, s, task, status, error, claim=None):
        receipt = {"status": status, "kind": "answer", "reply": None, "notes_applied": [],
                   "guidance_action": "keep", "guidance": None, "followup_conditions": [],
                   "unresolved": [], "handoff": None, "read_request": None,
                   "error": deepcopy(error), "usage": None, "delivery": None,
                   "model_attempt_id": (claim or {}).get("attempt_id"),
                   "actor_continuation": "await_explicit", "retry_automatically": False}
        self._record_task(s, task, receipt)

    def _run_task(self, cur):
        s, task_id = cur["session"], cur["task_id"]
        token, status, error = cur["token"], "failed", None
        try:
            read_results = [{"request": deepcopy(row.get("request")), "coverage": deepcopy(row.get("coverage"))}
                            for row in self.reads_for(s, task_id, generation=cur.get("generation") or 1)]
            rounds = len(read_results)
            while True:
                with self.host.lock:
                    if self.host.session is not s or s.branch_id != cur["branch_id"]:
                        return
                    stale = self._baseline_stale(cur, s)
                    if stale:
                        self._task_failure(s, cur, "stale", {"code": stale,
                                          "detail": "导演等待期间事实基线变化；旧结果不会采用，也不会自动重试。"})
                        status = "stale"
                        return
                    proj = self.project(s)
                    packet = self._build_task_packet(s, cur, proj, read_results)
                    purpose = cur.get("purpose") or PURPOSE_LIGHT
                    role = self._role(purpose)
                    if role["state"] != "ready":
                        detail = role["issues"][0]["detail"] if role["issues"] else "模型用途尚未配置。"
                        self._task_failure(s, cur, "failed", {"code": "DIRECTOR_MODEL_UNCONFIGURED",
                                                              "detail": detail})
                        status = "failed"
                        return
                    adapter = self.adapter or self.current_adapter(purpose)
                    system = self._system_prompt(purpose)
                    request_model = role.get("model") or getattr(adapter, "model", "") or ""
                    style_parts, expression = narrative_style.director_parts(
                        self.host.rule("narrative_style"), purpose, request_model,
                        catalog=cur.get('style_catalog'))
                    if style_parts:
                        system += "\n\n" + "\n\n".join(style_parts)
                    prompt_packet = self._director_prompt_packet(packet)
                    if isinstance(prompt_packet.get("materials"), dict):
                        prompt_packet["materials"]["sidequests"] = self._sidequest_state(s, include_secret_vault=True)
                    user = ("导演输入包（methods.technical_seams 是当前独立职责说明，先于 methods.basic 原方法适用；"
                            "methods 字段是本次实际送达的方法内容；read_port 提供本任务的只读资料操作）：\n"
                            "```json\n" + json.dumps(prompt_packet, ensure_ascii=False, indent=1) + "\n```\n"
                            "只回复一个 director/2 JSON 对象。")
                    request = ModelRequest(provider=getattr(adapter, "provider", "unknown"),
                        model=request_model,
                        system=system, user=user,
                        idempotency_key=f"{s.game_id}:{s.branch_id}:{task_id}:director:{purpose}:g:{cur.get('generation') or 1}:r{rounds}",
                        attempt=1, purpose=purpose, cancel_token=token,
                        key_ref=getattr(adapter, "key_ref", None),
                        max_output_tokens=(config.MODEL_MAX_OUTPUT_TOKENS if purpose != PURPOSE_PROBE else None),
                        timeout_ms=(config.DIRECTOR_PROBE_TIMEOUT_MS if purpose == PURPOSE_PROBE else config.MODEL_TIMEOUT_MS))
                    prepare_request(adapter, request)
                    prompt_sha = hashlib.sha256((system + "\n\x00\n" + user).encode("utf-8")).hexdigest()
                    identity = {"request_id": cur["request_id"], "causation_id": cur.get("trigger_event_id"),
                                "model_request": {k: deepcopy(getattr(request, k)) for k in
                                    ("provider", "model", "system", "user", "idempotency_key", "attempt",
                                     "purpose", "max_output_tokens", "timeout_ms", "key_ref",
                                     "thinking", "reasoning_effort", "output_config")}}
                    audit_base = {"call_id": f"director-v2:{task_id}:g:{cur.get('generation') or 1}:r{rounds}",
                                  "task_id": task_id, "generation": cur.get("generation") or 1,
                                  "input_packet": packet, "prompt_rendered_sha256": prompt_sha,
                                  "director_contract": CONTRACT, "method_version": packet["methods"]["version"],
                                  **({"prompt_blocks": {"expression": expression}} if expression is not None else {})}
                    claim = self.host.model_attempt_reserve(s, owner="director",
                        operation_key=cur["operation_key"] + f":r{rounds}", input_identity=identity,
                        audit_base=audit_base)
                    cur["claim"] = claim
                result = self._adapter_call(adapter, request)
                rec = {"call_id": audit_base["call_id"], "purpose": purpose, "task_id": task_id,
                       "generation": cur.get("generation") or 1, "provider": getattr(adapter, "provider", ""),
                       "model": result.model or role.get("model") or "",
                       "idempotency_key": request.idempotency_key, "attempt": 1,
                       "input_packet": packet, "prompt_rendered_sha256": prompt_sha,
                       "prompt_blocks": {"director_system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
                                          "method_version": packet["methods"]["version"],
                                          **({"expression": expression} if expression is not None else {})},
                       "raw_output": result.raw_text, "status": result.status, "parsed_ok": False,
                       "validation": None, "usage": result.usage, "latency_ms": result.latency_ms,
                       "provider_request_id": result.provider_request_id, "error": result.error,
                       "director_contract": CONTRACT, "delivery": delivery_of(result),
                       "provider_status": result.status, "provider_error": deepcopy(result.error),
                       "provider_meta": deepcopy(result.provider_meta),
                       "request_parameters": {k: deepcopy(getattr(request, k)) for k in
                                     ("purpose", "max_output_tokens", "timeout_ms", "thinking", "reasoning_effort", "output_config")}}
                audit = ev.draft("model.call_recorded", rec, source="narrator", call_id=rec["call_id"],
                                 causation_id=cur.get("trigger_event_id"))
                saved = self.host.model_attempt_store_result(s, claim, result, [audit])
                audit = saved["audits"][0]
                with self.host.lock:
                    if self.host.session is not s or s.branch_id != cur["branch_id"]:
                        # The immutable result belongs to its original claim.
                        # A closed or switched Session has no writable event log.
                        status = "stale"
                        return
                    stale = self._baseline_stale(cur, s)
                    output = None
                    if token.cancelled:
                        rec_status, error = "cancelled", {"code": "DIRECTOR_TASK_CANCELLED",
                                                          "detail": "导演任务已取消；原调用记录保留，不会自动重试。"}
                    elif result.status == "cancelled":
                        rec_status, error = "cancelled", {"code": "DIRECTOR_TASK_CANCELLED",
                                                          "detail": (result.error or {}).get("detail") or "导演任务已取消。"}
                    elif result.status != "ok":
                        unknown = delivery_of(result)["state"] == "outcome_unknown"
                        rec_status = "outcome_unknown" if unknown else "failed"
                        error = {"code": "DIRECTOR_MODEL_OUTCOME_UNKNOWN" if unknown else "DIRECTOR_MODEL_FAILED",
                                 "detail": (result.error or {}).get("detail") or "导演模型未返回可用结果。"}
                    else:
                        try:
                            output = parse_director_output(result.raw_text, packet, cur.get('style_catalog'))
                            rec["parsed_ok"] = True
                            rec["validation"] = {"passed": True, "errors": []}
                            rec_status = "ok"
                        except V2ContractError as exc:
                            rec["status"] = "invalid_output"
                            rec["validation"] = {"passed": False, "errors": [str(exc)]}
                            rec["error"] = {"kind": "schema", "detail": str(exc)}
                            output = None
                            rec_status = "invalid_output"
                            error = {"code": "DIRECTOR_CONTRACT_INVALID", "detail": str(exc)}
                    if stale:
                        rec_status = "stale"
                        error = {"code": stale, "detail": "导演结果返回时基线已失效；未采用笔记或指导，也未自动重试。"}
                    if output is not None and not stale and rec_status == "ok" and output["kind"] == "read_request":
                        rounds += 1
                        coverage, material_state = self._execute_material_request(
                            s, cur, output["read_request"], read_results)
                        read_draft = ev.draft("director.read_result", {"task_id": task_id,
                            "generation": cur.get("generation") or 1, "round": rounds,
                            "model_attempt_id": (claim or {}).get("attempt_id"),
                            "model_call_event_id": audit.get("event_id"),
                            "request": deepcopy(output["read_request"]), "coverage": coverage,
                            "material_session": material_state,
                            "new_material": bool(coverage["new_material"])}, source="author",
                            causation_id=cur.get("trigger_event_id"))
                        envs = self.host._commit(s, [audit, read_draft],
                            request_id=f"{cur['request_id']}:read:{rounds}", state_changed=False,
                            beat_id=cur.get("beat_id"), snapshot=False)
                        self.host.model_attempt_mark_committed(s, claim, envs)
                        if not coverage["new_material"]:
                            receipt = self._answer_receipt(cur, packet, output=None,
                                status="insufficient_context",
                                error={"code": "DIRECTOR_MATERIAL_GAP",
                                       "detail": "请求重复了同版同页或相同操作结果，未取得新信息；缺口与可续读范围保留在资料记录中。"},
                                usage=result.usage, delivery=delivery_of(result), claim=claim, audit=audit)
                            receipt["read_request"] = deepcopy(output["read_request"])
                            receipt["read_coverage"] = coverage
                            self._record_task(s, cur, receipt)
                            status = "insufficient_context"
                            return
                        read_results.append({"request": deepcopy(output["read_request"]), "coverage": coverage})
                        cur["read_round"] = rounds
                        continue
                    if output is not None and not stale and rec_status == "ok" and output.get("handoff") is not None:
                        if purpose == PURPOSE_MAIN:
                            rec_status, error = "invalid_output", {"code": "DIRECTOR_CONTRACT_INVALID",
                                "detail": "主导演不能再次转交；同一问题不在两种模式间循环。"}
                        else:
                            main_role = self._role(PURPOSE_MAIN)
                            if main_role["state"] != "ready":
                                handoff = {"task_id": task_id, "generation": cur.get("generation") or 1,
                                           "reason": output["handoff"]["reason"], "scope": output["handoff"]["scope"],
                                           "status": "unconfigured", "purpose": PURPOSE_MAIN}
                                receipt = self._answer_receipt(cur, packet, output=output, status="awaiting_main_director",
                                    error={"code": "DIRECTOR_MAIN_UNCONFIGURED",
                                           "detail": "主导演未配置；局部判断与材料保留可见，不假装转交成功。"},
                                    usage=result.usage, delivery=delivery_of(result), claim=claim, audit=audit)
                                envs = self._record_task(s, cur, receipt,
                                                         [audit, ev.draft("director.handoff_recorded", handoff,
                                                                          source="author")])
                                self.host.model_attempt_mark_committed(s, claim, envs)
                                status = "awaiting_main_director"
                                return
                            handoff = {"task_id": task_id, "generation": cur.get("generation") or 1,
                                       "reason": output["handoff"]["reason"], "scope": output["handoff"]["scope"],
                                       "status": "running", "purpose": PURPOSE_MAIN}
                            envs = self.host._commit(s, [audit, ev.draft("director.handoff_recorded", handoff,
                                                                          source="author")],
                                request_id=f"{cur['request_id']}:handoff", state_changed=False,
                                beat_id=cur.get("beat_id"), snapshot=False)
                            self.host.model_attempt_mark_committed(s, claim, envs)
                            cur = {**cur, "purpose": PURPOSE_MAIN,
                                   "operation_key": cur["operation_key"].replace(":upstream:", ":upstream-main:")
                                   if ":upstream:" in cur["operation_key"] else cur["operation_key"] + ":main",
                                   "local_judgment": output, "handoff": handoff,
                                   "baseline": {**deepcopy(cur.get("baseline") or {}),
                                                "notes_revision": packet["baseline"]["notes_revision"],
                                                "guidance_revision": packet["baseline"]["guidance_revision"],
                                                "prep_version": packet["baseline"]["prep_version"],
                                                "source_refs": packet["baseline"]["source_refs"]}}
                            self.task_current = cur
                            continue
                    if output is not None and not stale and rec_status == "ok":
                        receipt, drafts, adopted = self._apply_delivery(s, cur, packet, output, claim, audit,
                                                                        result.usage, delivery_of(result))
                        envs = self._record_task(s, cur, receipt, drafts)
                        self.host.model_attempt_mark_committed(s, claim, envs)
                        status = receipt["status"]
                        return
                    self._record_task(s, cur, self._answer_receipt(cur, packet, output=None, status=rec_status,
                        error=error, usage=result.usage, delivery=delivery_of(result), claim=claim, audit=audit),
                        [audit])
                    status = rec_status
                    return
        except Exception as exc:
            self.log.error("director v2 task %s failed\n%s", task_id, traceback.format_exc())
            code = getattr(exc, "code", None)
            with self.host.lock:
                if self.host.session is s and s.branch_id == cur["branch_id"]:
                    error = {"code": code or "DIRECTOR_INTERNAL", "detail": str(exc)}
                    status = "save_pending" if code in ("SAVE_PENDING", "MODEL_ATTEMPT_SAVE_PENDING",
                                                        "MODEL_AUDIT_PENDING") else "failed"
                    try:
                        self._task_failure(s, cur, status, error, cur.get("claim"))
                    except Exception:
                        self.log.error("director v2 failure receipt could not commit\n%s", traceback.format_exc())
        finally:
            with self.host.lock:
                self._finish_task(task_id, status, error,
                    publish=self.host.session is s and s.branch_id == cur["branch_id"])

    def _answer_receipt(self, task, packet, *, output, status, error, usage, delivery, claim, audit):
        receipt = {"status": status, "kind": (output or {}).get("kind") if output else None,
                   "purpose": packet.get('role'),
                   "reply": deepcopy((output or {}).get("reply")), "notes_applied": [],
                   "guidance_action": (output or {}).get("guidance_action") or "keep",
                   "guidance": None, "followup_conditions": deepcopy((output or {}).get("followup_conditions") or []),
                   "unresolved": deepcopy((output or {}).get("unresolved") or []),
                   "handoff": deepcopy((output or {}).get("handoff")),
                   "read_request": deepcopy((output or {}).get("read_request")),
                   "error": deepcopy(error), "usage": deepcopy(usage), "delivery": deepcopy(delivery),
                   "model_attempt_id": (claim or {}).get("attempt_id"),
                   "model_call_event_id": audit.get("event_id"),
                   "baseline": deepcopy(task["baseline"]),
                   "evidence_baseline": deepcopy(packet["baseline"]),
                   "material_scope_baseline": deepcopy(task.get("material_scope_baseline", task["baseline"])),
                   "identity": deepcopy(packet["identity"]),
                   "material_refs": deepcopy(packet["baseline"]["source_refs"]),
                   "applied_prompt_config": deepcopy(task.get("applied_prompt_config")),
                   "method_version": packet["methods"]["version"],
                   "read_round": packet.get("read_round") or 0,
                   "actor_continuation": "await_explicit", "retry_automatically": False}
        receipt['used_feedback_ids'] = deepcopy(task.get('used_feedback_ids') or [])
        receipt['feedback_consumed'] = False
        return receipt

    def _apply_delivery(self, s, task, packet, output, claim, audit, usage, delivery):
        proj = self.project(s)
        baseline = packet["baseline"]
        notes = deepcopy(proj.notes)
        applied = []
        notes_draft = None
        if output["notes_ops"]:
            notes, applied = apply_notes_ops(notes, output["notes_ops"], task["task_id"])
            notes.update(schema="director-notes/2", game_id=s.game_id, branch_id=s.branch_id)
            notes_draft = ev.draft("director.notes_changed", {"task_id": task["task_id"],
                "notes": notes, "expected_notes_revision": baseline["notes_revision"]}, source="author")
        guidance = None
        guidance_draft = None
        action = output["guidance_action"]
        if action == "replace":
            source = deepcopy(output["guidance"])
            revision = int(baseline["guidance_revision"]) + 1
            guidance = {"guidance_id": s.next_id("dg"), "guidance_revision": revision,
                        "status": "active", "game_id": s.game_id, "branch_id": s.branch_id,
                        "focus": source["focus"], "scene_arrangement": source["scene_arrangement"],
                        "techniques": source["techniques"], "style": source["style"],
                        "scope": source["scope"], "invalidate_on": source["invalidate_on"],
                        "followup_conditions": deepcopy(output["followup_conditions"]),
                        "basis": {"prep_version": baseline["prep_version"],
                                  "notes_revision": int(notes.get("notes_revision") or 0),
                                  "at_seq": packet["identity"]["at_seq"],
                                  "engine_revision": packet["identity"]["engine_revision"],
                                  "source_refs": source["source_refs"]},
                        "provenance": {"task_id": task["task_id"], "generation": task.get("generation") or 1,
                                       "purpose": task.get("purpose") or PURPOSE_LIGHT,
                                       "model_attempt_id": (claim or {}).get("attempt_id")}}
            if "presentation" in source:
                guidance["presentation"] = deepcopy(source["presentation"])
            if (task.get('style_catalog') or {}).get("schema") == "prompt-package-catalog/1":
                guidance["package_ids"] = list((source.get("presentation") or {}).get("blocks") or [])
                guidance["prompt_config_basis"] = deepcopy(task.get("applied_prompt_config"))
            elif task.get('style_catalog') is not None:
                from .style_presets import freeze_selection
                guidance['style_selection'] = freeze_selection(source.get('presentation'), task['style_catalog'])
            previous = proj.guidance
            guidance_draft = ev.draft("director.guidance_changed", {
                "task_id": task["task_id"], "action": "replace", "guidance": guidance,
                "guidance_stream_revision": revision, "superseded_guidance": deepcopy(previous),
                "expected_guidance_revision": baseline["guidance_revision"]}, source="author")
        elif action == "withdraw":
            revision = int(baseline["guidance_revision"]) + 1
            guidance_draft = ev.draft("director.guidance_changed", {
                "task_id": task["task_id"], "action": "withdraw", "guidance": None,
                "guidance_stream_revision": revision, "reason": (output.get("reply") or {}).get("text") or "导演撤下",
                "superseded_guidance": deepcopy(proj.guidance),
                "expected_guidance_revision": baseline["guidance_revision"]}, source="author")
        elif output["followup_conditions"]:
            gid = (proj.guidance or {}).get("guidance_id")
            if gid:
                guidance_draft = ev.draft("director.guidance_changed", {
                    "task_id": task["task_id"], "action": "keep", "guidance_id": gid,
                    "followup_conditions": deepcopy(output["followup_conditions"])}, source="author")
        receipt = self._answer_receipt(task, packet, output=output, status="answered", error=None,
                                       usage=usage, delivery=delivery, claim=claim, audit=audit)
        receipt.update({"notes_applied": applied,
                        "guidance": deepcopy(guidance),
                        "guidance_id": (guidance or {}).get("guidance_id"),
                        "guidance_revision": (guidance or {}).get("guidance_revision"),
                        "actor_continuation": "proceed"})
        receipt['feedback_consumed'] = True
        if task.get('auto_continue') is False:
            receipt['actor_continuation'] = ('await_explicit' if task['user_target']['phase'] == 'suspended'
                                             else 'not_applicable')
        drafts = [audit]
        if notes_draft is not None:
            drafts.append(notes_draft)
        if guidance_draft is not None:
            drafts.append(guidance_draft)
        return receipt, drafts, {"notes": applied, "guidance_action": action}

    def reads_for(self, s, task_id, generation=None):
        return [row.get("payload") or {} for row in s.effective_view()
                if row.get("type") == "director.read_result"
                and (row.get("payload") or {}).get("task_id") == task_id
                and (generation is None or int((row.get("payload") or {}).get("generation") or 1) == int(generation))]

    @staticmethod
    def _system_prompt(purpose):
        schema = (
            "只回复一个 director/2 JSON 对象，字段闭合："
            "director_contract=\"director/2\"；"
            "kind=\"answer\" 或 \"read_request\"；"
            "reply={text,evidence_refs,gap}（kind=read_request 时为 null）；"
            "notes_ops=[{op:\"add\",kind,text,evidence_refs,scope} 或 {op:\"revise\",note_id,text,evidence_refs,reason,scope} 或 "
            "{op:\"supersede|fulfill|defer|invalidate|resolve_unknown\",note_id,reason}]；"
            "guidance_action=\"keep\"|\"replace\"|\"withdraw\"；guidance 仅在 replace 时给完整对象 "
            "{focus,scene_arrangement,techniques,style,scope:{kind,scene_id,beat_id},invalidate_on,source_refs}，否则 null；"
            "followup_conditions=[{kind,text,scope}]；unresolved=[{text,evidence_refs,owner:\"director\"|\"materials\"|\"actor\"}]；"
            "handoff={reason,scope} 或 null；read_request={refs?:[],operations?:[{operation,arguments}],question,reason} 或 null；"
            "expected_notes_revision 与 expected_guidance_revision 必须等于输入包 baseline 的两个修订。"
            "来源只能引用输入包 baseline.source_refs、本轮 read_results 或 methods 中实际给出的 ref；"
            "read_request 的 refs 兼容原来源引用；operations 使用 read_port.tools 给出的 materials_discover/search/read/links/follow。"
            "每项使用完整工具名与 arguments 参数对象；正文在下轮 read_results 实际返回，长文用 next_cursor 或精确范围继续。"
            "read_request 不提前应用 notes/guidance；keep/replace/withdraw 则按本次判断给出。"
        )
        if purpose == PURPOSE_MAIN:
            return (
                "你是这次冒险的主导演，接手轻指导转交的同一问题。输入包含原问题、已读材料、局部判断与基础方法。"
                "只在既有因果与裁量内扩大受影响部分的判断，沿用有效内容，交付一份完整当前指导。"
                "分别返回给请求者的答复、笔记操作、指导处理（keep/replace/withdraw）、后续关注条件与未决项；"
                "不写机械状态、玩家决定、记忆页或正文。不要再次转交；资料操作经 read_request 交宿主执行。\n" + schema
            )
        return (
            "你是模组导演层的轻指导。输入包的 methods 是本次实际送达的方法内容；只根据包内和 read_port 实际读取的来源作判断。"
            "先理解请求与证据范围，决定沿用、修订或撤下指导，或只维护笔记；可以返回 read_request 要求材料口补读，"
            "此时不提前应用笔记或指导。答复与依据、笔记操作、指导处理、后续条件、未决项分开表达。"
            "指导是演员的场面安排，不是正文；不写机械状态、玩家决定、记忆页或世界事实。"
            "需要扩大因果、承诺或整场方向时，返回 handoff 交主导演，并保留局部判断；同一问题不在两种模式间循环。"
            "资料操作经 read_request 交宿主执行。\n" + schema
        )

    # ── probe worker ──
    def _recover_probe_target(self, s, probe, item):
        """Restore the target of this durable attempt, never the current scene."""
        audit = item.get("audit_base") or {}
        packet = audit.get("input_packet") or {}
        if not packet:
            packet = next(((row.get("payload") or {}).get("input_packet") or {}
                           for row in item.get("audits") or []
                           if isinstance((row.get("payload") or {}).get("input_packet"), dict)), {})
        target = deepcopy(audit.get("target") or probe.get("target") or {})
        scope = packet.get("scope") or {}
        target_id = target.get("event_id") or scope.get("event_id") or (item.get("input_identity") or {}).get("causation_id")
        if not target_id:
            return target or None
        original = next((event for event in s.effective_view()
                         if event.get("type") == "narration.rendered" and event.get("event_id") == target_id), {})
        payload = original.get("payload") or {}
        target.update(event_id=target_id,
                      call_id=target.get("call_id") or original.get("call_id") or payload.get("call_id"),
                      beat_id=target.get("beat_id") or scope.get("beat_id") or original.get("beat_id"),
                      narration_seq=target.get("narration_seq") or original.get("seq"),
                      runtime_round=deepcopy(target.get("runtime_round") or scope.get("runtime_round") or payload.get("runtime_round")))
        if not isinstance(target.get("actor_packet_materials"), dict):
            actual = self._probe_actor_materials(s, {"target": target}, original)
            if actual.get("status") != "recorded_actor_request" and packet:
                applied = deepcopy(packet.get("applied_prompt_config"))
                binding = (applied or {}).get("binding")
                toolbox = getattr(self.host, "prompt_toolbox", None)
                if binding and toolbox is not None and hasattr(toolbox, "resolve_binding"):
                    applied = toolbox.resolve_binding(binding)
                actual = {"guidance": deepcopy(packet.get("guidance")),
                          "applied_prompt_config": applied,
                          "style_selection": deepcopy(packet.get("style_selection")),
                          "status": "recovered_probe_input"}
            target["actor_packet_materials"] = actual
        return target

    def _probe_actor_materials(self, s, probe, target):
        stored = (probe.get("target") or {}).get("actor_packet_materials")
        if isinstance(stored, dict):
            return deepcopy(stored)
        call_id = (probe.get("target") or {}).get("call_id") or target.get("call_id") or (target.get("payload") or {}).get("call_id")
        for event in reversed(s.effective_view()):
            payload = event.get("payload") or {}
            if (event.get("type") == "model.call_recorded" and call_id
                    and call_id in (event.get("call_id"), payload.get("call_id"))
                    and isinstance(payload.get("input_packet"), dict)
                    and payload.get("status") == "ok"):
                packet = payload["input_packet"]
                return {"guidance": deepcopy(packet.get("director_guidance")),
                        "applied_prompt_config": deepcopy(packet.get("applied_prompt_config")),
                        "style_selection": deepcopy(packet.get("style_selection")),
                        "status": "recorded_actor_request"}
        identity = (target.get("payload") or {}).get("materials") or {}
        gid, revision = identity.get("director_guidance_id"), identity.get("director_guidance_revision")
        proj = self.project(s)
        guidance = next((deepcopy(row) for row in [proj.guidance, *proj.guidance_history]
                         if isinstance(row, dict) and row.get("guidance_id") == gid
                         and row.get("guidance_revision") == revision), None) if gid else None
        return {"guidance": guidance, "applied_prompt_config": None, "style_selection": None,
                "status": "legacy_guidance_only" if guidance else "legacy_unrecorded"}

    def _probe_sources(self, s, probe):
        target_id = (probe.get("target") or {}).get("event_id")
        view = s.effective_view()
        target = next((e for e in view if e.get("event_id") == target_id), None)
        if target is None:
            return None, None
        proj = self.project(s)
        source_table, refs = {}, []
        def put(ref, text):
            if ref in source_table or len(source_table) >= config.DIRECTOR_PROBE_SOURCES_MAX:
                return
            text = str(text or "")
            if not text.strip():
                return
            source_table[ref] = _clip(text, config.DIRECTOR_PROBE_SOURCE_MAX)
            refs.append(ref)
        prep, _ = self._prep(s)
        if prep:
            put("prep:" + str(prep.get("prep_id") or "current"),
                json.dumps(prep, ensure_ascii=False, indent=1, sort_keys=True))
            for row in self._relevant_prep(s, prep):
                put("prep:" + str(row.get("id")), json.dumps(row, ensure_ascii=False, indent=1, sort_keys=True))
        module_id = _module_id(s)
        for name in PACK_FILES:
            path = str(self._packs_dir() / (module_id or "") / name)
            try:
                if os.path.isfile(path) and os.path.getsize(path) <= 512 * 1024:
                    with open(path, encoding="utf-8") as stream:
                        put(f"module_source:packs/{module_id}/{name}", stream.read())
            except OSError:
                continue
        actual = self._probe_actor_materials(s, probe, target)
        guidance = actual.get("guidance")
        if guidance:
            put("direction:" + guidance["guidance_id"],
                json.dumps(narrative_style.guidance_summary(guidance), ensure_ascii=False, indent=1, sort_keys=True))
        side = self._sidequest_state(s)
        put("sidequest:state", json.dumps(side, ensure_ascii=False, indent=1, sort_keys=True))
        players = [e for e in view if e.get("type") in ("player.action", action_story.REQUEST)
                   and int(e.get("seq") or 0) <= int(target.get("seq") or 0)]
        for event in players[-2:]:
            put(_event_ref(event), _event_text(event))
        narrations = [e for e in view if e.get("type") == "narration.rendered" and int(e.get("seq") or 0) <= int(target.get("seq") or 0)]
        for event in narrations[-2:]:
            payload = event.get("payload") or {}
            menu_text = _event_text(event)
            if payload.get("options"):
                menu_text += "\n实际选项：\n" + json.dumps(payload["options"], ensure_ascii=False, indent=1)
            if payload.get("action_suggestions"):
                menu_text += "\n实际行动建议：\n" + json.dumps(payload["action_suggestions"], ensure_ascii=False, indent=1)
            put(_event_ref(event), menu_text)
        receipt_ids = set((target.get("payload") or {}).get("action_receipt_ids") or [])
        for event in action_story.receipts(s):
            if event["event_id"] in receipt_ids and int(event["seq"]) <= int(target.get("seq") or 0):
                put(_event_ref(event), _event_text(event))
        for event in view:
            if target.get("beat_id") and event.get("beat_id") == target.get("beat_id") and event.get("type") in (
                    "check.resolved", "check.required", "check.waived", "jiaobei.cast", "engine.combat",
                    "engine.interrupt_hit", "engine.rest", "engine.purchase", "engine.item", "scene.entered",
                    "scene.left", "time.skipped"):
                put(_event_ref(event), _event_text(event))
        for row in proj.probe_order[-3:]:
            old = proj.probes[row]
            put("review:" + row, json.dumps({k: old.get(k) for k in ("decision", "issue", "director_question",
                                                                    "handled", "target", "status")},
                                             ensure_ascii=False, indent=1, sort_keys=True))
        return source_table, {"target": target, "guidance": guidance,
                              "applied_prompt_config": actual.get("applied_prompt_config"),
                              "style_selection": actual.get("style_selection"),
                              "material_binding_status": actual.get("status"), "sidequests": side,
                              "previous_probes": self._previous_probes(proj), "refs": refs}

    def _run_probe(self, cur):
        s, probe_id = cur["session"], cur["probe_id"]
        token, status, error = cur["token"], "failed", None
        try:
            with self.host.lock:
                if self.host.session is not s or s.branch_id != cur["branch_id"]:
                    return
                source_table, context = self._probe_sources(s, cur)
                if source_table is None:
                    self._record_probe(s, {"probe_id": probe_id, "target": cur["target"],
                        "input_saved": bool(cur.get("input_saved")),
                        "status": "stale", "decision": None,
                        "error": {"code": "DIRECTOR_PROBE_TARGET_GONE",
                                  "detail": "被检查的正式正文已不在当前有效分支；旧结果保留，不作用于新正文。"},
                        "handled": {"kind": "none"}}, [])
                    status = "stale"
                    return
                role = self.probe_role()
                ready, why = self.probe_ready()
                if not ready:
                    self._record_probe(s, {"probe_id": probe_id, "target": cur["target"],
                        "input_saved": bool(cur.get("input_saved")),
                        "status": "unconfigured", "decision": None,
                        "error": {"code": "DIRECTOR_PROBE_UNCONFIGURED", "detail": str(why)},
                        "source_coverage": {"sources": len(source_table)},
                        "handled": {"kind": "none"}}, [])
                    status = "unconfigured"
                    return
                adapter = self.adapter or self.current_adapter(PURPOSE_PROBE)
                system = self._probe_system_prompt()
                user_packet = {"director_probe_contract": PROBE_CONTRACT,
                               "scope": {"game_id": s.game_id, "branch_id": s.branch_id,
                                         "beat_id": (cur.get("target") or {}).get("beat_id"),
                                         "event_id": (cur.get("target") or {}).get("event_id"),
                                         "runtime_round": (cur.get("target") or {}).get("runtime_round")},
                               "guidance": deepcopy(context.get("guidance")),
                               "applied_prompt_config": self._configuration_metadata(context.get("applied_prompt_config")),
                               "style_selection": deepcopy(context.get("style_selection")),
                               "material_binding_status": context.get("material_binding_status"),
                               "sidequests": deepcopy(context.get("sidequests")),
                               "previous_probes": deepcopy(context.get("previous_probes")),
                               "source_table": source_table,
                               "coverage": {"sources": len(source_table), "refs": list(source_table),
                                            "unread": "本探针只读取 source_table 列出的实际来源；未列入的历史与文件是未读，不等于不存在。",
                                            "sidequest_generator": "connected" if getattr(self.host, "sidequest", None) is not None else "not_connected",
                                            "previous_probe_records": len(context.get("previous_probes") or [])}}
                probe_prompt = self._director_prompt_packet(user_packet)
                probe_prompt["sidequests"] = self._sidequest_state(s, include_secret_vault=True)
                user = ("探针输入：\n```json\n" + json.dumps(probe_prompt, ensure_ascii=False, indent=1)
                        + "\n```\n只返回四个字段的 JSON。")
                request = ModelRequest(provider=getattr(adapter, "provider", "unknown"),
                    model=role.get("model") or getattr(adapter, "model", "") or "",
                    system=system, user=user,
                    idempotency_key=f"{s.game_id}:{s.branch_id}:{probe_id}:probe:g:{cur.get('attempt') or 1}",
                    attempt=cur.get("attempt") or 1, purpose=PURPOSE_PROBE, cancel_token=token,
                    key_ref=getattr(adapter, "key_ref", None),
                    timeout_ms=config.DIRECTOR_PROBE_TIMEOUT_MS,
                    **deepcopy(role["probe_execution"]["request_options"]))
                prepare_request(adapter, request)
                if (role.get("provider") or {}).get("kind") in ("claude_cli", "codex_cli", "kimi_cli"):
                    for name, value in role["probe_execution"]["request_options"].items():
                        setattr(request, name, deepcopy(value))
                prompt_sha = hashlib.sha256((system + "\n\x00\n" + user).encode("utf-8")).hexdigest()
                identity = {"request_id": cur["request_id"],
                            "causation_id": (cur.get("target") or {}).get("event_id"),
                            "model_request": {k: deepcopy(getattr(request, k)) for k in
                                ("provider", "model", "system", "user", "idempotency_key", "attempt",
                                 "purpose", "max_output_tokens", "timeout_ms", "key_ref",
                                 "thinking", "reasoning_effort", "output_config")}}
                audit_base = {"call_id": f"director-probe:{probe_id}:g:{cur.get('attempt') or 1}",
                              "probe_id": probe_id, "target": deepcopy(cur.get("target")),
                              "probe_attempt": int(cur.get("attempt") or 1),
                              "probe_execution": deepcopy(role["probe_execution"]),
                              "input_packet": {k: v for k, v in user_packet.items()
                                                                    if k != "source_table"},
                              "prompt_rendered_sha256": prompt_sha, "director_probe_contract": PROBE_CONTRACT}
                claim = self.host.model_attempt_reserve(s, owner="director", operation_key=cur["operation_key"],
                    input_identity=identity, audit_base=audit_base)
                cur["claim"] = claim
            result = self._adapter_call(adapter, request)
            rec = {"call_id": audit_base["call_id"], "purpose": PURPOSE_PROBE, "probe_id": probe_id,
                   "provider": getattr(adapter, "provider", ""), "model": result.model or role.get("model") or "",
                   "idempotency_key": request.idempotency_key, "attempt": cur.get("attempt") or 1,
                   "input_packet": audit_base["input_packet"], "prompt_rendered_sha256": prompt_sha,
                   "probe_execution": deepcopy(role["probe_execution"]),
                   "prompt_blocks": {"probe_system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest()},
                   "raw_output": result.raw_text, "status": result.status, "parsed_ok": False,
                   "validation": None, "usage": result.usage, "latency_ms": result.latency_ms,
                   "provider_request_id": result.provider_request_id, "error": result.error,
                   "director_probe_contract": PROBE_CONTRACT, "delivery": delivery_of(result),
                   "provider_status": result.status, "provider_error": deepcopy(result.error),
                   "provider_meta": deepcopy(result.provider_meta),
                   "request_parameters": {k: deepcopy(getattr(request, k)) for k in
                                    ("purpose", "max_output_tokens", "timeout_ms", "thinking", "reasoning_effort", "output_config")}}
            audit = ev.draft("model.call_recorded", rec, source="narrator", call_id=rec["call_id"])
            saved = self.host.model_attempt_store_result(s, claim, result, [audit])
            audit = saved["audits"][0]
            with self.host.lock:
                if token.cancelled or result.status == "cancelled":
                    row = {"probe_id": probe_id, "target": cur["target"], "status": "cancelled",
                           "input_saved": bool(cur.get("input_saved")),
                           "decision": None, "error": {"code": "DIRECTOR_PROBE_CANCELLED",
                           "detail": "探针已关闭或取消；没有自动重放。原调用记录保留。"},
                           "usage": result.usage, "delivery": delivery_of(result),
                           "model_attempt_id": claim["attempt_id"], "model_call_event_id": audit.get("event_id"),
                           "source_coverage": {"sources": len(source_table)},
                           "handled": {"kind": "none"}}
                    status = "cancelled"
                elif result.status != "ok":
                    unknown = delivery_of(result)["state"] == "outcome_unknown"
                    row = {"probe_id": probe_id, "target": cur["target"],
                           "input_saved": bool(cur.get("input_saved")),
                           "status": "outcome_unknown" if unknown else "failed", "decision": None,
                           "error": {"code": "DIRECTOR_PROBE_OUTCOME_UNKNOWN" if unknown else "DIRECTOR_PROBE_FAILED",
                                     "detail": "探针模型未返回可用结果；可查询原记录，明确重试或跳过。"},
                           "usage": result.usage, "delivery": delivery_of(result),
                           "model_attempt_id": claim["attempt_id"], "model_call_event_id": audit.get("event_id"),
                           "source_coverage": {"sources": len(source_table)},
                           "handled": {"kind": "none"}}
                    status = row["status"]
                else:
                    try:
                        output = parse_probe_output(result.raw_text, source_table)
                        rec["parsed_ok"] = True
                        rec["validation"] = {"passed": True, "errors": []}
                        row = {"probe_id": probe_id, "target": cur["target"], "status": output["decision"],
                               "decision": output["decision"], "issue": output["issue"],
                               "evidence": output["evidence"], "director_question": output["director_question"],
                               "usage": result.usage, "delivery": delivery_of(result),
                               "model_attempt_id": claim["attempt_id"],
                               "model_call_event_id": audit.get("event_id"),
                               "source_coverage": {"sources": len(source_table), "refs": list(source_table)},
                               "handled": {"kind": "none"}}
                        status = output["decision"]
                    except V2ContractError as exc:
                        rec["status"] = "invalid_output"
                        rec["validation"] = {"passed": False, "errors": [str(exc)]}
                        rec["error"] = {"kind": "schema", "detail": str(exc)}
                        row = {"probe_id": probe_id, "target": cur["target"], "status": "invalid_output",
                               "decision": None, "error": {"code": "DIRECTOR_PROBE_CONTRACT_INVALID",
                                                           "detail": str(exc)},
                               "usage": result.usage, "delivery": delivery_of(result),
                               "model_attempt_id": claim["attempt_id"],
                               "model_call_event_id": audit.get("event_id"),
                               "source_coverage": {"sources": len(source_table)},
                               "handled": {"kind": "none"}}
                        status = "invalid_output"
                drafts = [audit]
                row["attempt"] = cur.get("attempt") or 1
                row["input_saved"] = bool(cur.get("input_saved"))
                if row["decision"] in PROBE_REVIEW:
                    request_payload = self._probe_request_payload(s, cur, row)
                    drafts.append(ev.draft("director.request_saved", request_payload, source="author",
                                           causation_id=(cur.get("target") or {}).get("event_id")))
                    row["handled"] = {"kind": "saved_request", "request_id": request_payload["request_id"]}
                envs = self._record_probe(s, row, drafts)
                self.host.model_attempt_mark_committed(s, claim, envs)
        except Exception as exc:
            self.log.error("director probe %s failed\n%s", probe_id, traceback.format_exc())
            code = getattr(exc, "code", None)
            with self.host.lock:
                if self.host.session is s and s.branch_id == cur["branch_id"]:
                    status = "save_pending" if code in ("SAVE_PENDING", "MODEL_ATTEMPT_SAVE_PENDING",
                                                        "MODEL_AUDIT_PENDING") else "failed"
                    try:
                        self._record_probe(s, {"probe_id": probe_id, "target": cur.get("target"),
                            "status": status, "decision": None,
                            "error": {"code": code or "DIRECTOR_PROBE_INTERNAL", "detail": str(exc)},
                            "handled": {"kind": "none"}}, [])
                    except Exception:
                        self.log.error("probe failure receipt could not commit\n%s", traceback.format_exc())
        finally:
            self._finish_probe(probe_id, status, error)
            if cur.get("input_saved") and not cur.get("waiter") and self.host.session is s:
                players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
                if players:
                    try:
                        self.host._launch_upstream_continuation(
                            s, players[-1], {"action": "wait", "status": "waiting_probe",
                                             "probe_id": probe_id})
                    except Exception:
                        self.log.error("probe continuation failed\n%s", traceback.format_exc())

    def _probe_request_payload(self, s, probe, row):
        request_id = s.next_id("drq")
        target = next((event for event in s.effective_view()
                       if event.get("event_id") == (probe.get("target") or {}).get("event_id")), {})
        actual = self._probe_actor_materials(s, probe, target)
        return {"schema": "director-request/2", "request_id": request_id,
                "client_request_id": None, "requested_by": "probe", "probe_id": probe["probe_id"],
                "timing": "after_beat", "issue": row["issue"],
                "change_refs": [item["source_id"] for item in row.get("evidence") or []],
                "guidance_ref": (actual.get("guidance") or {}).get("guidance_id"),
                "question": row.get("director_question") or row["issue"],
                "trigger_event_id": (probe.get("target") or {}).get("event_id"),
                "beat_id": (probe.get("target") or {}).get("beat_id"),
                "scene_id": _scene_id(s),
                "call_id": (probe.get("target") or {}).get("call_id"),
                "source_event_id": (probe.get("target") or {}).get("event_id"),
                "needs_material": row["decision"] == "insufficient_context"}

    def _record_probe(self, s, row, drafts=()):
        payload = {"schema": PROBE_CONTRACT, **deepcopy(row)}
        current = self.probe_current or {}
        payload.setdefault("attempt", int(current.get("attempt") or 1) if current.get("probe_id") == row.get("probe_id") else 1)
        payload.setdefault("created_at", time.time())
        return self.host._commit(s, list(drafts) + [ev.draft("director.probe_recorded", payload,
                                                             source="author",
                                                             causation_id=(row.get("target") or {}).get("event_id"))],
                                 request_id=f"director-probe-receipt:{row['probe_id']}:{len(drafts)}",
                                 state_changed=False, snapshot=False)

    @staticmethod
    def _probe_system_prompt():
        path = os.path.join(config.REPO_DIR, "docs", "director", "probe-system.txt")
        try:
            with open(path, encoding="utf-8", newline="") as stream:
                return stream.read()
        except OSError:
            return ("你是DND模组文游系统中的报警探针。只返回四字段 JSON："
                    "decision=continue|director_review|insufficient_context、issue、evidence、director_question。")

    # ── explicit retry / continue / probe handling ──
    def retry_task(self, task_id, body):
        if (body or {}).get("confirm_model_call") is not True:
            raise _error("DIRECTOR_RETRY_NOT_CONFIRMED", "明确重试会再次调用模型并可能计费；请确认后再发起。", 422)
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            proj = self.project(s)
            task = proj.tasks.get(task_id)
            if task is None:
                raise _error("DIRECTOR_TASK_NOT_FOUND", "没有找到这次导演任务。", 404)
            if not task.get('user_target') and self._manual_successor(proj, task) is not None:
                raise _error('DIRECTOR_USER_TARGET_STALE', '此挂起拍已进入人工导演讨论，请查询并处理最新讨论任务。')
            if task.get('user_target'):
                if any(row.get('retry_request_id') == request_id for row in task.get('records') or []):
                    return {**self.task(task_id), 'director_task_id': task_id, 'call_id': None,
                            'actor_call_id': None, 'replayed': True}
                why = self._manual_task_error(s, task, proj)
                candidate = {**task, 'session': s, 'branch_id': s.branch_id}
                if why or task.get('status') == 'stale' or self._baseline_stale(candidate, s):
                    raise _error('DIRECTOR_USER_TARGET_STALE', why or '原导演基线已失效；请明确选择新目标发新请求。')
            if task.get("status") not in BLOCKED_TASK:
                raise _error("DIRECTOR_TASK_NOT_RETRYABLE", "只有失败、结果未知、中断或缺口状态才需要明确重试。")
            retry_blocked = self._automatic_retry_block(s, task)
            if retry_blocked:
                raise _error(retry_blocked['code'], retry_blocked['detail'], retry_blocked=retry_blocked)
            if self.busy():
                raise _error("DIRECTOR_TASK_IN_PROGRESS", "请先查询正在进行的原任务，不会并发重试。")
            if self.mode() != "on":
                raise _error("DIRECTOR_MODE_NOT_ON", "明确重试前请先把导演模式设为按需。")
            if task.get('user_target'):
                narrator = getattr(self.host, 'narrator', None)
                if ((narrator is not None and narrator.busy()) or self._runtime_waiters
                        or any(thread.is_alive() for thread in getattr(self.host, '_director_threads', ()))):
                    raise _error('DIRECTOR_TASK_IN_PROGRESS', '原演员或续演等待仍在进行，请先查询。')
                if self._role(PURPOSE_LIGHT)['state'] != 'ready':
                    raise _error('DIRECTOR_MODEL_UNCONFIGURED', '明确重试前请先保存可用的导演用途。')
            current_applied = self._applied_config(s)
            refresh_prompt = self._prompt_change(task.get("applied_prompt_config"), current_applied).get("kind") == "structural"
            refresh_scope = any((task.get("material_scope_baseline") or task["baseline"]).get(name) != value
                                for name, value in (("notes_revision", int(proj.notes_revision)),
                                                    ("guidance_revision", int(proj.guidance_revision))))
            task = {**task, "session": s, "branch_id": s.branch_id,
                    "operation_key": f"upstream:{task_id}:retry:{int(time.time() * 1000)}",
                    "request_id": f"director-v2-retry:{task_id}:{int(time.time() * 1000)}",
                    "purpose": PURPOSE_LIGHT, "handoff": None, "local_judgment": None,
                    "baseline": {**deepcopy(task.get("baseline") or {}),
                                 "notes_revision": int(proj.notes_revision),
                                 "guidance_revision": int(proj.guidance_revision)}}
            if task.get('user_target') or refresh_prompt or refresh_scope:
                task['generation'] = int(task.get('generation') or 1) + 1
                task['operation_key'] = f"upstream:{task_id}:g:{task['generation']}"
                task['request_id'] = f"director-v2:{task_id}:g:{task['generation']}"
                if refresh_prompt:
                    task["applied_prompt_config"] = current_applied
                    task["style_catalog"] = self._task_catalog(s, current_applied)
                task["material_scope_baseline"] = deepcopy(task["baseline"])
                self._record_task(s, task, {'status': 'queued', 'retry_request_id': request_id,
                    'actor_continuation': ('await_explicit' if task['user_target']['phase'] == 'suspended' else 'not_applicable')
                        if task.get('user_target') else 'await_director',
                    'error': None, 'purpose': PURPOSE_LIGHT, 'baseline': deepcopy(task['baseline']),
                    'material_scope_baseline': deepcopy(task["material_scope_baseline"]),
                    'applied_prompt_config': deepcopy(task.get('applied_prompt_config')),
                    'style_catalog': deepcopy(task.get('style_catalog'))})
            self._start_task(task)
            trigger = next((e for e in s.effective_view()
                            if e.get("event_id") == task.get("trigger_event_id")), None)
            response = {"ok": True, "call_id": None, "director_task_id": task_id,
                        "director": {"status": "running", "task_id": task_id,
                                     "actor_continuation": "await_review"}}
            self.host._remember(s, request_id, response)
            if task.get('user_target'):
                response = {**response, **self.task(task_id), 'actor_call_id': None,
                            'director_calls': self._director_calls(s, task_id)}
                self.host._remember(s, request_id, response)
                return response
            if isinstance(task.get("runtime_binding"), dict):
                binding = task["runtime_binding"]
                service = self.host.narrator
                if service is not None:
                    self.launch_runtime_task(service, s, binding, {"event_id": None,
                                                                  "beat_id": task.get("beat_id")}, task_id)
                return response
        if trigger is not None:
            self.host._launch_upstream_continuation(
                s, trigger, {"action": "run", "status": "queued", "director_task_id": task_id})
        return response

    def _resume_task_actor(self, s, task, trigger):
        """before_current resumes the same beat; after_beat starts the next input normally."""
        if task.get("timing") == "before_current":
            return self.host.narrator.continue_beat(trigger) if self.host.narrator is not None else None
        return self.host.narrator_hook(self.host, trigger) if self.host.narrator_hook else None

    def continue_task(self, task_id, body):
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            proj = self.project(s)
            task = proj.tasks.get(task_id)
            if task is None:
                raise _error("DIRECTOR_TASK_NOT_FOUND", "没有找到这次导演任务。", 404)
            if not task.get('user_target') and self._manual_successor(proj, task) is not None:
                raise _error('DIRECTOR_USER_TARGET_STALE', '此挂起拍已进入人工导演讨论，请从最新讨论明确继续。')
            if task.get('user_target'):
                return self._continue_user_task(s, task, request_id, proj)
            if self.busy():
                raise _error("DIRECTOR_TASK_IN_PROGRESS", "原任务仍在进行；不能假装它已结束。")
            binding = task.get("runtime_binding")
            if isinstance(binding, dict):
                from . import runtime_narrator
                service = self.host.narrator
                if task.get("status") not in SUCCESS_TASK:
                    receipt = {"status": "continued_without_direction", "kind": "answer", "reply": None,
                               "notes_applied": [], "guidance_action": "keep", "guidance": None,
                               "followup_conditions": [], "unresolved": deepcopy(task.get("unresolved") or []),
                               "handoff": deepcopy(task.get("handoff")), "read_request": None,
                               "continued_from_status": task.get("status"),
                               "error": None, "actor_continuation": "continue_without_direction",
                               "continuation_request_id": request_id, "retry_automatically": False}
                    self._record_task(s, task, receipt)
                call_id = (runtime_narrator.resume_after_director(service, s, binding)
                           if service is not None else None)
                response = {"ok": True, "recorded": False, "call_id": call_id,
                            "director_task_id": task_id,
                            "director": {"status": "answered" if task.get("status") in SUCCESS_TASK
                                         else "continued_without_direction",
                                         "actor_continuation": "proceed"}}
                self.host._remember(s, request_id, response)
                return response
            trigger = next((e for e in s.effective_view()
                            if e.get("event_id") == task.get("trigger_event_id")), None)
            if trigger is None or not self._is_latest_trigger(s, trigger):
                raise _error("DIRECTOR_TASK_ALREADY_CONTINUED", "原输入之后已有新输入；请从新一拍处理。")
            if any(e.get("type") == "narration.rendered" and e.get("beat_id") == trigger.get("beat_id")
                   for e in s.effective_view()):
                raise _error("DIRECTOR_TASK_ALREADY_CONTINUED", "这一拍已有正文；不会重复续演。")
            if task.get("status") in SUCCESS_TASK:
                if task.get("timing") != "before_current":
                    raise _error("DIRECTOR_TASK_ALREADY_CONTINUED", "这次导演任务已经完成，无需再续。")
                # The director answered the suspended current beat, but the actor
                # has not produced prose yet (for example its own retry failed).
                # This explicit click only restarts that actor; no new model call.
                call_id = self._resume_task_actor(s, task, trigger)
                response = {"ok": True, "recorded": True, "already_answered": True,
                            "call_id": call_id, "director_task_id": task_id,
                            "director": {"status": "answered", "actor_continuation": "proceed"}}
                self.host._remember(s, request_id, response)
                return response
            receipt = {"status": "continued_without_direction", "kind": "answer", "reply": None,
                       "notes_applied": [], "guidance_action": "keep", "guidance": None,
                       "followup_conditions": [], "unresolved": deepcopy(task.get("unresolved") or []),
                       "handoff": deepcopy(task.get("handoff")), "read_request": None,
                       "continued_from_status": task.get("status"),
                       "error": None, "actor_continuation": "continue_without_direction",
                       "continuation_request_id": request_id, "retry_automatically": False}
            self._record_task(s, task, receipt)
            call_id = self._resume_task_actor(s, task, trigger)
            response = {"ok": True, "recorded": False, "call_id": call_id, "director_task_id": task_id,
                        "director": {"status": "continued_without_direction",
                                     "actor_continuation": "continue_without_direction"}}
            self.host._remember(s, request_id, response)
            return response

    def _continue_user_task(self, s, task, request_id, proj):
        """An explicit click resumes an actual suspended input once, never published prose."""
        task_id = task['task_id']
        if task['user_target']['phase'] != 'suspended':
            raise _error('DIRECTOR_USER_NO_ACTOR_CONTINUATION', '这项讨论针对已发表正文，只交付导演答复和后续指导。')
        if task.get('continuation_request_id') == request_id:
            return {'ok': True, 'replayed': True, 'director_task_id': task_id,
                    'call_id': task.get('actor_call_id'), 'actor_call_id': task.get('actor_call_id'),
                    'director': {'status': task.get('status'), 'actor_continuation': task.get('actor_continuation')},
                    **self.task(task_id)}
        why = self._manual_task_error(s, task, proj)
        if why:
            raise _error('DIRECTOR_USER_TARGET_STALE', why)
        if not self._user_task_view(s, task, proj)['allowed_actor_actions']:
            raise _error('DIRECTOR_USER_NO_ACTOR_CONTINUATION', '此任务没有可续演动作；请查询已有演员调用或当前目标。')
        service = self.host.narrator
        if self.busy() or service is None or service.busy() or self._runtime_waiters:
            raise _error('DIRECTOR_TASK_IN_PROGRESS', '导演或演员尚未空闲，保留原输入等待。')
        if any(thread.is_alive() for thread in getattr(self.host, '_director_threads', ())):
            raise _error('DIRECTOR_TASK_IN_PROGRESS', '原自动续演等待尚未结束，请先查询。')
        # Reserve this explicit operation durably before starting any actor. A
        # lost response/reopen returns its receipt, never a second invocation.
        status = 'answered' if task.get('status') in SUCCESS_TASK else 'continued_without_direction'
        receipt_task = {**task, 'request_id': f'director-user-continue:{task_id}:{request_id}'}
        self._record_task(s, receipt_task, {'status': status, 'continuation_request_id': request_id,
            'continued_from_status': task.get('status'), 'actor_continuation': 'continuation_requested',
            'actor_call_id': None, 'retry_automatically': False})
        try:
            if task.get('runtime_binding'):
                from . import runtime_narrator
                call_id = runtime_narrator.resume_after_director(service, s, task['runtime_binding'])
            else:
                trigger = next(e for e in s.effective_view() if e.get('event_id') == task.get('trigger_event_id'))
                call_id = self._resume_task_actor(s, task, trigger)
        except Exception as exc:
            self._record_task(s, {**receipt_task, 'request_id': receipt_task['request_id'] + ':start'}, {
                'actor_continuation': 'await_query',
                'actor_start_error': {'code': getattr(exc, 'code', 'ACTOR_START_FAILED'), 'detail': str(exc)}})
            raise
        self._record_task(s, {**receipt_task, 'request_id': receipt_task['request_id'] + ':started'}, {
            'actor_call_id': call_id, 'actor_continuation': 'proceed' if call_id else 'await_query'})
        response = {'ok': True, 'director_task_id': task_id, 'call_id': call_id, 'actor_call_id': call_id,
                    'director': {'status': status, 'actor_continuation': 'proceed' if call_id else 'await_query'},
                    **self.task(task_id)}
        self.host._remember(s, request_id, response)
        return response

    def _record_probe_handled(self, s, probe_id, action, request_id, body):
        proj = self.project(s)
        probe = proj.probes.get(probe_id)
        if probe is None:
            raise _error("DIRECTOR_PROBE_NOT_FOUND", "没有找到这次探针记录。", 404)
        handled = {"kind": action, "request_id": (probe.get("handled") or {}).get("request_id"),
                   "reason": "explicit_user_action"}
        payload = {"probe_id": probe_id, "handled": handled,
                   "close_request_ids": [handled["request_id"]] if handled["request_id"] else []}
        self.host._commit(s, [ev.draft("director.probe_handled", payload, source="author")],
                          request_id=f"{request_id}:probe-handled:{probe_id}", state_changed=False, snapshot=False)
        return {"ok": True, "probe_id": probe_id, "handled": handled}

    def skip_probe(self, probe_id, body):
        continue_trigger = None
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            with self._lock:
                cur = self.probe_current
                if cur is not None and cur.get("probe_id") == probe_id and not cur.get("settled"):
                    cur["token"].cancel()
            result = self._record_probe_handled(s, probe_id, "skipped", request_id, body)
            response = {**result, "ok": True, "call_id": None}
            self.host._remember(s, request_id, response)
            # Explicit user choice: continue a saved input with the still-valid
            # guidance. A director suspension that needs a decision is never
            # released by a probe failure/skip.
            proj = self.project(s)
            players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
            latest = players[-1] if players else None
            blocked_task = self._suspended_before_current(s, proj) is not None
            narrated = latest and any(e.get("type") == "narration.rendered"
                                      and e.get("seq", 0) > latest.get("seq", 0) for e in s.effective_view())
            if latest is not None and not blocked_task and not narrated:
                continue_trigger = latest
        if continue_trigger is not None:
            self.wait_idle(3.0)
            with self.host.lock:
                if (self.host.session is s and self.host.narrator_hook is not None
                        and not self.busy() and not self.host.closing and not self.host.shutting_down):
                    response["call_id"] = self.host.narrator_hook(self.host, continue_trigger)
                    self.host._remember(s, request_id, response)
        return response

    def retry_probe(self, probe_id, body):
        if (body or {}).get("confirm_model_call") is not True:
            raise _error("DIRECTOR_RETRY_NOT_CONFIRMED", "明确重试会再次调用模型并可能计费；请确认后再发起。", 422)
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            proj = self.project(s)
            probe = proj.probes.get(probe_id)
            if probe is None:
                raise _error("DIRECTOR_PROBE_NOT_FOUND", "没有找到这次探针记录。", 404)
            if probe.get("status") not in ("failed", "outcome_unknown", "interrupted", "invalid_output",
                                            "unconfigured", "cancelled", "deferred"):
                raise _error("DIRECTOR_PROBE_NOT_RETRYABLE", "这次探针结果不属于可明确重试的状态。")
            if self.probe_role()["state"] != "ready":
                raise _error("DIRECTOR_PROBE_UNCONFIGURED", "请先显式保存 director_probe 用途。", 422)
            ready, why = self.probe_ready()
            if not ready:
                raise _error("DIRECTOR_PROBE_BACKEND_UNSUPPORTED", "探针模型配置不可用：" + str(why), 422)
            if self.probe_current is not None:
                raise _error("DIRECTOR_PROBE_IN_PROGRESS", "请先查询正在进行的原探针。")
            attempt = int(probe.get("attempt") or 1) + 1
            trigger = {"event_id": (probe.get("target") or {}).get("event_id"),
                       "beat_id": (probe.get("target") or {}).get("beat_id")}
            new = {**probe, "session": s, "branch_id": s.branch_id, "attempt": attempt,
                   "operation_key": f"probe:{probe_id}:g:{attempt}",
                   "request_id": f"director-probe:{probe_id}:g:{attempt}",
                   "input_saved": False, "waiter": False, "trigger": trigger}
            players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
            latest = players[-1] if players else None
            target_seq = int((probe.get("target") or {}).get("narration_seq") or 0)
            narrated = latest and any(e.get("type") == "narration.rendered"
                                      and int(e.get("seq") or 0) > int(latest.get("seq") or 0)
                                      for e in s.effective_view())
            if latest is not None and int(latest.get("seq") or 0) > target_seq and not narrated:
                new["input_saved"] = True
            self._start_probe(new)
            response = {"ok": True, "call_id": None, "probe_id": probe_id,
                        "probe": {"status": "running", "attempt": attempt}}
            self.host._remember(s, request_id, response)
            return response

    def _user_scope(self, s, body):
        expected = {'game_id': s.game_id, 'branch_id': s.branch_id, 'expected_scene_id': _scene_id(s)}
        if any(key not in body for key in expected):
            raise _error('VALIDATION', '请提供当前局、分支与预期场景。', 422)
        if any(body[key] != value for key, value in expected.items()):
            raise _error('DIRECTOR_USER_TARGET_STALE', '局、分支或场景已变化；原问题保留，请明确选择当前目标。')

    def _user_target_error(self, s, target):
        if (target.get('game_id') != s.game_id or target.get('branch_id') != s.branch_id
                or target.get('scene_id') != _scene_id(s)):
            return '原讨论的局、分支或场景已变化。'
        view = s.effective_view()
        source = next((e for e in view if e.get('event_id') == target.get('event_id')), None)
        if source is None:
            return '原目标来源已作废或不在有效分支。'
        if target.get('phase') == 'published':
            latest = next((e for e in reversed(view) if e.get('type') == 'narration.rendered'), None)
            if (source.get('type') != 'narration.rendered' or latest is None
                    or latest['event_id'] != source['event_id'] or source.get('scene_id') != _scene_id(s)):
                return '请选择当前场景最新的正式正文。'
            if any(e.get('type') in ACTOR_TRIGGERS and int(e.get('seq') or 0) > int(source.get('seq') or 0) for e in view):
                return '原正文之后已有新的待演输入；不会把旧讨论绑到新输入。'
            return None
        if target.get('phase') != 'suspended':
            return '这不是已发表正文或真实挂起拍。'
        proj = self.project(s)
        if target.get('runtime_binding'):
            from . import runtime_narrator
            if runtime_narrator.candidate(s) != target['runtime_binding']:
                return '原已结算轮次的阅读门或generation已变化。'
            if any(e.get('type') == 'narration.rendered' and (e.get('payload') or {}).get('runtime_round') == target['runtime_binding'] for e in view):
                return '这轮已经有正式正文，不能继续原挂起演员。'
            return None
        trigger = next((e for e in view if e.get('event_id') == target.get('trigger_event_id')), None)
        suspended = self._suspended_before_current(s, proj, trigger) if trigger is not None else None
        if suspended is None:
            return '原输入已不是真实的before_current挂起拍。'
        request = suspended['request']
        origin = request.get('source_actor_request_id') or request.get('request_id')
        if origin != target.get('actor_request_id'):
            return '当前挂起的是另一项演员请求。'
        return None

    def _resolve_user_target(self, s, value, proj):
        if not isinstance(value, dict) or set(value) not in ({'event_id'}, {'task_id'}):
            raise _error('VALIDATION', '目标只接受真实event_id或挂起task_id二选一。', 422)
        key = next(iter(value)); identity = value[key]
        if not isinstance(identity, str) or not identity:
            raise _error('VALIDATION', '目标标识需要非空字符串。', 422)
        if key == 'event_id':
            source = next((e for e in s.effective_view() if e.get('event_id') == identity), None)
            if source is None or source.get('type') != 'narration.rendered':
                raise _error('DIRECTOR_USER_TARGET_STALE', '请选择实际正式正文，不把草稿当作已发表。')
            target = {'phase': 'published', 'event_id': identity, 'beat_id': source.get('beat_id'),
                      'scene_id': source.get('scene_id'), 'game_id': s.game_id, 'branch_id': s.branch_id,
                      'source_branch_id': source.get('branch_id'), 'trigger_event_id': source.get('causation_id')}
        else:
            task = proj.tasks.get(identity)
            if task is None:
                raise _error('DIRECTOR_TASK_NOT_FOUND', '未找到这个挂起任务。', 404)
            if isinstance(task.get('user_target'), dict):
                target = deepcopy(task['user_target'])
            else:
                if task.get('timing') != 'before_current':
                    raise _error('DIRECTOR_USER_TARGET_STALE', '这个任务没有待续演的当前拍。')
                original = next((proj.requests[rid] for rid in task.get('request_ids') or []
                                 if rid in proj.requests and proj.requests[rid].get('requested_by') == 'actor'), None)
                if original is None:
                    raise _error('DIRECTOR_USER_TARGET_STALE', '没有可核对的原演员挂起请求。')
                target = {'phase': 'suspended', 'task_id': identity, 'actor_request_id': original['request_id'],
                          'event_id': original.get('request_event_id'), 'trigger_event_id': task.get('trigger_event_id'),
                          'beat_id': task.get('beat_id'), 'scene_id': task.get('scene_id'),
                          'game_id': s.game_id, 'branch_id': s.branch_id,
                          'runtime_binding': deepcopy(task.get('runtime_binding'))}
        why = self._user_target_error(s, target)
        if why:
            raise _error('DIRECTOR_USER_TARGET_STALE', why)
        return target

    @staticmethod
    def _same_user_target(left, right):
        fields = ('phase', 'game_id', 'branch_id', 'scene_id', 'event_id', 'actor_request_id', 'runtime_binding')
        return all(left.get(key) == right.get(key) for key in fields)

    def _chat_projection(self, s, task):
        """Read one manual task's final text without adopting its delivery."""
        result = {"chat_reply": None, "chat_update_status": "none"}
        if not isinstance(task.get('user_target'), dict) or task.get('status') in ('queued', 'running'):
            return result
        call_event_id = task.get('model_call_event_id')
        if not call_event_id:
            return result
        view = s.effective_view()
        generation = task.get('generation') or 1
        receipt = next((event for event in reversed(view)
                        if event.get('type') == 'director.task_recorded'
                        and (event.get('payload') or {}).get('task_id') == task['task_id']
                        and ((event.get('payload') or {}).get('generation') or 1) == generation
                        and (event.get('payload') or {}).get('model_call_event_id') == call_event_id), None)
        if receipt is None or receipt['payload'].get('status') not in (
                'answered', 'invalid_output', 'awaiting_main_director', 'stale'):
            return result
        audit = next((event for event in view if event.get('event_id') == call_event_id
                      and event.get('type') == 'model.call_recorded'), None)
        source = (audit or {}).get('payload') or {}
        provider_status = source.get('provider_status')
        provider_ok = (provider_status == 'ok' or provider_status is None
                       and source.get('status') in ('ok', 'invalid_output'))
        if (source.get('task_id') != task['task_id'] or (source.get('generation') or 1) != generation
                or not provider_ok
                or (source.get('delivery') or {}).get('state') not in (None, 'completed')):
            return result
        raw = source.get('raw_output')
        if not isinstance(raw, str) or not raw.strip():
            return result
        body = raw.strip()
        if body.startswith('```'):
            body = re.sub(r'^```(?:json)?\s*|\s*```$', '', body, flags=re.IGNORECASE)
        try:
            parsed = json.loads(body)
        except (TypeError, ValueError):
            parsed = None
            text, gap, origin = raw, None, 'model.final_text'
        else:
            if isinstance(parsed, dict):
                if parsed.get('kind') == 'read_request':
                    return result
                reply = parsed.get('reply') if isinstance(parsed.get('reply'), dict) else {}
                text, gap, origin = reply.get('text'), reply.get('gap'), 'model.reply_text'
            elif isinstance(parsed, str):
                text, gap, origin = raw, None, 'model.final_text'
            else:
                text, gap, origin = None, None, 'model.final_text'
        request_id = receipt.get('request_id')
        applied = request_id is not None and any(
            event.get('type') in ('director.notes_changed', 'director.guidance_changed')
            and event.get('request_id') == request_id
            and (event.get('payload') or {}).get('task_id') == task['task_id'] for event in view)
        proposed = isinstance(parsed, dict) and (bool(parsed.get('notes_ops'))
            or parsed.get('guidance_action') in ('replace', 'withdraw') or bool(parsed.get('followup_conditions')))
        result['chat_update_status'] = 'applied' if applied else 'not_applied' if proposed else 'none'
        if isinstance(text, str) and text.strip():
            result['chat_reply'] = {"text": text, "origin": origin, "generation": generation,
                                    "model_call_event_id": call_event_id}
            if isinstance(gap, str) and gap.strip():
                result['chat_reply']['gap'] = gap
        return result

    def _discussion_context(self, s, proj, previous, target):
        rows, seen = [], set()
        while previous:
            if previous in seen:
                raise _error('VALIDATION', '讨论关联不能形成循环。', 422)
            seen.add(previous)
            task = proj.tasks.get(previous)
            if task is None:
                raise _error('DIRECTOR_TASK_NOT_FOUND', '原讨论不在当前有效分支。', 404)
            if not task.get('user_target') or not self._same_user_target(task['user_target'], target):
                raise _error('DIRECTOR_USER_TARGET_STALE', '追问必须保留同一真实讨论目标。')
            rows.append({'task_id': task['task_id'], 'question': task.get('user_text') or '',
                         'reply': deepcopy(task.get('reply')), 'reply_origin': 'director/2.reply',
                         **self._chat_projection(s, task),
                         'status': task.get('status'), 'error': deepcopy(task.get('error')),
                         'receipt_event_id': task.get('receipt_event_id')})
            previous = task.get('reply_to_task_id')
            if len(rows) == 16:
                break
        earlier = proj.tasks.get(previous) or {}
        earlier_refs = ['event:' + earlier[key] for key in ('opened_event_id', 'receipt_event_id') if earlier.get(key)]
        return list(reversed(rows)), {'included_task_ids': [row['task_id'] for row in reversed(rows)],
                                     'earlier_task_id': previous, 'earlier_event_refs': earlier_refs}

    def _manual_task_error(self, s, task, proj=None):
        why = self._user_target_error(s, task['user_target'])
        if why:
            return why
        if task.get('user_engine_revision') != s.revision:
            return '原讨论之后规则状态已经变化，请明确选择当前目标。'
        effective = {event.get('event_id') for event in s.effective_view()}
        if any(ref[6:] not in effective for ref in (task.get('baseline') or {}).get('source_refs') or []
               if isinstance(ref, str) and ref.startswith('event:')):
            return '原讨论采用的实际来源已失效，请明确选择当前目标。'
        if task['user_target']['phase'] == 'suspended':
            proj = proj or self.project(s)
            later = [row for row in proj.tasks.values() if row.get('user_target')
                     and self._same_user_target(row['user_target'], task['user_target'])
                     and int(row.get('opened_seq') or 0) > int(task.get('opened_seq') or 0)]
            if later:
                return '同一挂起拍已有更新的人工导演讨论，请从最新任务处理。'
        return None

    def _director_calls(self, s, task_id):
        return [{key: deepcopy((event.get('payload') or {}).get(key)) for key in
                 ('call_id', 'purpose', 'model', 'provider', 'status', 'usage', 'latency_ms', 'generation')}
                for event in s.effective_view() if event.get('type') == 'model.call_recorded'
                and (event.get('payload') or {}).get('task_id') == task_id]

    def _user_task_view(self, s, task, proj=None):
        why = self._manual_task_error(s, task, proj)
        allowed = []
        if why is None and task['user_target']['phase'] == 'suspended' and not task.get('continuation_request_id'):
            if task.get('status') == 'answered':
                allowed = ['resume_current']
            elif task.get('status') in BLOCKED_TASK - {'stale', 'save_pending'}:
                allowed = ['continue_without_direction']
        calls = self._director_calls(s, task['task_id'])
        current = self.task_current or {}
        return {**self._chat_projection(s, task),
                'resolved_target': deepcopy(task['user_target']), 'target_state': 'stale' if why else 'current',
                'target_detail': why, 'allowed_actor_actions': allowed,
                'reply_origin': 'director/2.reply' if isinstance(task.get('reply'), dict) else None,
                'actor_call_id': task.get('actor_call_id'), 'director_calls': calls,
                'director_call_state': 'running' if current.get('task_id') == task['task_id'] else 'recorded' if calls else task.get('status'),
                'usage_summary': {'recorded_calls': len(calls), 'calls_with_usage': sum(isinstance(row.get('usage'), dict) for row in calls),
                                  'reported_usage': [deepcopy(row['usage']) for row in calls if isinstance(row.get('usage'), dict)]}}

    def _user_response(self, s, request, proj=None):
        detail = self.task(request['task_id'])
        task = detail['task']
        return {**detail, 'request_id': request['client_request_id'], 'director_task_id': request['task_id'],
                'status': task.get('status'), 'resolved_target': deepcopy(task.get('user_target')),
                'actor_call_id': None, 'call_id': None, 'director_calls': task.get('director_calls') or []}

    def user_request(self, body):
        if not isinstance(body, dict) or set(body) - {'request_id', 'game_id', 'branch_id', 'expected_scene_id',
                                                     'target', 'text', 'reply_to_task_id', 'feedback_ids'}:
            raise _error('VALIDATION', '人工导演请求字段需要检查。', 422)
        text = body.get('text')
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise _error('VALIDATION', '请写一段不超过4000字的导演问题。', 422)
        explicit = body.get('feedback_ids') or []
        if (not isinstance(explicit, list) or len(explicit) > 16 or any(not isinstance(fid, str) or not fid for fid in explicit)
                or len(set(explicit)) != len(explicit)):
            raise _error('VALIDATION', '反馈引用需要不重复的实际ID列表。', 422)
        previous = body.get('reply_to_task_id')
        if previous is not None and (not isinstance(previous, str) or not previous):
            raise _error('VALIDATION', '追问来源需要实际任务ID。', 422)
        with self.host.lock:
            s = self.host._require_game()
            rid = self.host._require_request_id(body)
            canonical = {**deepcopy(body), 'text': text.strip(), 'feedback_ids': list(explicit), 'reply_to_task_id': previous}
            proj = self.project(s)
            prior = next((row for row in proj.requests.values() if row.get('client_request_id') == rid and row.get('requested_by') == 'ada'), None)
            if prior is not None:
                if prior.get('user_request_body') != canonical:
                    raise _error('DIRECTOR_USER_REQUEST_REUSED', '这个RID已用于另一份导演问题；请查询原请求。')
                return self._user_response(s, prior, proj)
            self._user_scope(s, body)
            if self.mode() != 'on':
                raise _error('DIRECTOR_MODE_NOT_ON', '请先显式启用按需导演；本次没有改开关。')
            role = self._role(PURPOSE_LIGHT)
            if role['state'] != 'ready':
                raise _error('DIRECTOR_MODEL_UNCONFIGURED', '轻指导用途尚未可用；请先保存导演连接或明确选择继承。')
            narrator = getattr(self.host, 'narrator', None)
            waiters = getattr(self.host, '_director_threads', ())
            if self.busy() or (narrator is not None and narrator.busy()) or self._runtime_waiters or any(thread.is_alive() for thread in waiters):
                raise _error('DIRECTOR_TASK_IN_PROGRESS', '原导演、探针或演员续演仍在进行，请先查询原任务。')
            target = self._resolve_user_target(s, body.get('target'), proj)
            context, coverage = self._discussion_context(s, proj, previous, target)
            automatic = [row['feedback_id'] for row in self._relevant_feedback(proj)]
            wanted = list(dict.fromkeys([*automatic, *explicit]))
            available = self._relevant_feedback(proj, task={'used_feedback_ids': wanted})
            available_ids = {row['feedback_id'] for row in available}
            if any(fid in proj.feedback_consumed or fid not in available_ids for fid in explicit):
                raise _error('DIRECTOR_USER_TARGET_STALE', '所选反馈已消费、来源失效或不适用当前范围；原记录保留。')
            view = s.effective_view()
            if target.get('runtime_binding'):
                # Runtime renders use their settled binding and a render beat,
                # not an ordinary player.action event. Keep that existing port.
                trigger = {'event_id': target.get('trigger_event_id'), 'beat_id': target.get('beat_id')}
            else:
                trigger = next((event for event in view if event.get('event_id') == target.get('trigger_event_id')), None)
                if trigger is None:
                    trigger = next(event for event in view if event.get('event_id') == target['event_id'])
            task_id, request_id = s.next_id('dt'), s.next_id('dur')
            request = {'schema': 'director-request/2', 'request_id': request_id, 'client_request_id': rid, 'user_request_body': canonical,
                       'requested_by': 'ada', 'task_id': task_id, 'timing': 'before_current' if target['phase'] == 'suspended' else 'after_beat',
                       'question': text.strip(), 'issue': '用户场外请求导演判断',
                       'change_refs': ['event:' + target['event_id']], 'guidance_ref': (self.current_guidance(s, proj) or {}).get('guidance_id'),
                       'trigger_event_id': trigger['event_id'], 'beat_id': target.get('beat_id'), 'scene_id': target['scene_id'],
                       'source_actor_request_id': target.get('actor_request_id')}
            draft = ev.draft('director.request_saved', request, source='author', causation_id=target['event_id'])
            draft['event_id'] = ev.new_ulid()
            request['change_refs'].append('event:' + draft['event_id'])
            draft['payload'] = deepcopy(request)
            user_context = {'user_target': target, 'user_text': text.strip(), 'user_operation_id': rid,
                            'user_engine_revision': s.revision, 'reply_to_task_id': previous,
                            'discussion_context': context, 'conversation_coverage': coverage}
            self.open_task(s, proj, trigger, [request], reasons=['user_request'], task_id=task_id,
                           prelude=[draft], user_context=user_context, runtime_binding=target.get('runtime_binding'),
                           used_feedback_ids=[row['feedback_id'] for row in available])
            return self._user_response(s, request)

    def feedback(self, body):
        body = body if isinstance(body, dict) else {}
        text = body.get("text")
        if not isinstance(text, str) or not text.strip() or len(text) > 4000:
            raise _error("VALIDATION", "反馈需要一段有界文字。", 422)
        scope = body.get("scope") if isinstance(body.get("scope"), dict) else {}
        kind = scope.get("kind") or "scene"
        if kind not in ("scene", "beat", "branch"):
            raise _error("VALIDATION", "反馈范围必须是 scene / beat / branch。", 422)
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            proj = self.project(s)
            canonical = {'text': text.strip(), 'scope': deepcopy(scope), 'target': deepcopy(body.get('target'))}
            prior = next((row for row in proj.feedback if row.get('client_request_id') == request_id), None)
            if prior is not None:
                if prior.get('feedback_body') != canonical:
                    raise _error('DIRECTOR_USER_REQUEST_REUSED', '这个RID已保存另一份反馈，请保留原记录并使用新RID。')
                return {'ok': True, 'feedback': deepcopy(prior), 'replayed': True, 'call_id': None}
            if scope.get('scene_id') is not None and scope['scene_id'] != _scene_id(s):
                raise _error('DIRECTOR_USER_TARGET_STALE', '反馈场景已变化，请明确选择当前场景。')
            if body.get('target') is not None:
                target = self._resolve_user_target(s, body['target'], proj)
            else:
                # Save-only feedback can also originate before any formal prose.
                # Use an actual current source, never a fabricated current beat.
                source = next((e for e in reversed(s.effective_view())
                               if e.get('scene_id') == _scene_id(s) and e.get('type') in
                               ('narration.rendered', 'player.action', action_story.REQUEST, OPENING_REQUEST, 'scene.entered')), None)
                if source is None:
                    raise _error('DIRECTOR_USER_TARGET_STALE', '当前没有可核对的反馈来源。')
                target = {'phase': 'reference', 'event_id': source['event_id'], 'beat_id': source.get('beat_id'),
                          'game_id': s.game_id, 'branch_id': s.branch_id, 'scene_id': _scene_id(s)}
            if kind == 'beat' and (not target.get('beat_id') or scope.get('beat_id') not in (None, target['beat_id'])):
                raise _error('DIRECTOR_USER_TARGET_STALE', '反馈拍需要对应实际来源，不能改绑其他拍。')
            record = {"feedback_id": s.next_id("fb"), "text": text.strip(),
                      "scope": {"kind": kind, "scene_id": _scene_id(s), "beat_id": target.get('beat_id')},
                      "source": "out_of_character", "not_character_speech": True,
                      "applies_to": "next_related_judgment", "delivery": "once", 'target': target,
                      'client_request_id': request_id, 'feedback_body': canonical,
                      "game_id": s.game_id, "branch_id": s.branch_id}
            drafts = self.host._commit(s, [ev.draft("director.feedback_recorded", record, source="author",
                                                   causation_id=target['event_id'])],
                              request_id=f"director-feedback:{record['feedback_id']}",
                              state_changed=False, snapshot=False)
            response = {"ok": True, "feedback": {**record, 'event_id': drafts[0]['event_id']}, 'call_id': None}
            self.host._remember(s, request_id, response)
            return response

    def task(self, task_id):
        with self.host.lock:
            s = self.host._require_game()
            proj = self.project(s)
            task = proj.tasks.get(task_id)
            if task is None:
                raise _error("DIRECTOR_TASK_NOT_FOUND", "没有找到这次导演任务。", 404)
            attempts = [*self._attempts_for(s, "upstream:", task_id),
                        *self._attempts_for(s, "upstream-main:", task_id)]
            probes = [row for row in proj.probes.values()
                      if (row.get("handled") or {}).get("request_id") in (task.get("request_ids") or [])]
            public = self._public_task(task)
            if task.get('user_target'):
                public.update(self._user_task_view(s, task, proj))
            else:
                public['retry_blocked'] = self._automatic_retry_block(s, task)
            return {"ok": True, "task": public, 'director_calls': self._director_calls(s, task_id),
                    "read_results": self.reads_for(s, task_id),
                    "model_attempts": attempts, "probes": [self._public_probe(row) for row in probes],
                    "retry_automatically": False}

    def probe(self, probe_id):
        with self.host.lock:
            s = self.host._require_game()
            proj = self.project(s)
            probe = proj.probes.get(probe_id)
            if probe is None:
                raise _error("DIRECTOR_PROBE_NOT_FOUND", "没有找到这次探针记录。", 404)
            attempts = self._attempts_for(s, "probe:", probe_id)
            return {"ok": True, "probe": self._public_probe(probe), "model_attempts": attempts,
                    "retry_automatically": False}

    def _attempts_for(self, s, prefix, row_id):
        out = []
        for row in self.host.model_attempt_entries(s, owner="director"):
            key = row["binding"]["operation_key"]
            if key.startswith(prefix):
                parts = key.split(":")
                if len(parts) > 1 and parts[1] == row_id:
                    out.append(row)
        public = []
        for row in out:
            public.extend(self.host.model_attempt_status(s, owner="director",
                                                        operation_key=row["binding"]["operation_key"]))
        return public

    def _public_task(self, task):
        keys = ("task_id", "generation", "timing", "status", "reasons", "requested_by", "request_ids",
                "questions", "trigger_event_id", "beat_id", "new_input_event_id", "scene_id",
                "reply", "notes_applied", "guidance_action", "guidance", "guidance_id", "guidance_revision",
                "followup_conditions", "unresolved", "handoff", "read_request", "read_coverage",
                "error", "usage", "delivery", "model_attempt_id", "model_call_event_id", "baseline",
                "identity", "material_refs", "evidence_baseline", "material_scope_baseline", "method_version", "read_round", "actor_continuation",
                "continued_from_status", "purpose", "auto_continue", "user_target", "user_text", "user_operation_id",
                "reply_to_task_id", "discussion_context", "conversation_coverage", "used_feedback_ids", "feedback_consumed",
                "continuation_request_id", "actor_call_id", "actor_start_error")
        return {key: deepcopy(task.get(key)) for key in keys if key in task} | {
            "runtime": isinstance(task.get("runtime_binding"), dict),
            "prompt_configuration": self._configuration_metadata(task.get("applied_prompt_config"))}

    def _public_probe(self, probe):
        keys = ("probe_id", "target", "status", "decision", "issue", "evidence", "director_question",
                "source_coverage", "usage", "delivery", "error", "handled", "model_attempt_id",
                "model_call_event_id", "created_at")
        return {key: deepcopy(probe.get(key)) for key in keys if key in probe}

    # ── state and pending phases ──
    def _pending(self, s, proj):
        suspended = self._suspended_before_current(s, proj)
        if suspended is not None:
            status = (suspended.get("task") or {}).get("status") or "requested"
            return {"kind": "actor_request", "timing": "before_current",
                    "phase": "continuation_pending" if status in SUCCESS_TASK else "current_beat_blocked",
                    "blocking": True,
                    "task_id": (suspended.get("task") or {}).get("task_id"),
                    "request_id": (suspended.get("request") or {}).get("request_id"),
                    "status": status,
                    "beat_id": suspended["request"].get("beat_id"),
                    "error": deepcopy((suspended.get("task") or {}).get("error"))}
        with self._lock:
            cur = self.probe_current
            if cur is not None and not cur.get("settled"):
                return {"kind": "probe", "probe_id": cur.get("probe_id"), "phase": "probe_running",
                        "blocking": bool(cur.get("input_saved")), "input_saved": bool(cur.get("input_saved")),
                        "status": "running", "beat_id": (cur.get("target") or {}).get("beat_id")}
            task = self.task_current
        for pid in reversed(proj.probe_order):
            row = proj.probes[pid]
            if (row.get("input_saved") and row.get("status") in
                    ("failed", "outcome_unknown", "invalid_output", "cancelled", "unconfigured",
                     "interrupted", "stale", "save_pending")
                    and (row.get("handled") or {}).get("kind") not in ("skipped", "saved_request")):
                return {"kind": "probe", "probe_id": pid, "phase": "awaiting_user",
                        "blocking": True, "input_saved": True, "status": row.get("status"),
                        "beat_id": (row.get("target") or {}).get("beat_id"),
                        "error": deepcopy(row.get("error"))}
        if task is not None and not task.get("settled"):
            return {"kind": "director", "task_id": task.get("task_id"), "phase": "director_running",
                    "blocking": True, "timing": task.get("timing"),
                    "status": "running", "beat_id": task.get("beat_id")}
        runtime_tasks = [task for task in proj.tasks.values() if isinstance(task.get("runtime_binding"), dict)]
        if runtime_tasks:
            latest = max(runtime_tasks, key=lambda row: int(row.get("opened_seq") or 0))
            binding = latest.get("runtime_binding") or {}
            narrated = any(e.get("type") == "narration.rendered"
                           and (e.get("payload") or {}).get("runtime_round") == binding
                           for e in s.effective_view())
            if not narrated and latest.get("status") in BLOCKED_TASK:
                return {"kind": "director", "task_id": latest.get("task_id"), "phase": "awaiting_user",
                        "blocking": True, "timing": latest.get("timing"), "status": latest.get("status"),
                        "beat_id": latest.get("beat_id"), "runtime_round": deepcopy(binding),
                        "error": deepcopy(latest.get("error"))}
            if not narrated and (latest.get("status") in SUCCESS_TASK
                                 or latest.get("status") == "continued_without_direction"):
                return {"kind": "director", "task_id": latest.get("task_id"),
                        "phase": "continuation_pending", "blocking": True,
                        "timing": latest.get("timing"), "status": latest.get("status"),
                        "beat_id": latest.get("beat_id"), "runtime_round": deepcopy(binding)}
        open_requests = self._open_requests(proj)
        after = [row for row in open_requests if row.get("timing") == "after_beat"]
        if after:
            return {"kind": "actor_request", "timing": "after_beat", "phase": "waiting_next_input",
                    "blocking": False, "request_id": after[-1].get("request_id"),
                    "status": "waiting_input", "beat_id": after[-1].get("beat_id"),
                    "issue": after[-1].get("issue")}
        before = [row for row in open_requests if row.get("timing") == "before_current"]
        if before:
            return {"kind": "actor_request", "timing": "before_current",
                    "phase": "current_beat_blocked", "blocking": True,
                    "request_id": before[-1].get("request_id"), "status": "requested",
                    "beat_id": before[-1].get("beat_id"), "issue": before[-1].get("issue")}
        players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
        latest_input = players[-1].get("event_id") if players else None
        blocked = [task for task in proj.tasks.values()
                   if task.get("status") in BLOCKED_TASK and latest_input is not None
                   and (task.get('user_target') or {}).get('phase') != 'published'
                   and task.get("trigger_event_id") == latest_input]
        if blocked:
            task = max(blocked, key=lambda row: int(row.get("opened_seq") or 0))
            later = [row for row in proj.tasks.values()
                     if row.get("trigger_event_id") == task.get("trigger_event_id")
                     and int(row.get("opened_seq") or 0) > int(task.get("opened_seq") or 0)
                     and row.get("status") in SUCCESS_TASK | {"continued_without_direction"}]
            if not later:
                return {"kind": "director", "task_id": task.get("task_id"), "phase": "awaiting_user",
                        "blocking": True, "timing": task.get("timing"), "status": task.get("status"),
                        "beat_id": task.get("beat_id"), "error": deepcopy(task.get("error"))}
        return None

    def extend_state(self, s, v1proj):
        proj = self.project(s)
        role = self.probe_role()
        probe_ready, probe_issue = self.probe_ready()
        tasks = []
        retry_context = None
        for tid in proj.task_order[-50:]:
            row = proj.tasks[tid]
            public = self._public_task(row)
            if row.get('user_target'):
                public.update(self._user_task_view(s, row, proj))
            elif row.get('status') in BLOCKED_TASK:
                if retry_context is None:
                    prep, _ = self._prep(s)
                    retry_context = (prep, {event.get('event_id') for event in s.effective_view()})
                public['retry_blocked'] = self._automatic_retry_block(s, row, context=retry_context)
            tasks.append(public)
        feedback = [{**deepcopy(row), 'consumed_by_task_id': proj.feedback_consumed.get(row.get('feedback_id')),
                     'delivery_state': ('consumed' if row.get('feedback_id') in proj.feedback_consumed else
                                        'pending_once' if row.get('delivery') == 'once' else 'explicit_link_required')}
                    for row in proj.feedback[-30:]]
        return {
            "protocol": {"director": CONTRACT, "narrator": NARRATOR_CONTRACT, "probe": PROBE_CONTRACT,
                         "actor_presentation": narrative_style.PRESENTATION_SCHEMA,
                         "legacy_director": "director/1", "legacy_narrator": "narrator/1"},
            "probe": {"enabled": self.probe_enabled(),
                      "stored_enabled": bool(((((self.host.host_config or {}).get("director") or {}).get("probe") or {}).get("enabled"))),
                      "configured": probe_ready, "detail": probe_issue,
                      "model_role": role,
                      "recommendation": role.get("recommendation"),
                      "requires_mode": "on", "independent_of_view": True},
            "v2_notes": {"notes_revision": proj.notes_revision, "entries": deepcopy(proj.notes.get("entries") or []),
                         "effective": effective_notes(proj.notes), "history": deepcopy(proj.notes.get("history") or [])[-40:]},
            "v2_guidance": {**(deepcopy(proj.guidance) or {}),
                            "invalidated_reason": self._guidance_invalid_reason(s, proj)} if isinstance(proj.guidance, dict) else None,
            "v2_guidance_revision": proj.guidance_revision,
            "v2_guidance_history": deepcopy(proj.guidance_history[-30:]),
            "v2_tasks": tasks,
            "v2_requests": [deepcopy(proj.requests[rid]) for rid in proj.request_order[-50:]],
            "v2_current": ({"task_id": self.task_current.get("task_id"), "generation": self.task_current.get("generation"),
                            "status": "running"} if self.task_current is not None else None),
            "v2_pending": self._pending(s, proj),
            "probe_tasks": [self._public_probe(proj.probes[pid]) for pid in proj.probe_order[-30:]],
            "feedback": feedback,
            "answered_questions": self.answered_questions(s, proj),
            "model_purposes": {"director": self._role(PURPOSE_MAIN), "director_light": self._role(PURPOSE_LIGHT),
                               "director_probe": role},
        }

    # ── recovery ──
    @staticmethod
    def _committed_read_attempt(s, task_id, item):
        """Read-result commits settle their model round without a final task receipt."""
        events = s.effective_view()
        reads = [event for event in events if event.get("type") == "director.read_result"
                 and (event.get("payload") or {}).get("task_id") == task_id]
        if any((event.get("payload") or {}).get("model_attempt_id") == item.get("attempt_id")
               for event in reads):
            return True
        # Legacy read events have no attempt ID. Their audit and read result
        # were committed in the same Host transaction and share request_id.
        audit_ids = set(item.get("audit_event_ids") or []) | {
            audit.get("event_id") for audit in item.get("audits") or [] if audit.get("event_id")}
        committed_requests = {event.get("request_id") for event in events
                              if event.get("type") == "model.call_recorded"
                              and event.get("event_id") in audit_ids and event.get("request_id")}
        return any(event.get("request_id") in committed_requests for event in reads)

    def recover_interrupted(self, s):
        """Cold open exposes unknown work only; it never resumes a model or actor."""
        state = self.project(s)
        for row in self.host.model_attempt_entries(s, owner="director"):
            key = row["binding"]["operation_key"]
            if not (key.startswith("upstream:") or key.startswith("probe:") or key.startswith("upstream-main:")):
                continue
            parts = key.split(":")
            item = row["attempts"][-1]
            if key.startswith("probe:"):
                probe_id = parts[1] if len(parts) > 1 else None
                probe = state.probes.get(probe_id) or {}
                if any(r.get("model_attempt_id") == item["attempt_id"] for r in [probe]):
                    continue
                if any(e.get("payload", {}).get("probe_id") == probe_id
                       and e.get("payload", {}).get("model_attempt_id") == item["attempt_id"]
                       for e in s.effective_view() if e.get("type") == "director.probe_recorded"):
                    continue
                delivery = delivery_of(item.get("result") or {"status": "failed"})
                unknown = item["phase"] == "claimed" or delivery["state"] == "outcome_unknown"
                target = self._recover_probe_target(s, probe, item)
                attempt = (item.get("audit_base") or {}).get("probe_attempt")
                if not isinstance(attempt, int):
                    attempt = int(parts[3]) if len(parts) > 3 and parts[2] == "g" and parts[3].isdigit() else int(probe.get("attempt") or 1)
                self._record_probe(s, {"probe_id": probe_id, "target": target, "attempt": attempt,
                    "status": "outcome_unknown" if unknown else "interrupted", "decision": None,
                    "error": {"code": "DIRECTOR_PROBE_OUTCOME_UNKNOWN" if unknown else "DIRECTOR_PROBE_INTERRUPTED",
                              "detail": "重开只恢复原探针记录；请查询原任务，明确重试或跳过。"},
                    "model_attempt_id": item["attempt_id"], "recovery_of_attempt_id": item["attempt_id"],
                    "handled": {"kind": "none"}}, [])
                state = self.project(s)
                continue
            task_id = parts[1] if len(parts) > 1 else None
            task = state.tasks.get(task_id) or {}
            if any(r.get("model_attempt_id") == item["attempt_id"] for r in task.get("records") or []):
                continue
            if self._committed_read_attempt(s, task_id, item):
                continue
            delivery = delivery_of(item.get("result") or {"status": "failed"})
            unknown = item["phase"] == "claimed" or delivery["state"] == "outcome_unknown"
            self._record_task(s, {"task_id": task_id, "generation": task.get("generation") or 1,
                                  "beat_id": task.get("beat_id"), "trigger_event_id": task.get("trigger_event_id"),
                                  "request_id": f"director-v2-recovery:{task_id}"},
                {"status": "outcome_unknown" if unknown else "interrupted", "kind": None,
                 "reply": None, "notes_applied": [], "guidance_action": "keep", "guidance": None,
                 "followup_conditions": [], "unresolved": [], "handoff": None, "read_request": None,
                 "error": {"code": "DIRECTOR_MODEL_OUTCOME_UNKNOWN" if unknown else "DIRECTOR_TASK_INTERRUPTED",
                           "detail": "重开只恢复原任务记录；请查询原任务，明确重试或无指导继续。"},
                 "model_attempt_id": item["attempt_id"], "recovery_of_attempt_id": item["attempt_id"],
                 "actor_continuation": "await_explicit", "retry_automatically": False})
            state = self.project(s)
        for task in list(state.tasks.values()):
            if task.get("status") != "queued":
                continue
            with self._lock:
                live = (self.task_current or {}).get("task_id") == task["task_id"] and not (self.task_current or {}).get("settled")
            if live:
                continue
            self._record_task(s, task, {"status": "interrupted", "kind": None, "reply": None,
                "notes_applied": [], "guidance_action": "keep", "guidance": None,
                "followup_conditions": [], "unresolved": [], "handoff": None, "read_request": None,
                "error": {"code": "DIRECTOR_TASK_INTERRUPTED",
                          "detail": "重开发现任务尚未登记模型尝试；未自动补发，请查询后明确重试或无指导继续。"},
                "recovery_of_queued_task": True, "actor_continuation": "await_explicit",
                "retry_automatically": False})
            state = self.project(s)
        # A crash can land after the legal suspension event but before the task
        # was opened. Expose an interrupted task so query/retry/continue exists.
        proj = self.project(s)
        players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
        latest = players[-1] if players else None
        if latest is not None:
            consumed = proj.consumed_request_ids()
            for rid in proj.request_order:
                request = proj.requests[rid]
                if (request.get("timing") != "before_current" or rid in consumed
                        or request.get("trigger_event_id") != latest.get("event_id")
                        or request.get("closed_by")):
                    continue
                if any(e.get("type") == "narration.rendered" and e.get("beat_id") == latest.get("beat_id")
                       for e in s.effective_view()):
                    continue
                task_id = s.next_id("dt")
                prep, _ = self._prep(s)
                applied = self._applied_config(s)
                payload = {"schema": "director-task/2", "task_id": task_id, "generation": 1,
                           "request_ids": [rid], "questions": [request.get("question")],
                           "timing": "before_current", "reasons": ["interrupted"],
                           "requested_by": request.get("requested_by") or "actor",
                           "trigger_event_id": latest.get("event_id"), "beat_id": latest.get("beat_id"),
                           "new_input_event_id": latest.get("event_id"), "scene_id": _scene_id(s),
                           "baseline": {"prep_id": (prep or {}).get("prep_id"),
                                        "prep_version": (prep or {}).get("prep_version"),
                                        "notes_revision": int(proj.notes_revision),
                                        "guidance_revision": int(proj.guidance_revision),
                                        "source_refs": list(request.get("change_refs") or [])},
                           "guidance_id": (proj.guidance or {}).get("guidance_id"),
                           "invalidation_reason": None, "handoff": None, "purpose": PURPOSE_LIGHT,
                           "status": "interrupted", "opened_seq": s.last_seq() + 1,
                           "actor_continuation": "await_explicit",
                           "style_catalog": self._task_catalog(s, applied),
                           "applied_prompt_config": applied}
                payload["material_scope_baseline"] = deepcopy(payload["baseline"])
                self.host._commit(s, [ev.draft("director.task_opened", payload, source="author",
                                               causation_id=latest.get("event_id"))],
                                  request_id=f"director-v2-orphan:{task_id}", state_changed=False,
                                  beat_id=latest.get("beat_id"), snapshot=False)
                proj = self.project(s)

    def cancel_all(self, wait_s=5.0):
        with self.host.lock:
            with self._lock:
                for cur in (self.task_current, self.probe_current):
                    if cur is not None and not cur.get("settled"):
                        cur["token"].cancel()
        self.wait_idle(wait_s)

    def discard_for_event(self, s, target_event_id):
        """Regenerate: in-flight probe/request for the old prose no longer applies."""
        with self._lock:
            cur = self.probe_current
            if cur is not None and (cur.get("target") or {}).get("event_id") == target_event_id:
                cur["token"].cancel()
        with self.host.lock:
            if self.host.session is not s:
                return []
            drafts = []
            proj = self.project(s)
            for event in s.effective_view():
                payload = event.get("payload") or {}
                if event.get("type") == "director.request_saved" and payload.get("source_event_id") == target_event_id:
                    drafts.append(ev.draft("record.voided", {"target_ids": [event["event_id"]],
                        "reason": "regenerate_text", "cascade": []}, source="author"))
            for task in proj.tasks.values():
                requests = [proj.requests.get(rid) or {} for rid in task.get("request_ids") or []]
                if not any(row.get("source_event_id") == target_event_id for row in requests):
                    continue
                if task.get("status") in ("queued", "running"):
                    with self._lock:
                        if (self.task_current or {}).get("task_id") == task.get("task_id"):
                            self.task_current["token"].cancel()
                    drafts.append(ev.draft("director.task_recorded", {
                        "schema": "director-task/2", "task_id": task["task_id"],
                        "generation": task.get("generation") or 1, "status": "stale",
                        "kind": None, "reply": None, "notes_applied": [],
                        "guidance_action": "keep", "guidance": None,
                        "followup_conditions": [], "unresolved": [], "handoff": None,
                        "read_request": None,
                        "error": {"code": "DIRECTOR_BASELINE_STALE",
                                  "detail": "对应正文已被重新生成；旧请求的未消费结果不作用于新正文。"},
                        "actor_continuation": "await_explicit", "retry_automatically": False},
                        source="author", causation_id=target_event_id))
            return self.host._commit(s, drafts, request_id=f"director-v2-discard:{target_event_id}",
                                     state_changed=False, snapshot=False) if drafts else []
