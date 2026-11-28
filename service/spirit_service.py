"""Durable companion sidebar, available-material readings and explicit handoff.

Lock order: Host.lock -> this service.lock. No network/model operation runs
under either. Original desktop and legacy Node journals are never rewritten.
"""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid

from .host import HostError
from .model_layer import CancelToken
from .spirit_reading import SpiritReader, parse_and_validate
from .spirit_spreads import SpreadStore, SpreadError, BUILTIN, validate_snapshot


ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
ACTIVE = ("queued", "running")
DEFAULT_SUBJECT = {"subject_id": "leon", "display_name": "Leon"}
PUBLIC_SUBJECT = {"subject_id": "leon", "display_name": "Leon"}


def now():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def stable(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(stable(value).encode("utf-8")).hexdigest()


def ident(value, field="标识"):
    if not isinstance(value, str) or not ID.fullmatch(value) or ".." in value:
        raise HostError("VALIDATION", 422, field + "格式需要检查。")
    return value


def text(value, field="文字", maximum=16000, default=""):
    if value is None:
        return default
    if not isinstance(value, str) or len(value) > maximum or "\x00" in value:
        raise HostError("VALIDATION", 422, field + "格式或长度需要检查。")
    return value.strip()


def atomic_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            stream.write(stable(value)); stream.flush(); os.fsync(stream.fileno())
        for attempt, pause in enumerate((0, .02, .04, .08, .16)):
            if pause:
                time.sleep(pause)
            try:
                os.replace(temporary, path)
                break
            except OSError as exc:
                if os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32, 33) or attempt == 4:
                    raise
    finally:
        temporary.unlink(missing_ok=True)


