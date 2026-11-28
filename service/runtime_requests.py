"""Accepted runtime requests, durable bindings, and a short-lock status index.

Game state still belongs to Host._commit. A binding is metadata in the outer
combat_runtime record, saved WITH the normal mechanical proposal. Its event
anchor becomes usable only after the host event log has flushed and fsynced.
The in-memory index is disposable and never reconstructs or executes mechanics.
"""
import asyncio
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from threading import RLock, local


def _safe_receipt(receipt):
    if receipt is None:
        return None
    outcome = receipt.get("outcome")
    return {"action_id": receipt["action_id"], "status": receipt["status"],
            "outcome": None if outcome is None else {key: outcome.get(key) for key in
                ("status", "reason_rule_id", "final_event_id")},
            "revision": receipt["revision"],
            "event_range": {key: receipt["event_range"][key] for key in ("first_seq", "last_seq")},
            "paid": [{"cost_id": item["cost_id"], "amount": item["amount"]}
                     for item in receipt.get("paid", [])]}


class RuntimeRequests:
    METHODS = frozenset({"runtime_begin", "runtime_commit", "runtime_end_turn",
                         "runtime_advance", "runtime_response", "runtime_control"})
    INPUT_EVENTS = frozenset({'player.action', 'record.voided', 'symbol.imported', 'constraint.activated',
                              'constraint.expired', 'scene.entered', 'scene.left'})

    @classmethod
    def _input_watermark(cls, session):
        # Append-only player/author input need not increment Host revision.
        # Derived model audits/memory notifications do not invalidate a segment.
        return next((event['event_id'] for event in reversed(session.log.events) if event['type'] in cls.INPUT_EVENTS), None)

    def __init__(self, host):
        self.host = host
        self.lock = RLock()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="combat-runtime")
        self.rows = OrderedDict()
        self.closed = False
        self._active = local()
        self._indexed_session = None
        self._indexed_count = 0
        self._proofs = {}
        self._host_revisions = {}

    def _scope(self, game_id=None, branch_id=None):
        from .host import HostError
        session = self.host.session
        if session is None:
            raise HostError("NO_GAME_OPEN", 409, "没有打开的局")
        scope = (session.game_id, session.branch_id)
        if game_id not in (None, "current", scope[0]) or branch_id not in (None, "current", scope[1]):
            raise HostError("RUNTIME_REQUEST_SCOPE", 409, "请求结果属于另一局或分支")
        return session, scope

    @staticmethod
    def _empty(scope, request_id, status="not_found"):
        return {"ok": True, "game_id": scope[0], "branch_id": scope[1], "request_id": request_id,
                "status": status, "receipt": None, "view_revision": None, "error": None}

    @staticmethod
    def _binding_key(scope, request_id):
        return json.dumps([*scope, request_id], ensure_ascii=False, separators=(",", ":"))

    @staticmethod
    def _fingerprint(method, body, *, current_scope=False):
        if current_scope and type(body.get("scope")) is dict and set(body["scope"]) == {"game_id", "branch_id", "session_id"}:
            # Current session is admission, not a cold mechanical identity.
            # Every submission/replay separately validates the full fresh scope.
            body = {**body, "scope": {k: v for k, v in body["scope"].items() if k != "session_id"}}
        encoded = json.dumps([method, body], sort_keys=True, ensure_ascii=False,
                             separators=(",", ":"), allow_nan=False).encode("utf-8")
        return "sha256:" + hashlib.sha256(encoded).hexdigest()

    @staticmethod
    def _result_digest(anchor):
        result = {"event_request_id": anchor["event_request_id"],
                  "event_action_id": anchor["event_action_id"],
                  "view_revision": anchor["view_revision"],
                  "receipt": _safe_receipt(anchor["receipt"])}
        raw = json.dumps(result, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        return "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()

    def sync_committed(self, session):
        """Called with Host.lock, after log append or once after game-open.

        EventLog exposes an envelope only after its fsync. Status queries never
        call this method or scan the growing log; they inspect only this index.
        """
        with self.lock:
            start = self._indexed_count if self._indexed_session is session else 0
        events = session.log.events
        additions = {}
        host_revisions = {}
        for event in events[start:]:
            if event.get("type") != "combat.runtime":
                continue
            payload = event.get("payload") or {}
            if not payload.get("transport_request_id"):
                continue
            additions[event["event_id"]] = {
                "scope": (event["game_id"], event["branch_id"]),
                "event_request_id": event.get("request_id"),
                "request_id": payload["transport_request_id"],
                "route": payload.get("transport_route"),
                "fingerprint": payload.get("transport_fingerprint"),
                "view_revision": payload.get("runtime_revision"),
                "action_id": payload.get("action_id"),
                "result_digest": payload.get("transport_result_digest"),
            }
            host_revisions[event['event_id']] = event['engine_revision']
        with self.lock:
            if self._indexed_session is not session:
                self._indexed_session, self._proofs, self._host_revisions = session, {}, {}
            self._proofs.update(additions)
            self._host_revisions.update(host_revisions)
            self._indexed_count = len(events)

    def _binding_record(self, session, scope, request_id):
        state = session.state; current = state.get('combat_runtime') or {}; archive = state.get('combat_runtime_archive') or {}
        from .host import HostError
        if type(archive) is not dict:
            raise HostError('RUNTIME_REQUEST_BINDING', 409, '原战斗归档需要核对。', request_id=request_id)
        found = [(record, (record.get('request_bindings') or {}).get(self._binding_key(scope, request_id)))
            for record in [current, *archive.values()] if type(record) is dict]
        found = [(record, row) for record, row in found if row is not None]
        if not found: return None, None
        if len(found) != 1:
            raise HostError('RUNTIME_REQUEST_BINDING', 409, '原请求对应的战斗记录不唯一。', request_id=request_id)
        record, row = found[0]
        if (row.get("version"), row.get("game_id"), row.get("branch_id"), row.get("request_id")) != (1, *scope, request_id):
            raise HostError("RUNTIME_REQUEST_BINDING", 409, "请求绑定需要恢复", request_id=request_id)
        return record, row

    def _binding(self, session, scope, request_id):
        return self._binding_record(session, scope, request_id)[1]

    def _persisted(self, session, scope, request_id, *, include_proof=False):
        record, row = self._binding_record(session, scope, request_id)
        if row is None:
            return None
        with self.lock:
            if self._indexed_session is not session:
                return None
            # Earlier anchors survive an internal step failing before fsync.
            for anchor in reversed(row.get("commits", [])):
                try:
                    result_digest = self._result_digest(anchor)
                except (KeyError, TypeError, ValueError):
                    continue
                if result_digest != anchor.get("result_digest"):
                    continue
                proof = self._proofs.get(anchor["event_id"])
                if proof != {"scope": scope, "event_request_id": anchor["event_request_id"],
                             "request_id": request_id, "route": row["route"],
                             "fingerprint": row["fingerprint"], "view_revision": anchor["view_revision"],
                             "action_id": anchor["event_action_id"], "result_digest": result_digest}:
                    continue
                result = self._empty(scope, request_id, "committed")
                result.update(receipt=_safe_receipt(anchor["receipt"]), view_revision=anchor["view_revision"])
                result.update({key: record.get(key) for key in ('combat_id', 'runtime_version', 'content_pin', 'spatial_profile', 'execution_profile')})
                result['archived'] = record.get('combat_id') != (session.state.get('combat_runtime') or {}).get('combat_id')
                if include_proof:
                    result['confirmation'] = {'commit_event_id': anchor['event_id'], 'result_digest': result_digest,
                        'host_revision': self._host_revisions.get(anchor['event_id'])}
                return result
        return None

    def require_successor(self, session, request_id, expected_revision):
        """A warm, normally finished operation plus its actual fsynced proof.

        Cold/GET recovery does not manufacture a continuation. The player may
        always start a separate explicit advance without this internal link.
        """
        from .host import HostError
        scope = (session.game_id, session.branch_id)
        with self.lock:
            row = self.rows.get((*scope, request_id))
            normal = (row is not None and row['session'] is session and not row['running']
                      and row['status']['status'] == 'committed' and row['status'].get('error') is None
                      and row.get('continuation_input') == self._input_watermark(session))
        original = self._binding(session, scope, request_id)
        persisted = self._persisted(session, scope, request_id, include_proof=True)
        current = self.host.narrator.current if self.host.narrator is not None else None
        if (not normal or not original or original['route'] != 'runtime_advance' or persisted is None
                or persisted['confirmation']['host_revision'] != session.revision
                or persisted['view_revision'] != expected_revision
                or current is not None and current['token'].cancelled):
            raise HostError('RUNTIME_CONTINUATION_CHANGED', 409, '自动推进已停在当前记录；请查看后再明确继续。')
        return persisted

    def attach_commit(self, session, work, payload, event_id, event_request_id, kind, receipt):
        """Add request metadata to the SAME outer state proposal. No I/O here."""
        context = getattr(self._active, "context", None)
        if context is None or context["session"] is not session:
            return
        scope, request_id = context["scope"], context["request_id"]
        key = self._binding_key(scope, request_id)
        table = work["combat_runtime"].setdefault("request_bindings", {})
        previous = table.get(key)
        if previous is not None and (previous["route"], previous["fingerprint"]) != (context["route"], context["fingerprint"]):
            from .host import HostError
            raise HostError("REQUEST_REUSE", 409, "同一请求号不能更换动作内容", request_id=request_id)
        commits = deepcopy((previous or {}).get("commits", []))
        primary_receipt = commits[-1]["receipt"] if commits else None
        if event_request_id == request_id or (context["route"] == "runtime_advance" and kind == "autonomous_action"):
            primary_receipt = _safe_receipt(receipt)
        anchor = {"event_id": event_id, "event_request_id": event_request_id,
                  "event_action_id": payload.get("action_id"),
                  "view_revision": payload["runtime_revision"], "receipt": primary_receipt}
        anchor["result_digest"] = self._result_digest(anchor)
        commits.append(anchor)
        table[key] = {"version": 1, "game_id": scope[0], "branch_id": scope[1], "request_id": request_id,
                      "route": context["route"], "fingerprint": context["fingerprint"], "commits": commits}
        payload.update(transport_request_id=request_id, transport_route=context["route"],
                       transport_fingerprint=context["fingerprint"], transport_result_digest=anchor["result_digest"])

    def submit(self, method, body):
        from .host import HostError
        if method not in self.METHODS or not isinstance(body, dict):
            raise HostError("RUNTIME_REQUEST_METHOD", 422, "未声明的运行操作")
        request_id = self.host._require_request_id(body)
        with self.host.lock:
            session, scope = self._scope(body.get("game_id"), body.get("branch_id"))
            self.host._runtime_external_scope(session, body)
            selected = body.get('selection') if type(body.get('selection')) is dict else {}
            current_scope = ((session.state.get('combat_runtime') or {}).get('runtime_version') in ('2.1.0', '2.2.0')
                             or selected.get('runtime_version') in ('2.1.0', '2.2.0'))
        # Scope is captured separately; preserve the Host's closed body format.
        frozen = deepcopy({key: value for key, value in body.items() if key not in ("game_id", "branch_id")})
        try:
            fingerprint = self._fingerprint(method, frozen, current_scope=current_scope)
        except (TypeError, ValueError):
            raise HostError("VALIDATION", 422, "运行请求必须是有限的 JSON 值", request_id=request_id)
        key = (*scope, request_id)
        with self.lock:
            if self.closed:
                raise HostError("SHUTTING_DOWN", 503, "宿主正在关闭", request_id=request_id)
            old = self.rows.get(key)
            if old is not None:
                if old["fingerprint"] != fingerprint:
                    raise HostError("REQUEST_REUSE", 409, "同一请求号不能更换动作内容", request_id=request_id)
                retry_committed_error = (not old["running"] and old["status"]["status"] == "committed"
                                         and old["future"].done() and old["future"].exception() is not None)
                if old["session"] is session and not retry_committed_error:
                    return old["future"], True
                if old["running"]:
                    raise HostError("RUNTIME_REQUEST_SCOPE", 409, "原请求仍属于先前打开的会话", request_id=request_id)
            if sum(row["running"] for row in self.rows.values()) >= 32:
                raise HostError("RUNTIME_BUSY", 409, "待处理动作过多，请先确认已有动作结果", request_id=request_id)
            row = {"fingerprint": fingerprint, "session": session, "running": True,
                   "status": self._empty(scope, request_id, "pending"), "future": None}
            self.rows[key] = row
            future = self.executor.submit(self._run, key, row, session, method, frozen)
            row["future"] = future
            while len(self.rows) > 512:
                removable = next((k for k, value in self.rows.items() if not value["running"] and k != key), None)
                if removable is None:
                    break
                self.rows.pop(removable)
            return future, False

    def _replay(self, session, persisted):
        result = {"ok": True, "request_id": persisted["request_id"], "replayed": True,
                  "receipt": deepcopy(persisted["receipt"]), "runtime_revision": persisted["view_revision"],
                  "host_revision": session.revision}
        scope = (session.game_id, session.branch_id)
        record, _ = self._binding_record(session, scope, persisted['request_id'])
        record = record or {}
        result['archived'] = persisted.get('archived', False)
        if record.get("runtime_version") in ("2.1.0", "2.2.0"):
            from .runtime_encounters import scope
            result["request_scope"] = scope(session)
        result.update({key: record.get(key) for key in ("runtime_version", "content_pin", "combat_id")})
        result.update({key: record[key] for key in ("execution_profile", "spatial_profile") if key in record})
        # A committed receipt stays committed if a follow-up view fails.
        try:
            if result['archived']:
                _, pack = self.host._runtime_pack(session)
                if record.get('content_pin') != pack.pin['content_fingerprint']:
                    raise ValueError('Original archived battle needs its own installed interpreter')
                selected = self.host._runtime_executor(session, pack)
                observer = next(p['entity_id'] for p in record['state']['combat']['participants'] if p['controller'] == 'player')
                result['view'] = selected.view(record['state'], observer, pack=pack, names=record['resource_ledger']['party'])
            else:
                result["view"] = self.host._runtime_view(session)
        except Exception:
            result.update(view=None, result_pending=True)
        return result

    def _run(self, key, row, accepted_session, method, body):
        from .host import HostError
        from .runtime_bindings import operation
        scope, request_id = key[:2], key[2]
        terminal = self._empty(scope, request_id, "pending")
        try:
            with self.host.lock, operation(accepted_session):
                current = self.host._require_game()
                if current is not accepted_session or (current.game_id, current.branch_id) != scope:
                    raise HostError("RUNTIME_REQUEST_SCOPE", 409, "受理动作后局或分支已改变；动作未执行", request_id=request_id)
                self.host._runtime_external_scope(current, body)
                self.sync_committed(current)
                binding = self._binding(current, scope, request_id)
                if binding is not None:
                    if (binding["route"], binding["fingerprint"]) != (method, row["fingerprint"]):
                        raise HostError("REQUEST_REUSE", 409, "同一请求号不能更换动作内容", request_id=request_id)
                    persisted = self._persisted(current, scope, request_id)
                    if persisted is None:
                        raise HostError("RESULT_UNCONFIRMED", 409, "原请求的落账记录仍待恢复，暂不重复执行", request_id=request_id)
                    terminal = persisted
                    return self._replay(current, persisted)
                if self.host._cached(current, request_id) is not None:
                    raise HostError("RUNTIME_REQUEST_UNBOUND", 409, "旧请求没有动作绑定，不能作为新动作重用", request_id=request_id)
                original_state = current.state
                self._active.context = {"session": current, "scope": scope, "request_id": request_id,
                                        "route": method, "fingerprint": row["fingerprint"]}
                try:
                    response = getattr(self.host, method)(body)
                    self.sync_committed(current)
                    persisted = self._persisted(current, scope, request_id, include_proof=method == 'runtime_advance')
                    if persisted is None:
                        # Successful no-op: one ordinary metadata commit. Never
                        # store the final HTTP response as another authority.
                        runtime = (current.state.get("combat_runtime") or {}).get("state")
                        if runtime is not None:
                            self.host._runtime_commit_proposal(current,
                                {"state": runtime, "events": [], "receipt": None}, request_id, "request_noop")
                            self.sync_committed(current)
                            persisted = self._persisted(current, scope, request_id, include_proof=method == 'runtime_advance')
                            response["host_revision"] = current.revision
                    if persisted is None:
                        raise HostError("RESULT_UNCONFIRMED", 409, "操作结果尚待持久记录确认", request_id=request_id)
                    terminal = persisted
                    if method == 'runtime_advance' and (current.state.get('combat_runtime') or {}).get('runtime_version') in ('2.1.0', '2.2.0'):
                        proof = persisted.get('confirmation')
                        if (proof and proof['host_revision'] == current.revision and response.get('runtime_revision') == persisted['view_revision']):
                            response['advance_confirmation'] = {'schema': 'runtime-advance-confirmation/1',
                                'status': 'committed', 'request_id': request_id, 'game_id': scope[0], 'branch_id': scope[1],
                                'session_id': current.session_id, 'combat_id': current.state['combat_runtime']['combat_id'],
                                'view_revision': persisted['view_revision'], **proof}
                            row['continuation_input'] = self._input_watermark(current)
                    return response
                except Exception as exc:
                    self.sync_committed(current)
                    persisted = self._persisted(current, scope, request_id)
                    if persisted is not None:
                        terminal = persisted
                        if isinstance(exc, HostError) and exc.code == 'BATTLE_CONSEQUENCE_PENDING':
                            terminal['error'] = {'code': exc.code, 'message': exc.detail, 'recovery': 'game.open'}
                        else:
                            terminal["error"] = {"code": "COMMITTED_FOLLOWUP_INCOMPLETE",
                                "message": "已有动作结果保存成功；后续步骤未完成，请查看当前状态，勿重复原动作。"}
                    elif isinstance(exc, HostError) and current.state is original_state:
                        terminal.update(status="failed", error={"code": exc.extra.get("rule_code") or exc.code,
                            "message": "动作未执行；请查看原请求的错误说明。"})
                    else:
                        terminal["error"] = {"code": "RESULT_UNCONFIRMED", "message": "操作结果仍待持久记录确认，暂不重复执行。"}
                    raise
                finally:
                    self._active.context = None
        except HostError as exc:
            if terminal["status"] == "pending" and terminal["error"] is None and exc.code != "RESULT_UNCONFIRMED":
                terminal.update(status="failed", error={"code": exc.extra.get("rule_code") or exc.code,
                    "message": "动作未执行；请求所属会话或内容不再匹配。"})
            raise
        finally:
            with self.lock:
                if self.rows.get(key) is row:
                    row.update(status=terminal, running=False)

    async def wait(self, method, body):
        future, replayed = self.submit(method, body)
        result = await asyncio.shield(asyncio.wrap_future(future))
        if replayed:
            result = {**deepcopy(result), "replayed": True}
        return result

    def status(self, game_id, branch_id, request_id):
        from .host import HostError
        self.host._require_request_id({"request_id": request_id})
        session, scope = self._scope(game_id, branch_id)
        binding_exists = self._binding(session, scope, request_id) is not None
        persisted = self._persisted(session, scope, request_id)
        with self.lock:
            row = self.rows.get((*scope, request_id))
            row = row if row is not None and row["session"] is session else None
            if row is not None and row["running"]:
                # A multi-step advance is still pending until its worker stops,
                # even though an earlier substep is already durably committed.
                result = deepcopy(persisted or row["status"])
                result.update(status="pending", error=None)
            elif persisted is not None:
                result = persisted
                if row is not None and row["status"]["status"] == "committed":
                    result["error"] = deepcopy(row["status"].get("error"))
            elif binding_exists:
                result = self._empty(scope, request_id, "pending")
                result["error"] = {"code": "RESULT_UNCONFIRMED", "message": "原请求的持久结果绑定需要恢复，暂不重复执行。"}
            else:
                result = deepcopy(row["status"]) if row is not None else self._empty(scope, request_id)
        if self.host.session is not session or session.branch_id != scope[1]:
            raise HostError("RUNTIME_REQUEST_SCOPE", 409, "读取结果时局或分支已改变")
        return result

    def close(self):
        # Call before acquiring Host.lock. Drain accepted work normally.
        with self.lock:
            self.closed = True
        self.executor.shutdown(wait=True, cancel_futures=False)
