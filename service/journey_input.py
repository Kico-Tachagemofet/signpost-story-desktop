"""Finite natural journey input; existing journey owns every mechanical result.

The journal stores the original input, choice and stable journey ticket before
execution. Query/recovery never replace an uncertain ticket with a new request.
"""
from copy import deepcopy
import re

from . import events as ev

STATE = "journey.input_state"
SCHEMA = "journey-input/1"
MODES = {"步行": "walk", "走路": "walk", "划艇": "rowboat", "划船": "rowboat", "乘船": "rowboat", "坐船": "rowboat"}
NUM = r"[0-9零〇一二两三四五六七八九十百千万]+"


def number(text):
    if text.isascii() and text.isdigit():
        return int(text) if len(text) <= 6 else None
    digits = dict(zip("零〇一二两三四五六七八九", (0, 0, 1, 2, 2, 3, 4, 5, 6, 7, 8, 9)))
    if text and all(char in digits for char in text):
        return int("".join(str(digits[char]) for char in text)) if len(text) <= 6 else None
    units = {"十": 10, "百": 100, "千": 1000, "万": 10000}
    total, current, previous = 0, None, 100000
    for char in text:
        if char in digits:
            if digits[char] == 0 and current is None:
                continue
            if current is not None:
                return None
            current = digits[char]
        elif char in units and units[char] < previous:
            total += (1 if current is None else current) * units[char]
            current, previous = None, units[char]
        else:
            return None
    return total + (current or 0)


def duration(text):
    if text in ("半小时", "半个小时"):
        return 1800
    pattern = rf"({NUM})(个小时|小时|分钟|分|秒钟|秒|天|日)"
    parts = list(re.finditer(pattern, text))
    if not parts or "".join(part.group(0) for part in parts) != text:
        return None
    values, used = [], set()
    for part in parts:
        value = number(part.group(1))
        unit = 86400 if part.group(2) in ("天", "日") else 3600 if "小时" in part.group(2) else 60 if part.group(2) in ("分钟", "分") else 1
        if value is None or unit in used:
            return None
        used.add(unit)
        values.append(value * unit)
    return sum(values)


def parse_action(text, kind="act"):
    if kind != "act" or not isinstance(text, str) or len(text) > 120:
        return None
    text = text.strip().rstrip("。.").replace(" ", "")
    if (not text or any(char in text for char in '\n\r，,；;？！?!“”‘’「」『』\"\'')
            or re.search(r"然后|接着|并且|同时|顺便|再去|再等|以及|会怎样|要多久|为什么|能否|是否|如何|假如|假设|如果|希望|打算|将来|以后", text)
            or text.endswith(("吗", "么", "呢"))):
        return None
    text = re.sub(r"^(?:我们现在|我现在|我们|现在|我)", "", text)
    travel = re.fullmatch(r"(?P<mode>步行|走路|划艇|划船|乘船|坐船)?(?:前往|走到|返回|回到|去)(?P<destination>[\u3400-\u9fffA-Za-z·]{1,32})", text)
    if travel:
        return {"kind": "travel", "destination": travel["destination"], "mode": MODES.get(travel["mode"])}
    wait = re.fullmatch(r"(?:原地)?(?:等待|等候|等)(?P<tail>.*)", text)
    if wait is None:
        return None
    tail = wait["tail"]
    if tail.startswith("到"):
        return {"kind": "wait", "until_text": tail[1:]}
    seconds = duration(tail)
    if seconds is not None:
        return {"kind": "wait", "seconds": seconds}
    if tail in ("", "一会", "一会儿", "片刻", "天亮", "日出", "天黑", "黄昏"):
        return {"kind": "wait", "until_text": tail}
    return None