class SpiritService:
    def __init__(self, host, *, tools=None, packages=None, reader=None, run_in_thread=True):
        from .spirit_tools import SpiritTools
        from .spirit_packages import SpiritPackages
        self.host = host
        self.root = Path(host.data_dir) / "spirit"
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.package_lock = threading.RLock()
        self.run_in_thread = run_in_thread
        self.sessions = {}
        self.groups = {}
        self.threads = {}
        self.jobs = {}
        self.requests = {}
        self.tokens = {}
        self.workers = {}
        self.blocked_sessions = set()
        self.stopped = False
        self.spreads = SpreadStore(self.root / "spreads")
        self.settings_path = self.root / "settings.json"
        self.package_requests_path = self.root / "package-requests.json"
        self.package_requests = json.loads(self.package_requests_path.read_text(encoding="utf-8")) if self.package_requests_path.exists() else {}
        self.settings = self._load_settings()
        self._load_native()
        self._load_legacy()
        self._injected_tools = tools is not None
        pool = (self.settings.get('wordcard_pools') or {}).get(self._default_subject()['subject_id'])
        self.tools = tools or SpiritTools(self.settings.get("sources", {}).get("profile_dir"), state_dir=self.root / "channel",
                                         wordcards_override=deepcopy(pool['cards']) if pool else None)
        self.packages = packages or SpiritPackages(self.root / "packages")
        self.reader = reader or SpiritReader(host)
        self._restore_receipts()
        self._recover()
        host.spirit = self

    def _load_settings(self):
        boot = deepcopy((self.host.host_config or {}).get("spirit") or {})
        sources = boot.get("sources") if isinstance(boot.get("sources"), dict) else {}
        if boot.get("profile_dir") and "profile_dir" not in sources:
            sources["profile_dir"] = boot["profile_dir"]
        settings = {"sources": sources, "reading": boot.get("reading") or {}}
        if self.settings_path.exists():
            try:
                saved = json.loads(self.settings_path.read_text(encoding="utf-8"))
                if not isinstance(saved, dict):
                    raise ValueError()
                settings.update(saved)
            except (OSError, ValueError):
                raise HostError("SPIRIT_SETTINGS_INVALID", 409, "符号设置文件无法读取，请保留原文件后恢复设置。")
        return settings

    def _path(self, subject, session_id):
        return self.root / ident(subject, "对象") / "sessions" / (ident(session_id, "会话") + ".jsonl")

    def _append(self, subject, session_id, kind, payload):
        if session_id in self.blocked_sessions:
            raise HostError("SPIRIT_LEDGER_UNCERTAIN", 409, "这份侧栏记录有未确认写入，请另开会话；原文件保留。")
        path = self._path(subject, session_id)
        path.parent.mkdir(parents=True, exist_ok=True)
        event = {"schema": "spirit/1", "ts": now(), "subject_id": subject, "sidebar_session_id": session_id,
                 "type": kind, "payload": deepcopy(payload)}
        try:
            with path.open("a", encoding="utf-8", newline="\n") as stream:
                stream.write(stable(event) + "\n"); stream.flush(); os.fsync(stream.fileno())
        except OSError as exc:
            self.blocked_sessions.add(session_id)
            if session_id in self.sessions:
                self.sessions[session_id]["status"] = "STOPPED"
            raise HostError("SPIRIT_WRITE_FAILED", 500, "侧栏记录没有可靠保存，已停住；不会自动重抽或重发模型。") from exc
        self._apply(event)
        return event

    def _apply(self, event):
        p = event["payload"]
        kind, sid, subject = event["type"], event["sidebar_session_id"], event["subject_id"]
        if kind == "session.opened":
            self.sessions[sid] = deepcopy(p)
        elif kind == "session.closed":
            self.sessions[sid]["status"] = p["status"]
            self.sessions[sid]["closed_at"] = event["ts"]
        elif kind in ("draw.started", "draw.completed", "draw.failed", "packet.saved"):
            group = deepcopy(p["group"])
            self.groups[(sid, group["draw_id"])] = group
            if kind == "draw.failed":
                self.sessions[sid]["status"] = "STOPPED"
            if p.get("request_id"):
                self.requests[(subject, p["request_id"])] = {"signature": p["signature"], "operation": "draw", "sid": sid, "id": group["draw_id"]}
        elif kind == "note.saved":
            self.sessions[sid].setdefault("notes", []).append(deepcopy(p["note"]))
            self.requests[(subject, p["request_id"])] = {"signature": p["signature"], "operation": "note", "response": p["note"]}
        elif kind == "reading.created":
            self.threads[p["thread"]["thread_id"]] = deepcopy(p["thread"])
        elif kind == "reading.prepared":
            self.threads[p["thread_id"]]["_prepared"] = deepcopy(p["prepared"])
            self.threads[p["thread_id"]]["package_versions"] = deepcopy(p["prepared"]["packages"])
        elif kind in ("reading.started", "reading.finished", "reading.revalidated"):
            turn = deepcopy(p["turn"])
            thread = self.threads[p["thread_id"]]
            thread["turns"] = [t for t in thread.get("turns", []) if t["turn_id"] != turn["turn_id"]] + [turn]
            self.jobs[turn["job_id"]] = {"thread_id": thread["thread_id"], "turn_id": turn["turn_id"]}
            if kind == "reading.started":
                self.requests[(subject, p["request_id"])] = {"signature": p["signature"], "operation": "reading", "id": turn["job_id"]}
        elif kind in ("import.started", "import.finished"):
            self.requests[(subject, p["request_id"])] = {"signature": p["signature"], "operation": "import", **deepcopy(p)}
            if kind == "import.finished":
                request = p["request"]
                source = self.groups.get((request["sidebar_session_id"], request.get("draw_id")))
                if request.get('source_kind') == 'human_report':
                    source = next((n for n in self.sessions.get(request['sidebar_session_id'], {}).get('notes', [])
                                   if n.get('id') == request.get('note_id')), None)
                if source is not None:
                    receipt = {**deepcopy(p["receipt"]), "receipt": deepcopy(p["receipt"]), "into": request["into"],
                               "sentence": (request.get("content") or {}).get("attitude") or "",
                               "content": deepcopy(request.get("content")),
                               "target": {**deepcopy(p.get("target") or {}), **deepcopy(p['receipt'].get('target') or {})}}
                    source["receipts"] = [r for r in source.get("receipts", []) if r.get("import_request_id") != p["request_id"]] + [receipt]

    def _load_native(self):
        for path in sorted(self.root.glob("*/sessions/*.jsonl")):
            subject, sid = path.parent.parent.name, path.stem
            try:
                ident(subject); ident(sid)
            except HostError:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeError):
                self.blocked_sessions.add(sid); continue
            for line in lines:
                if not line.strip():
                    continue
                try:
                    e = json.loads(line)
                    if e.get("schema") != "spirit/1" or e.get("subject_id") != subject or e.get("sidebar_session_id") != sid:
                        raise ValueError()
                    self._apply(e)
                except (ValueError, KeyError, TypeError):
                    self.blocked_sessions.add(sid)
                    break
            if sid in self.blocked_sessions and sid in self.sessions:
                self.sessions[sid]["status"] = "STOPPED"

    def _load_legacy(self):
        root = Path(self.host.data_dir) / "sidebar"
        for path in sorted(root.glob("*/sessions/*.jsonl")):
            subject, sid = path.parent.parent.name, path.stem
            if sid in self.sessions:
                continue
            try:
                ident(subject); ident(sid)
                rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
            except (OSError, ValueError, HostError):
                continue
            session = {"ok": True, "sidebar_session_id": sid, "subject": {"subject_id": subject, "display_name": subject},
                       "status": "CLOSED", "opened_at": rows[0].get("ts") if rows else "", "origin": {"kind": "legacy"}, "legacy": True, "notes": []}
            self.sessions[sid] = session
            for row in rows:
                typ = row.get("type")
                if typ == "sb.session_opened":
                    session["subject"] = deepcopy(row.get("subject") or session["subject"])
                    session["origin"] = deepcopy(row.get("origin") or session["origin"])
                elif typ == "sb.draw_started":
                    gid = row.get("draw_id")
                    if not isinstance(gid, str):
                        continue
                    self.groups[(sid, gid)] = {"ok": True, "draw_id": gid, "sidebar_session_id": sid, "subject": session["subject"],
                        "question": row.get("question") or "", "situation": None, "preset_id": row.get("preset_id") or "lite_six",
                        "ask_ref": row.get("ask_ref"), "asked_at": None, "follow_up_of": row.get("follow_up_of"),
                        "created_at": row.get("ts"), "items": [], "session_status": "CLOSED", "legacy": True}
                elif typ == "sb.draw_completed":
                    group = self.groups.get((sid, row.get("draw_id")))
                    if group is not None:
                        group["items"].append({"tool": row.get("tool"), "raw": deepcopy(row.get("raw")), "formatted": row.get("formatted") or "", "status": "completed"})
                elif typ == "sb.note":
                    session["notes"].append({"id": "legacy-note-" + digest(row)[:16], "text": row.get("text") or "", "ts": row.get("ts"), "sidebar_session_id": sid})
                elif typ == "sb.import_sent":
                    group = self.groups.get((sid, row.get("draw_id")))
                    receipt = row.get("receipt")
                    if group is not None and isinstance(receipt, dict):
                        content = row.get("content") or (row.get("request") or {}).get("content") or {}
                        entry = {**deepcopy(receipt), "receipt": deepcopy(receipt), "into": row.get("into") or (row.get("request") or {}).get("into"),
                            "sentence": content.get("attitude") or "", "content": deepcopy(content), "legacy": True}
                        group.setdefault("receipts", []).append(entry)

    def _recover(self):
        for (sid, _gid), group in list(self.groups.items()):
            if group.get("session_status") == "DRAWING":
                group["session_status"] = "STOPPED"
                group["error"] = {"code": "DRAW_OUTCOME_UNCERTAIN", "detail": "上次抽取在完成落账前中断，不会自动重抽。"}
                self.sessions[sid]["status"] = "STOPPED"
        for thread in self.threads.values():
            for turn in thread.get("turns", []):
                if turn.get("status") in ACTIVE:
                    turn["status"] = "interrupted"
                    turn["error"] = {"code": "READING_INTERRUPTED", "detail": "上次解读中断，原符号保持；需要主动重试。", "outcome_uncertain": True}
                    if thread["sidebar_session_id"] not in self.blocked_sessions:
                        self._append(thread["subject_id"], thread["sidebar_session_id"], "reading.finished", {"thread_id": thread["thread_id"], "turn": turn})

    def _restore_receipts(self):
        # Legacy groups load after native receipt logs; attach their confirmed
        # receipts only in memory, never modify the legacy source file.
        for prior in self.requests.values():
            if prior.get("operation") != "import" or not prior.get("receipt"):
                continue
            req = prior["request"]
            group = self.groups.get((req["sidebar_session_id"], req["draw_id"]))
            if group is not None:
                receipt = {**deepcopy(prior["receipt"]), "receipt": deepcopy(prior["receipt"]), "into": req["into"],
                    "sentence": (req.get("content") or {}).get("attitude") or "", "content": deepcopy(req.get("content")), "target": deepcopy(prior.get("target"))}
                group["receipts"] = [r for r in group.get("receipts", []) if r.get("import_request_id") != req["import_request_id"]] + [receipt]

    def _default_subject(self, settings=None, *, requested_id=None):
        if os.environ.get("DND_PUBLIC_EDITION") == "1":
            return PUBLIC_SUBJECT
        settings = self.settings if settings is None else settings
        private_id = DEFAULT_SUBJECT['subject_id']
        if requested_id == private_id:
            return DEFAULT_SUBJECT
        with self.lock:
            if ((settings.get('sources') or {}).get('profile_dir')
                    or private_id in (settings.get('wordcard_pools') or {})
                    or any(row.get('subject_id') == private_id for row in settings.get('subject_bindings') or [])
                    or any(s['subject']['subject_id'] == private_id for s in self.sessions.values())):
                return DEFAULT_SUBJECT
            game = getattr(self.host, 'session', None)
            party = game.state.get('party') if game is not None else None
            private_names = (private_id, DEFAULT_SUBJECT['display_name'].casefold())
            if isinstance(party, dict) and any(
                    str(row.get('name') or key).casefold() in private_names
                    for key, row in party.items() if isinstance(row, dict)):
                return DEFAULT_SUBJECT
        return PUBLIC_SUBJECT

    def _subject(self, body):
        subject = body.get("subject")
        if subject is not None and not isinstance(subject, dict):
            raise HostError("VALIDATION", 422, "对象资料格式需要检查。")
        return ident(body.get("subject_id") or (subject or {}).get("subject_id") or self._default_subject()["subject_id"], "对象")

    def _session(self, body, *, must_open=False):
        subject = self._subject(body)
        sid = body.get("sidebar_session_id")
        if sid is not None:
            sid = ident(sid, "会话")
            session = self.sessions.get(sid)
        else:
            matches = [s for s in self.sessions.values() if s["subject"]["subject_id"] == subject and not s.get("legacy")]
            open_matches = [s for s in matches if s["status"] == "OPEN"]
            session = (open_matches or matches)[-1] if matches else None
        if session is None or session["subject"]["subject_id"] != subject:
            raise HostError("SPIRIT_SESSION_UNKNOWN", 404, "尚未找到这份侧栏会话。")
        if must_open and (session["status"] != "OPEN" or session.get("legacy")):
            raise HostError("SPIRIT_SESSION_STOPPED", 409, "这份会话已收好或停住，请新开一份继续记录。")
        return session

    def _group(self, body):
        session = self._session(body)
        gid = ident(body.get("draw_id"), "抽取")
        group = self.groups.get((session["sidebar_session_id"], gid))
        if group is None:
            raise HostError("SPIRIT_DRAW_UNKNOWN", 404, "尚未找到这组原始符号。")
        return session, group

    def _latest(self, sid):
        latest = {}
        for (session_id, _gid), group in self.groups.items():
            if session_id != sid or group.get("is_packet") or group.get("error") or group.get("session_status") in ("DRAWING", "STOPPED"):
                continue
            for item in group["items"]:
                if item.get("status") == "completed":
                    latest[item["tool"]] = {**deepcopy(item), "draw_id": group["draw_id"]}
        return latest

    def _replay(self, subject, rid, signature):
        prior = self.requests.get((subject, rid))
        if prior and prior["signature"] != signature:
            raise HostError("SPIRIT_REQUEST_REUSED", 409, "这个请求标识已用于另一份内容。", request_id=rid)
        return prior

    def status(self):
        return self._status(self.settings)

    def _status(self, settings):
        with self.host.lock, self.lock:
            tool_status = self.tools.status()
            subject = self._default_subject(settings)
            active = next((s for s in reversed(list(self.sessions.values())) if s["subject"]["subject_id"] == subject["subject_id"] and s["status"] == "OPEN" and not s.get("legacy") and s.get('origin', {}).get('kind') != 'human_report'), None)
            role = ((self.host.host_config or {}).get("roles") or {}).get("reading")
            providers = {p.get("id"): p for p in (self.host.host_config or {}).get("providers", []) if isinstance(p, dict)}
            provider = providers.get((role or {}).get("provider"), {}) if isinstance(role, (dict, type(None))) else {}
            reading_model = {"provider_id": (role or {}).get("provider") if isinstance(role, (dict, type(None))) else None,
                "kind": provider.get("kind") if role else "claude_cli", "model": (role or {}).get("model") if isinstance(role, (dict, type(None))) else None,
                "configured": role is not None, "default_cli": role is None}
            return {"ok": True, "contract": "spirit/1", **deepcopy(tool_status), "packages": self.packages.status(),
                    'response_subjects': self._response_subjects(settings), 'pending_human_decision': self._human_decision(),
                    'subject_bindings_revision': int(settings.get('subject_bindings_revision') or 0),
                    'wordcards': self._wordcard_view(subject['subject_id'], settings, include_cards=False),
                    "settings": {key: deepcopy(settings.get(key, {})) for key in ('sources', 'reading')},
                    "reading_model": reading_model, "subject": deepcopy(subject), "active_session_id": active["sidebar_session_id"] if active else None}

    def _settings_prior(self, operation, body):
        rid = ident(body.get('request_id'), '请求')
        previous = (self.settings.get('source_requests') or {}).get(rid)
        if previous is not None:
            if previous.get('operation') != operation or previous.get('body') != body:
                raise HostError('SPIRIT_REQUEST_REUSED', 409, '原操作编号已用于另一份设置；请完成原操作。', request_id=rid)
            return deepcopy(previous['result'])
        return None

    def _save_source_setting(self, operation, body, candidate, result):
        rid = body['request_id']
        result = {'ok': True, 'request_id': rid, **result}
        candidate.setdefault('source_requests', {})[rid] = {'operation': operation, 'body': deepcopy(body), 'result': deepcopy(result)}
        try:
            atomic_json(self.settings_path, candidate)
        except OSError as exc:
            raise HostError('SPIRIT_SETTINGS_WRITE_PENDING', 503,
                            '原设置结果待确认；保留原内容和操作编号，完成同一次保存。',
                            request_id=rid, result_status='unknown') from exc
        self.settings = candidate
        return result

    def _binding_for(self, s, subject_id, settings=None, snapshot=None):
        settings = self.settings if settings is None else settings
        rows = [row for row in settings.get('subject_bindings', []) if row.get('subject_id') == subject_id
                and row.get('game_id') == s.game_id]
        if snapshot is not None:
            rows = [row for row in rows if row.get('binding_id') == snapshot.get('binding_id')
                    and row.get('revision') == snapshot.get('version', snapshot.get('revision'))]
        if not rows:
            return None
        row = deepcopy(rows[-1])
        matches = [(name, unit) for name, unit in (s.state.get('party') or {}).items()
                   if isinstance(unit, dict) and unit.get('entity_id') == row['actor_id'] and unit.get('public_view') is not False]
        if len(matches) != 1:
            return None
        row.update(actor_label=matches[0][0], branch_id=s.branch_id)
        return row

    def bind_subject(self, body):
        keys = {'request_id', 'subject_id', 'actor_id', 'game_id', 'branch_id', 'expected_scene_id', 'expected_revision'}
        if not isinstance(body, dict) or set(body) != keys:
            raise HostError('VALIDATION', 422, '绑定需要明确对象、实际角色、目标范围与版本。')
        with self.host.lock, self.lock:
            prior = self._settings_prior('bind_subject', body)
            if prior is not None:
                return prior
            s = self._check_target(body, required=True)
            sid = ident(body['subject_id'], '符号对象')
            subject = self._default_subject(requested_id=sid)
            if sid != subject['subject_id']:
                raise HostError('SPIRIT_PROFILE_UNAVAILABLE', 409, '这位对象尚没有自己的符号资料来源。')
            current = int(self.settings.get('subject_bindings_revision') or 0)
            if type(body['expected_revision']) is not int or body['expected_revision'] != current:
                raise HostError('SPIRIT_BINDING_VERSION_CONFLICT', 409, '对象绑定已变化；请保留选择并重新读取。', current_revision=current)
            aid = ident(body['actor_id'], '实际角色')
            matches = [(name, unit) for name, unit in (s.state.get('party') or {}).items()
                       if isinstance(unit, dict) and unit.get('entity_id') == aid and unit.get('public_view') is not False]
            if len(matches) != 1:
                raise HostError('SPIRIT_SUBJECT_MISMATCH', 409, '请选择当前局实际存在的游戏角色。')
            binding = {'binding_id': 'sb-' + uuid.uuid4().hex, 'revision': current + 1,
                       'subject_id': sid, 'game_id': s.game_id, 'branch_id': s.branch_id,
                       'actor_id': aid, 'actor_label': matches[0][0], 'source_display_name': subject['display_name'],
                       'profile_id': (getattr(self.tools, 'profile', {}) or {}).get('profile_id'),
                       'bound_at': {'scene_id': (s.scene or {}).get('scene_id'), 'seq': s.last_seq()}, 'created_at': now()}
            candidate = deepcopy(self.settings)
            candidate['subject_bindings_revision'] = current + 1
            candidate.setdefault('subject_bindings', []).append(binding)
            result = {**self._status(candidate), 'subject_binding': deepcopy(binding)}
            return self._save_source_setting('bind_subject', body, candidate, result)

    def subject_binding_candidate(self, s, subject, identity, source_branch, symbol_id, snapshot=None):
        if not isinstance(identity, dict):
            return None
        subject_id = identity.get('subject_id')
        if subject_id != self._default_subject(requested_id=subject_id)['subject_id']:
            return None
        if snapshot is not None and snapshot.get('source') != 'spirit.subject_bindings':
            return None
        row = self._binding_for(s, subject_id, snapshot=snapshot)
        if row is None or ('profile_id' in identity and identity['profile_id'] != row.get('profile_id')):
            return None
        if subject not in (row['source_display_name'], row['actor_label']):
            return None
        binding = {'schema': 'symbol-game-binding/1', 'source': 'spirit.subject_bindings', 'version': row['revision'],
                   'binding_id': row['binding_id'], 'subject_id': row['subject_id'], 'actor_id': row['actor_id'],
                   'actor_ref': 'party:' + row['actor_label'], 'game_id': s.game_id,
                   'source_branch_id': source_branch, 'symbol_event_id': symbol_id, 'mode': 'explicit'}
        if row.get('profile_id'):
            binding['profile_id'] = row['profile_id']
        return {'actor_name': row['actor_label'], 'subject': subject, 'binding': binding}

    def _wordcard_view(self, subject_id, settings=None, include_cards=True):
        if subject_id != self._default_subject(settings, requested_id=subject_id)['subject_id']:
            raise HostError('SPIRIT_PROFILE_UNAVAILABLE', 409, '请先选择这位对象实际绑定的符号资料来源。')
        settings = self.settings if settings is None else settings
        pool = (settings.get('wordcard_pools') or {}).get(subject_id)
        cards = deepcopy(pool['cards']) if pool else deepcopy(getattr(self.tools, 'wordcards', []))
        result = {'ok': True, 'schema': 'spirit-wordcards/1', 'subject_id': subject_id,
                  'revision': int(pool.get('revision') or 0) if pool else 0,
                  'origin': 'personal' if pool else 'profile' if cards else 'unconfigured',
                  'count': len(cards), 'editable': True}
        if include_cards:
            result['cards'] = cards
        return result

    def wordcards(self, subject_id=None):
        with self.host.lock, self.lock:
            if subject_id is None:
                subject_id = self._default_subject()['subject_id']
            return self._wordcard_view(ident(subject_id, '字卡对象'))

    def save_wordcards(self, body):
        if not isinstance(body, dict) or set(body) != {'request_id', 'subject_id', 'expected_revision', 'cards'}:
            raise HostError('VALIDATION', 422, '字卡保存需要对象、原操作编号、版本和完整卡片列表。')
        with self.host.lock, self.lock:
            prior = self._settings_prior('wordcards', body)
            if prior is not None:
                return prior
            sid = ident(body['subject_id'], '字卡对象')
            previous = self._wordcard_view(sid)
            if type(body['expected_revision']) is not int or body['expected_revision'] != previous['revision']:
                raise HostError('SPIRIT_WORDCARDS_VERSION_CONFLICT', 409, '字卡池已有新版本；请保留草稿后重新读取。',
                                current_revision=previous['revision'])
            cards = body['cards']
            if (not isinstance(cards, list) or len(cards) < 3
                    or not all(isinstance(card, str) and card.strip() for card in cards) or len(set(cards)) != len(cards)):
                raise HostError('SPIRIT_WORDCARDS_INVALID', 422, '请提供至少三张不重复的非空字卡。')
            if self._injected_tools:
                if not callable(getattr(self.tools, 'set_wordcards', None)):
                    raise HostError('SPIRIT_WORDCARDS_UNAVAILABLE', 409, '当前资料适配器没有可保存的字卡池。')
                replacement = self.tools
            else:
                from .spirit_tools import SpiritTools
                replacement = SpiritTools(self.settings.get('sources', {}).get('profile_dir'), state_dir=self.root / 'channel',
                                          wordcards_override=cards)
            candidate = deepcopy(self.settings)
            saved = {'revision': previous['revision'] + 1, 'cards': deepcopy(cards), 'created_at': now()}
            versions = deepcopy(((candidate.get('wordcard_pools') or {}).get(sid) or {}).get('versions', []))
            candidate.setdefault('wordcard_pools', {})[sid] = {**saved, 'versions': [*versions, deepcopy(saved)]}
            result = self._save_source_setting('wordcards', body, candidate, self._wordcard_view(sid, candidate))
            if self._injected_tools:
                replacement.set_wordcards(cards)
            self.tools = replacement
            return result

    def configure(self, body):
        from .spirit_tools import SpiritTools
        with self.host.lock, self.lock:
            if any(token for token in self.tokens.values()):
                raise HostError("SPIRIT_BUSY", 409, "请等当前解读完成或取消后再更换符号资料。")
            candidate = deepcopy(self.settings)
            if "sources" in body:
                if not isinstance(body["sources"], dict) or set(body["sources"]) - {"profile_dir"}:
                    raise HostError("VALIDATION", 422, "本地来源只接受 profile_dir。")
                profile = body["sources"].get("profile_dir")
                if profile is not None:
                    profile = text(profile, "资料目录", maximum=2048)
                    if not Path(profile).is_absolute():
                        raise HostError("VALIDATION", 422, "请选择本地资料的完整路径。")
                candidate["sources"] = {"profile_dir": profile}
            if "reading" in body:
                selection = body["reading"]
                if not isinstance(selection, dict) or set(selection) - {"provider", "model"}:
                    raise HostError("VALIDATION", 422, "解读模型设置格式需要检查。")
                candidate["reading"] = {k: text(v, "模型设置", maximum=256) for k, v in selection.items() if v is not None}
            pool = (candidate.get('wordcard_pools') or {}).get(self._default_subject(candidate)['subject_id'])
            replacement = self.tools if self._injected_tools else SpiritTools(candidate.get("sources", {}).get("profile_dir"), state_dir=self.root / "channel",
                wordcards_override=deepcopy(pool['cards']) if pool else None)
            atomic_json(self.settings_path, candidate)
            self.settings, self.tools = candidate, replacement
            return self.status()

    def channel(self, body):
        with self.host.lock, self.lock:
            self.tools.set_channel(body.get("state"))
            return self.status()

    def _spread(self, method, *args):
        with self.lock:
            if self.stopped and method in ("save", "recover"):
                raise HostError("SPIRIT_STOPPING", 409, "侧栏正在收好，请稍后再保存牌阵。")
            try:
                return getattr(self.spreads, method)(*args)
            except SpreadError as exc:
                raise HostError(exc.code, exc.status, exc.detail) from exc
            except OSError as exc:
                raise HostError("SPREAD_LIBRARY_UNAVAILABLE", 503, "本机牌阵文件暂时无法读取，原件保留。") from exc

    def spreads_list(self):
        return self._spread("list")

    def spreads_read(self, selection):
        return {"ok": True, "spread": self._spread("resolve", selection)}

    def spreads_save(self, body):
        return self._spread("save", body)

    def spreads_status(self, request_id):
        return self._spread("status", request_id)

    def spreads_recover(self, body):
        return self._spread("recover", body)

    def _response_subjects(self, settings=None):
        """Actual party IDs and recorded subjects; no guessed cross-source merge."""
        available = any(row.get('available') for row in self.tools.status().get('tools', []))
        profile_subject = self._default_subject(settings)
        profile_id = profile_subject['subject_id']
        result = [dict(profile_subject, source_kind='configured_profile', can_report=True, can_draw=available,
                       draw_subject_id=profile_id, draw_reason=None if available else '本地符号资料尚未就绪。')]
        s = self.host.session
        if s is not None:
            binding = self._binding_for(s, profile_id, settings)
            result[0].update(binding=deepcopy(binding), actor_label=(binding or {}).get('actor_label'))
            from .party_control import roster
            for actor in roster(s.state):
                if actor['can_view']:
                    aid = actor['actor_id']
                    bound = binding is not None and binding['actor_id'] == aid
                    result.append({'subject_id': aid, 'actor_id': aid, 'display_name': actor['name'],
                        'game_id': s.game_id, 'source_kind': 'game_party', 'can_report': True, 'can_draw': bound and available,
                        'binding': deepcopy(binding) if bound else None, 'actor_label': actor['name'],
                         'draw_subject_id': profile_id if bound else None,
                        'draw_reason': None if bound and available else '本地符号资料尚未就绪。' if bound else '尚未将符号资料对象绑定到这位游戏角色。'})
        seen = {(row['subject_id'], row.get('game_id')) for row in result}
        for session in self.sessions.values():
            subject = session['subject']; key = (subject['subject_id'], subject.get('game_id'))
            if key not in seen:
                result.append({**deepcopy(subject), 'source_kind': 'recorded_subject',
                    'can_report': not bool(subject.get('actor_id')), 'can_draw': False})
                seen.add(key)
        return result

    def _human_decision(self):
        s = self.host.session
        helper = getattr(self.host, 'runtime_intents', None)
        if s is None or helper is None:
            return None
        row = helper._combat_row(s) or {}
        current = (row.get('generations') or {}).get(row.get('current')) or {}
        decision = current.get('decision') or {}
        if current.get('phase') != 'awaiting_decision' or not decision.get('decision_id'):
            return None
        return {'decision_id': decision['decision_id'], 'actor_id': row.get('actor_id'),
            'subject_id': row.get('actor_id'), 'summary': decision.get('summary'),
            'game_id': s.game_id, 'branch_id': s.branch_id, 'expected_scene_id': (s.scene or {}).get('scene_id')}

    def _report_subject(self, body):
        sid = self._subject(body); actor_id = body.get('actor_id')
        if actor_id is not None:
            s = self._check_target(body, required=True)
            matches = [(name, unit) for name, unit in (s.state.get('party') or {}).items()
                       if isinstance(unit, dict) and unit.get('entity_id') == actor_id and unit.get('public_view') is not False]
            if len(matches) != 1 or sid != actor_id:
                raise HostError('SPIRIT_SUBJECT_MISMATCH', 409, '人工转述只绑定所选的实际同伴，不变更角色身份。')
            return {'subject_id': actor_id, 'actor_id': actor_id, 'game_id': s.game_id,
                    'display_name': matches[0][0], 'source_kind': 'game_party'}
        profile_subject = self._default_subject(requested_id=sid)
        if sid == profile_subject['subject_id']:
            return dict(profile_subject, source_kind='configured_profile')
        known = [s['subject'] for s in self.sessions.values() if s['subject']['subject_id'] == sid and not s['subject'].get('actor_id')]
        if not known:
            raise HostError('SPIRIT_SUBJECT_UNKNOWN', 409, '请选择已有真实来源的对象；不把旧记录改归当前同伴。')
        return deepcopy(known[-1])

    def open_session(self, body):
        with self.host.lock, self.lock:
            if self.stopped:
                raise HostError("SPIRIT_STOPPING", 409, "侧栏正在收好。")
            subject = self._subject(body)
            origin = body.get('origin') or {'kind': 'free'}
            human = isinstance(origin, dict) and origin.get('kind') == 'human_report'
            report_subject = self._report_subject(body) if human else None
            profile_subject = self._default_subject(requested_id=subject)
            if not human and subject != profile_subject["subject_id"]:
                raise HostError("SPIRIT_SUBJECT_MISMATCH", 422, f"当前已接入的本地工具属于 {profile_subject['display_name']}，其他对象的旧记录仍可回看。")
            for s in reversed(list(self.sessions.values())):
                if (s["subject"]["subject_id"] == subject and s["status"] == "OPEN" and not s.get("legacy")
                        and (s.get('origin', {}).get('kind') == 'human_report') == human
                        and (not human or s['subject'].get('game_id') == report_subject.get('game_id'))):
                    return deepcopy(s)
            origin = body.get("origin") or {"kind": "free"}
            if not isinstance(origin, dict) or origin.get("kind") not in ("game_ask", "free", 'human_report'):
                raise HostError("VALIDATION", 422, "会话来源需要检查。")
            s = {"ok": True, "sidebar_session_id": "sp-" + uuid.uuid4().hex, "subject": {"subject_id": subject,
                 "display_name": profile_subject["display_name"]},
                 "status": "OPEN", "opened_at": now(), "origin": {"kind": origin["kind"]}}
            if human:
                s['subject'] = report_subject
            self._append(subject, s["sidebar_session_id"], "session.opened", s)
            return deepcopy(s)

    def close_session(self, body):
        with self.lock:
            s = self._session(body)
            if s.get("legacy") or s["status"] == "CLOSED":
                return deepcopy(s)
            for job_id, job in self.jobs.items():
                if self.threads[job["thread_id"]]["sidebar_session_id"] == s["sidebar_session_id"] and job_id in self.tokens:
                    self.tokens[job_id].cancel()
            self._append(s["subject"]["subject_id"], s["sidebar_session_id"], "session.closed", {"status": "CLOSED"})
            return deepcopy(s)

    def draw(self, body):
        subject, rid = self._subject(body), ident(body.get("request_id"), "请求")
        signature = digest({"op": "draw", "body": body})
        with self.lock:
            prior = self._replay(subject, rid, signature)
            if prior:
                return deepcopy(self.groups[(prior["sid"], prior["id"])])
            s = self._session(body, must_open=True)
            if s.get('origin', {}).get('kind') == 'human_report' or subject != self._default_subject(requested_id=subject)['subject_id']:
                raise HostError('SPIRIT_PROFILE_UNAVAILABLE', 409, '这个对象只接人工转述；没有借用其他同伴的符号通道。')
            tool = text(body.get("tool"), "工具", maximum=64)
            available = {t["id"]: t for t in self.tools.status()["tools"]}
            if tool not in available:
                raise HostError("SPIRIT_TOOL_UNKNOWN", 422, "这个工具尚未登记。")
            if not available[tool].get("available"):
                raise HostError("SPIRIT_TOOL_UNAVAILABLE", 409, available[tool].get("reason") or "这个工具的本地资料尚未就绪。")
            if "preset" in body and "preset_id" in body or "preset_id" in body and body["preset_id"] != "lite_six":
                raise HostError("SPREAD_INVALID", 422, "请从本机牌阵库选择一个完整版本。")
            if tool != "tarot" and ("preset" in body or "preset_id" in body):
                raise HostError("SPREAD_INVALID", 422, "牌阵选择仅用于塔罗主牌；其他工具保持原有方式。")
            preset = None
            latest = self._latest(s["sidebar_session_id"])
            if tool == "tarot":
                selection = body.get("preset", {key: BUILTIN[key] for key in ("id", "version", "hash")})
                preset = self._spread("resolve", selection)
            elif tool == "supplement":
                parent = ((latest.get("tarot") or {}).get("raw") or {}).get("preset_snapshot")
                if parent is not None:
                    try:
                        preset = validate_snapshot(parent)
                    except SpreadError as exc:
                        raise HostError(exc.code, exc.status, exc.detail) from exc
            group = {"ok": True, "draw_id": "dr-" + uuid.uuid4().hex, "sidebar_session_id": s["sidebar_session_id"],
                "subject": deepcopy(s["subject"]), "question": text(body.get("question"), "问题"), "situation": text(body.get("situation"), "处境"),
                "preset_id": "lite_six", "ask_ref": body.get("ask_ref"), "asked_at": deepcopy(body.get("asked_at")),
                "origin": {"kind": "game_ask" if body.get("ask_ref") or body.get("asked_at") else "free"}, "follow_up_of": body.get("follow_up_of"), "created_at": now(), "items": [],
                "session_status": "DRAWING", "request_id": rid}
            if preset is not None:
                group.update(preset_id=preset["id"], preset_snapshot=deepcopy(preset))
            if body.get('anchored_field') is not None:
                group['anchored_field'] = ident(body['anchored_field'], '原决定')
            payload = {"group": group, "request_id": rid, "signature": signature}
            self._append(subject, s["sidebar_session_id"], "draw.started", payload)
            try:
                item = (self.tools.draw(tool, latest, preset=preset) if tool == "tarot" and preset["id"] != "lite_six"
                        else self.tools.draw(tool, latest))
                if tool == "tarot":
                    item = deepcopy(item)
                    item.setdefault("raw", {})["preset_snapshot"] = deepcopy(preset)
                group["items"] = [deepcopy(item)]
                group["session_status"] = "OPEN"
                self._append(subject, s["sidebar_session_id"], "draw.completed", {**payload, "group": group})
            except Exception as exc:
                group["session_status"] = "STOPPED"
                group["error"] = {"code": getattr(exc, "code", "DRAW_OUTCOME_UNCERTAIN"), "detail": "本次抽取未可靠完成，已停住；不会自动重抽。"}
                self.groups[(s["sidebar_session_id"], group["draw_id"])] = deepcopy(group)
                s["status"] = "STOPPED"
                if s["sidebar_session_id"] not in self.blocked_sessions:
                    self._append(subject, s["sidebar_session_id"], "draw.failed", {**payload, "group": group})
                raise HostError("DRAW_OUTCOME_UNCERTAIN", 409, group["error"]["detail"], request_id=rid) from exc
            return deepcopy(group)

    def note(self, body):
        subject, rid = self._subject(body), ident(body.get("request_id"), "请求")
        signature = digest({"op": "note", "body": body})
        with self.host.lock, self.lock:
            prior = self._replay(subject, rid, signature)
            if prior:
                return deepcopy(prior["response"])
            s = self._session(body, must_open=True)
            value = text(body.get("text"), "笔记")
            if not value:
                raise HostError("VALIDATION", 422, "先写下一笔。")
            note = {"ok": True, "id": "nt-" + uuid.uuid4().hex, "text": value, "ts": now(), "sidebar_session_id": s["sidebar_session_id"]}
            if body.get('source_kind') == 'human_report':
                if s.get('origin', {}).get('kind') != 'human_report':
                    raise HostError('SPIRIT_REPORT_SOURCE', 409, '人工原话需要对应的人工转述记录，不使用抽取来源。')
                target = self._check_target(body, required=bool(s['subject'].get('actor_id')))
                if s['subject'].get('actor_id'):
                    actual = self._report_subject({**body, 'actor_id': s['subject']['actor_id']})
                    if actual['game_id'] != s['subject'].get('game_id'):
                        raise HostError('SPIRIT_CONTEXT_CHANGED', 409, '这份同伴记录属于另一份手札。')
                anchor = body.get('anchored_field')
                if anchor is not None:
                    current = self._human_decision()
                    if (not current or anchor != current['decision_id']
                            or s['subject'].get('actor_id') != current['actor_id']):
                        raise HostError('COMPANION_DECISION_BINDING', 409, '只可明确绑定所选同伴当前真实等待的决定。')
                note.update(source_kind='human_report', note_id=note['id'], subject=deepcopy(s['subject']),
                    target=({'game_id': target.game_id, 'branch_id': target.branch_id,
                             'expected_scene_id': (target.scene or {}).get('scene_id')} if target is not None else None),
                    anchored_field=anchor)
            self._append(subject, s["sidebar_session_id"], "note.saved", {"note": note, "request_id": rid, "signature": signature})
            return deepcopy(note)

    def packet(self, body):
        with self.lock:
            s = self._session(body)
            sid = s["sidebar_session_id"]
            latest = self._latest(sid)
            groups = [g for (session_id, _gid), g in self.groups.items() if session_id == sid and not g.get("is_packet") and g["items"]]
            source = groups[-1] if groups else {}
            question = text(body.get("question"), "问题", default=source.get("question") or "")
            result = self.tools.packet(latest, {"subject": s["subject"]["display_name"], "question": question,
                "timestamp": source.get("created_at") or s["opened_at"], "session_id": sid})
            components = {k: v["draw_id"] for k, v in latest.items() if any(i["tool"] == k for i in result["items"])}
            packet_id = "pk-" + digest({"sid": sid, "components": components, "question": question, "raw": result.get("raw")})[:32]
            group = {"ok": True, **deepcopy(result), "draw_id": packet_id, "sidebar_session_id": sid, "subject": deepcopy(s["subject"]),
                "question": question, "situation": source.get("situation") or "", "ask_ref": source.get("ask_ref"), "asked_at": deepcopy(source.get("asked_at")),
                "origin": deepcopy(source.get("origin") or s.get("origin")), "component_draw_ids": components, "is_packet": True,
                "created_at": source.get("created_at") or s["opened_at"], "session_status": s["status"]}
            if source.get('anchored_field') is not None:
                group['anchored_field'] = source['anchored_field']
            preset = ((latest.get("tarot") or {}).get("raw") or {}).get("preset_snapshot")
            if preset is not None:
                group.update(preset_id=preset["id"], preset_snapshot=deepcopy(preset))
            if group['items']:
                group = self._materials(group)
            if group['items'] and (sid, packet_id) not in self.groups:
                if s.get("legacy"):
                    raise HostError("SPIRIT_LEGACY_PACKET", 409, "旧记录保持原样；可直接选择原记录解读，不在旧会话新建聚合。")
                self._append(s["subject"]["subject_id"], sid, "packet.saved", {"group": group})
            return deepcopy(self.groups.get((sid, packet_id), group))

    def _materials(self, group):
        from .spirit_materials import snapshot
        try:
            # An individual supplement keeps its recorded parent, never the latest tarot.
            supplement = next((i for i in group.get('items', []) if i.get('tool') == 'supplement' and i.get('status') == 'completed'), None)
            if supplement is not None and not any(i.get('tool') == 'tarot' for i in group['items']):
                parent_id = supplement.get('parent_tarot_id')
                parent = self.groups.get((group['sidebar_session_id'], parent_id)) or {}
                tarot = next((i for i in parent.get('items', []) if i.get('tool') == 'tarot' and i.get('status') == 'completed'), None)
                if tarot is not None:
                    group = {**deepcopy(group), 'items': [deepcopy(tarot), *deepcopy(group['items'])],
                        'component_draw_ids': {'tarot': parent_id, 'supplement': group['draw_id']}}
            return snapshot(group)
        except ValueError as exc:
            raise HostError('READING_MATERIALS', 422, str(exc)) from exc

    def _public_thread(self, thread):
        result = {k: deepcopy(v) for k, v in thread.items() if not k.startswith("_") and k != "packet"}
        for turn in result.get("turns", []):
            turn["can_revalidate"] = self._can_revalidate(thread, turn)
        return result

    @staticmethod
    def _can_revalidate(thread, turn):
        return bool(turn.get("status") == "failed" and (turn.get("error") or {}).get("code") == "READING_INCOMPLETE"
                    and isinstance(turn.get("raw_response"), str) and turn["raw_response"].strip() and thread.get("_prepared"))

    def history(self, subject=None):
        with self.host.lock, self.lock:
            subject = ident(self._default_subject()['subject_id'] if subject is None else subject, "对象")
            sessions = [deepcopy(s) for s in self.sessions.values() if s["subject"]["subject_id"] == subject]
            groups = [deepcopy(g) for g in self.groups.values() if g["subject"]["subject_id"] == subject]
            for source in [*groups, *(note for session in sessions for note in session.get('notes', []))]:
                source['receipts'] = [self.host.decorate_import_receipt(receipt) for receipt in source.get('receipts', [])]
            return {"ok": True, "sessions": sessions,
                "groups": groups,
                "notes": [deepcopy(n) for s in sessions for n in s.get("notes", [])],
                "threads": [self._public_thread(t) for t in self.threads.values() if t["subject_id"] == subject],
                "legacy_count": sum(bool(s.get("legacy")) for s in sessions)}

    def copy(self, body):
        with self.lock:
            thread_id = body.get("thread_id")
            if thread_id:
                thread = self._thread(body)
                parts = [thread["packet"].get("formatted") or "", "问题：" + thread["question"]]
                for i, turn in enumerate(thread.get("turns", []), 1):
                    parts += [f"\n—— 解读 · 第 {i} 轮 ——", "你：" + (turn.get("message") or "请解读这一组。"),
                              turn.get("natural_answer") or (turn.get("error") or {}).get("detail") or turn["status"]]
                    if turn.get("context_note"):
                        parts.append("你的新增语境：" + turn["context_note"])
                    if turn.get("answer_text") != turn.get("natural_answer") and turn.get("answer_text"):
                        parts.append(turn["answer_text"])
                    if turn.get("analysis"):
                        parts += ["完整分析：", json.dumps(turn["analysis"], ensure_ascii=False, indent=2)]
                return {"ok": True, "text": "\n".join(parts)}
            if body.get("draw_id"):
                _s, group = self._group(body)
                formatted = group.get("formatted") or "\n\n".join(i.get("formatted") or "" for i in group["items"])
                headers = ["对象：" + group["subject"]["display_name"], "时间：" + (group.get("created_at") or "未记录"), "问题：" + group["question"]]
                if group.get("situation"):
                    headers.append("处境：" + group["situation"])
                return {"ok": True, "text": "\n".join(headers) + "\n\n" + formatted}
            p = self.packet(body)
            if not p.get('items'):
                raise HostError('READING_MATERIALS', 422, '这份记录还没有可解读的已有材料。')
            return {"ok": True, "text": p["formatted"]}

    def export(self, body):
        copied = self.copy(body)
        ref = body.get("thread_id") or body.get("draw_id") or body.get("sidebar_session_id") or "packet"
        return {**copied, "filename": "符号记录-" + ident(ref) + ".txt"}

    def _check_target(self, body, *, required=False):
        s = self.host.session
        keys = ("game_id", "branch_id", "expected_scene_id")
        if required and not all(k in body for k in keys):
            raise HostError("SPIRIT_TARGET_REQUIRED", 422, "请确认要带入的局、分支与场景。")
        if s is None:
            if required or any(body.get(k) is not None for k in keys):
                raise HostError("NO_GAME", 409, "当前没有打开这一局。")
            return None
        actual = {"game_id": s.game_id, "branch_id": s.branch_id, "expected_scene_id": (s.scene or {}).get("scene_id")}
        if any(k in body and body[k] != actual[k] for k in keys):
            raise HostError("SPIRIT_CONTEXT_CHANGED", 409, "当前局、分支或场景已变化，请核对后重新发起。")
        return s

    def _capture_context(self, body, group, question):
        with self.host.lock:
            mode = body.get("context_mode") or ("game" if body.get("game_id") or (group.get("origin") or {}).get("kind") == "game_ask" else "free")
            if mode not in ("game", "free"):
                raise HostError("VALIDATION", 422, "语境模式需要为当前游戏或自由提问。")
            s = None if mode == "free" else self._check_target(body)
            context = {"mode": mode,
                       "game_id": None, "branch_id": None, "scene_id": None, "location_id": None, "at_seq": None,
                       "beat_id": None, "question": question, "context_note": text(body.get("context_note"), "补充语境", maximum=24000),
                       "events": [], "party": [], "captured_at": now()}
            if s is not None:
                asked = body.get("asked_at") if isinstance(body.get("asked_at"), dict) else group.get("asked_at") or {}
                cutoff = asked.get("at_seq") if asked.get("at_seq") is not None else s.last_seq()
                if type(cutoff) is not int or cutoff < 0 or cutoff > s.last_seq():
                    raise HostError("SPIRIT_CONTEXT_CHANGED", 409, "这份问题的场景位置无法在当前记录中核对。")
                effective = [e for e in s.effective_view() if int(e.get("seq") or 0) <= cutoff]
                beat_id = asked.get("beat_id")
                if beat_id and not any(e.get("beat_id") == beat_id or (e.get("payload") or {}).get("beat_id") == beat_id for e in effective):
                    raise HostError("SPIRIT_CONTEXT_CHANGED", 409, "这份问题对应的正文已不在当前有效记录里。")
                context.update(game_id=s.game_id, branch_id=s.branch_id, at_seq=cutoff, beat_id=beat_id)
                for e in effective:
                    p = e.get("payload") or {}
                    if e.get("type") == "scene.entered":
                        context["scene_id"] = e.get("scene_id") or p.get("scene_id")
                        context["location_id"] = p.get("location_id")
                    elif e.get("type") == "scene.left":
                        context["scene_id"] = None
                    if e.get("type") == "narration.rendered":
                        value = p.get("prose") or p.get("text")
                    elif e.get("type") == "player.action" and p.get("kind") != "ui":
                        value = p.get("text")
                    else:
                        continue
                    if isinstance(value, str) and value.strip():
                        context["events"].append({"event_id": e.get("event_id"), "seq": e.get("seq"), "type": e["type"], "text": value[:16000]})
                context["events"] = context["events"][-12:]
                from .persona_resolver import resolve_member_persona
                party = s.state.get("party") or {}
                party_entries = []
                if isinstance(party, dict):
                    for k, v in party.items():
                        if isinstance(v, dict):
                            party_entries.append((str(v.get("name") or k), v))
                else:
                    for v in party:
                        if isinstance(v, dict) and v.get("name"):
                            party_entries.append((str(v.get("name")), v))
                party_source = s.state.get("party_source")
                source_members = (party_source.get("members") or {}) if isinstance(party_source, dict) else {}
                base = Path(self.host.party_dir()).resolve()
                seed_names = ("Ada", "Leon") if os.environ.get("DND_PUBLIC_EDITION") == "1" else ("Ada", "Leon")
                seed_entities = dict(zip(("entity-000001", "entity-000002"), seed_names))
                for name, unit_row in party_entries:
                    eid = unit_row.get("entity_id")
                    src_member = (source_members.get(eid) if eid and isinstance(source_members, dict) else None)
                    if src_member is None and isinstance(source_members, dict):
                        src_member = next((m for m in source_members.values()
                                           if isinstance(m, dict) and m.get("name") == name), None)
                    persona_obj = None
                    if isinstance(src_member, dict) and src_member.get("persona"):
                        persona_obj = src_member.get("persona")
                    elif unit_row.get("persona"):
                        persona_obj = unit_row.get("persona")
                    elif isinstance(src_member, dict):
                        src_info = src_member.get("source") or {}
                        seed_hint = src_info.get("source_name") or seed_entities.get(src_info.get("source_entity_id"))
                        if seed_hint:
                            persona_obj = {"base_source": f"party/{str(seed_hint).lower()}.md"}
                    if persona_obj is not None:
                        resolved = resolve_member_persona(str(base), name=name, persona_obj=persona_obj)
                        if resolved:
                            context["party"].append({"name": name, "text": resolved[:65536]})
                            continue
                    if not re.fullmatch(r"[A-Za-z0-9 _.-]{1,100}", name) or ".." in name:
                        context["party"].append({"name": name, "text": "已确认的队伍成员。"}); continue
                    card = base / (name.lower() + ".md")
                    if card.is_file() and card.resolve().parent == base and card.stat().st_size <= 100000:
                        content = card.read_text(encoding="utf-8")
                        lines = content.splitlines()
                        split = next((i for i, line in enumerate(lines) if line.strip() == "---"), -1)
                        content = "\n".join(lines[split + 1:]) if split >= 0 else content
                        context["party"].append({"name": name, "text": content.strip()})
                    else:
                        context["party"].append({"name": name, "text": "已确认的队伍成员；本轮未提供人物卡。"})
            visible = "\n\n".join(("玩家：" if e["type"] == "player.action" else "正文：") + e["text"] for e in context["events"])
            context["visible_text"] = visible
            context["summary"] = "\n".join(x for x in [context.get("location_id"), visible, context["context_note"]] if x)
            return context

    def _thread(self, body):
        tid = ident(body.get("thread_id"), "解读线程")
        thread = self.threads.get(tid)
        if thread is None or thread["subject_id"] != self._subject(body) or (body.get("sidebar_session_id") and thread["sidebar_session_id"] != body["sidebar_session_id"]):
            raise HostError("SPIRIT_THREAD_UNKNOWN", 404, "未找到这条解读对话。")
        if body.get("draw_id") and thread["draw_id"] != body["draw_id"]:
            raise HostError("SPIRIT_DRAW_MISMATCH", 409, "这条解读对应另一份原始符号。")
        return thread

    def submit_reading(self, body):
        subject, rid = self._subject(body), ident(body.get("request_id"), "请求")
        signature = digest({"op": "reading", "body": body})
        # No Host or sidebar lock while waiting for package installation. This
        # snapshot pins identities; expensive validation/Phase3 runs in worker.
        snapshot = None if body.get("thread_id") else self.packages.snapshot()
        # Acquire in global order. Freeze game context before releasing Host.
        with self.host.lock:
            with self.lock:
                if self.stopped:
                    raise HostError("SPIRIT_STOPPING", 409, "侧栏正在收好。")
                prior = self._replay(subject, rid, signature)
                if prior:
                    return self.get_reading(prior["id"])
                if body.get("thread_id"):
                    thread = self._thread(body)
                    self._check_target(body)
                    if any(t["status"] in ACTIVE for t in thread.get("turns", [])):
                        raise HostError("SPIRIT_READING_BUSY", 409, "这条对话正在解读，请等完成或取消。")
                    message = text(body.get("message"), "追问", maximum=24000)
                    if not message and not text(body.get("context_note"), "补充语境", maximum=24000):
                        raise HostError("VALIDATION", 422, "请写下追问或补充语境。")
                else:
                    session, group = self._group(body)
                    group = self._materials(group)
                    question = text(body.get("question"), "问题", default=group.get("question") or "")
                    if not question:
                        question = "请根据这组符号说明当前状态与可以支持的解释。"
                    context = self._capture_context(body, group, question)
                    thread = {"thread_id": "th-" + uuid.uuid4().hex, "subject_id": subject, "sidebar_session_id": session["sidebar_session_id"],
                        "draw_id": group["draw_id"], "question": question, "context": context, "packet": deepcopy(group),
                        'material_coverage': {**deepcopy(group['coverage']), 'complete': group['complete']},
                        "package_versions": {k: {field: v for field, v in entry.items() if field != "path"} for k, entry in snapshot.items()},
                        "created_at": now(), "turns": [], "_snapshot": snapshot}
                    self._append(subject, session["sidebar_session_id"], "reading.created", {"thread": thread})
                    thread = self.threads[thread["thread_id"]]
                    message = text(body.get("message"), "问题", maximum=24000) or question
                turn = {"turn_id": "tr-" + uuid.uuid4().hex, "job_id": "rd-" + uuid.uuid4().hex, "message": message,
                        "context_note": text(body.get("context_note"), "补充语境", maximum=24000), "status": "queued", "created_at": now()}
                self._append(subject, thread["sidebar_session_id"], "reading.started", {"thread_id": thread["thread_id"], "turn": turn,
                    "request_id": rid, "signature": signature})
                token = CancelToken()
                self.tokens[turn["job_id"]] = token
                config = deepcopy(self.host.host_config)
                settings = deepcopy(self.settings)
                job_id = turn["job_id"]
        if self.run_in_thread:
            worker = threading.Thread(target=self._run_reading, args=(job_id, token, config, settings), daemon=True, name="spirit-" + job_id)
            with self.lock:
                self.workers[job_id] = worker
            worker.start()
        else:
            self._run_reading(job_id, token, config, settings)
        return self.get_reading(job_id)

    def _turn(self, job_id):
        job = self.jobs.get(ident(job_id, "解读任务"))
        if job is None:
            raise HostError("SPIRIT_READING_UNKNOWN", 404, "未找到这次解读。")
        thread = self.threads[job["thread_id"]]
        turn = next(t for t in thread["turns"] if t["turn_id"] == job["turn_id"])
        return thread, turn

    def _run_reading(self, job_id, token, config, settings):
        with self.lock:
            thread, turn = self._turn(job_id)
            turn["status"] = "running"
            captured_thread, captured_turn = deepcopy(thread), deepcopy(turn)
        try:
            if token.cancelled:
                result = {"status": "cancelled", "error": {"code": "CANCELLED", "detail": "本轮解读已取消。"}}
            else:
                if "_prepared" not in captured_thread:
                    prepared = self.packages.prepare(captured_thread["packet"], snapshot=captured_thread["_snapshot"])
                    with self.lock:
                        self._append(captured_thread["subject_id"], captured_thread["sidebar_session_id"], "reading.prepared",
                                     {"thread_id": captured_thread["thread_id"], "prepared": prepared})
                    captured_thread["_prepared"] = prepared
                result = self.reader.run(captured_thread, captured_turn, captured_thread["_prepared"], token, config, settings)
        except Exception as exc:
            result = {"status": "failed", "error": {"code": getattr(exc, "code", "READING_FAILED"),
                "detail": getattr(exc, "detail", "解读暂未完成；原符号保持，请检查模型与资料配置。")}}
        with self.lock:
            thread, turn = self._turn(job_id)
            final = {**deepcopy(turn), **result, "finished_at": now()}
            if token.cancelled and final["status"] == "completed":
                final["status"] = "cancelled"
                final["error"] = {"code": "CANCELLED", "detail": "本轮解读已取消；回复只留记录，不可默认带入。"}
            try:
                self._append(thread["subject_id"], thread["sidebar_session_id"], "reading.finished", {"thread_id": thread["thread_id"], "turn": final})
            except HostError:
                turn["status"] = "interrupted"
                turn["error"] = {"code": "SPIRIT_WRITE_FAILED", "detail": "模型已返回但记录未可靠保存，不会自动重发。", "outcome_uncertain": True}
            finally:
                self.tokens.pop(job_id, None)
                self.workers.pop(job_id, None)

    def get_reading(self, job_id):
        with self.lock:
            thread, turn = self._turn(job_id)
            public_turn = {**deepcopy(turn), "can_revalidate": self._can_revalidate(thread, turn)}
            return {"ok": True, "job_id": job_id, "thread_id": thread["thread_id"], "turn_id": turn["turn_id"],
                    "status": turn["status"], "error": deepcopy(turn.get("error")), "turn": public_turn, "thread": self._public_thread(thread)}

    def revalidate_reading(self, job_id):
        with self.lock:
            thread, turn = self._turn(job_id)
            if not self._can_revalidate(thread, turn):
                raise HostError("READING_REVALIDATE_UNAVAILABLE", 409, "只有已保存完整回复但结构核验未过的轮次可重新核验；不会重发模型。")
            audit = {"at": now(), "validator": "spirit-reading/1-20261024.2", "previous_status": turn["status"],
                     "previous_error": deepcopy(turn.get("error")), "model_calls": 0, "random_draws": 0}
            final = deepcopy(turn)
            try:
                clean = parse_and_validate(turn["raw_response"], thread["_prepared"], thread["packet"], game_context=thread["context"]["mode"] == "game")
                final.update(clean)
                final["status"] = "completed"
                final["error"] = None
                audit["outcome"] = "completed"
            except HostError as exc:
                final["error"] = {"code": exc.code, "detail": exc.detail}
                audit.update(outcome="failed", error=deepcopy(final["error"]))
            final.setdefault("validation_history", []).append(audit)
            final["revalidated_at"] = audit["at"]
            self._append(thread["subject_id"], thread["sidebar_session_id"], "reading.revalidated", {"thread_id": thread["thread_id"], "turn": final})
            return self.get_reading(job_id)

    def cancel_reading(self, job_id):
        with self.lock:
            self._turn(job_id)
            token = self.tokens.get(job_id)
            if token:
                token.cancel()
            return self.get_reading(job_id)

    def human_source(self, body):
        """Read the immutable source fields, never the mutable import receipts."""
        with self.lock:
            session = self._session(body)
            note_id = ident(body.get('note_id'), '人工转述')
            note = next((n for n in session.get('notes', []) if n.get('id') == note_id), None)
            if note is None or note.get('source_kind') != 'human_report' or note.get('subject') != session['subject']:
                raise HostError('SPIRIT_REPORT_UNKNOWN', 404, '未找到属于这个对象的人工原话记录。')
            return {'note_id': note['id'], 'text': note['text'], 'ts': note['ts'],
                    'subject': deepcopy(note['subject']), 'target': deepcopy(note.get('target')),
                    'anchored_field': note.get('anchored_field')}

    def _human_import(self, body, s, rid):
        session = self._session(body)
        source = self.human_source(body)
        target = {'game_id': s.game_id, 'branch_id': s.branch_id, 'expected_scene_id': (s.scene or {}).get('scene_id')}
        if source['target'] is not None and source['target'] != target:
            raise HostError('SPIRIT_CONTEXT_CHANGED', 409, '原话记录属于另一局、分支或场景，请保留原来源。')
        subject = source['subject']
        actor_id = subject.get('actor_id')
        identity = {'subject_id': subject['subject_id']}
        display = subject['display_name']
        if actor_id:
            actual = self._report_subject({**target, 'subject_id': subject['subject_id'], 'actor_id': actor_id})
            if actual['game_id'] != subject.get('game_id'):
                raise HostError('SPIRIT_CONTEXT_CHANGED', 409, '这个同伴来源属于另一局。')
            display, identity = actual['display_name'], None
        into = body.get('into')
        if into not in ('constraint', 'record'):
            raise HostError('VALIDATION', 422, '请选择带入本场或只留记录。')
        sentence = text(body.get('sentence'), '带入文字', maximum=24000, default=source['text'])
        if into == 'constraint' and not sentence:
            raise HostError('VALIDATION', 422, '带入本场需要明确的原话或整理文字。')
        return session, {'import_request_id': rid, 'source_kind': 'human_report', 'note_id': source['note_id'],
            'sidebar_session_id': session['sidebar_session_id'], 'draw_id': None,
            'into': into, 'purpose': 'attitude_intent' if into == 'constraint' else 'record_only',
            'subject': display, **({'subject_identity': identity} if identity is not None else {}),
            'tools': ['human_report'], 'raw': {'human_report': source}, 'question': None,
            'asked_at': None, 'reading': None, 'anchored_field': source['anchored_field'] if into == 'constraint' else None,
            'content': {'attitude': sentence, 'wants': ''} if into == 'constraint' else None, **target}

    def import_result(self, body):
        subject, rid = self._subject(body), ident(body.get("import_request_id"), "带入请求")
        signature = digest({"op": "import", "body": body})
        with self.host.lock:
            with self.lock:
                prior = self._replay(subject, rid, signature)
                if prior and prior.get("receipt"):
                    # Returning an immutable, completed receipt is a pure read;
                    # current game drift must not conceal a confirmed outcome.
                    return {**self.host.decorate_import_receipt(prior["receipt"]), "replayed": True}
                s = self._check_target(body, required=True)
                if body.get('note_id') is not None:
                    if body.get('draw_id') is not None or body.get('thread_id') is not None:
                        raise HostError('VALIDATION', 422, '人工原话与符号解读分别保留各自来源。')
                    session, request = self._human_import(body, s, rid)
                    return self._commit_import(subject, rid, signature, body, session, request, prior, s)
                session, group = self._group(body)
                if body.get('anchored_field') is not None and body['anchored_field'] != group.get('anchored_field'):
                    raise HostError('COMPANION_DECISION_BINDING', 409, '这份原记录属于另一个提问时的决定，不能改绑。')
                if group.get("error") or group.get("session_status") in ("DRAWING", "STOPPED"):
                    raise HostError("SPIRIT_DRAW_INCOMPLETE", 409, "这组抽取未可靠完成，不能作为已确认结果带入。")
                into = body.get("into")
                if into not in ("constraint", "record"):
                    raise HostError("VALIDATION", 422, "请选择带入本场或只留记录。")
                reading = None
                default_sentence = ""
                if body.get("thread_id"):
                    thread = self._thread(body)
                    turn_id = ident(body.get("turn_id"), "解读轮次")
                    turn = next((t for t in thread["turns"] if t["turn_id"] == turn_id), None)
                    if turn is None or turn.get("status") != "completed":
                        raise HostError("SPIRIT_ANSWER_UNAVAILABLE", 409, "这轮尚未得到完整可带入答案。")
                    default_sentence = turn["answer_text"]
                    reading = {"reading_id": thread["thread_id"], "text": default_sentence,
                               "pipeline": "symbol-anchor-check", "call_ref": turn["job_id"]}
                sentence = text(body.get("sentence"), "带入文字", maximum=24000, default=default_sentence)
                if into == "constraint" and not sentence:
                    raise HostError("VALIDATION", 422, "写一句再带入，或选择只留记录。")
                items = [i for i in group["items"] if i.get("status") == "completed"]
                if not items:
                    raise HostError("SPIRIT_DRAW_INCOMPLETE", 409, "这组没有可靠完成的原始符号。")
                request = {"import_request_id": rid, "sidebar_session_id": session["sidebar_session_id"], "draw_id": group["draw_id"],
                    "thread_id": body.get("thread_id"), "turn_id": body.get("turn_id"), "ask_id": group.get("ask_ref"),
                    "into": into, "purpose": "attitude_intent" if into == "constraint" else "record_only",
                    "subject": group["subject"]["display_name"], "tools": [i["tool"] for i in items], "raw": {i["tool"]: deepcopy(i["raw"]) for i in items},
                    "subject_identity": {"subject_id": group["subject"]["subject_id"]},
                    "question": group["question"], "asked_at": group.get("asked_at"), "reading": reading, "anchored_field": group.get('anchored_field'),
                    "content": {"attitude": sentence, "wants": ""} if into == "constraint" else None,
                    "game_id": s.game_id, "branch_id": s.branch_id, "expected_scene_id": (s.scene or {}).get("scene_id")}
                return self._commit_import(subject, rid, signature, body, session, request, prior, s)

    def _commit_import(self, subject, rid, signature, body, session, request, prior, s):
        # Existing durable Host commit/idempotency, with a receipt for either source kind.
        receipt_session = session
        if session.get('legacy'):
            receipt_session = self.open_session({'subject': session['subject'], 'origin': {'kind': 'free'}})
        target = {k: body[k] for k in ('game_id', 'branch_id', 'expected_scene_id')}
        if prior is None:
            self._append(subject, receipt_session['sidebar_session_id'], 'import.started',
                {'request_id': rid, 'signature': signature, 'request': request, 'target': target})
        receipt = {**self.host.imports(request), 'scene_id': (s.scene or {}).get('scene_id')}
        finished = {'request_id': rid, 'signature': signature, 'request': request, 'receipt': receipt, 'target': target}
        try:
            self._append(subject, receipt_session['sidebar_session_id'], 'import.finished', finished)
        except HostError:
            # Game commit is already confirmed. Keep that authority
            # visible rather than turning a sidecar disk failure into
            # an apparent failed action and inviting a duplicate write.
            receipt = {**receipt, 'sidebar_receipt_pending': True, 'warning': '本场已收到，侧栏回执待恢复。'}
            self.requests[(subject, rid)] = {'operation': 'import', **finished, 'receipt': receipt}
            self._restore_receipts()
        return deepcopy(receipt)

    def package_action(self, action, body):
        with self.package_lock:
            rid = ident(body.get("request_id"), "更新请求") if action in ("update", "rollback") else None
            signature = digest({"action": action, "body": body})
            if rid:
                prior = self.package_requests.get(rid)
                if prior:
                    if prior["signature"] != signature:
                        raise HostError("SPIRIT_REQUEST_REUSED", 409, "这个资料包请求已经用于另一项操作。")
                    if prior.get("result"):
                        return deepcopy(prior["result"])
                    raise HostError("PACKAGE_OUTCOME_UNCERTAIN", 409, "上次资料包操作中断，请先查看当前版本，再主动发起新的操作。")
                self.package_requests[rid] = {"signature": signature, "status": "started"}
                atomic_json(self.package_requests_path, self.package_requests)
            if action == "configure":
                self.packages.configure(body)
            elif action == "install-local":
                self.packages.install_local(body.get("package"), body.get("directory"))
            elif action == "update":
                self.packages.update(body.get("package"))
            elif action == "rollback":
                self.packages.rollback(body.get("package"), body.get("digest") or body.get("version_id"))
            else:
                raise HostError("VALIDATION", 422, "未知资料包操作。")
            result = {"ok": True, **self.packages.status()}
            if rid:
                self.package_requests[rid] = {"signature": signature, "status": "completed", "result": result}
                atomic_json(self.package_requests_path, self.package_requests)
            return result

    def shutdown(self):
        with self.lock:
            self.stopped = True
            for token in self.tokens.values():
                token.cancel()
            workers = list(self.workers.values())
        deadline = time.monotonic() + 2
        for worker in workers:
            worker.join(max(0, deadline - time.monotonic()))
        with self.lock:
            for s in list(self.sessions.values()):
                if s["status"] == "OPEN" and not s.get("legacy"):
                    try:
                        self.close_session({"subject_id": s["subject"]["subject_id"], "sidebar_session_id": s["sidebar_session_id"]})
                    except HostError:
                        pass
