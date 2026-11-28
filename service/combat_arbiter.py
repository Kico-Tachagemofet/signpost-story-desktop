"""Convert freeform action text to validated ledger arguments."""

import json
from pathlib import Path

import dnd_hub

from . import ledger_primitives as ledger, model_layer, party_contract


_PROMPT = Path(__file__).with_name("prompts") / "combat_arbiter.md"
_INTENT_FIELDS = {"intent_kind", "effect", "check", "rationale"}
_CHECK_FIELDS = {"actor", "key", "dc", "kind", "mode", "context"}


def _object(value, allowed, field):
    if not isinstance(value, dict) or set(value) - allowed:
        raise ledger.EngineRule("ARBITER_INTENT", f"{field} 含未声明的结算字段或不是对象")
    return value


def request_input(state, args):
    text = args.get("action_text")
    if not isinstance(text, str) or not text.strip():
        raise ledger.EngineRule("ARGS", "combat/freeform 需要 action_text 或 effect")
    combat = state.get("combat") or {}
    if not combat.get("active"):
        raise ledger.EngineRule("NOT_IN_COMBAT", "自由战斗裁定需要已开始的战斗")
    current = dnd_hub.current_combat_actor(state)[0]
    _, actor, actor_unit = ledger._unit(state, args.get("actor") or current or party_contract.primary_actor(state))
    if not dnd_hub.can_act(actor_unit):
        raise ledger.EngineRule("ACTOR_CANNOT_ACT", f"{actor} 现在无法行动")
    participants = []
    for entry in combat.get("order") or []:
        side, name, unit = dnd_hub.unit_by_entity_id(state, entry.get("entity_id"))
        if unit is None:
            continue
        distance = dnd_hub.distance_packet(state, actor_unit.get("entity_id"), unit.get("entity_id"))
        band = distance.get("band")
        row = {"name": name, "side": side, "hp": unit.get("hp"), "max_hp": unit.get("max"),
               "ac": unit.get("ac"), "temp_hp": unit.get("temp_hp", 0),
               "distance_band": ledger.BANDS[band] if band is not None else None,
               "slots": unit.get("slots") or {}, "conditions": list(unit.get("conditions") or {}),
               "dead": bool(dnd_hub.is_dead(unit)), "down": bool(dnd_hub.is_down(unit))}
        for key in ("saves", "attack", "spell_dc", "spell_mod", "pools", "resources"):
            if key in unit:
                row[key] = unit[key]
        if side == "foes":
            row["statblock"] = {key: unit[key] for key in
                                ("note", "traits", "specials", "special_abilities", "actions", "on_hit")
                                if key in unit}
        participants.append(row)
    return json.dumps({"state_slice": {"round": combat.get("round"), "current": current,
                                      "participants": participants},
                       "actor": actor, "action_text": text.strip()}, ensure_ascii=False), actor


def interpret(user_input, actor, *, host_config, secret_lookup, idempotency_key, log=None):
    adapter, _ = model_layer.adapter_from_config(host_config, log=log, secrets_lookup=secret_lookup,
                                                 purpose="combat_arbiter")
    request = model_layer.ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None),
                                       system=_PROMPT.read_text(encoding="utf-8"), user=user_input,
                                       idempotency_key=idempotency_key, purpose="combat_arbiter")
    try:
        result = adapter.call(model_layer.prepare_request(adapter, request))
    except model_layer.ModelRequestError as exc:
        raise ledger.EngineRule("ARBITER_MODEL", str(exc)) from exc
    if result.status != "ok":
        raise ledger.EngineRule("ARBITER_MODEL", (result.error or {}).get("detail") or "裁判模型没有返回结果")
    try:
        value = json.loads(result.raw_text)
    except (TypeError, ValueError) as exc:
        if adapter.provider == "fake":
            return {"intent_kind": "narrative_only", "effect": {}, "check": {}, "rationale": ""}
        raise ledger.EngineRule("ARBITER_JSON", "裁判模型需要返回纯 JSON 对象") from exc
    if adapter.provider == "fake" and isinstance(value, dict) and "intent_kind" not in value:
        return {"intent_kind": "narrative_only", "effect": {}, "check": {}, "rationale": ""}
    value = _object(value, _INTENT_FIELDS, "intent")
    kind = value.get("intent_kind")
    rationale = value.get("rationale", "")
    if not isinstance(rationale, str) or kind not in ("combat_effect", "skill_check", "narrative_only"):
        raise ledger.EngineRule("ARBITER_INTENT", "裁判意图类型或理由无效")
    effect = _object(value.get("effect", {}), ledger.EFFECT_FIELDS - {"effect_id"}, "effect")
    check = _object(value.get("check", {}), _CHECK_FIELDS, "check")
    if (bool(effect) != (kind == "combat_effect") or bool(check) != (kind == "skill_check")):
        raise ledger.EngineRule("ARBITER_INTENT", "裁判意图与 effect/check 字段不一致")
    if effect or check:
        operation = effect or check
        proposed_actor = operation.get("actor", actor)
        if not isinstance(proposed_actor, str) or proposed_actor.casefold() != actor.casefold():
            raise ledger.EngineRule("ARBITER_INTENT", "裁判不能替换行动者")
        operation["actor"] = actor
    return {"intent_kind": kind, "effect": effect, "check": check, "rationale": rationale}


def effect_id(args):
    value = args.get("effect_id")
    effect = args.get("effect")
    if value is None and isinstance(effect, dict):
        value = effect.get("effect_id")
    return ledger._id(value, "effect_id")


def replay(data, args):
    identity = effect_id(args)
    prior = ledger.replay(data, "freeform", identity)
    if prior is not None:
        return prior
    prior = ledger.replay_effect(data, identity)
    if prior is not None:
        return {**prior, "intent_kind": "combat_effect", "rationale": ""}
    return None


def execute(data, args, ctx):
    prior = replay(data, args)
    if prior is not None:
        return prior
    identity = effect_id(args)
    if "effect" in args:
        effect = _object(args["effect"], ledger.EFFECT_FIELDS, "effect")
        intent = {"intent_kind": "combat_effect", "effect": effect, "rationale": ""}
    else:
        intent = ctx.combat_intent
        if intent is None:
            raise ledger.EngineRule("ARBITER_INTENT", "自由行动需要宿主裁定")
    kind, rationale = intent["intent_kind"], intent["rationale"]
    if kind == "combat_effect":
        effect = dict(intent["effect"])
        effect["effect_id"] = identity
        if "actor" not in effect and args.get("actor") is not None:
            effect["actor"] = args["actor"]
        result = ledger.apply_combat_effect(data, effect, ctx)
    elif kind == "skill_check":
        result = ledger.propose_check(data, intent["check"], ctx, allow_npc=True)
    else:
        result = {"block_text": None, "retains_turn": True}
    return ledger.remember(data, "freeform", identity, {**result, "intent_kind": kind, "rationale": rationale})