def until_seconds(text, clock, target=None):
    """Clock arithmetic only; sunrise/sunset are not world-clock facts."""
    if target is None:
        match = re.fullmatch(rf"(?:(今天|明天)|第({NUM})(?:日|天))?(?:(凌晨|早上|上午|下午|晚上))?({NUM})(?:点|时)(?:半|({NUM})分?)?", text)
        colon = re.fullmatch(r"(?:(今天|明天))?(\d{1,2}):(\d{2})(?::(\d{2}))?", text)
        if match:
            relative, day_text, period, hour_text, minute_text = match.groups()
            hour, minute, second = number(hour_text), 30 if text.endswith("半") else number(minute_text) if minute_text else 0, 0
            day = number(day_text) if day_text else clock["day"] + (1 if relative == "明天" else 0)
            if period in ("下午", "晚上") and hour is not None and 1 <= hour < 12:
                hour += 12
            elif period in ("凌晨", "早上", "上午") and hour is not None and hour >= 12:
                return None, None
            elif (period == "晚上" and hour == 12) or (period in ("下午", "晚上") and hour == 0):
                return None, None
        elif colon:
            relative, hour, minute, second = colon.groups()
            day, hour, minute, second = clock["day"] + (1 if relative == "明天" else 0), int(hour), int(minute), int(second or 0)
        else:
            return None, None
        if day is None or day < 1 or hour is None or minute is None or not 0 <= hour <= 23 or not 0 <= minute <= 59 or not 0 <= second <= 59:
            return None, None
        target = (day - 1) * 86400 + hour * 3600 + minute * 60 + second
    return target - clock["seconds"], target


