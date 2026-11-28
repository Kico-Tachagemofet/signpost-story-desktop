"""Small source-backed initial capability set, compiled by fixed code only."""
from copy import deepcopy
import json
import hashlib
from pathlib import Path

from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from service.combat_rules.validator import definition_content_fingerprint, fingerprint
from .contracts import need, exact

from service.combat_runtime.installation import REPO as ROOT
SOURCES = Path(__file__).resolve().parent / 'data/sources'
GHOUL_PATH = SOURCES / 'stormwreck_ghoul.json'
ACTIONS = {"action.move": "move", "action.attack.weapon": "attack", "action.strike.weapon": "attack",
           "action.attack.weapon.jiaobei": "attack", "action.strike.weapon.jiaobei": "attack",
           "action.opportunity": "opportunity", "action.opportunity.jiaobei": "opportunity", "action.end_turn": "end_turn", "action.stand": "stand"}
CLASS_ACTIONS = {'action.cutting_words': 'cutting_words', 'action.uncanny_dodge': 'uncanny_dodge', 'action.sneak_attack': 'sneak_attack'}
CLASS_ACTIONS['action.turn_start_hook'] = 'start_hooks'
SELECTED_EXECUTORS = {'治疗真言': 'family.restore_hp', '不谐低语': 'dissonant_whispers', '匕首之云': 'cloud_daggers',
    '恶意嘲笑': 'vicious_mockery', '妖火': 'faerie_fire', '塔莎狂笑': 'hideous_laughter', '定人术': 'hold_person', '小幻象': 'minor_illusion'}


def source_material(base):
    ghoul = json.loads(GHOUL_PATH.read_text(encoding="utf8"))
    need(ghoul["editorial_template_key"] == "stormwreck_ghoul", "COMMON_SOURCE", "Exact approved ghoul source required")
    for ref in ghoul["source_refs"]:
        raw = base.source_bytes(ref["source_path"])
        need("sha256:" + __import__("hashlib").sha256(raw).hexdigest() == ref["file_fingerprint"], "COMMON_SOURCE", "Ghoul source bytes differ")
        need(value_fingerprint(resolve_pointer(json.loads(raw), ref["pointer"])) == ref["value_fingerprint"], "COMMON_SOURCE", "Ghoul original occurrence differs")
    claw = next(a for a in ghoul["actions"] if a["editorial_action_key"] == "claw")
    need(claw["attack_bonus"] == 4 and claw["damage_parts"] == [{"dice": "2d4+2", "damage_type": "slashing"}]
         and ghoul["reference_statistics"]["speed_ft"]["walk"] == 30, "COMMON_SOURCE", "Closed approved claw recipe differs")
    zombie = json.loads((SOURCES / 'stormwreck_zombie_2014.json').read_text(encoding='utf-8'))
    need(exact(zombie, base.adopted['templates']['stormwreck_zombie_2014']), 'COMMON_SOURCE', 'Zombie must be the actually approved old template')
    selected = json.loads((SOURCES / 'selected-party.json').read_text(encoding='utf-8'))
    for ref in selected['source_refs']:
        raw = (ROOT / ref['path']).read_bytes()
        need('sha256:' + hashlib.sha256(raw).hexdigest() == ref['sha256'], 'COMMON_SOURCE', 'Selected-card adoption source changed')
        lines = raw.decode('utf-8-sig').splitlines()
        need(all(lines[row['line']-1] == row['text'] for row in ref['selected_lines']), 'COMMON_SOURCE', 'Selected-card line differs')
    spells = json.loads((SOURCES / 'selected-spells.json').read_text(encoding='utf-8'))
    raw = base.source_bytes('spells5e.json')
    need('sha256:' + hashlib.sha256(raw).hexdigest() == spells['source_sha256'], 'COMMON_SOURCE', 'Selected spell source changed')
    actual = json.loads(raw)
    need(exact(spells['spells'], {name: actual[name] for name in selected['party']['entity-000001']['spells']}),
         'COMMON_SOURCE', 'Selected eight differ from original source')
    recipes = json.loads((SOURCES / 'selected-eight-recipes.json').read_text(encoding='utf-8'))
    need(recipes['contract'] == 'selected-eight-recipes/1' and set(recipes['original_semantic_snapshots']) ==
         {'cloud_daggers', 'dissonant_whispers_bg3', 'healing_word', 'hold_person_bg3', 'minor_illusion_bg3', 'vicious_mockery'},
         'COMMON_SOURCE', 'Closed eight selected-source recipes required')
    for recipe in recipes['original_semantic_snapshots'].values():
        for ref in recipe['source_refs']:
            source_bytes = base.source_bytes(ref['source_path'])
            need('sha256:' + hashlib.sha256(source_bytes).hexdigest() == ref['file_fingerprint'] and
                 value_fingerprint(resolve_pointer(json.loads(source_bytes), ref['pointer'])) == ref['value_fingerprint'],
                 'COMMON_SOURCE', 'Actual selected recipe occurrence changed')
    for key in ('faerie_fire', 'hideous_laughter'):
        adoption = recipes['new_adoptions'][key]
        need(adoption['source_sha256'] == spells['source_sha256'] and resolve_pointer(actual, adoption['source_pointer']) == actual[adoption['source_name']],
             'COMMON_SOURCE', 'New selected adoption lost its actual local spell source')
    return {"ghoul": ghoul, "ghoul_fingerprint": fingerprint(ghoul), 'selected_recipes': recipes,
            'templates': {'stormwreck_ghoul': ghoul, 'stormwreck_zombie_2014': zombie},
            'selected_party': selected, 'selected_spells': spells}


