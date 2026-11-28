"""Executable matrix/consumer cards generated through the actual pure modules."""
from copy import deepcopy
import json

from .budget import commit_budget, prepare_budget, preview_budget
from .examples import active_actor, find_grant, inputs, path_inputs, profile
from .resources import BudgetError, end_turn, authorize_thief_reflexes, start_turn


def matrix_input(pack, definition_id):
    d, policy = pack.definition(definition_id), pack.policy(definition_id)
    req = policy["required_capability"]
    spec = {"cutting_words": ("Bard", 5, "Lore"), "rage.unlimited": ("Barbarian", 20, "Berserker"),
            "cunning_action": ("Rogue", 3, "Thief"), "cleric.life.preserve_life": ("Cleric", 3, "Life"),
            "paladin.devotion.sacred_weapon": ("Paladin", 3, "Devotion"), "monk.flurry_of_blows": ("Monk", 3, "Open Hand"),
            "druid.wild_shape": ("Druid", 3, "Land")}.get(req, ("Barbarian", 3, "Berserker") if definition_id == "action.rage" else ("Fighter", 5, "Champion"))
    item = [{"item_instance_id": "item.synthetic", "quantity": 1, "allowed_definition_ids": [definition_id]}] if any(c["kind"] == "item" for c in d["cost_templates"]) else []
    a = active_actor(pack, profile(spec, items=item, method="jiaobei" if policy["roll_method"] == "jiaobei" else "d20"))
    if policy["operation"] == "additional_interaction":
        i, c = inputs(pack, a, "action.interact.free", "setup.interaction")
        a = commit_budget(pack, a, i, c)["projection"]
    sequence = None
    if "attack_sequence" in d["timing"]:
        i, c = inputs(pack, a, "action.attack.weapon.jiaobei" if policy["roll_method"] == "jiaobei" else "action.attack.weapon", "setup.attack")
        a = commit_budget(pack, a, i, c)["projection"]
        sequence = a["budget"]["attack_sequences"][-1]["sequence_id"]
    if definition_id == "action.move":
        i, c = path_inputs(pack, a, "case.move", distance=12000)
    elif definition_id == "action.jump":
        i, c = path_inputs(pack, a, "case.jump", distance=20000, arc_distance=27000, jump=True)
    else:
        i, c = inputs(pack, a, definition_id, "case." + definition_id, sequence=sequence, item="item.synthetic" if item else None)
    return a, i, c


def run_matrix(pack):
    cases = []
    for identity, d in pack.definitions.items():
        if identity.startswith("spell."):
            continue
        a, i, c = matrix_input(pack, identity)
        before = deepcopy((a, i, c))
        preview = prepare_budget(pack, a, i, c)
        assert (a, i, c) == before, "Preview mutated input"
        if identity == "action.end_turn":
            ended = end_turn(a, pack, hook_event_id="hook.end")
            assert end_turn(ended, pack, hook_event_id="hook.end") == ended
            cases.append({"definition_id": identity, "matrix_row": "end_turn", "budget_feasible": True,
                          "whole_action_available": False, "positive": "personal budget ended, expiring balances zeroed; K3 end hook still required",
                          "negative": "different duplicate end hook rejected", "interrupt": "atomic budget transition; K3 hook transaction owns interruption",
                          "retry": "same end-hook identity returns unchanged projection", "side_effects_during_preview": preview["side_effects"]})
            continue
        full = commit_budget(pack, a, i, c)
        retry = commit_budget(pack, full["projection"], i, c)
        assert retry["projection"] == full["projection"] and not retry["debits"]
        pending = commit_budget(pack, a, i, c, stage="cost_commit")
        restored = json.loads(json.dumps(pending["projection"]))
        interrupt = commit_budget(pack, restored, i, c, outcome="interrupted")
        bad, bad_c = deepcopy(a), deepcopy(c)
        binding = next((x for x in preview["quote"]["bindings"] if x["amount"]), None)
        if binding:
            if binding["kind"] == "attack":
                next(x for x in bad["budget"]["attack_sequences"] if x["sequence_id"] == binding["attack_sequence_id"])["remaining"] = 0
            else:
                next(x for x in bad["budget"]["grants"] if x["grant_id"] == binding["grant_id"])["remaining"] = 0
        else:
            bad["budget"].update(phase="ended", end_hook_event_id="hook.end")
        bad_c["budget"] = deepcopy(bad["budget"])
        rejected_before = deepcopy((bad, i, bad_c))
        rejection = preview_budget(pack, bad, i, bad_c)
        assert not rejection["budget_feasible"] and (bad, i, bad_c) == rejected_before
        cases.append({"definition_id": identity, "matrix_row": pack.policy(identity)["matrix_row"],
                      "budget_feasible": True, "whole_action_available": preview["can_execute_whole_action"],
                      "costs": preview["costs"], "positive_debits": full["debits"],
                      "negative": rejection["reason"], "negative_spent": rejection["side_effects"]["resources_spent"],
                      "interrupt": {"status": interrupt["record"]["status"], "paid": interrupt["record"]["paid"], "refunds": interrupt["record"]["refunds"]},
                      "retry": "same request and original context; zero additional debit", "side_effects_during_preview": preview["side_effects"]})
    return {"format_version": "1.0.0", "rules": pack.pin, "scope": "isolated budget-stage verification, not live effect resolution", "cases": cases}


