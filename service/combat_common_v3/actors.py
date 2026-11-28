"""Trusted source actors and the first fully bound ghoul claw recipe."""
from copy import deepcopy

from service.combat_rules.bp_b import resources as bp
from service.combat_rules.validator import fingerprint
from service.combat_runtime import actors as old_actors, bridge as old_bridge, weapons
from service.combat_runtime.physical_profiles import pc_template, creature_template
from .contracts import need, closed, exact, uint, identity

SKILLS = {'运动':'athletics', '体操':'acrobatics', '巧手':'sleight_of_hand', '隐匿':'stealth',
          '奥秘':'arcana', '历史':'history', '调查':'investigation', '自然':'nature', '宗教':'religion',
          '驯兽':'animal_handling', '洞悉':'insight', '医药':'medicine', '察觉':'perception', '求生':'survival',
          '欺瞒':'deception', '威吓':'intimidation', '表演':'performance', '游说':'persuasion'}


def _custom_card(unit, name, profile):
    card = unit.get("combat_card")
    need(type(card) is dict and card.get("custom") is True, "PARTY_SOURCE_REQUIRED",
         "Saved actor needs its own character card")
    need(card.get("name") == name, "PARTY_SOURCE_REQUIRED", "Saved card name must match the actual actor")
    race, subrace = old_bridge.resolve_race(card.get("race"), card.get("subrace"))
    need(race == profile["race_id"] and subrace == profile.get("subrace_id"),
         "PARTY_SOURCE_REQUIRED", "Saved card race must match the actual actor")
    build = unit.get("build") or {}
    need(any(c.get("class") == card.get("class") and c.get("subclass") == card.get("subclass")
             for c in build.get("classes") or ()), "PARTY_SOURCE_REQUIRED",
         "Saved card class/subclass must match the actual actor")
    selected = deepcopy(card)
    for key in ("spells", "weapons", "gear", "feats", "armor"):
        selected[key] = list(selected.get(key) or [])
    return selected