def compile_content(legacy):
    definitions, policies = {}, {}
    operations = {**ACTIONS, **CLASS_ACTIONS}
    for did, operation in operations.items():
        d, p = legacy.definition(did), legacy.policy(did)
        d.pop("rules", None)
        if did == "action.move":
            d["target"].update(selection="entities", min_targets=1, max_targets=1)
            d["cost_templates"][0]["rule_ref"] = "cost.common_movement.v1"
        d["status"].update(entry="available")
        d["effects"] = [{**e, "resolver_id": "common." + operation + ".v2"} for e in d["effects"]]
        definitions[did], policies[did] = d, p
    selected = source_material(legacy)['selected_spells']['spells']
    for did, original in legacy.definitions.items():
        if original['display_name'] not in selected: continue
        d = deepcopy(original); d.pop('rules', None)
        operation = SELECTED_EXECUTORS.get(d['display_name'])
        d['status'].update(entry='available' if operation is not None else 'unavailable')
        if operation is not None:
            operations[did] = operation
            d['status'].update(definition='defined', resolver='implemented', verification='isolated')
            if operation in ('cloud_daggers', 'faerie_fire', 'minor_illusion'): d['target'].update(selection='entities', min_targets=1, max_targets=1)
            if operation == 'hold_person': d['target'].update(max_targets=8)
            if operation in ('vicious_mockery', 'faerie_fire', 'hideous_laughter', 'hold_person'):
                d['checks'] = [{'stage': 'save_roll', 'method': 'd20', 'modifier_policy': 'normal', 'rule_ref': 'common.source.save.v2'}]
                if operation == 'vicious_mockery': d['checks'].append({'stage': 'damage_roll', 'method': 'dice', 'modifier_policy': 'normal', 'rule_ref': 'common.source.mockery.v2'})
            d['effects'] = [{**e, 'resolver_id': 'common.' + operation + '.v2'} for e in d['effects']]
        definitions[did], policies[did] = d, legacy.policy(did)
    # Source Minor Illusion's ordinary Investigation action uses a real main
    # action. This fixed compiler alone supplies the bounded image interface.
    d = legacy.definition('action.interact.main'); d.pop('rules', None)
    d.update(definition_id='action.investigate_illusion', display_name='调查小幻象', precondition_rule_ids=['common.illusion.observed.v2'])
    d['target'].update(selection='object', min_targets=0, max_targets=0)
    d['checks'] = [{'stage': 'ability_check', 'method': 'd20', 'modifier_policy': 'normal', 'rule_ref': 'common.illusion.investigation.v2'}]
    d['effects'] = [{**e, 'resolver_id': 'common.investigate_illusion.v2'} for e in d['effects']]
    did = d['definition_id']; definitions[did] = d
    policies[did] = {**legacy.policy('action.interact.main'), 'operation': 'spend'}
    operations[did] = 'investigate_illusion'
    return definitions, policies, operations
