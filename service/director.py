"""T-059 D1/D2: event-sourced module direction and one-shot pre-beat review.

The Host remains the only writer. A review freezes its material and context under
Host.lock, calls director_light without that lock, then commits audit + notes +
direction + receipt in one Host transaction. Opening and GET never call a model.
"""
from copy import deepcopy
import hashlib
import json
import os
import threading
import time
import traceback

from . import events as ev, narrative_style
from .director_contract import (CONTRACT, MODES, TRIGGERS, OUTPUT_SCHEMA,
                                ContractError, actor_direction, parse_output)
from .model_layer import (CancelToken, ModelRequest, ModelResult, adapter_from_config, prepare_request,
                          delivery_info, delivery_of)
from .model_roles import resolve_role
from .scene_opening import ACTOR_TRIGGERS, REQUEST as OPENING_REQUEST

HERE = os.path.dirname(os.path.abspath(__file__))
FIXTURES = os.path.join(HERE, "fixtures", "director")
EXCLUDE_FROM_CONTEXT = ("model.call_recorded", "memory.page_written")
TERMINAL_BLOCKING = {"failed", "invalid_output", "cancelled", "interrupted", "outcome_unknown",
                     "stale", "defer", "escalate", "save_pending"}
SUCCESS = {"noop", "guide", "shadow", "continued_without_direction"}
PURPOSE = "director_light"


def context_signature(s):
    """Match narrator retrieval: audits and ordinary derived pages are not facts."""
    return tuple(e.get("event_id") for e in s.view() if e.get("type") not in EXCLUDE_FROM_CONTEXT)