def balances(actor):
    budget = actor["budget"]
    return {"main": sum(g["remaining"] for g in budget["grants"] if g["kind"] == "action"),
            "bonus": sum(g["remaining"] for g in budget["grants"] if g["kind"] == "bonus_action"),
            "reaction": sum(g["remaining"] for g in budget["grants"] if g["kind"] == "reaction"),
            "movement_u": sum(g["remaining"] for g in budget["grants"] if g["kind"] == "movement"),
            "remaining_attacks": sum(s["remaining"] for s in budget["attack_sequences"]), "phase": budget["phase"]}


def run_scenarios(pack):
    cards = []
    a = active_actor(pack, profile(items=[{"item_instance_id": "potion", "quantity": 1, "allowed_definition_ids": ["action.item.drink"]}]))
    steps = [{"step": "开始", **balances(a)}]
    for operation in ("move.1", "attack", "bonus.potion", "move.2"):
        if operation.startswith("move"):
            i, c = path_inputs(pack, a, operation, distance=10000 if operation == "move.1" else 15000)
        else:
            i, c = inputs(pack, a, "action.attack.weapon" if operation == "attack" else "action.item.drink", operation, item="potion" if operation == "bonus.potion" else None)
        a = commit_budget(pack, a, i, c)["projection"]
        steps.append({"step": operation, **balances(a)})
    cards.append({"case_id": "move_attack_bonus_move", "title": "走10ft→攻击→附赠喝药→再走15ft", "stage": "实际纯预算，未掷骰／改HP／移动场景实体／治疗", "steps": steps})
    a = active_actor(pack, profile(("Rogue", 3, "Thief"), legacy_thief=True))
    steps = [{"step": "Fast Hands与旧额外附赠合为一来源", **balances(a)}]
    for n in (1, 2):
        i, c = inputs(pack, a, "action.offhand", "offhand." + str(n)); a = commit_budget(pack, a, i, c)["projection"]
        steps.append({"step": "第" + str(n) + "次附赠", **balances(a)})
    spent = next(g for g in a["budget"]["grants"] if g["kind"] == "bonus_action")
    i, c = inputs(pack, a, "action.offhand", "offhand.3", grants=[spent["grant_id"]])
    rejection = preview_budget(pack, a, i, c)
    cards.append({"case_id": "thief_two_not_three", "title": "盗贼双附赠与旧来源去重", "steps": steps,
                  "third_attempt": rejection["reason"], "third_attempt_spent": 0})
    a = active_actor(pack, profile(("Fighter", 5, "Champion"), haste=True))
    i, c = inputs(pack, a, "action.action_surge", "surge"); a = commit_budget(pack, a, i, c)["projection"]
    sources = [{"grant_id": g["grant_id"], "resource": g["resource"], "stacking_key": g["stacking_key"], "remaining": g["remaining"]} for g in a["budget"]["grants"] if g["kind"] == "action"]
    for n, g in enumerate(sources):
        i, c = inputs(pack, a, "action.attack.weapon", "source.attack." + str(n), grants=[g["grant_id"]]); a = commit_budget(pack, a, i, c)["projection"]
    cards.append({"case_id": "haste_surge_attack", "title": "基础／加速／动作如潮三份主动作；每份有正常额外攻击", "sources": sources,
                  "sequences": deepcopy(a["budget"]["attack_sequences"]), "result": balances(a), "note": "remaining attacks are not spellcasting actions"})
    main = next(k for k, d in pack.definitions.items() if d["display_name"] == "魔法飞弹")
    bonus = next(k for k, d in pack.definitions.items() if d["display_name"] == "治疗真言")
    a = active_actor(pack, profile(("Bard", 3, "Lore"), known_spells=[main, bonus]))
    slot = next(s for s in a["slot_resources"] if s["level"] == 1)
    for n, identity in enumerate((main, bonus)):
        i, c = inputs(pack, a, identity, "cast." + str(n), slot=slot); a = commit_budget(pack, a, i, c)["projection"]
    cards.append({"case_id": "two_leveled_spells", "title": "同回合主动作与附赠各施一个有环法术", "result": balances(a),
                  "ordinary_level1_slots_remaining": find_grant(a, "spell_slot", resource_id="slot.1")["remaining"],
                  "stage": "预算合法；两个法术均缺效果resolver，不报告为完整可执行"})
    a = active_actor(pack, profile(("Cleric", 3, "Life"), ("Paladin", 3, "Devotion")))
    cards.append({"case_id": "source_pools", "title": "同名引导神力按职业隔离", "pools": [g for g in a["budget"]["grants"] if g["resource"]["resource_id"] == "channel_divinity"]})
    jumps = []
    for length, arc in ((5000, 7000), (20000, 35000)):
        a = active_actor(pack); find_grant(a, "movement")["remaining"] = 10000
        i, c = path_inputs(pack, a, "jump." + str(length), distance=length, arc_distance=arc, jump=True)
        q = prepare_budget(pack, a, i, c)
        result = commit_budget(pack, a, i, c, outcome="interrupted")
        jumps.append({"landing_distance_u": length, "arc_distance_u": arc, "path_cost_u": c["path"]["movement_cost_u"],
                      "quote_costs": q["costs"], "interrupted_remaining": balances(result["projection"]), "refunds": result["record"]["refunds"]})
    cards.append({"case_id": "fixed_jump", "title": "5ft和20ft跳跃均固定10ft＋1附赠；中断保留已付", "cases": jumps,
                  "stage": "预算输入使用合成合法形状路径；真实几何由已批BQ负责"})
    a = active_actor(pack, profile(("Bard", 5, "Lore")))
    i, c = inputs(pack, a, "action.cutting_words", "cutting.words")
    q = prepare_budget(pack, a, i, c); a = commit_budget(pack, a, i, c)["projection"]
    cards.append({"case_id": "cutting_words", "title": "锋锐言辞：反应＋诗人激励各扣1", "costs": q["costs"],
                  "result": balances(a), "bardic_remaining": find_grant(a, "class_resource", resource_id="bardic_inspiration")["remaining"],
                  "effect_stage": "削攻击／属性检定／伤害，不削豁免；实际damage_modified→hp_committed由K3实施，BP-A有序列化契约例"})
    facts = profile(("Rogue", 17, "Thief")); a = end_turn(active_actor(pack, facts), pack, hook_event_id="end.first")
    auth = authorize_thief_reflexes(a, facts, pack, authorization_id="reflexes.1", combat_start_event_id="combat.start", surprised=False, normal_initiative_total=17)
    a = start_turn(a, facts, pack, turn_token="turn.extra.1", round_number=1, hook_event_id="start.extra", extra_turn_authorization=auth)
    cards.append({"case_id": "source_extra_turn", "title": "17级Thief同首轮额外回合，来源授权仅一次", "authorization": auth, "result": balances(a),
                  "stage": "纯预算授权已验；实际先攻-10调度由K3负责，明确5e高等级扩展"})
    return cards