def pc_inputs(name, unit, pack):
    need(type(unit) is dict and all(type(unit.get(k)) is int for k in ("hp", "ac"))
         and all(type(unit[k]) is int for k in ("max", "temp_hp", "init", "spell_dc", "spell_mod") if k in unit),
         "PARTY_PROFILE", "Exact saved integer body facts required; no implicit numeric conversion")
    build = unit.get("build")
    need(type(build) is dict and type(build.get("classes")) is list and bool(build["classes"])
         and all(type(c) is dict and type(c.get("level")) is int and 1 <= c["level"] <= 20 for c in build["classes"]),
         "PARTY_PROFILE", "Exact source class levels required")
    scores = build.get("scores")
    need(type(scores) is dict and set(scores) == set(old_bridge.ABILITY_KEYS)
         and all(type(v) is int and 1 <= v <= 30 for v in scores.values()), "PARTY_PROFILE", "All six exact source ability scores required")
    need(type(unit.get("saves", {})) is dict and all(k in old_bridge.SAVE_KEYS and type(v) is int for k, v in unit.get("saves", {}).items()),
         "PARTY_PROFILE", "Typed source save modifiers required")
    need(build.get("attack_mode", "d20") in ("d20", "jiaobei"), "ROLL_METHOD", "Actual selected numerical or symbolic attack method required")
    custom = type(unit.get("combat_card")) is dict and unit["combat_card"].get("custom") is True
    if custom:
        profile = old_bridge.pc_profile(name, unit, pack)
        selected = _custom_card(unit, name, profile)
        profile["wearing_armor"] = bool(selected.get("armor"))
        profile["using_shield"] = bool(selected.get("shield"))
        adapted = deepcopy(unit)
        adapted["spells"] = list(dict.fromkeys(list(unit.get("spells") or []) + selected["spells"]))
        loadout = unit.get("equipment")
        if not loadout:
            loadout = [{"weapon": weapon, "grip": "one_handed", "ammunition_remaining": None}
                       for weapon in selected["weapons"]]
        need(bool(loadout), "EQUIPMENT_SELECTION", "Saved custom actor needs an actual weapon source")
        template = pc_template(profile, pack)
        body = old_bridge.pc_body(unit, profile, pack, loadout, template)
    else:
        selected = pack.source_material['selected_party']['party'].get(unit.get('entity_id'))
        need(selected is not None and selected['name'] == name and selected['race'] == build['race']
             and any(c['class'] == selected['class'] and c.get('subclass') == selected['subclass'] for c in build['classes']),
             'PARTY_SOURCE_REQUIRED', 'Current selected-card identity must match the actual saved actor')
        adapted = deepcopy(unit)
        # The retained selected-card grant is explicit source material, never an
        # inferred spell from a race name or an empty generic build.
        adapted['spells'] = list(dict.fromkeys(list(unit.get('spells') or []) + selected['spells']))
        loadout = unit.get('equipment')
        if loadout is None:
            current = (unit.get('attack') or {}).get('name')
            need(current in selected['weapons'], 'PARTY_SOURCE_REQUIRED', 'Actual saved attack weapon must have a selected-card source')
            loadout = [current] + [w for w in selected['weapons'] if w != current]
        profile = old_bridge.pc_profile(name, adapted, pack)
        profile['wearing_armor'] = True
        template = pc_template(profile, pack)
        body = old_bridge.pc_body(unit, profile, pack, loadout, template)
    import dnd_hub
    legacy_death = unit.get('death') or {}
    need(type(legacy_death) is dict and all(uint(legacy_death.get(key, 0), 3) for key in ('s', 'f')), 'PARTY_PROFILE', 'Actual bounded saved death counters required')
    dead = bool(dnd_hub.is_dead(unit))
    need(not (dead or dnd_hub.is_down(unit)) or body['hp'] == 0, 'PARTY_PROFILE', 'Saved dead/down flags cannot accompany positive HP')
    body['death'] = {'successes': legacy_death.get('s', 0), 'failures': legacy_death.get('f', 0), 'stable': legacy_death.get('s', 0) >= 3, 'dead': dead}
    # Zero-HP survival is a current derivation, not a permanent source origin.
    # lifecycle refreshes it after the immutable actor origins are captured.
    if not custom:
        body['perception']['darkvision_range_u'] = 60000
    from .selected_abilities import enabled
    active = unit.get('active_weapons') if enabled(pack) else None
    if active is not None:
        need(type(active) is list and 1 <= len(active) <= 2 and len(set(active)) == len(active)
             and set(active) <= {w['instance_id'] for w in body['equipment']}, 'EQUIPMENT_SELECTION', 'Saved active weapons must be actually carried')
        for entry in body['equipment']: entry['equipped'] = entry['instance_id'] in active
    else:
        for entry in body['equipment']:
            if entry.get('ranged'): entry['equipped'] = False
    return profile, body, selected


def pc(name, unit, pack, scope, combat_id):
    profile, body, selected = pc_inputs(name, unit, pack)
    result = old_actors.pc_actor(profile, pack, scope=scope, combat_id=combat_id,
        turn_token=identity("common.turn", [combat_id, 1, profile["actor_id"]]), body=body)
    result['source']['selection'] = deepcopy(selected)
    skills = unit.get('skills') or {}
    from .selected_abilities import enabled
    result['source']['skills'] = ({SKILLS.get(key, key): value for key, value in skills.items()
        if (key in SKILLS or key in SKILLS.values()) and type(value) is int} if enabled(pack)
        else {'investigation': skills['调查']} if type(skills.get('调查')) is int else {})
    return result


def creature(actor_id, template_key, pack, scope, combat_id):
    if template_key == 'stormwreck_ghoul': return ghoul(actor_id, pack, scope, combat_id)
    if template_key in ('stormwreck_kobold','stormwreck_harpy','stormwreck_violet_fungus'):
        from .source_creatures import create
        return create(actor_id,template_key,pack,scope,combat_id)
    need(template_key == 'stormwreck_zombie_2014', 'MISSING_RESOLVER', 'Only actually bound source creatures are currently enabled')
    return old_actors.creature_actor(pack, source_id='packs/stormwreck/statblocks.json', pointer='/僵尸', actor_id=actor_id,
        scope=scope, combat_id=combat_id, turn_token=identity('common.turn', [combat_id, 1, actor_id]),
        physical_template=creature_template('僵尸', pack))