def _sha(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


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


class DirectorService:
    def __init__(self, host, adapter=None, *, fixtures_dir=None, run_in_thread=True):
        self.host = host
        self.adapter = adapter
        self.fixtures_dir = fixtures_dir or FIXTURES
        self.run_in_thread = run_in_thread
        self.log = host.log
        self._lock = threading.RLock()
        self._idle = threading.Condition(self._lock)
        self.current = None
        self.last_result = None
        self._cfg_adapter = None
        self._cfg_sig = None
        self.adapter_info = None
        self._preps = {}
        host.director = self

    # ── Read-only fixtures and effective event projection ──
    def prep_for(self, module_id):
        if module_id != "stormwreck":
            return None
        if module_id not in self._preps:
            try:
                with open(os.path.join(self.fixtures_dir, "stormwreck-prep-v1.json"), encoding="utf-8") as f:
                    prep = json.load(f)
                with open(os.path.join(self.fixtures_dir, "stormwreck-session-notes-v1.json"), encoding="utf-8") as f:
                    notes = json.load(f)
                if (prep.get("schema") != "module-prep/1" or prep.get("module_id") != module_id
                        or notes.get("schema") != "session-direction-notes/1"
                        or notes.get("prep_id") != prep.get("prep_id")
                        or notes.get("prep_version") != prep.get("prep_version")):
                    raise ValueError("director fixture identity mismatch")
                self._preps[module_id] = (prep, notes)
            except (OSError, ValueError, TypeError, KeyError) as exc:
                raise _error("DIRECTOR_PREP_UNAVAILABLE", f"手写导演底稿暂时读不出：{exc}", 503) from exc
        prep, notes = self._preps[module_id]
        return deepcopy(prep), deepcopy(notes)

    def project(self, s):
        """Project only this branch's effective lineage; sibling state never leaks."""
        loaded = self.prep_for(_module_id(s))
        prep, initial = loaded if loaded is not None else (None, None)
        notes = None
        if initial is not None:
            notes = deepcopy(initial)
            notes.update(game_id=s.game_id, branch_id=s.branch_id,
                         origin_branch_id=None, inherited=False)
        state = {"prep": prep, "notes": notes, "notes_revision": 0,
                 "direction_revision": 0, "current_direction": None,
                 "direction_history": [], "reviews": {}, "review_order": [],
                 "suppressed_beats": set()}
        for event in s.effective_view():
            kind, payload = event.get("type"), event.get("payload") or {}
            if kind == "director.review_requested":
                rid = payload.get("review_request_id")
                if not isinstance(rid, str):
                    continue
                row = state["reviews"].get(rid)
                if row is None:
                    row = {"review_request_id": rid, "records": []}
                    state["reviews"][rid] = row
                    state["review_order"].append(rid)
                preserved = {"records": row["records"],
                             "_request_event_id": row.get("_request_event_id") or event.get("event_id")}
                row.update(deepcopy(payload), **preserved)
                row["request_branch_id"] = event.get("branch_id")
            elif kind == "director.review_recorded":
                rid = payload.get("review_request_id")
                if not isinstance(rid, str):
                    continue
                row = state["reviews"].setdefault(rid, {"review_request_id": rid, "records": []})
                if rid not in state["review_order"]:
                    state["review_order"].append(rid)
                row["records"].append(deepcopy(payload))
                for key, value in payload.items():
                    if key != "review_request_id":
                        row[key] = deepcopy(value)
                row["receipt_event_id"] = event.get("event_id")
                if payload.get("actor_continuation") == "continue_without_direction":
                    state["suppressed_beats"].add(payload.get("beat_id") or event.get("beat_id"))
                if (payload.get("status") in ("noop", "guide") and notes is not None
                        and isinstance(payload.get("baseline"), dict)):
                    base = payload["baseline"]
                    notes["checked_through"] = {"at_seq": (payload.get("identity") or {}).get("at_seq"),
                                                "engine_revision": (payload.get("identity") or {}).get("engine_revision")}
            elif kind == "director.notes_revised" and notes is not None:
                revised = payload.get("notes")
                if isinstance(revised, dict):
                    origin = event.get("branch_id")
                    notes = deepcopy(revised)
                    notes.update(game_id=s.game_id, branch_id=s.branch_id,
                                 origin_branch_id=origin, inherited=origin != s.branch_id)
                    state["notes_revision"] = max(state["notes_revision"], int(notes.get("notes_revision") or 0))
            elif kind == "director.direction_changed":
                direction = payload.get("direction")
                if not isinstance(direction, dict):
                    continue
                previous = payload.get("superseded_direction")
                if isinstance(previous, dict):
                    old = deepcopy(previous)
                    old["status"] = "superseded"
                    state["direction_history"].append(old)
                current = deepcopy(direction)
                current["effective_branch_id"] = s.branch_id
                current["inherited"] = event.get("branch_id") != s.branch_id
                state["current_direction"] = current
                state["direction_revision"] = max(state["direction_revision"],
                                                   int(payload.get("direction_stream_revision") or 0),
                                                   int(current.get("direction_revision") or 0))
                state["direction_history"].append(deepcopy(current))
        state["notes"] = notes
        if notes is not None:
            state["notes_revision"] = max(state["notes_revision"], int(notes.get("notes_revision") or 0))
        return state

    @staticmethod
    def _review(state, rid):
        return (state.get("reviews") or {}).get(rid)

    @staticmethod
    def _event_ref(event):
        return "event:" + str(event.get("event_id"))

    def _invalid_reason(self, s, state):
        direction = state.get("current_direction")
        if not direction or direction.get("status") != "active":
            return None
        prep = state.get("prep") or {}
        basis = direction.get("basis") or {}
        if basis.get("prep_version") != prep.get("prep_version"):
            return "prep_mismatch"
        scope = direction.get("scope") or {}
        if scope.get("kind") == "beat" and scope.get("beat_id") != s.meta.get("current_beat"):
            return "beat_end"
        if scope.get("kind") == "scene" and scope.get("scene_id") != _scene_id(s):
            return "scene_exit"
        effective = {e.get("event_id") for e in s.effective_view()}
        for ref in basis.get("source_refs") or []:
            if str(ref).startswith("event:") and ref[6:] not in effective:
                return "source_voided"
        return None

    def valid_direction(self, s, state=None):
        state = state or self.project(s)
        if self._invalid_reason(s, state) is not None:
            return None
        direction = state.get("current_direction")
        return deepcopy(direction) if direction and direction.get("status") == "active" else None

    def for_actor(self, s, beat_id):
        """PacketBuilder's only Director dependency; absent Director means null."""
        if self.mode() != "pre_beat" or beat_id in self.project(s)["suppressed_beats"]:
            return None
        return actor_direction(self.valid_direction(s))

    # ── Mode and read models ──
    def mode(self):
        value = (self.host.host_config or {}).get("director") or {}
        return value.get("mode") if value.get("mode") in MODES else "off"

    def describe(self):
        return {purpose: resolve_role(self.host.host_config or {}, purpose)
                for purpose in ("director", PURPOSE, "director_probe")}

    def on_config_changed(self, previous, current):
        old = ((previous or {}).get("director") or {}).get("mode", "off")
        new = ((current or {}).get("director") or {}).get("mode", "off")
        if old == new:
            return
        with self._lock:
            cur = self.current
            if cur is not None and new != "pre_beat":
                cur["token"].cancel()
        if new == "off" and self.host.session is not None:
            s = self.host.session
            state = self.project(s)
            if self._invalid_reason(s, state) is None and state.get("current_direction", {}) is not None \
                    and (state.get("current_direction") or {}).get("status") == "active":
                self._expire(s, state, "manual_disable")

    def set_mode(self, body):
        mode = (body or {}).get("mode")
        if mode not in MODES:
            raise _error("VALIDATION", "导演模式必须是 off / shadow / pre_beat / on", 422)
        with self.host.lock:
            self.host._require_game()
            config = deepcopy(self.host.host_config or {})
            previous = deepcopy(config.get("director") or {})
            config["director"] = {**previous, "mode": mode}
            self.host.set_config(config)
        return self.state()

    def disable(self, body=None):
        """Explicit local disable only; never retries or continues a model/actor."""
        return self.set_mode({"mode": "off"})

    def _public_review(self, row):
        if row is None:
            return None
        return deepcopy(row)

    def state(self):
        with self.host.lock:
            s = self.host._require_game()
            projected = self.project(s)
            with self._lock:
                current = deepcopy({k: v for k, v in (self.current or {}).items()
                                    if k in ("review_request_id", "generation", "started_at")}) or None
            reviews = [self._public_review(projected["reviews"][rid])
                       for rid in projected["review_order"][-100:]]
            extra = {}
            upstream = getattr(self.host, "director_v2", None)
            if upstream is not None:
                try:
                    extra = upstream.extend_state(s, projected)
                except Exception as exc:                 # view must stay readable
                    self.log.warning("director v2 state projection failed: %s", exc)
                    extra = {"v2_error": {"code": getattr(exc, "code", "DIRECTOR_V2_STATE"),
                                          "detail": str(exc)}}
            return {"ok": True, "game_id": s.game_id, "branch_id": s.branch_id,
                    "mode": self.mode(), "busy": self.busy(), "current_review": current,
                    "prep": deepcopy(projected["prep"]), "notes": deepcopy(projected["notes"]),
                    "notes_revision": projected["notes_revision"],
                    "direction_revision": projected["direction_revision"],
                    "current_direction": deepcopy(projected["current_direction"]),
                    "direction_history": deepcopy(projected["direction_history"][-30:]),
                    "reviews": reviews, "model_purposes": self.describe(),
                    "expression": narrative_style.latest_expression(s.effective_view()),
                    "capabilities": {"pre_beat_light": True, "post_beat_review": upstream is not None,
                                     "ooc_discussion": upstream is not None, "automatic_escalation": False,
                                     "automatic_prep": False, "sidequest_generation": False,
                                     "actor_request": upstream is not None, "probe": upstream is not None},
                    **extra}

    def review(self, review_request_id):
        with self.host.lock:
            s = self.host._require_game()
            row = self._review(self.project(s), review_request_id)
            if row is None:
                raise _error("DIRECTOR_REVIEW_NOT_FOUND", "没有找到这次导演审核。", 404)
            generation = int(row.get("generation") or 1)
            attempts = self.host.model_attempt_status(s, owner="director",
                operation_key=f"review:{review_request_id}:g:{generation}")
            return {"ok": True, "review": self._public_review(row), "model_attempts": attempts,
                    "retry_automatically": False}

    def request_review(self, body):
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            state = self.project(s)
            for row in state["reviews"].values():
                if row.get("client_request_id") == request_id:
                    return {"ok": True, "recorded": True, "review": self._public_review(row)}
            rid = s.next_id("dr")
            payload = {"schema": "director-review/1", "review_request_id": rid,
                       "client_request_id": request_id, "request_kind": "next_beat",
                       "requested_by": "ada", "reasons": ["explicit_review"],
                       "status": "armed", "execution_mode": self.mode()}
            envs = self.host._commit(s, [ev.draft("director.review_requested", payload, source="author")],
                request_id=request_id, state_changed=False, snapshot=False)
            row = self._review(self.project(s), rid)
            row["_request_event_id"] = envs[0]["event_id"]
            return {"ok": True, "recorded": False, "review": self._public_review(row)}

    # ── Trigger selection and immutable pre-beat packet ──
    def _prep_point(self, s, state):
        prep = state.get("prep") or {}
        points = (prep.get("review_policy") or {}).get("points") or []
        location = _location_id(s)
        scene_id = _scene_id(s)
        mode = self.mode()
        act = (s.state.get("campaign") or {}).get("act")
        node = ((prep.get("review_policy") or {}).get("act_nodes") or {}).get(act)
        # The fixture may use the pack's act-node spelling without duplicating the map.
        if _module_id(s) == "stormwreck":
            node = {"幕1 · 溺亡水手滩": "main.act1.drowned_sailors",
                    "幕2 · 巨龙憩所": "main.act2.dragons_rest"}.get(act, node)
        for point in points:
            if point.get("location_id") not in (None, location):
                continue
            if point.get("node_id") not in (None, node):
                continue
            matches = [row for row in state["reviews"].values()
                       if row.get("execution_mode") == mode
                       and row.get("review_point_id") == point.get("review_point_id")
                       and row.get("scene_id") == scene_id
                       and (row.get("baseline") or {}).get("prep_version") == prep.get("prep_version")]
            current_point = {**point, "scene_id": scene_id}
            if not matches:
                return current_point
            # Shadow never consumes a future pre_beat point. Failed/stale originals
            # remain queryable and are never paid-retried by an ordinary input.
            if not any(row.get("status") in SUCCESS for row in matches):
                return {"existing": matches[-1], **current_point}
        return None

    def _relevant_prep(self, s, state):
        prep = state.get("prep") or {}
        location = _location_id(s)
        rows = []
        for section in ("causal_view", "entry_points"):
            for row in prep.get(section) or []:
                if row.get("location_id") in (None, location):
                    rows.append({"kind": section, **deepcopy(row)})
        return rows[:24]

    def _build_packet(self, s, state, trigger, reasons, rid, point=None, ooc=None, at_seq=None):
        prep = state["prep"]
        if prep is None:
            raise _error("DIRECTOR_PREP_UNAVAILABLE", "这个模组还没有已挂载的手写导演底稿。", 422)
        view = s.effective_view()
        effective_ids = {e.get("event_id") for e in view}
        checked = int(((state.get("notes") or {}).get("checked_through") or {}).get("at_seq") or 0)
        excluded = ("model.call_recorded", "director.review_requested", "director.review_recorded",
                    "director.notes_revised", "director.direction_changed")
        delta = [e for e in view if int(e.get("seq") or 0) > checked and e.get("type") not in excluded][-24:]
        players = [e for e in view if e.get("type") == "player.action"][-4:]
        prose = [e for e in view if e.get("type") == "narration.rendered"][-3:]
        relevant_notes = deepcopy((state.get("notes") or {}).get("judgment_entries") or [])[-24:]
        uncertainties = deepcopy((state.get("notes") or {}).get("uncertainties") or [])[-12:]
        if uncertainties:
            relevant_notes.append({"kind": "uncertainties", "entries": uncertainties,
                                   "evidence_refs": (state.get("notes") or {}).get("evidence_refs") or []})
        direction = deepcopy(state.get("current_direction"))
        refs = set(prep.get("source_refs") or [])
        for row in self._relevant_prep(s, state):
            refs.update(row.get("source_refs") or [])
        for row in relevant_notes:
            refs.update(row.get("evidence_refs") or [])
            for entry in row.get("entries") or []:
                if isinstance(entry, dict):
                    refs.update(entry.get("evidence_refs") or [])
        # 只有仍有效的指导才能把自己的来源带进新基线。已撤下/过期的旧指导只作为
        # 上下文出现，不能让被作废的来源重新进入 allowed refs 或冻结基线。
        if direction and direction.get("status") == "active":
            refs.update((direction.get("basis") or {}).get("source_refs") or [])
        for event in delta + players + prose:
            refs.add(self._event_ref(event))
        if ooc and ooc.get("source_ref"):
            refs.add(ooc["source_ref"])
        # 冻结基线只能是“此刻仍有效”的来源；已作废事件不得进入新审核，
        # 否则新审核会在模型调用前就与本拍自己的基线自相矛盾。
        refs = {ref for ref in refs
                if not (isinstance(ref, str) and ref.startswith("event:"))
                or ref[6:] in effective_ids}
        task = {"mode": "light_review", "reasons": list(reasons), "requested_by": "host",
                "review_request_id": rid, "beat_id": trigger.get("beat_id"),
                "scene_id": _scene_id(s)}
        packet = {"director_contract": CONTRACT, "task": task,
            "identity": {"game_id": s.game_id, "branch_id": s.branch_id, "module_id": _module_id(s),
                         "at_seq": s.last_seq() if at_seq is None else int(at_seq),
                         "engine_revision": s.revision},
            "baseline": {"prep_id": prep["prep_id"], "prep_version": prep["prep_version"],
                         "notes_revision": state["notes_revision"],
                         "direction_revision": state["direction_revision"],
                         "source_refs": sorted(refs)},
            "working_view": {"relevant_prep": self._relevant_prep(s, state),
                "relevant_notes": relevant_notes, "current_direction": direction,
                "effective_delta": [{"event_ref": self._event_ref(e), "seq": e.get("seq"),
                                     "type": e.get("type"), "payload": deepcopy(e.get("payload") or {})}
                                    for e in delta],
                "recent_player_inputs": [{"event_ref": self._event_ref(e), "seq": e.get("seq"),
                                          "beat_id": e.get("beat_id"), **deepcopy(e.get("payload") or {})}
                                         for e in players],
                "recent_prose": [{"event_ref": self._event_ref(e), "seq": e.get("seq"),
                                  "beat_id": e.get("beat_id"),
                                  "prose": (e.get("payload") or {}).get("prose") or ""} for e in prose]},
            "ooc_request": deepcopy(ooc), "read_port": ["event", "module_source", "memory_page"]}
        if trigger.get('type') == OPENING_REQUEST:
            packet['system_opening'] = deepcopy(trigger.get('payload') or {})
        return packet

    def _expire(self, s, state, reason):
        old = deepcopy(state["current_direction"])
        stream_revision = state["direction_revision"] + 1
        expired = deepcopy(old)
        expired["status"] = "expired"
        expired["invalidated_reason"] = reason
        payload = {"direction": expired, "direction_stream_revision": stream_revision,
                   "reason": reason, "previous_direction_id": old.get("direction_id"),
                   "previous_direction_revision": old.get("direction_revision")}
        self.host._commit(s, [ev.draft("director.direction_changed", payload, source="author")],
            request_id=f"director-expire:{old.get('direction_id')}:{stream_revision}:{reason}",
            state_changed=False, snapshot=False)
        return old

    def _dedup_invalidation(self, state, invalidated):
        """同一指导版本＋同一失效原因在同一执行模式下只生成一个审核任务。"""
        mode = self.mode()
        needle = {"kind": "direction_invalidated", "direction_id": invalidated.get("direction_id"),
                  "direction_revision": invalidated.get("direction_revision"),
                  "reason": invalidated.get("invalidated_reason")}
        for row in state["reviews"].values():
            if row.get("execution_mode") == mode and row.get("invalidation") == needle:
                return row
        return None

    def _existing_plan(self, s, state, row, trigger=None):
        status = row.get("status")
        rid = row["review_request_id"]
        if status in SUCCESS:
            return {"action": "proceed", "status": status, "review_request_id": rid,
                    "actor_continuation": row.get("actor_continuation")}
        # 已 stale 的“原触发”必须终局阻断，即使当前另有有效指导；
        # 后续新拍通过普通旁路沿用有效指导，不受这一条影响。
        same_trigger = trigger is not None and row.get("trigger_event_id") == trigger.get("event_id")
        if same_trigger and status == "stale":
            return {"action": "blocked", "status": status, "review_request_id": rid,
                    "error": deepcopy(row.get("error")), "actor_continuation": "await_explicit"}
        old = self.valid_direction(s, state)
        if old is not None and status in TERMINAL_BLOCKING:
            return {"action": "proceed", "status": status, "review_request_id": rid,
                    "actor_continuation": "proceed_with_existing",
                    "direction_id": old["direction_id"], "direction_revision": old["direction_revision"]}
        return {"action": "blocked", "status": status or "queued", "review_request_id": rid,
                "error": deepcopy(row.get("error")), "actor_continuation": "await_explicit"}

    def prepare_input(self, s, trigger):
        """Called with Host.lock after player.action and before any narrator build."""
        # `on` belongs to director/2 (DirectorV2Service).  Old modes keep exactly
        # the v1 semantics; the two services never run the same input twice.
        if self.mode() in ("off", "on"):
            return {"action": "proceed", "status": self.mode(), "review_request_id": None}
        with self._lock:
            if self.current is not None and not self.current.get("settled"):
                return {"action": "wait", "status": "running",
                        "review_request_id": self.current["review_request_id"]}
        state = self.project(s)
        armed = next((row for row in state["reviews"].values()
                      if row.get("status") == "armed" and row.get("request_kind") == "next_beat"), None)
        reasons, covered, invalidated, point = (["explicit_review"] if armed is not None else []), [], None, None
        # 1) 当前指导的确定性失效：先撤下旧指导，再决定本拍是否复核。
        invalid = self._invalid_reason(s, state)
        if invalid:
            if self.mode() == "pre_beat":
                invalidated = self._expire(s, state, invalid)
                invalidated["invalidated_reason"] = invalid
                state = self.project(s)
            else:
                invalidated = deepcopy(state.get("current_direction"))
                invalidated["invalidated_reason"] = invalid
            duplicate = None if armed is not None else self._dedup_invalidation(state, invalidated)
            if duplicate is not None:
                covered.append(duplicate)
            else:
                reasons.append("direction_invalidated")
        # 2) 手写复核点只去重它自己；已有回执（无论成功与否）不得吞掉本拍新的失效原因。
        point_info = self._prep_point(s, state)
        if point_info:
            if point_info.get("existing"):
                covered.append(point_info["existing"])
            else:
                point = point_info
                reasons.append("prep_review_point")
        if not reasons:
            if not covered:
                return {"action": "proceed", "status": "idle", "review_request_id": None}
            # 所有触发原因都已有回执：本拍按普通旁路沿用（新拍），旧触发仍由 after_wait 阻断。
            return self._existing_plan(s, state, covered[0], trigger)
        rid = armed["review_request_id"] if armed else s.next_id("dr")
        ooc = None
        if armed:
            ooc = {"kind": "next_beat", "requested_by": "ada",
                   "source_ref": "event:" + str(armed.get("_request_event_id"))}
        invalidation = None
        if invalidated:
            invalidation = {"kind": "direction_invalidated",
                "direction_id": invalidated.get("direction_id"),
                "direction_revision": invalidated.get("direction_revision"),
                "reason": invalidated.get("invalidated_reason")}
        if self.mode() == "shadow":
            prep = state.get("prep") or {}
            baseline = {"prep_id": prep.get("prep_id"), "prep_version": prep.get("prep_version"),
                "notes_revision": state["notes_revision"], "direction_revision": state["direction_revision"],
                "source_refs": []}
            requested = {"schema": "director-review/1", "review_request_id": rid,
                "request_kind": "next_beat" if armed else "pre_beat", "requested_by": "ada" if armed else "host",
                "reasons": reasons, "status": "shadow", "execution_mode": "shadow",
                "generation": 0, "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
                "scene_id": _scene_id(s), "review_point_id": (point or {}).get("review_point_id"),
                "ooc_request": deepcopy(ooc), "invalidation": invalidation, "baseline": deepcopy(baseline)}
            receipt = {"schema": "director-review/1", "review_request_id": rid, "generation": 0,
                "status": "shadow", "decision": None, "would_call": True, "reasons": reasons,
                "execution_mode": "shadow", "trigger_event_id": trigger.get("event_id"),
                "beat_id": trigger.get("beat_id"), "scene_id": _scene_id(s),
                "review_point_id": (point or {}).get("review_point_id"), "invalidation": invalidation,
                "baseline": baseline, "output": None, "raw_output": None, "usage": None, "error": None,
                "actor_continuation": "proceed_without_direction"}
            self.host._commit(s, [ev.draft("director.review_requested", requested, source="author"),
                                  ev.draft("director.review_recorded", receipt, source="author")],
                request_id=f"director-shadow:{rid}", state_changed=False,
                beat_id=trigger.get("beat_id"), snapshot=False)
            return {"action": "proceed", "status": "shadow", "review_request_id": rid,
                    "actor_continuation": "proceed_without_direction"}
        try:
            return self._schedule(s, state, trigger, reasons, rid, point=point, ooc=ooc,
                                  armed=armed, invalidated=invalidated, generation=1)
        except Exception as exc:
            if getattr(exc, "code", None) != "DIRECTOR_PREP_UNAVAILABLE":
                raise
            return self._record_prep_failure(s, trigger, reasons, rid, point, ooc, armed, exc)

    def _record_prep_failure(self, s, trigger, reasons, rid, point, ooc, armed, exc):
        """Player input is already committed; expose a failed review instead of losing it."""
        error = {"code": "DIRECTOR_PREP_UNAVAILABLE", "detail": str(exc)}
        requested = {"schema": "director-review/1", "review_request_id": rid,
            "client_request_id": (armed or {}).get("client_request_id"),
            "request_kind": "next_beat" if armed else "pre_beat", "requested_by": "ada" if armed else "host",
            "reasons": list(reasons), "status": "failed", "execution_mode": "pre_beat", "generation": 1,
            "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
            "scene_id": _scene_id(s), "review_point_id": (point or {}).get("review_point_id"),
            "ooc_request": deepcopy(ooc)}
        receipt = {"schema": "director-review/1", "review_request_id": rid, "generation": 1,
            "status": "failed", "decision": None, "reasons": list(reasons), "execution_mode": "pre_beat",
            "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
            "scene_id": _scene_id(s), "output": None, "raw_output": None, "usage": None, "delivery": None,
            "error": error, "actor_continuation": "await_explicit", "retry_automatically": False}
        self.host._commit(s, [ev.draft("director.review_requested", requested, source="author"),
                              ev.draft("director.review_recorded", receipt, source="author",
                                       causation_id=trigger.get("event_id"))],
            request_id=f"director-prep-failed:{rid}", state_changed=False,
            beat_id=trigger.get("beat_id"), snapshot=False)
        return {"action": "blocked", "status": "failed", "review_request_id": rid,
                "error": error, "actor_continuation": "await_explicit"}

    def _schedule(self, s, state, trigger, reasons, rid, *, point=None, ooc=None,
                  armed=None, invalidated=None, generation):
        draft = ev.draft("director.review_requested", {}, source="author")
        draft["event_id"] = ev.new_ulid()
        packet = self._build_packet(s, state, trigger, reasons, rid, point=point, ooc=ooc,
                                    at_seq=s.last_seq() + 1)
        invalidation = None
        if invalidated:
            invalidation = {"kind": "direction_invalidated",
                "direction_id": invalidated.get("direction_id"),
                "direction_revision": invalidated.get("direction_revision"),
                "reason": invalidated.get("invalidated_reason")}
        signature = list(context_signature(s)) + [draft["event_id"]]
        payload = {"schema": "director-review/1", "review_request_id": rid,
            "client_request_id": (armed or {}).get("client_request_id"),
            "request_kind": "next_beat" if armed else "pre_beat", "requested_by": "ada" if armed else "host",
            "reasons": list(reasons), "status": "queued", "execution_mode": "pre_beat",
            "generation": generation, "trigger_event_id": trigger.get("event_id"),
            "beat_id": trigger.get("beat_id"), "scene_id": _scene_id(s),
            "review_point_id": (point or {}).get("review_point_id"), "ooc_request": deepcopy(ooc),
            "invalidation": invalidation, "identity": deepcopy(packet["identity"]),
            "baseline": deepcopy(packet["baseline"]), "context_signature": signature,
            "material_sha256": _sha(packet["working_view"]),
            "style_catalog": (deepcopy(armed.get('style_catalog')) if generation > 1 and armed
                              else self.host.style_presets.freeze_catalog())}
        draft["payload"] = payload
        self.host._commit(s, [draft], request_id=f"director-queue:{rid}:g:{generation}",
            state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)
        ticket = {"session": s, "branch_id": s.branch_id, "review_request_id": rid,
            "generation": generation, "operation_key": f"review:{rid}:g:{generation}",
            "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
            "packet": packet, "context_signature": tuple(signature),
            "material_sha256": payload["material_sha256"], "request_id": f"director:{rid}:g:{generation}",
            "style_catalog": deepcopy(payload['style_catalog'])}
        self._start(ticket)
        return {"action": "run", "status": "queued", "review_request_id": rid,
                "generation": generation}

    # ── Worker lifecycle; no actor is started by this worker ──
    def _start(self, ticket):
        token = CancelToken()
        with self._lock:
            if self.current is not None and not self.current.get("settled"):
                raise _error("DIRECTOR_REVIEW_IN_PROGRESS", "另一次导演审核仍在进行。")
            cur = {**ticket, "token": token, "started_at": time.time(), "thread": None, "settled": False}
            self.current = cur
            if self.run_in_thread:
                th = threading.Thread(target=self._run, args=(cur,), name=f"director-{ticket['review_request_id']}", daemon=True)
                cur["thread"] = th
                th.start()
        self.host._push_frame({"frame": "director.status", "status": "running",
            "review_request_id": ticket["review_request_id"], "generation": ticket["generation"]})

    def busy(self):
        with self._lock:
            return self.current is not None

    def wait_idle(self, timeout=120.0):
        with self._idle:
            deadline = time.time() + timeout
            while self.current is not None:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._idle.wait(left)
            return True

    def wait_for(self, plan):
        """Host calls this outside its lock. Synchronous fixtures still release Host.lock."""
        with self._lock:
            cur = self.current
        if cur is not None and not self.run_in_thread and cur.get("thread") is None:
            cur["thread"] = threading.current_thread()
            self._run(cur)
            return True
        return self.wait_idle()

    def cancel_all(self, wait_s=5.0):
        with self.host.lock:
            with self._lock:
                cur = self.current
                if cur is not None and not cur.get("settled"):
                    cur["token"].cancel()
        if cur is not None:
            self.wait_idle(wait_s)

    def _finish(self, rid, status, error=None):
        with self._idle:
            self.last_result = {"review_request_id": rid, "status": status, "error": deepcopy(error)}
            if self.current is not None and self.current.get("review_request_id") == rid:
                self.current = None
            self._idle.notify_all()
        self.host._push_frame({"frame": "director.status", "status": status,
            "review_request_id": rid, "error": deepcopy(error)})

    def current_adapter(self):
        if self.adapter is not None:
            return self.adapter
        cfg = self.host.host_config or {}
        sig = json.dumps({"providers": cfg.get("providers"), "roles": cfg.get("roles")},
                         sort_keys=True, ensure_ascii=False, default=str)
        if sig != self._cfg_sig or self._cfg_adapter is None:
            self._cfg_adapter, self.adapter_info = adapter_from_config(cfg, log=self.log,
                secrets_lookup=self.host.secret_lookup, purpose=PURPOSE)
            self._cfg_sig = sig
        return self._cfg_adapter

    @staticmethod
    def _system_prompt():
        return """你是模组导演层的轻指导，不是演员，也不是规则引擎。只根据输入包中实际提供的来源作判断。
你只能返回 director/1 的一个 JSON 对象：decision 为 noop、guide、escalate、defer 之一；rationale 给出可审阅判断及真实 evidence_refs；notes_update 必须带当前 expected_notes_revision；guide 的指导必须带当前 expected_direction_revision、focus、scene_arrangement、具体 techniques、style、scope、invalidate_on、source_refs。
指导是演员的场面安排，不是正文，不得复述后台措辞，不得生成演员 prose。不得指定或改写骰子、HP、距离、物品、任务完成、记忆页或玩家决定。未来安排不得写成已经发生。材料不足用 defer，超出轻指导权限用 escalate；本任务不会自动升级或递归调用。
scene scope 只能使用当前 task.scene_id；beat scope 只能使用当前 task.beat_id；persistent 不得虚构场景或拍身份。只回复 JSON，不要使用工具。"""

    @staticmethod
    def _adapter_call(adapter, request):
        try:
            return adapter.call(request)
        except Exception as exc:
            return ModelResult(status="failed", attempt=request.attempt, model=request.model,
                error={"kind": "transport", "detail": "导演适配器未能确认原结果。"},
                provider_meta={"adapter_exception": type(exc).__name__},
                delivery=delivery_info("outcome_unknown", "adapter_exception"))

    def _baseline_error(self, cur):
        s, packet = cur["session"], cur["packet"]
        if self.host.session is not s or s.branch_id != cur["branch_id"]:
            return "DIRECTOR_BASELINE_STALE"
        identity, baseline = packet["identity"], packet["baseline"]
        if (identity.get("game_id") != s.game_id or identity.get("branch_id") != s.branch_id
                or identity.get("engine_revision") != s.revision):
            return "DIRECTOR_BASELINE_STALE"
        if context_signature(s) != cur["context_signature"]:
            return "DIRECTOR_BASELINE_STALE"
        state = self.project(s)
        prep = state.get("prep") or {}
        if (baseline.get("prep_version") != prep.get("prep_version")
                or baseline.get("notes_revision") != state["notes_revision"]
                or baseline.get("direction_revision") != state["direction_revision"]):
            return "DIRECTOR_BASELINE_STALE"
        effective = {e.get("event_id") for e in s.effective_view()}
        if any(ref.startswith("event:") and ref[6:] not in effective for ref in baseline.get("source_refs") or []):
            return "DIRECTOR_BASELINE_STALE"
        return None

    def _run(self, cur):
        s, rid, generation = cur["session"], cur["review_request_id"], cur["generation"]
        packet, token = cur["packet"], cur["token"]
        status, error, claim = "failed", None, None
        try:
            with self.host.lock:
                stale = self._baseline_error(cur)
                if stale:
                    self._record_without_model(cur, "stale", {"code": stale,
                        "detail": "导演等待期间事实基线已变化；旧结果不会采用，也不会自动重试。"})
                    status = "stale"
                    return
                adapter = self.current_adapter()
                system = self._system_prompt()
                style_parts, expression = narrative_style.director_parts(
                    self.host.rule("narrative_style"), PURPOSE, getattr(adapter, "model", None), routing=False,
                    catalog=cur.get('style_catalog'))
                if style_parts:
                    system += "\n\n" + "\n\n".join(style_parts)
                user = "导演输入包：\n```json\n" + json.dumps(packet, ensure_ascii=False, indent=1) + "\n```\n只回复一个 director/1 JSON 对象。"
                request = ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None) or "",
                    system=system, user=user, idempotency_key=f"{s.game_id}:{s.branch_id}:{rid}:director:g:{generation}",
                    attempt=1, purpose=PURPOSE, cancel_token=token, response_schema=deepcopy(OUTPUT_SCHEMA),
                    key_ref=getattr(adapter, "key_ref", None))
                prepare_request(adapter, request)
                prompt_sha = hashlib.sha256((system + "\n\x00\n" + user).encode("utf-8")).hexdigest()
                identity = {"request_id": cur["request_id"], "causation_id": cur["trigger_event_id"],
                    "model_request": {k: deepcopy(getattr(request, k)) for k in
                        ("provider", "model", "system", "user", "idempotency_key", "attempt", "purpose",
                         "max_output_tokens", "timeout_ms", "key_ref", "thinking", "reasoning_effort", "output_config")}}
                audit_base = {"call_id": f"director:{rid}:g:{generation}", "review_request_id": rid,
                    "generation": generation, "input_packet": packet, "prompt_rendered_sha256": prompt_sha,
                    "director_contract": CONTRACT,
                    **({"prompt_blocks": {"expression": expression}} if expression is not None else {})}
                claim = self.host.model_attempt_reserve(s, owner="director", operation_key=cur["operation_key"],
                    input_identity=identity, audit_base=audit_base)
                cur["claim"] = claim
            result = self._adapter_call(adapter, request)
            rec = {"call_id": f"director:{rid}:g:{generation}", "purpose": PURPOSE,
                "review_request_id": rid, "generation": generation, "provider": adapter.provider,
                "model": result.model or getattr(adapter, "model", None) or "",
                "idempotency_key": request.idempotency_key, "attempt": 1,
                "input_packet": packet, "prompt_rendered_sha256": prompt_sha,
                "prompt_blocks": {"director_system_sha256": hashlib.sha256(system.encode("utf-8")).hexdigest(),
                                  **({"expression": expression} if expression is not None else {})},
                "raw_output": result.raw_text, "status": result.status, "parsed_ok": False,
                "validation": None, "usage": result.usage, "latency_ms": result.latency_ms,
                "provider_request_id": result.provider_request_id, "error": result.error,
                "director_contract": CONTRACT, "delivery": delivery_of(result),
                "provider_status": result.status, "provider_error": deepcopy(result.error),
                "provider_meta": deepcopy(result.provider_meta)}
            output = None
            if result.status == "ok":
                try:
                    output = parse_output(result.raw_text, packet)
                    rec["parsed_ok"] = True
                    rec["validation"] = {"passed": True, "errors": []}
                except ContractError as exc:
                    rec["status"] = "invalid_output"
                    rec["validation"] = {"passed": False, "errors": [str(exc)]}
                    rec["error"] = {"kind": "schema", "detail": str(exc)}
            audit = ev.draft("model.call_recorded", rec, source="narrator",
                call_id=rec["call_id"], causation_id=cur["trigger_event_id"])
            saved = self.host.model_attempt_store_result(s, claim, result, [audit])
            audit = saved["audits"][0]
            with self.host.lock:
                stale = self._baseline_error(cur)
                if self.mode() != "pre_beat":
                    stale = "DIRECTOR_MODE_CHANGED"
                if token.cancelled and stale is None:
                    rec_status = "cancelled"
                    error = {"code": "DIRECTOR_REVIEW_CANCELLED", "detail": "导演审核已取消；原调用记录保留，不会自动重试。"}
                elif result.status == "cancelled":
                    rec_status = "cancelled"
                    error = {"code": "DIRECTOR_REVIEW_CANCELLED", "detail": (result.error or {}).get("detail") or "导演审核已取消。"}
                elif result.status != "ok":
                    rec_status = "outcome_unknown" if delivery_of(result)["state"] == "outcome_unknown" else "failed"
                    error = {"code": "DIRECTOR_MODEL_OUTCOME_UNKNOWN" if rec_status == "outcome_unknown" else "DIRECTOR_MODEL_FAILED",
                        "detail": (result.error or {}).get("detail") or "导演模型未返回可用结果。"}
                elif rec["status"] == "invalid_output":
                    rec_status = "invalid_output"
                    error = {"code": "DIRECTOR_CONTRACT_INVALID", "detail": rec["error"]["detail"]}
                else:
                    rec_status = output["decision"]
                if stale:
                    rec_status = "stale"
                    error = {"code": "DIRECTOR_BASELINE_STALE", "detail": "导演结果返回时基线已失效；未采用指导或笔记，也未自动重试。"}
                    # 冻结审计已在 model_attempt_store_result 中定型；此处不得再改写它。
                    # stale 的交付状态只记在审核回执这个非冻结字段上。
                drafts = [audit]
                adopted = None
                if not stale and rec_status == "guide":
                    notes_draft, direction_draft, adopted = self._guide_drafts(s, cur, output, audit)
                    if notes_draft is not None:
                        drafts.append(notes_draft)
                    drafts.append(direction_draft)
                old = self.valid_direction(s)
                if rec_status in ("noop", "guide"):
                    continuation = "proceed"
                elif rec_status == "stale":
                    # 已 stale 的原触发不得从旧触发续接演员，即使当前另有有效指导。
                    continuation = "await_explicit"
                else:
                    continuation = "proceed_with_existing" if old is not None else "await_explicit"
                receipt = {"schema": "director-review/1", "review_request_id": rid,
                    "generation": generation, "status": rec_status,
                    "decision": output.get("decision") if output else None,
                    "reasons": deepcopy(packet["task"]["reasons"]),
                    "execution_mode": "pre_beat", "trigger_event_id": cur["trigger_event_id"],
                    "beat_id": cur["beat_id"], "scene_id": packet["task"].get("scene_id"),
                    "identity": deepcopy(packet["identity"]), "baseline": deepcopy(packet["baseline"]),
                    "material_refs": deepcopy(packet["baseline"]["source_refs"]),
                    "material_sha256": cur["material_sha256"], "rationale": deepcopy((output or {}).get("rationale")),
                    "output": deepcopy(output), "raw_output": result.raw_text,
                    "usage": deepcopy(result.usage), "latency_ms": result.latency_ms,
                    "delivery": delivery_of(result),
                    "delivery_status": "context_changed" if stale else None,
                    "error": deepcopy(error),
                    "model_attempt_id": claim["attempt_id"], "model_call_event_id": audit.get("event_id"),
                    "adopted": adopted, "actor_continuation": continuation,
                    "retry_automatically": False}
                drafts.append(ev.draft("director.review_recorded", receipt, source="author",
                    causation_id=cur["trigger_event_id"]))
                envs = self.host._commit(s, drafts, request_id=cur["request_id"], state_changed=False,
                    beat_id=cur["beat_id"], snapshot=False)
                try:
                    self.host.model_attempt_mark_committed(s, claim, envs)
                except Exception as exc:
                    self.log.warning("director audit receipt needs review attempt=%s code=%s",
                        claim["attempt_id"], getattr(exc, "code", type(exc).__name__))
                status, error = rec_status, error
        except Exception as exc:
            self.log.error("director review %s 内部错误\n%s", rid, traceback.format_exc())
            code = getattr(exc, "code", None)
            if code in ("SAVE_PENDING", "MODEL_ATTEMPT_SAVE_PENDING", "MODEL_AUDIT_PENDING"):
                status, error = "save_pending", {"code": code or "SAVE_PENDING", "detail": str(exc)}
            else:
                status = "failed"
                error = {"code": code or "DIRECTOR_INTERNAL", "detail": str(exc)}
                try:
                    with self.host.lock:
                        if self.host.session is s and s.branch_id == cur["branch_id"]:
                            self._record_without_model(cur, "failed", error)
                except Exception:
                    self.log.error("director failure receipt could not commit\n%s", traceback.format_exc())
        finally:
            self._finish(rid, status, error)

    def _record_without_model(self, cur, status, error):
        receipt = {"schema": "director-review/1", "review_request_id": cur["review_request_id"],
            "generation": cur["generation"], "status": status, "decision": None,
            "execution_mode": "pre_beat", "trigger_event_id": cur["trigger_event_id"],
            "beat_id": cur["beat_id"], "identity": deepcopy(cur["packet"]["identity"]),
            "baseline": deepcopy(cur["packet"]["baseline"]), "material_refs": deepcopy(cur["packet"]["baseline"]["source_refs"]),
            "output": None, "raw_output": None, "usage": None, "delivery": None,
            "error": deepcopy(error), "actor_continuation": "await_explicit", "retry_automatically": False}
        self.host._commit(cur["session"], [ev.draft("director.review_recorded", receipt, source="author",
            causation_id=cur["trigger_event_id"])], request_id=cur["request_id"] + ":local-receipt",
            state_changed=False, beat_id=cur["beat_id"], snapshot=False)

    def _guide_drafts(self, s, cur, output, audit):
        state = self.project(s)
        packet = cur["packet"]
        baseline = packet["baseline"]
        # A second fail-closed revision gate immediately before constructing writes.
        if (state["notes_revision"] != baseline["notes_revision"]
                or state["direction_revision"] != baseline["direction_revision"]):
            raise _error("DIRECTOR_BASELINE_STALE", "指导或笔记修订已变化，本次交付不采用。")
        update = output["notes_update"]
        notes = deepcopy(state["notes"])
        entries = deepcopy(update["entries"])
        next_notes_revision = baseline["notes_revision"]
        notes_draft = None
        if entries:
            next_notes_revision += 1
            prior = notes.get("judgment_entries") or []
            for index, entry in enumerate(entries, 1):
                entry["entry_id"] = f"{cur['review_request_id']}-note-{index}"
                entry["status"] = "active"
            notes.update(notes_revision=next_notes_revision,
                judgment_entries=prior + entries,
                checked_through={"at_seq": packet["identity"]["at_seq"],
                                 "engine_revision": packet["identity"]["engine_revision"]},
                supersedes=(notes.get("supersedes") or []) + ([{"notes_revision": baseline["notes_revision"],
                    "reason": "director guide", "review_request_id": cur["review_request_id"]}] if prior else []))
            notes_draft = ev.draft("director.notes_revised", {"notes": notes,
                "review_request_id": cur["review_request_id"], "expected_notes_revision": baseline["notes_revision"]}, source="author")
        guidance = output["guidance"]
        revision = baseline["direction_revision"] + 1
        direction = {"direction_id": s.next_id("dir"), "direction_revision": revision,
            "game_id": s.game_id, "branch_id": s.branch_id,
            "basis": {"prep_version": baseline["prep_version"], "notes_revision": next_notes_revision,
                      "at_seq": packet["identity"]["at_seq"], "engine_revision": packet["identity"]["engine_revision"],
                      "source_refs": deepcopy(guidance["source_refs"])},
            "focus": guidance["focus"], "scene_arrangement": guidance["scene_arrangement"],
            "techniques": deepcopy(guidance["techniques"]), "style": guidance["style"],
            "scope": deepcopy(guidance["scope"]), "invalidate_on": deepcopy(guidance["invalidate_on"]),
            "status": "active", "provenance": {"review_request_id": cur["review_request_id"],
                "generation": cur["generation"], "model_attempt_id": cur["claim"]["attempt_id"],
                "model_call_event_id": audit.get("event_id")}}
        previous = self.valid_direction(s, state)
        direction_draft = ev.draft("director.direction_changed", {"direction": direction,
            "direction_stream_revision": revision, "reason": "guide",
            "superseded_direction": previous,
            "expected_direction_revision": baseline["direction_revision"],
            "review_request_id": cur["review_request_id"]}, source="author")
        adopted = {"direction_id": direction["direction_id"], "direction_revision": revision,
                   "notes_revision": next_notes_revision}
        return notes_draft, direction_draft, adopted

    # ── Host continuation after its own worker has finished ──
    @staticmethod
    def _is_latest_trigger(s, trigger):
        players = [e for e in s.effective_view() if e.get("type") in ACTOR_TRIGGERS]
        return bool(players and players[-1].get("event_id") == trigger.get("event_id"))

    def after_wait(self, s, trigger, plan):
        if self.host.session is not s:
            raise _error("DIRECTOR_CONTEXT_CHANGED", "导演等待期间手札已切换；请查询原任务。")
        if not self._is_latest_trigger(s, trigger):
            return {"action": "blocked", "status": "stale", "review_request_id": plan.get("review_request_id"),
                    "error": {"code": "DIRECTOR_BASELINE_STALE", "detail": "已有更新玩家输入，旧触发不会继续生成正文。"},
                    "actor_continuation": "await_explicit"}
        if plan.get("action") == "wait":
            return self.prepare_input(s, trigger)
        state = self.project(s)
        row = self._review(state, plan.get("review_request_id"))
        if row is None:
            return self.prepare_input(s, trigger)
        return self._existing_plan(s, state, row, trigger)

    # ── Explicit retry / no-direction continuation / recovery ──
    def _retryable_trigger(self, s, state, row):
        trigger = next((e for e in s.effective_view() if e.get("event_id") == row.get("trigger_event_id")), None)
        if trigger is None or not self._is_latest_trigger(s, trigger):
            raise _error("DIRECTOR_BEAT_ALREADY_CONTINUED", "原拍之后已有新输入或原输入已作废；请从新一拍明确检查。")
        if any(e.get("type") == "narration.rendered" and e.get("beat_id") == trigger.get("beat_id")
               for e in s.effective_view()):
            raise _error("DIRECTOR_BEAT_ALREADY_CONTINUED", "这一拍已有正文，导演不能拍后倒改；请只对下一拍发起检查。")
        return trigger

    def retry(self, rid, body):
        if (body or {}).get("confirm_model_call") is not True:
            raise _error("DIRECTOR_RETRY_NOT_CONFIRMED", "明确重试会再次调用模型并可能计费；请确认后再发起。", 422)
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            state = self.project(s)
            row = self._review(state, rid)
            if row is None:
                raise _error("DIRECTOR_REVIEW_NOT_FOUND", "没有找到这次导演审核。", 404)
            if self.busy():
                raise _error("DIRECTOR_REVIEW_IN_PROGRESS", "请先查询正在进行的原任务，不会并发重试。")
            trigger = self._retryable_trigger(s, state, row)
            if self.mode() != "pre_beat":
                raise _error("DIRECTOR_MODE_NOT_PRE_BEAT", "明确重试前请先把导演模式设为 pre_beat。")
            generation = max([int(row.get("generation") or 0)] +
                             [int(r.get("generation") or 0) for r in row.get("records") or []]) + 1
            point = {"review_point_id": row.get("review_point_id"), "scene_id": row.get("scene_id")} \
                if row.get("review_point_id") else None
            plan = self._schedule(s, state, trigger, row.get("reasons") or ["explicit_review"], rid,
                point=point, ooc=row.get("ooc_request"), armed=row, generation=generation)
            response = {"ok": True, "call_id": None, "director_review_id": rid,
                "director": {"status": "running", "review_request_id": rid,
                             "generation": generation, "actor_continuation": "await_review"}}
            self.host._remember(s, request_id, response)
        # The HTTP write returns now. Only the normal Host continuation may start
        # the actor after this generation has a committed, usable outcome.
        self.host._launch_director_continuation(s, trigger, plan)
        return response

    def continue_without(self, rid, body):
        with self.host.lock:
            s = self.host._require_game()
            request_id = self.host._require_request_id(body)
            cached = self.host._cached(s, request_id)
            if cached is not None:
                return cached
            state = self.project(s)
            row = self._review(state, rid)
            if row is None:
                raise _error("DIRECTOR_REVIEW_NOT_FOUND", "没有找到这次导演审核。", 404)
            if row.get("actor_continuation") == "continue_without_direction":
                response = {"ok": True, "recorded": True, "already_continued": True,
                    "call_id": None, "director_review_id": rid,
                    "director": {"status": "continued_without_direction",
                                 "actor_continuation": "continue_without_direction"}}
                self.host._remember(s, request_id, response)
                return response
            if self.busy():
                raise _error("DIRECTOR_REVIEW_IN_PROGRESS", "原审核仍在进行；请先查询或取消，不能假装它已结束。")
            trigger = self._retryable_trigger(s, state, row)
            receipt = {"schema": "director-review/1", "review_request_id": rid,
                "generation": int(row.get("generation") or 0), "status": "continued_without_direction",
                "decision": None, "continued_from_status": row.get("status"),
                "execution_mode": row.get("execution_mode") or "pre_beat",
                "trigger_event_id": trigger.get("event_id"), "beat_id": trigger.get("beat_id"),
                "scene_id": _scene_id(s), "output": None, "raw_output": None, "usage": None,
                "error": None, "actor_continuation": "continue_without_direction",
                "continuation_request_id": request_id, "retry_automatically": False}
            self.host._commit(s, [ev.draft("director.review_recorded", receipt, source="author",
                causation_id=trigger.get("event_id"))], request_id=request_id,
                state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)
            call_id = self.host.narrator_hook(self.host, trigger) if self.host.narrator_hook else None
            response = {"ok": True, "recorded": False, "call_id": call_id, "director_review_id": rid,
                    "director": {"status": "continued_without_direction",
                                 "actor_continuation": "continue_without_direction"}}
            self.host._remember(s, request_id, response)
            return response

    def recover_interrupted(self, s):
        """Cold open exposes unknown/interrupted work only; it never resumes a model or actor."""
        view = s.effective_view()
        state = self.project(s)
        for row in self.host.model_attempt_entries(s, owner="director"):
            key = row["binding"]["operation_key"]
            if not key.startswith("review:"):
                continue
            parts = key.split(":")
            if len(parts) != 4 or parts[2] != "g":
                continue
            rid, generation = parts[1], int(parts[3])
            item = row["attempts"][-1]
            review = self._review(state, rid) or {}
            if any(r.get("recovery_of_attempt_id") == item["attempt_id"] for r in review.get("records") or []):
                continue
            if any(r.get("model_attempt_id") == item["attempt_id"] and r.get("status") not in TERMINAL_BLOCKING
                   for r in review.get("records") or []):
                continue
            if any(r.get("model_attempt_id") == item["attempt_id"] and r.get("status") in TERMINAL_BLOCKING
                   for r in review.get("records") or []):
                continue
            delivery = delivery_of(item.get("result") or {"status": "failed"})
            unknown = item["phase"] == "claimed" or delivery["state"] == "outcome_unknown"
            receipt = {"schema": "director-review/1", "review_request_id": rid, "generation": generation,
                "status": "outcome_unknown" if unknown else "interrupted", "decision": None,
                "execution_mode": "pre_beat", "trigger_event_id": (item.get("input_identity") or {}).get("causation_id"),
                "beat_id": review.get("beat_id"), "identity": review.get("identity"),
                "baseline": review.get("baseline"), "output": None,
                "raw_output": (item.get("result") or {}).get("raw_text"),
                "usage": deepcopy((item.get("result") or {}).get("usage")), "delivery": delivery,
                "error": {"code": "DIRECTOR_MODEL_OUTCOME_UNKNOWN" if unknown else "DIRECTOR_REVIEW_INTERRUPTED",
                          "detail": "重开只恢复原审核记录；请查询原任务，明确重试才可能再次调用。"},
                "model_attempt_id": item["attempt_id"], "recovery_of_attempt_id": item["attempt_id"],
                "actor_continuation": "await_explicit", "retry_automatically": False}
            self.host._commit(s, [ev.draft("director.review_recorded", receipt, source="author")],
                request_id=f"director-recovery:{item['attempt_id']}", state_changed=False,
                beat_id=review.get("beat_id"), snapshot=False)
            state = self.project(s)
        # A crash can land after the queued review but before model_attempt_reserve.
        # There is then no attempt journal to drive the loop above, yet the player
        # still needs an explicit retry / continue exit after a cold open.
        with self._lock:
            active = deepcopy({k: v for k, v in (self.current or {}).items()
                               if k in ("review_request_id", "generation", "settled")})
        for rid, review in list(state["reviews"].items()):
            if review.get("status") != "queued":
                continue
            generation = int(review.get("generation") or 1)
            if (active.get("review_request_id") == rid
                    and int(active.get("generation") or 0) == generation
                    and not active.get("settled")):
                continue                       # same-process reopen must not interrupt live work
            receipt = {"schema": "director-review/1", "review_request_id": rid, "generation": generation,
                "status": "interrupted", "decision": None, "execution_mode": "pre_beat",
                "trigger_event_id": review.get("trigger_event_id"), "beat_id": review.get("beat_id"),
                "scene_id": review.get("scene_id"), "identity": deepcopy(review.get("identity")),
                "baseline": deepcopy(review.get("baseline")), "output": None, "raw_output": None,
                "usage": None, "delivery": None,
                "error": {"code": "DIRECTOR_REVIEW_INTERRUPTED",
                          "detail": "重开发现审核尚未登记模型尝试；未自动补发，请查询后明确重试或无指导继续。"},
                "recovery_of_queued_review": True, "actor_continuation": "await_explicit",
                "retry_automatically": False}
            self.host._commit(s, [ev.draft("director.review_recorded", receipt, source="author")],
                request_id=f"director-recovery:queued:{rid}:g:{generation}", state_changed=False,
                beat_id=review.get("beat_id"), snapshot=False)
            state = self.project(s)
