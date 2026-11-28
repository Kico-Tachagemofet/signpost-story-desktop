"""Public, durable receipts and ordinary-actor continuation of settled actions.

This module never calls a world/journey producer. A receipt is committed in the
same batch as its engine source; retries only enter the existing narrator path.
"""
from copy import deepcopy

from . import events as ev

RECEIPT = "action.receipt"
REQUEST = "action.narration_requested"
STARTED = "action.narration_started"
PREPARATIONS = {"equip", "bardic_roll"}
NAMES = {"bardic_grant": "吟游激励", "bardic_roll": "检定激励设置", "equip": "更换装备",
         "song_of_rest": "休憩曲", "stand": "起身", "check": "物件检定", "contact": "建立接触",
         "listen_sample": "聆听声样", "mimic": "声音模仿", "create_identity": "建立假身份",
         "prepare_disguise": "准备易容", "wear_disguise": "穿戴易容", "forge": "仿写文书",
         "end_concentration": "结束专注", "investigate_illusion": "调查幻象", "relocate": "移动落点",
         "survival_wait": "被动等待"}
CONDITIONS = {"prone": "倒地", "paralyzed": "麻痹", "incapacitated": "失能", "unconscious": "昏迷",
              "frightened": "恐慌", "frightened_frozen": "恐慌僵住", "charmed": "魅惑", "faerie_fire": "妖火",
              "poisoned": "中毒", "mockery_disadvantage": "恶意嘲笑", "blinded": "目盲", "deafened": "耳聋",
              "silenced": "沉默", "restrained": "束缚"}


def _text(value):
    return value if isinstance(value, str) else ""


def _number(value):
    return type(value) is int


def receipts(s):
    view = s.effective_view()
    by_id = {row["event_id"]: row for row in view}
    seen, result = set(), []
    for row in view:
        body = row.get("payload") or {}
        source = by_id.get(body.get("source_event_id"))
        if (row.get("type") != RECEIPT or body.get("schema") != "public-action-receipt/1"
                or source is None or source.get("source") != "engine"
                or source.get("type") != body.get("source_type")
                or source.get("type") not in ("world.runtime", "engine.journey", "engine.play")
                or source["event_id"] in seen):
            continue
        seen.add(source["event_id"])
        result.append(row)
    return result


def consumed_ids(s):
    return {rid for row in s.effective_view() if row.get("type") == "narration.rendered"
            for rid in (row.get("payload") or {}).get("action_receipt_ids", [])}


def public_result(row):
    body = row["payload"]
    return {"event_id": row["event_id"], **deepcopy({key: body[key] for key in (
        "schema", "source_event_id", "source_type", "action_name", "actor_name", "targets",
        "summary", "costs", "duration_seconds", "narration_mode", "outcome_kind",
        "input_event_id", "input_text", "input_clarification", "actor_id") if key in body})}


def packet_results(s, trigger):
    """Only public receipt fields; engine proofs/roll packets never reach actor."""
    done = consumed_ids(s)
    requested = (trigger.get("payload") or {}).get("receipt_event_ids") if trigger.get("type") == REQUEST else None
    result = []
    for row in receipts(s):
        if row["event_id"] in done:
            continue
        if row['payload'].get('actor_action_owned') and row['payload'].get('input_event_id') != trigger.get('event_id'):
            continue
        if requested is not None and row["event_id"] not in requested and row["payload"].get("narration_mode") != "deferred":
            continue
        if (int(row["seq"]) > int(trigger.get("seq") or 0)
                and row['payload'].get('input_event_id') != trigger.get('event_id')):
            continue
        result.append(public_result(row))
    return result


def sources_valid(s, packet):
    wanted = packet.get("action_receipts") or []
    if not wanted:
        return True
    current = {row["event_id"]: row["payload"] for row in receipts(s)}
    done = consumed_ids(s)
    return all(row.get("event_id") in current and row["event_id"] not in done
               and current[row["event_id"]].get("source_event_id") == row.get("source_event_id") for row in wanted)