def ghoul(actor_id, pack, scope, combat_id):
    source = pack.source_material["ghoul"]
    stats, defenses, physical = source["reference_statistics"], source["defenses"], source["physical_body"]
    profile = {"actor_id": actor_id, "source_id": "packs/stormwreck/statblocks.json", "pointer": "/食尸鬼",
               "template_key": source["editorial_template_key"], "template_fingerprint": fingerprint(source),
               "value_fingerprint": source["source_refs"][0]["value_fingerprint"]}
    speed = stats["speed_ft"]["walk"] * 1000
    grants = [bp.grant(bp.resource("turn", name, "actor", actor_id), kind, capacity, "turn_start", actor_id,
              expires=kind != "reaction", eligibility="movement_only" if kind == "movement" else "any_action",
              remaining=capacity if kind == "reaction" else 0)
              for name, kind, capacity in (("main", "action", 1), ("bonus", "bonus_action", 1), ("reaction", "reaction", 1),
                                           ("movement", "movement", speed), ("interaction", "interaction", 1))]
    params = {"grants": grants, "movement_speed_u": speed, "attacks_per_action": 1, "capabilities": ["budget.basic", "creature.statblock"],
              "slot_resources": [], "item_resources": [], "unlimited_resources": [], "known_spell_ids": [], "attack_roll_method": "d20",
              "derivation_scope": "verified Stormwreck ghoul full template; no PC class/race inference"}
    projection = old_actors._projection(params, profile, pack, scope, combat_id, identity("common.turn", [combat_id, 1, actor_id]), 1)
    template = {"template_id": "common.body.ghoul.standing", "source_reference": "stormwreck_ghoul#/physical_body",
                "source_fingerprint": fingerprint(physical), "radius_u": physical["radius_u"], "height_u": physical["height_u"],
                "maximum_jump_distance_u": 0, "maximum_jump_rise_u": 0, "maximum_safe_fall_u": 0,
                "capability_scope": "standing only"}
    body = {"hp": stats["hit_points"], "max_hp": stats["hit_points"], "temp_hp": 0, "ac": stats["armor_class"],
            "initiative_modifier": stats["initiative_modifier"], "creature_type": source["identity"]["creature_type"],
            "abilities": {k.lower(): v for k, v in stats["ability_modifiers"].items()},
            "save_modifiers": {k.lower(): v for k, v in stats["saving_throw_totals"].items()},
            "spell_ability": None, "spell_save_dc": None, "spell_attack_modifier": None,
            "conditions": [], "resistances": deepcopy(defenses["damage_resistances"]), "immunities": deepcopy(defenses["damage_immunities"]),
            "condition_immunities": deepcopy(defenses["condition_immunities"]), "vulnerabilities": deepcopy(defenses["damage_vulnerabilities"]),
            "traits": [], "death": {"successes": 0, "failures": 0, "stable": False, "dead": False}, "concentration_effect_id": None,
            "equipment": [{"instance_id": actor_id + ".claw", "kind": "natural", "equipped": True,
                "source_id": "common.source.ghoul", "source_pointer": "/actions/claw", "source_value_fingerprint": fingerprint(source),
                "dice": "2d4+2", "attack_modifier": 4, "damage_type": "slashing", "reach_u": 5000, "finesse": False, "ranged": False}],
            "perception": {"sight_range_u": 120000, "darkvision_range_u": source["senses"]["darkvision_ft"] * 1000,
                           "blindsight_range_u": 0, "see_invisibility": False}, "physical_template": template, "monster_multiattack": None}
    bp.check_projection(projection, pack)
    return {"source": {"kind": "creature", "profile": profile}, "projection": projection, "body": old_actors._body(body)}


def start_turn(actor, pack, token, round_number, event_id):
    if actor["source"]["kind"] == "pc":
        return old_actors.start_actor_turn(actor, pack, turn_token=token, round_number=round_number, hook_event_id=event_id)["projection"]
    p = deepcopy(actor["projection"])
    bp.check_projection(p, pack)
    old = p["budget"]
    need(old["phase"] in ("not_started", "ended") and type(round_number) is int and round_number >= old["round"], "TURN_ORDER", "Actual later personal turn required")
    need(not any(r["status"] == "pending" for r in p["budget_records"]), "PENDING_ROOT", "Settle child/root before refresh")
    need(not any(r["turn_token"] == token for r in p["refresh_records"]), "TURN_TOKEN_REUSE", "Personal turn token already consumed")
    for g in p["budget"]["grants"]:
        if g["refresh"]["on"] == "turn_start":
            g["remaining"] = g["capacity"]
    p["budget"].update(turn_token=token, round=round_number, phase="active", start_hook_event_id=event_id,
                       end_hook_event_id=None, attack_sequences=[], limits=[])
    p["refresh_records"].append({"type": "turn_start", "turn_token": token, "round": round_number, "combat_id": p["combat_id"],
        "event_id": event_id, "extra_turn_authorization_id": None, "extra_turn_source_occurrence_id": None, "extra_turn_authorization_fingerprint": None})
    bp.check_projection(p, pack)
    return p