class JourneyInput:
    def __init__(self, host):
        self.host = host

    def states(self, s):
        view = s.effective_view()
        inputs = {event["event_id"]: event for event in view if event.get("type") == "player.action"}
        result = {}
        for event in view:
            if event.get("type") != STATE or event.get("source") != "engine":
                continue
            body = event.get("payload") or {}
            source = inputs.get(body.get("input_event_id")) if isinstance(body.get("input_event_id"), str) else None
            actor_request = self.host.actor_actions.request_for(s, body.get('actor_action_request_id')) if body.get('actor_action_request_id') else None
            if (body.get("schema") == SCHEMA and source is not None
                    and (source["payload"].get("journey_input_candidate") is True
                         or actor_request is not None and actor_request['payload']['input_event_id'] == source['event_id'])):
                result[body["input_event_id"]] = event
        return result

    def completed(self, s, row):
        rid = row["payload"]["journey_request_id"]
        return next((event for event in s.effective_view() if event.get("type") == "engine.journey"
                     and event.get("source") == "engine" and (event.get("payload") or {}).get("receipt", {}).get("request_id") == rid
                     and event.get("payload", {}).get("input_event_id") == row["payload"]["input_event_id"]), None)

    def active(self, s):
        return next((row for row in reversed(list(self.states(s).values())) if row["branch_id"] == s.branch_id
                     and row["payload"]["phase"] not in ("cancelled", "committed") and self.completed(s, row) is None), None)

    def before_input(self, s, body):
        if (body.get("kind") or "act") in ("act", "say", "request") and self.active(s) is not None:
            from .host import HostError
            raise HostError("JOURNEY_INPUT_PENDING", 409, "先在正文旁澄清、查询或取消原行程选择；原意仍已保存。")

    def save(self, s, source, body, request_id):
        draft = ev.draft(STATE, {"schema": SCHEMA, "input_event_id": source["event_id"],
            "journey_request_id": "journey-input:" + source["event_id"], **deepcopy(body)},
            source="engine", causation_id=source["event_id"])
        return self.host._commit(s, [draft], request_id=request_id, state_changed=False,
                                 beat_id=source.get("beat_id"), snapshot=False)[0]

    def response(self, s, row, request_id=None):
        phase = "committed" if self.completed(s, row) else "context_changed" if row["payload"]["phase"] == "committed" else row["payload"]["phase"]
        return {"ok": True, "journey_taken": True, "call_id": None,
                "request_id": request_id or row["request_id"], "event_id": row["payload"]["input_event_id"],
                "seq": row["seq"], "journey_phase": phase}

    def replay(self, s, request_id):
        source = next((event for event in s.effective_view() if event.get("type") == "player.action"
                       and event.get("request_id") == request_id), None)
        if source is None:
            if any(event.get("type") == "player.action" and event.get("request_id") == request_id
                   and event.get("payload", {}).get("journey_input_candidate") is True for event in s.view()):
                from .host import HostError
                raise HostError("JOURNEY_INPUT_SOURCE", 409, "原输入已撤销或不在有效记录中，不会重新执行行程。")
            return None
        row = self.states(s).get(source["event_id"])
        if row is not None:
            return self.response(s, row, request_id)
        if source["branch_id"] == s.branch_id and source["payload"].get("journey_input_candidate") is True:
            return self.intercept(s, source)
        return None

    def intercept(self, s, source):
        payload = source.get("payload") or {}
        if payload.get("addressed_to") or payload.get("confirms") or payload.get("engine_request"):
            return None
        parsed = parse_action(payload.get("text"), payload.get("kind"))
        if parsed is None:
            return None
        body = {"phase": "clarify", "parsed": parsed, "message": "核对当前真实路线与游戏钟。", "choices": [], "declarations": []}
        row = self.save(s, source, body, source["request_id"] + ":journey-input")
        return self.prepare(s, source, row, source["request_id"], auto=True)

    def prepare(self, s, source, row, request_id, *, auto=False, route_id=None, declaration_id=None, parsed=None):
        if row['payload'].get('actor_action_request_id'):
            return self.prepare_actor(s, source, row, request_id, declaration_id=declaration_id)
        body = deepcopy(row["payload"])
        body.update(phase="clarify", choices=[], declarations=[], preview=None, ticket=None)
        body["parsed"] = deepcopy(parsed or body["parsed"])
        parsed = body["parsed"]
        try:
            data = self.host.play._journey_view(s, actor_id=source['payload'].get('actor_id'))
            view = data["view"]
            body["declarations"] = [{"id": item["id"], "name": item["name"], "start_seconds": item["start_seconds"]}
                                    for item in view.get("clock_declarations") or []]
            selected_declaration = next((item for item in body["declarations"] if item["id"] == declaration_id), None)
            declaration = selected_declaration or (body["declarations"][0] if len(body["declarations"]) == 1 else None)
            intent = {"request_id": body["journey_request_id"], "action_id": "journey." + ("travel" if parsed["kind"] == "travel" else "wait")}
            if view.get("requires_clock_declaration"):
                if declaration is None:
                    body["message"] = "世界钟尚未建立，请明确选择已有开局时间声明。"
                    return self.response(s, self.save(s, source, body, request_id + ":clarify"), request_id)
                intent["clock_declaration_id"] = declaration["id"]
            if parsed["kind"] == "travel":
                routes = [item for item in view["routes"] if parsed["destination"] in item.get("destination_aliases", [])
                          and (parsed.get("mode") is None or parsed["mode"] == item["mode"])]
                body["choices"] = [{key: deepcopy(item[key]) for key in ("route_id", "display_label", "mode", "duration_seconds", "executable", "block") if key in item} for item in routes]
                chosen = next((item for item in routes if item["route_id"] == route_id), None)
                if chosen is None and len(routes) == 1:
                    chosen = routes[0]
                if chosen is None:
                    body["message"] = ("请选择本次实际路线／方式。" if routes else
                        "当前没有到该处／该方式的可执行跨地点路线，当前位置保持。若指地方内行动，可取消此选择后继续描述。")
                    return self.response(s, self.save(s, source, body, request_id + ":clarify"), request_id)
                intent["route_id"] = chosen["route_id"]
                body["selected_label"] = chosen["display_label"]
            else:
                seconds = parsed.get("seconds")
                if seconds is None:
                    clock = view.get("clock")
                    if clock is None and declaration is not None:
                        base = declaration["start_seconds"]
                        clock = {"seconds": base, "day": base // 86400 + 1}
                    seconds, target = until_seconds(parsed.get("until_text", ""), clock, parsed.get("target_seconds")) if clock is not None else (None, None)
                    if target is not None:
                        parsed["target_seconds"] = target
                if type(seconds) is not int or not 1 <= seconds <= 86400:
                    body["message"] = ("请明确等待多久或游戏钟的具体时刻。游戏钟尚无日出／日落时刻，需要你给出具体几点或等多久。"
                        if seconds is None else "该时刻已过或超出一次等待1秒至24小时的范围，请重新明确等待目标。")
                    return self.response(s, self.save(s, source, body, request_id + ":clarify"), request_id)
                intent["seconds"] = seconds
                body["selected_label"] = "原地等待；不作为休息或治疗"
            ticket = {"scope": self.host.world_actions.scope(s), "expected_revision": s.revision,
                      "actor_id": source['payload'].get('actor_id'), "intent": intent}
            preview = self.host.play.journey_preview(ticket)["preview"]
            if preview.get("executable") is not True:
                body.update(phase="blocked", message=(preview.get("error") or {}).get("detail") or "原路线预览未通过；尚未执行。")
                return self.response(s, self.save(s, source, body, request_id + ":blocked"), request_id)
            result = preview["result"]
            body["preview"] = {key: deepcopy(result[key]) for key in ("duration_seconds", "clock_start", "clock_after", "arrival_location_id", "costs") if key in result}
            body["ticket"] = ticket
            body.update(phase="confirm", message="按本次实际预览执行；等待不恢复休息资源。" + (" 首次采用世界钟，须确认下方开局声明。" if view.get("requires_clock_declaration") else ""))
            prepared = self.save(s, source, body, request_id + ":prepared")
            auto_execute = auto and not view.get("requires_clock_declaration") and len(body["choices"]) <= 1 and not result.get("costs")
        except Exception as exc:
            if s.storage_pending is not None:
                raise
            self.host.log.warning("natural journey preview unavailable", exc_info=True)
            body.update(phase="blocked", message=getattr(exc, "detail", "当前真实路线或游戏钟尚未读到；尚未执行。"))
            return self.response(s, self.save(s, source, body, request_id + ":blocked"), request_id)
        return self.execute(s, source, prepared, request_id) if auto_execute else self.response(s, prepared, request_id)

    def actor_proposal(self, s, source, request_id, intent, actor_id):
        """An actor already interpreted this input; only the clock needs consent."""
        body = {'phase': 'clarify', 'actor_action_request_id': request_id,
            'journey_request_id': request_id, 'actor_id': actor_id, 'proposal_intent': deepcopy(intent),
            'parsed': {'kind': 'travel' if intent['action_id'] == 'journey.travel' else 'wait',
                       **({'seconds': intent['seconds']} if 'seconds' in intent else {})},
            'message': '演员已按原意提出行程；请明确采用首次游戏钟。', 'choices': [], 'declarations': []}
        row = self.save(s, source, body, request_id + ':clock-choice')
        self.prepare_actor(s, source, row, request_id + ':clock-preview')
        return {'ok': True, 'committed': False, 'status': 'pending', 'request_id': request_id,
                'confirmation_required': True}

    def prepare_actor(self, s, source, row, request_id, *, declaration_id=None):
        body = deepcopy(row['payload']); actor_id = body['actor_id']
        self.host.world_actions.resolve_actor(s, actor_id, controlled=True)
        view = self.host.play._journey_view(s, actor_id=actor_id)['view']
        body.update(phase='clarify', choices=[], declarations=[{key: item[key] for key in ('id', 'name', 'start_seconds')}
                    for item in view.get('clock_declarations') or []], ticket=None, preview=None)
        intent = deepcopy(body['proposal_intent'])
        route = next((item for item in view.get('routes') or [] if item['route_id'] == intent.get('route_id')), None)
        body['selected_label'] = route['display_label'] if route is not None else '原地等待；只结算实际时间，不恢复休息资源'
        if view.get('requires_clock_declaration'):
            chosen = next((item for item in body['declarations'] if item['id'] == declaration_id), None)
            if chosen is None and len(body['declarations']) == 1:
                chosen = body['declarations'][0]
            if chosen is None:
                body['message'] = '请明确选择本次开局游戏钟；当前未推进时间。'
                return self.response(s, self.save(s, source, body, request_id + ':clock'), request_id)
            intent['clock_declaration_id'] = chosen['id']
        else:
            intent.pop('clock_declaration_id', None)
        ticket = {'scope': self.host.world_actions.scope(s), 'expected_revision': s.revision,
                  'actor_id': actor_id, 'intent': intent}
        preview = self.host.play.journey_preview(ticket)['preview']
        if not preview.get('executable'):
            body.update(phase='blocked', message=(preview.get('error') or {}).get('detail') or '原规则尚不允许这项行程。')
        else:
            result = preview['result']
            body.update(phase='confirm', ticket=ticket,
                preview={key: deepcopy(result[key]) for key in ('duration_seconds', 'clock_start', 'clock_after', 'arrival_location_id', 'costs') if key in result},
                message='确认采用所列首次游戏钟并执行演员提出的原行程；只按实际经过结算。')
        return self.response(s, self.save(s, source, body, request_id + ':prepared'), request_id)

    def binding(self, s, journey_request_id):
        row = next((row for row in self.states(s).values() if row["branch_id"] == s.branch_id
                    and row["payload"]["journey_request_id"] == journey_request_id
                    and row["payload"]["phase"] in ("executing", "pending", "unknown", "not_found", "committed")), None)
        if row is None:
            return None
        source = next(event for event in s.effective_view() if event["event_id"] == row["payload"]["input_event_id"])
        return {"input_event_id": source["event_id"], "input_text": source["payload"]["text"],
                "input_clarification": "仅按已确认路线或游戏钟的精确等待结算；不采用日出日落、休息或治疗约定。"}

    def status(self, s, source, row, request_id, result=None):
        body = deepcopy(row["payload"])
        if result is None:
            result = self.host.play._journey_status(s, body["journey_request_id"])
        status = result.get("status")
        if status == "committed" and self.completed(s, row) is None:
            status = "unknown"
        body.update(phase=status if status in ("committed", "pending", "not_found") else "unknown",
                    message={"committed": "原行程已生效；正文使用原结果，不再次执行。", "pending": "原行程尚待真实数值回应；只继续原窗口。",
                             "not_found": "原请求尚未执行。可核对并继续同一请求，或取消未执行的选择。"}.get(status, "原结果仍待查询；不会另建一次旅行。"),
                    pending=deepcopy(result.get("pending")))
        if s.storage_pending is not None:
            return {**self.response(s, row, request_id), "journey_phase": "unknown", "recovery": "game.open"}
        return self.response(s, self.save(s, source, body, request_id + ":status"), request_id)

    def execute(self, s, source, row, request_id):
        from .host import HostError
        try:
            self.host.action_story.require_idle(s)
        except HostError:
            return self.response(s, self.save(s, source, {**row["payload"], "phase": "confirm",
                "message": "原意和预览已保存；先完成当前演员／导演工作，再确认这次行程。"}, request_id + ":held"), request_id)
        body = deepcopy(row["payload"])
        if body.get('actor_action_request_id'):
            try:
                body['ticket']['intent'] = self.host.actor_actions.journey_intent(s, body['ticket']['intent'], body['actor_id'])
            except HostError as exc:
                cancelled = self.save(s, source, {**body, 'phase': 'cancelled', 'message': str(exc)}, request_id + ':blocked')
                self.host.actor_actions.confirmation_cancelled(s, source, body['actor_action_request_id'], str(exc))
                return self.response(s, cancelled, request_id)
        body.update(phase="executing", message="原行程请求已保存，结果待核对；这里只继续原请求。")
        row = self.save(s, source, body, request_id + ":executing")
        try:
            result = self.host.play.journey_act(deepcopy(body["ticket"]))
        except Exception:
            self.host.log.warning("natural journey must query its original ticket", exc_info=True)
            result = None
        return self.status(s, source, row, request_id, result)

    def request(self, s, request_id, value):
        from .host import HostError
        allowed = {"scope", "input_event_id", "state_event_id", "operation", "route_id", "declaration_id", "text", "window_id", "decision", "option_id"}
        if type(value) is not dict or set(value) - allowed or value.get("scope") != self.host.world_actions.scope(s):
            raise HostError("JOURNEY_INPUT_SCOPE", 409, "手札、分支或打开会话已变化，请从当前正文继续。")
        if (any(not isinstance(value.get(key), str) or not value[key] for key in ("input_event_id", "state_event_id", "operation"))
                or value["operation"] not in ("query", "cancel", "respond", "confirm", "continue", "choose", "clarify")
                or any(value.get(key) is not None and not isinstance(value[key], str) for key in ("route_id", "declaration_id", "window_id", "decision", "option_id"))):
            raise HostError("VALIDATION", 422, "请从当前行程卡的实际选择继续。")
        row = self.states(s).get(value.get("input_event_id"))
        if row is None or row["branch_id"] != s.branch_id:
            raise HostError("JOURNEY_INPUT_SOURCE", 409, "原选择不在当前有效分支；不会执行旧分支行程。")
        source = next(event for event in s.effective_view() if event["event_id"] == row["payload"]["input_event_id"])
        operation, phase = value.get("operation"), row["payload"]["phase"]
        if self.completed(s, row) is not None or phase in ("committed", "cancelled"):
            return self.response(s, row, request_id)
        if operation == "query":
            if phase in ("executing", "pending", "unknown", "not_found"):
                return self.status(s, source, row, request_id)
            return self.prepare(s, source, row, request_id,
                route_id=(row["payload"].get("ticket") or {}).get("intent", {}).get("route_id"),
                declaration_id=value.get('declaration_id') or (row['payload'].get('ticket') or {}).get('intent', {}).get('clock_declaration_id'))
        if value.get("state_event_id") != row["event_id"]:
            return self.response(s, row, request_id)
        if operation == "cancel" and phase in ("clarify", "confirm", "blocked", "not_found"):
            cancelled = self.save(s, source, {**row["payload"], "phase": "cancelled", "message": "已取消未执行的选择；原输入保留。"}, request_id)
            if row['payload'].get('actor_action_request_id'):
                self.host.actor_actions.confirmation_cancelled(s, source, row['payload']['actor_action_request_id'], '玩家取消首次时钟确认；行程未执行。')
            return self.response(s, cancelled, request_id)
        if operation == "respond" and phase == "pending":
            pending = self.host.world_actions.pending.current(s)
            if pending is None or pending["owner_request_id"] != row["payload"]["journey_request_id"]:
                raise HostError("JOURNEY_INPUT_QUERY_REQUIRED", 409, "原数值窗口已变化，请查询本次原行程。")
            result = self.host.world_actions.act({"request_id": request_id + ":world-response", "scope": self.host.world_actions.scope(s),
                "expected_revision": s.revision, "kind": "pending_response", 'actor_id': pending['frame']['window']['responder_id'],
                **{key: value.get(key) for key in ("window_id", "decision", "option_id")}})
            return self.status(s, source, row, request_id, result)
        if phase in ("executing", "pending", "unknown"):
            raise HostError("JOURNEY_INPUT_QUERY_REQUIRED", 409, "先查询原行程或继续原数值窗口；不能再次提交。")
        self.host.action_story.require_idle(s)
        ticket = row["payload"].get("ticket")
        if operation == 'confirm' and phase in ('clarify', 'blocked') and row['payload'].get('actor_action_request_id'):
            return self.prepare_actor(s, source, row, request_id, declaration_id=value.get('declaration_id'))
        if operation == "confirm" and phase == "confirm" and ticket is not None:
            if ticket["scope"] != self.host.world_actions.scope(s) or ticket["expected_revision"] != s.revision:
                return self.prepare(s, source, row, request_id, route_id=ticket["intent"].get("route_id"), declaration_id=ticket["intent"].get("clock_declaration_id"))
            if ticket["intent"].get("clock_declaration_id") and value.get("declaration_id") != ticket["intent"]["clock_declaration_id"]:
                return self.prepare(s, source, row, request_id, route_id=ticket["intent"].get("route_id"), declaration_id=value.get("declaration_id"))
            return self.execute(s, source, row, request_id)
        if operation == "continue" and phase == "not_found" and ticket is not None:
            return self.prepare(s, source, row, request_id, route_id=ticket["intent"].get("route_id"), declaration_id=ticket["intent"].get("clock_declaration_id"))
        if operation == "choose" and phase in ("clarify", "confirm", "blocked"):
            if value.get("route_id") not in {item["route_id"] for item in row["payload"].get("choices", [])}:
                raise HostError("JOURNEY_INPUT_ROUTE", 422, "只选择这次已返回的实际路线。")
            return self.prepare(s, source, row, request_id, route_id=value["route_id"], declaration_id=value.get("declaration_id"))
        if operation == "clarify" and row["payload"]["parsed"]["kind"] == "wait":
            if row['payload'].get('actor_action_request_id'):
                raise HostError('JOURNEY_INPUT_CHOICE', 422, '本选择绑定演员已理解的原意；可确认或取消，新的时长请在取消后交给演员。')
            text = value.get("text")
            if not isinstance(text, str):
                raise HostError("VALIDATION", 422, "请明确等待时长或游戏钟时刻。")
            text = text.strip().replace(" ", "")
            parsed = parse_action("等到" + text if duration(text.strip()) is None else "等" + text)
            if parsed is None:
                raise HostError("VALIDATION", 422, "请用精确时长或游戏钟时刻补充本次等待。")
            return self.prepare(s, source, row, request_id, parsed=parsed, declaration_id=value.get("declaration_id"))
        raise HostError("JOURNEY_INPUT_CHOICE", 422, "请从当前原行程的澄清、确认或查询入口继续。")