class ActionStory:
    def __init__(self, host):
        self.host = host
        self.dispatching = {}

    def require_idle(self, s):
        """Admission before a new mechanical action, never after its commit."""
        if self.host.director is not None and self.host.director.busy():
            from .host import HostError
            raise HostError("DIRECTOR_REVIEW_IN_PROGRESS", 409, "原导演工作仍在进行，请先处理原任务。")
        if self.host.director_v2 is not None:
            self.host.director_v2.before_input(s, {"kind": "ui"})
        if self.host.narrator is not None:
            self.host.narrator.before_input(s, {"kind": "ui"})

    def public_context(self, s, *, state=None):
        # Freeze visible labels before an action can hide/move its target.
        data = {}
        try:
            world = self.host.world_actions
            data = world.public(s, world.actor(s), state=state)
        except Exception:
            self.host.log.warning("action receipt has only public party labels", exc_info=True)
        if not isinstance(data, dict):
            data = {}
        names = {unit.get("entity_id"): name for name, unit in (s.state.get("party") or {}).items()}
        names.update({row.get("entity_id"): row.get("name") for row in data.get("targets", data.get("party", []))})
        return {"names": {key: _text(value) for key, value in names.items() if key and value},
                "objects": {row.get("object_id"): _text(row.get("label")) for row in data.get("objects", [])},
                "anchors": {row.get("anchor_id"): _text(row.get("label")) for row in data.get("anchors", [])},
                "spells": {row.get("definition_id"): _text(row.get("name")) for row in data.get("known_spells", [])},
                "items": {row.get("item_instance_id"): _text(row.get("label") or row.get("name")) for row in data.get("owned_items", [])},
                "presences": {row.get("presence_id"): _text(row.get("name")) for row in data.get("presences", [])
                              if row.get("can_observe") or row.get("can_listen")},
                "bodies": {row["entity_id"]: {key: deepcopy(row["body"][key]) for key in ("hp", "conditions") if key in row["body"]}
                           for row in data.get("targets", data.get("party", [])) if isinstance(row.get("body"), dict)}}

    @staticmethod
    def body_summary(before, after, ids=None, *, hp_recorded=()):
        result = []
        for key, body in before["bodies"].items():
            current, name = after["bodies"].get(key), before["names"].get(key)
            if not current or not name or ids is not None and key not in ids:
                continue
            if key not in hp_recorded and _number(body.get("hp")) and _number(current.get("hp")) and body["hp"] != current["hp"]:
                result.append(f"{name}生命 {body['hp']} → {current['hp']}。")
            if body.get("conditions") != current.get("conditions") and isinstance(current.get("conditions"), list):
                labels = [CONDITIONS.get(item, "其他公开状态") for item in current["conditions"]]
                result.append(name + "当前可见状态：" + ("、".join(labels) if labels else "无") + "。")
        return result

    @staticmethod
    def spell_summary(mechanical, command, before, after):
        """Copy explicit public facts from the same operation's event list."""
        result, hp_recorded, seen = [], set(), set()
        names = {**before["names"], **after["names"]}
        visible = set(before["bodies"]) | set(after["bodies"])
        for event in (mechanical.get("result") or {}).get("events") or []:
            if not isinstance(event, dict) or not event.get("event_id") or event["event_id"] in seen:
                continue
            seen.add(event["event_id"])
            body = event.get("payload") or {}
            kind, target = body.get("type"), body.get("target_id")
            if target in visible and target in names and kind in ("healing_committed", "damage_committed"):
                amount_key = "healing" if kind == "healing_committed" else "amount"
                if all(_number(body.get(key)) for key in ("hp_before", "hp_after", amount_key)):
                    label = "治疗点数" if kind == "healing_committed" else "实际伤害"
                    result.append(f"{names[target]}生命 {body['hp_before']} → {body['hp_after']}；本次{label} {body[amount_key]}。")
                    hp_recorded.add(target)
            elif kind == "rule_effect_created" and body.get("source_actor_id") == command.get("actor_id"):
                label = {"minor_illusion": "小幻象", "cloud_daggers": "匕首之云"}.get(body.get("recipe_key"))
                if label:
                    result.append(f"本次已在所选位置创建{label}。")
        return result, hp_recorded

    @staticmethod
    def _costs(raw, context):
        if not isinstance(raw, list):
            return None
        result = []
        for cost in raw:
            if not isinstance(cost, dict) or not _number(cost.get("amount")):
                continue
            kind, level = cost.get("kind"), cost.get("level")
            label = (f"{level}环法术位" if kind == "spell_slot" and _number(level) else
                     "吟游激励" if cost.get("resource_id") == "bardic_inspiration" else
                     context["items"].get(cost.get("item_instance_id"), "所用实物") if kind == "item" else "所用资源")
            result.append({"label": label, "amount": cost["amount"]})
        return result if len(result) == len(raw) else None

    def world_draft(self, s, source, mechanical, command, context, after_context):
        source.setdefault("event_id", ev.new_ulid())
        if any(row["payload"].get("source_event_id") == source["event_id"] for row in receipts(s)):
            return None
        action, outcome = command["action"], self.host.world_actions.public_outcome(mechanical)
        names = context["names"]
        name = (context["spells"].get(command.get("definition_id")) or _text(outcome.get("name")) or "施法") if action == "cast" else (
            context["items"].get(command.get("item_instance_id"), "使用物品") if action == "use_item" else
            "长休" if action == "rest" and command.get("kind") == "long" else "短休" if action == "rest" else NAMES.get(action, "场外行动"))
        ids = command.get("target_ids") or ([command["target_id"]] if command.get("target_id") else
              [command["listener_id"]] if command.get("listener_id") else [])
        targets = [names[key] for key in ids if key in names]
        if command.get("anchor_id") in context["anchors"]:
            targets = [context["anchors"][command["anchor_id"]]]
        if not targets and outcome.get("target_id") in context["objects"]:
            targets = [context["objects"][outcome["target_id"]]]
        if not targets and command.get("presence_id") in context["presences"]:
            targets = [context["presences"][command["presence_id"]]]
        if not targets and action == "contact":
            targets = [after_context["names"][row["entity_id"]] for row in outcome.get("presences", [])
                       if row.get("entity_id") in after_context["names"]]
        if not targets and action in ("rest", "song_of_rest"):
            targets = [name for name in outcome.get("actors", {}) if name in names.values()]
        if not targets and action in PREPARATIONS | {"stand", "end_concentration"} and command.get("actor_id") in names:
            targets = [names[command["actor_id"]]]
        summary = []
        kind = outcome.get("kind")
        if kind == "interrupted":
            summary.append("原动作因当前状态中断；此前已发生的结果保留。")
        elif kind == "healing" and all(_number(outcome.get(k)) for k in ("hp_before", "hp_after", "amount")):
            summary.append(f"生命 {outcome['hp_before']} → {outcome['hp_after']}；本次治疗点数 {outcome['amount']}。")
        elif kind == "bardic_granted" and _number(outcome.get("die_sides")):
            summary.append(f"获得一次 d{outcome['die_sides']} 吟游激励，长休前有效。")
        elif kind == "bardic_roll_configured":
            summary.append("下次数值检定已选择使用激励。" if outcome.get("enabled") else "下次数值检定将保留激励。")
        elif kind == "equipment_changed":
            summary.append("所选装备已更换并保存。")
        elif kind == "scroll_cast" and _number(outcome.get("pool")):
            summary.append(f"本次实际睡眠点数 {outcome['pool']}。")
        elif kind == "illusion_investigation":
            summary.append("本次已看穿幻象。" if outcome.get("success") else "本次未看穿幻象。")
        elif kind == "song_of_rest" and _number(outcome.get("remaining")):
            summary.append(f"本次短休恢复已结算；本长休剩余休憩曲 {outcome['remaining']} 次。")
        elif kind == "mimic":
            summary.append("本次声音模仿成功。" if outcome.get("success") else "本次声音模仿未成功。")
        for check in outcome.get("checks") or []:
            if _number(check.get("total")) and type(check.get("success")) is bool:
                summary.append(f"公开检定合计 {check['total']}：{'成功' if check['success'] else '失败'}。")
        if kind in ("spell", "scroll_cast"):
            affected = outcome.get("target_ids") or [row.get("target_id") for row in outcome.get("targets", []) if isinstance(row, dict)] or ids
            spell_lines, hp_recorded = self.spell_summary(mechanical, command, context, after_context)
            summary.extend(spell_lines)
            summary.extend(self.body_summary(context, after_context, affected, hp_recorded=hp_recorded))
        elif kind in ("rest", "song_of_rest", "stand", "survival_wait"):
            summary.extend(self.body_summary(context, after_context))
        if not summary:
            summary.append(f"{name}已按本次正式结果结算。")
        binding = self.host.actor_actions.binding(s, source.get('request_id'))
        if binding:
            source['causation_id'] = binding['input_event_id']
            source['payload']['input_event_id'] = binding['input_event_id']
        return self._draft(source, {"action_name": name, "actor_name": names.get(command.get("actor_id"), "当前行动者"),
            'actor_id': command.get('actor_id'), 'actor_action_owned': binding is not None, **(binding or {}),
            "targets": targets, "summary": summary, "outcome_kind": kind, "costs": self._costs(mechanical.get("costs"), context),
            "duration_seconds": mechanical.get("duration_seconds") if _number(mechanical.get("duration_seconds")) else None,
            "narration_mode": "deferred" if binding or action in PREPARATIONS or kind == "interrupted" else "brief"})

    def journey_draft(self, s, source, before_context, after_context):
        raw = (source.get("payload") or {}).get("receipt") or {}
        action = (raw.get("intent") or {}).get("action_id")
        if action not in ("journey.travel", "journey.wait"):
            return None  # World-clock advances inside another action are not a second action.
        source.setdefault("event_id", ev.new_ulid())
        result = raw.get("result") or {}
        route = result.get("route") or {}
        label = _text(route.get("name")) if action == "journey.travel" else "原地等待"
        clock = result.get("clock_after") or {}
        summary = ["本次行程与实际到达已保存。" if action == "journey.travel" else "本次实际等待已保存；不作为休息。"]
        if _text(clock.get("label")):
            summary.append("当前时间：" + clock["label"] + "。")
        summary.extend(self.body_summary(before_context, after_context))
        journey_input = getattr(self.host, "journey_input", None)
        binding = self.host.actor_actions.binding(s, raw.get('request_id'))
        actor_owned = binding is not None
        binding = binding or (journey_input.binding(s, raw.get("request_id")) if journey_input is not None else None)
        if binding:
            source["causation_id"] = binding["input_event_id"]
            source["payload"]["input_event_id"] = binding["input_event_id"]
        return self._draft(source, {"action_name": label or "旅行", "actor_name": "同行队伍", "targets": [],
            "summary": summary, "costs": None, "duration_seconds": raw.get("duration_seconds") if _number(raw.get("duration_seconds")) else None,
            "narration_mode": "deferred" if actor_owned else "brief", 'actor_action_owned': actor_owned, **(binding or {})})

    def play_draft(self, s, source, before_view, before_inventory, duration=None):
        """Public module operation receipt; private module proofs stay at source."""
        source.setdefault('event_id', ev.new_ulid())
        raw = (source.get('payload') or {}).get('receipt') or {}
        action, target = raw.get('action_id'), raw.get('target_id')
        labels = {'room.enter': '探索移动', 'object.inspect': '查看物件', 'object.open': '打开物件',
            'object.take': '拿取物件', 'npc.turn_in': '交付任务', 'npc.claim': '领取已核定回报'}
        names = {row['id']: row.get('name') for key in ('objects', 'quests') for row in before_view.get(key) or []}
        binding = self.host.actor_actions.binding(s, raw.get('request_id'))
        if binding:
            source['causation_id'] = binding['input_event_id']; source['payload']['input_event_id'] = binding['input_event_id']
        summary = ['本次操作已由原场景规则结算；可知内容以最新场景与任务记录为准。']
        after_items = (s.state.get('inventory') or {}).get('items') or {}
        for name in set(before_inventory) | set(after_items):
            old, new = before_inventory.get(name, 0), after_items.get(name, 0)
            if isinstance(old, dict): old = old.get('数量')
            if isinstance(new, dict): new = new.get('数量')
            if type(old) is int and type(new) is int and old != new:
                summary.append(f'共享背包 {name}：{old} → {new}。')
        actor_name = next((name for name, unit in s.state['party'].items() if unit.get('entity_id') == raw.get('actor_id')), '当前行动者')
        return self._draft(source, {'action_name': labels.get(action, '场景操作'), 'actor_name': actor_name,
            'actor_id': raw.get('actor_id'), 'targets': [names[target]] if names.get(target) else [],
            'summary': summary, 'costs': None, 'duration_seconds': duration,
            'outcome_kind': (raw.get('result') or {}).get('kind'),
            'narration_mode': 'deferred' if binding else 'brief', 'actor_action_owned': binding is not None, **(binding or {})})

    @staticmethod
    def _draft(source, public):
        result = ev.draft(RECEIPT, {"schema": "public-action-receipt/1", "source_event_id": source["event_id"],
            "source_type": source["type"], **public}, source="engine", causation_id=source["event_id"])
        result["event_id"] = ev.new_ulid()
        return result

    def trigger_allowed(self, s, trigger):
        if trigger.get("type") != REQUEST:
            return True
        if s is None or self.host.session is not s or self.host.closing or self.host.shutting_down:
            return False
        wanted = (trigger.get("payload") or {}).get("receipt_event_ids") or []
        available = {row["event_id"] for row in receipts(s)} - consumed_ids(s)
        return bool(self.host.session is s and not self.host.closing and not self.host.shutting_down
                    and wanted and all(key in available for key in wanted)
                    and any(row["event_id"] == trigger.get("event_id") for row in s.effective_view()))

    def after_commit(self, s, envs):
        if not any(row.get("type") == RECEIPT for row in envs):
            return
        if self.host.actor_actions.after_commit(s, envs):
            return
        try:
            self.start_pending(s)
        except Exception:
            # The mechanical batch is already durable. Never turn a derived
            # scheduling failure into an instruction to repeat the action.
            self.host.log.exception("settled action narration remains pending")

    def start_pending(self, s):
        if (self.host.session is not s or self.host.model_recovering or self.host.closing
                or self.host.shutting_down or s.storage_pending is not None):
            return None
        narrator = self.host.narrator
        if narrator is None or narrator.busy() or self.host.play._combat_active(s):
            return None
        actor_pending = self.host.actor_actions.start_pending(s)
        if actor_pending is not None:
            return actor_pending
        from .host import HostError
        try:
            self.require_idle(s)
        except HostError:
            return None  # A suspended actor/director keeps its original trigger.
        done = consumed_ids(s)
        requested = {rid for row in s.effective_view() if row.get("type") == REQUEST
                     for rid in (row.get("payload") or {}).get("receipt_event_ids", [])}
        row = next((row for row in receipts(s) if row["event_id"] not in done | requested
                    and row["payload"].get("narration_mode") == "brief"), None)
        if row is not None:
            return self._request(s, row, "action-story:" + row["event_id"])
        return None

    def _request(self, s, receipt, request_id):
        beat_id = s.next_id("b")
        s.meta["current_beat"] = beat_id
        body = receipt["payload"]
        draft = ev.draft(REQUEST, {"receipt_event_ids": [receipt["event_id"]], "kind": "settled_action",
            "text": "已结算结果：" + body["action_name"] + (" → " + "、".join(body["targets"]) if body["targets"] else "")},
            source="engine", causation_id=receipt["event_id"])
        trigger = self.host._commit(s, [draft], request_id=request_id, state_changed=False, beat_id=beat_id, snapshot=False)[0]
        return self._dispatch(s, trigger)

    def _dispatch(self, s, trigger):
        key = (s.session_id, trigger["event_id"])
        if key in self.dispatching or not self.trigger_allowed(s, trigger):
            saved = deepcopy(self.dispatching.get(key) or {})
            current = self.host.narrator.current if self.host.narrator is not None else None
            if not current or current.get("call_id") != saved.get("call_id"):
                saved["call_id"] = None
            return {"ok": True, "narration_pending": True, "beat_id": trigger.get("beat_id"), "seq": trigger["seq"], **saved}
        self.dispatching[key] = {}
        try:
            result = self.host.schedule_action_actor(s, trigger)
            self.dispatching[key] = deepcopy(result)
            return result
        except Exception:
            self.dispatching.pop(key, None)
            raise

    def request(self, s, request_id, value):
        from .host import HostError
        if (type(value) is not dict or set(value) - {"receipt_event_id", "scope", "confirm_unknown"}
                or not _text(value.get("receipt_event_id")) or type(value.get("confirm_unknown", False)) is not bool):
            raise HostError("VALIDATION", 422, "请选择原已结算行动的叙述入口。")
        if value.get("scope") != self.host.world_actions.scope(s):
            raise HostError("ACTION_SCOPE_CHANGED", 409, "手札、分支或打开会话已变化；请从当前回执继续。")
        row = next((row for row in receipts(s) if row["event_id"] == value["receipt_event_id"]), None)
        if row is None:
            raise HostError("ACTION_SOURCE_CHANGED", 409, "原行动或其来源已改变，请重新读取当前手札。")
        if row["event_id"] in consumed_ids(s):
            return {"ok": True, "request_id": request_id, "call_id": None, "narration_complete": True, "seq": row["seq"]}
        if self.host.narrator is None:
            raise HostError("NARRATOR_UNAVAILABLE", 503, "行动已生效，叙述服务尚未连接。")
        if self.host.closing or self.host.shutting_down:
            raise HostError("SHUTTING_DOWN", 503, "行动已保存，手札关闭后请重开再续本次正文。")
        if self.host.play._combat_active(s):
            raise HostError("ACTION_STORY_IN_COMBAT", 409, "原行动保留，先按当前战斗与阅读门继续。")
        self.require_idle(s)
        if row['payload'].get('actor_action_owned'):
            return self.host.actor_actions.retry_narration(s, row, request_id)
        requests = [event for event in s.effective_view() if event.get("type") == REQUEST
                    and row["event_id"] in (event.get("payload") or {}).get("receipt_event_ids", [])]
        trigger = requests[-1] if requests else None
        if trigger:
            failures = [event for event in s.effective_view() if event.get("type") in ("beat.failed", "beat.cancelled")
                        and event.get("causation_id") == trigger["event_id"]]
            if failures:
                failed = failures[-1]
                if (failed.get("payload", {}).get("delivery") or {}).get("state") == "outcome_unknown" and not value.get("confirm_unknown"):
                    raise HostError("MODEL_OUTCOME_UNKNOWN", 409, "行动已生效；先查询原叙述结果，新叙述调用可能再次计费。")
                return self.host.narrator.regenerate(s, {"request_id": request_id, "target_event_id": failed["event_id"],
                    "confirm_unknown": value.get("confirm_unknown", False)})
            return {"request_id": request_id, **self._dispatch(s, trigger)}
        return {"request_id": request_id, **self._request(s, row, request_id)}