def weapon(actor, instance_id, pack, *, operation='attack', require_ammunition=True):
    selected = next((w for w in actor["body"]["equipment"] if w["instance_id"] == instance_id and w["equipped"]), None)
    need(selected is not None, "ITEM_REQUIRED", "Select an actually equipped source weapon")
    if actor["source"]["kind"] == "creature":
        need(not selected.get('ranged'), 'CREATURE_RANGED_UNAVAILABLE',
             'This retained creature ranged source has no executable attack adapter yet')
        if actor['source']['profile']['template_key'] in ('stormwreck_kobold','stormwreck_harpy','stormwreck_violet_fungus'):
            from .source_creatures import weapon as actual_weapon
            return actual_weapon(actor,selected,pack)
        if actor['source']['profile']['template_key'] == 'stormwreck_zombie_2014':
            template = pack.source_material['templates']['stormwreck_zombie_2014']
            slam = next(a for a in template['actions'] if a['editorial_action_key'] == 'slam')
            need(actor['source']['profile']['template_fingerprint'] == fingerprint(template)
                 and selected['source_id'] == 'packs/stormwreck/statblocks.json'
                 and selected['source_pointer'] == '/僵尸/attack' and selected['dice'] == slam['damage_parts'][0]['dice']
                 and selected['attack_modifier'] == slam['attack_bonus'] and selected['reach_u'] == slam['reach_ft'] * 1000
                 and selected['damage_type'] == slam['damage_parts'][0]['damage_type'], 'COMMON_SOURCE', 'Real zombie Slam facts required')
            return {'dice': selected['dice'], 'attack_modifier': selected['attack_modifier'], 'damage_modifier': 0,
                'damage_type': selected['damage_type'], 'reach_u': selected['reach_u'], 'on_hit': None, 'disadvantage': False}
        template = pack.source_material["ghoul"]
        claw = next(a for a in template["actions"] if a["editorial_action_key"] == "claw")
        need(actor["source"]["profile"]["template_fingerprint"] == fingerprint(template)
             and selected["source_id"] == "common.source.ghoul" and selected["source_pointer"] == "/actions/claw"
             and selected["source_value_fingerprint"] == fingerprint(template)
             and selected["attack_modifier"] == claw["attack_bonus"] and selected["dice"] == claw["damage_parts"][0]["dice"]
             and selected["damage_type"] == claw["damage_parts"][0]["damage_type"] and selected["reach_u"] == claw["reach_ft"] * 1000,
             "COMMON_SOURCE", "Claw identity/facts differ from full installed source")
        return {"dice": selected["dice"], "attack_modifier": selected["attack_modifier"], "damage_modifier": 0,
                "damage_type": selected["damage_type"], "reach_u": selected["reach_u"], "on_hit": "ghoul_paralysis", "disadvantage": False}
    value = weapons.facts(pack, selected["source_pointer"])
    need(selected.get("source_value_fingerprint") == value["source_value_fingerprint"], "WEAPON_SOURCE", "Actual equipment source changed")
    from .selected_abilities import enabled
    need(value['special_kind'] is None and (enabled(pack) or value['ammunition'] is None), 'MISSING_RESOLVER', 'This installed source must expose its actual ordinary weapon executor')
    profile, body = actor["source"]["profile"], actor["body"]
    ability = weapons.attack_ability(value, body)
    proficiency = weapons.proficiency_bonus(profile) if weapons.proficient(profile, pack, value["name"]) else 0
    need(selected["attack_modifier"] == ability + proficiency, "WEAPON_SOURCE", "Materialized attack modifier differs from real source/build")
    if operation == 'offhand':
        others = [w for w in body['equipment'] if w['equipped'] and w['instance_id'] != instance_id and w.get('kind') == 'weapon']
        need(value['light'] and not value['two_handed'] and not value['ammunition'] and selected['grip'] == 'one_handed'
             and any(weapons.facts(pack, w['source_pointer'])['light'] and w['grip'] == 'one_handed' for w in others),
             'OFFHAND_LIGHT_REQUIRED', 'Actual two light one-handed weapons must be equipped')
    if value['ammunition'] and require_ammunition:
        remaining = selected['ammunition_remaining']
        need(remaining is None or type(remaining) is int and remaining > 0, 'AMMUNITION_EMPTY', 'Actual ammunition is empty')
    return {"dice": value["versatile_dice"] if selected.get("grip") == "two_handed" and value["versatile_dice"] else value["dice"],
            "attack_modifier": ability + proficiency, "damage_modifier": min(0, ability) if operation == 'offhand' and 'two_weapon_fighting' not in actor['projection']['capabilities'] else ability,
            "damage_type": value["damage_type"], "reach_u": value['ammunition']['long_u'] if value['ammunition'] else value["reach_u"],
            "on_hit": None, "disadvantage": weapons.heavy_disadvantage(profile, value, 'ranged' if value['ammunition'] else 'melee')}


def attack_facts(state, actor_id, target_id, instance_id, pack, *, operation='attack', require_ammunition=True):
    from . import perception, capability_rules
    actor = state['actors'][actor_id]
    from .support_geometry import require_supported_targets
    require_supported_targets(state,[target_id],operation)
    if actor['source']['kind']=='creature' and actor['source']['profile']['template_key']=='stormwreck_harpy' and actor['body']['monster_multiattack'] is not None and operation=='attack':
        first=any(g['kind']=='action' and g['remaining'] for g in actor['projection']['budget']['grants'])
        need(instance_id==actor_id+('.claw' if first else '.club'),'HARPY_MULTIATTACK_SOURCE','The actual harpy multiattack uses one Claw then one Club')
    value = weapon(actor, instance_id, pack, operation=operation, require_ammunition=require_ammunition)
    selected = next(w for w in actor['body']['equipment'] if w['instance_id'] == instance_id)
    if selected.get('ranged'):
        source = weapons.facts(pack, selected['source_pointer'])
        reach = capability_rules.spell_range(state, actor_id, target_id, source['ammunition']['long_u'], pack)
        need(reach['within_range'] and reach['clear'], 'OUT_OF_RANGE', 'Actual source bow range and effect line required')
        value['disadvantage'] |= not capability_rules.spell_range(state, actor_id, target_id, source['ammunition']['normal_u'], pack)['within_range']
        value['disadvantage'] |= any(p['faction_id'] != next(row['faction_id'] for row in state['combat']['participants'] if row['entity_id'] == actor_id)
            and p['entity_id'] != actor_id and state['actors'][p['entity_id']]['body']['hp'] > 0
            and perception.visible(state, actor_id, p['entity_id'], pack)
            and perception.range_result(state, actor_id, p['entity_id'], 5000, pack)['within_range'] for p in state['combat']['participants'])
    else:
        reach = perception.range_result(state, actor_id, target_id, value['reach_u'], pack)
        need(reach['within_range'] and reach['clear'], 'OUT_OF_RANGE', 'Real known range and effect line cannot reach target')
    return value


def immune_to_ghoul(actor):
    return actor["body"]["creature_type"] == "undead" or (actor["source"]["kind"] == "pc" and actor["source"]["profile"]["race_id"] == "精灵")


def validate(actor, pack):
    closed(actor, {"source", "projection", "body"}, "COMMON_ACTOR")
    closed(actor["source"], {"kind", "profile"} | ({'selection', 'skills'} if actor['source'].get('kind') == 'pc' else set()), "COMMON_ACTOR")
    if actor['source']['kind'] == 'pc':
        selection = actor['source'].get('selection')
        if type(selection) is dict and selection.get('custom') is True:
            profile = actor['source']['profile']
            need(selection.get('name') is not None
                 and old_bridge.resolve_race(selection.get('race'), selection.get('subrace'))
                     == (profile['race_id'], profile.get('subrace_id'))
                 and any(c['class_id'] == selection.get('class') and c.get('subclass_id') == selection.get('subclass')
                         for c in profile['classes']),
                 'COMMON_SOURCE', 'Custom card identity must remain the actual saved actor')
            for key in ('spells', 'weapons', 'gear', 'feats', 'armor'):
                need(type(selection.get(key)) is list, 'COMMON_SOURCE', 'Custom card retained lists required')
        else:
            expected = pack.source_material['selected_party']['party'].get(actor['source']['profile']['actor_id'])
            need(expected is not None and exact(actor['source']['selection'], expected), 'COMMON_SOURCE', 'Selected-card occurrence must remain exact')
        from .selected_abilities import enabled
        need(type(actor['source']['skills']) is dict and set(actor['source']['skills']) <= (set(SKILLS.values()) if enabled(pack) else {'investigation'}) and
             all(type(v) is int and -100 <= v <= 100 for v in actor['source']['skills'].values()), 'COMMON_SOURCE', 'Actual typed saved skill totals required')
    old_actors._body(actor["body"])
    need(actor["source"]["kind"] in ("pc", "creature"), "COMMON_ACTOR", "Source category required")
    body = actor["body"]
    need(type(body["abilities"]) is dict and set(body["abilities"]) == {"str", "dex", "con", "int", "wis", "cha"}
         and all(type(v) is int for v in body["abilities"].values())
         and type(body["save_modifiers"]) is dict and set(body["save_modifiers"]) <= set(body["abilities"])
         and all(type(v) is int for v in body["save_modifiers"].values()), "COMMON_ACTOR", "Exact body ability/save maps required")
    closed(body["death"], {"successes", "failures", "stable", "dead"}, "COMMON_ACTOR")
    need(all(uint(body["death"][k], 3) for k in ("successes", "failures")) and all(type(body["death"][k]) is bool for k in ("stable", "dead")), "COMMON_ACTOR", "Exact death counters/flags required")
    closed(body["perception"], {"sight_range_u", "darkvision_range_u", "blindsight_range_u", "see_invisibility"}, "COMMON_ACTOR")
    need(all(uint(body["perception"][k]) for k in ("sight_range_u", "darkvision_range_u", "blindsight_range_u"))
         and type(body["perception"]["see_invisibility"]) is bool, "COMMON_ACTOR", "Exact source perception required")
    for key in ("conditions", "resistances", "immunities", "condition_immunities", "vulnerabilities"):
        need(type(body[key]) is list and all(type(v) is str for v in body[key]) and len(body[key]) == len(set(body[key])), "COMMON_ACTOR", "Unique typed body facts required")
    template_key = actor['source'].get('profile',{}).get('template_key')
    expected_traits = (pack.source_material['templates'][template_key]['traits']
        if template_key in ('stormwreck_zombie_2014','stormwreck_kobold','stormwreck_harpy','stormwreck_violet_fungus') else [])
    from .harpy import enabled as harpy_enabled
    multi={'template_key':'stormwreck_harpy','children':['claw','club']} if template_key=='stormwreck_harpy' and harpy_enabled(pack) else None
    need(exact(body['traits'], expected_traits) and exact(body['monster_multiattack'],multi),
         "MISSING_RESOLVER", "Only currently bound source traits may enter this runtime")
    if actor["source"]["kind"] == "pc":
        need(exact(body["physical_template"], pc_template(actor["source"]["profile"], pack)), "COMMON_ACTOR", "Physical body must equal actual installed source template")
    need(type(body["equipment"]) is list and bool(body["equipment"]), "COMMON_ACTOR", "Actual source equipment required")
    for w in actor["body"]["equipment"]:
        need(type(w) is dict and type(w.get("equipped")) is bool, "COMMON_ACTOR", "Exact equipment flag required")
        if actor["source"]["kind"] == "pc":
            value = weapons.facts(pack, w["source_pointer"])
            profile = actor['source']['profile']
            modifier = weapons.attack_ability(value, body) + (weapons.proficiency_bonus(profile) if weapons.proficient(profile, pack, value['name']) else 0)
            expected = weapons.equipment_entry(pack, w["source_pointer"], w["instance_id"], grip=w["grip"],
                ammunition_remaining=w["ammunition_remaining"], equipped=w['equipped'], attack_modifier=modifier)
            need(exact(expected, w), "COMMON_ACTOR", "Equipped or retained equipment must equal actual source materialization")
        if w["equipped"]:
            weapon(actor, w["instance_id"], pack, require_ammunition=False)
