"""Small source-backed initial capability set, compiled by fixed code only."""
from copy import deepcopy
import json
import hashlib
from pathlib import Path

from service.combat_rules.bp_b.catalogue import resolve_pointer, value_fingerprint
from service.combat_rules.validator import definition_content_fingerprint, fingerprint
from .contracts import need, exact
from .selected_abilities import ACTION_OPERATIONS as SELECTED_ABILITY_OPERATIONS
from .harpy import ACTIONS as HARPY_ACTION_OPERATIONS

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
# Existing finite B receipt revision, independent of JSON byte formatting.
LEGACY_WORLD_OPERATION_REVISION = '7d1077483c6b8083924dd9d1da52db5bde0eee55d1626b7538231be32fa09e56'
WORLD_OPERATION_REVISION = '62e4e10b78d4c69eb8d49be9f85f46a3147dc89af4c51f410c991673ab211f28'
WORLD_OPERATION_REVISIONS = {LEGACY_WORLD_OPERATION_REVISION: 25, WORLD_OPERATION_REVISION: 29}
WORLD_SPELLS_REVISION = 'stormwreck.world-operations.20261029.1'
WORLD_OPERATION_REVISIONS[WORLD_SPELLS_REVISION] = 40
WORLD_SURVIVAL_REVISION = 'stormwreck.world-operations.20261029.2'
WORLD_OPERATION_REVISIONS[WORLD_SURVIVAL_REVISION] = 41


def source_material(base):
    ghoul = json.loads(GHOUL_PATH.read_text(encoding="utf8"))
    need(ghoul["editorial_template_key"] == "stormwreck_ghoul", "COMMON_SOURCE", "Exact approved ghoul source required")
    for ref in ghoul["source_refs"]:
        raw = base.source_bytes(ref["source_path"])
        need(value_fingerprint(resolve_pointer(json.loads(raw), ref["pointer"])) == ref["value_fingerprint"], "COMMON_SOURCE", "Ghoul original occurrence differs")
    claw = next(a for a in ghoul["actions"] if a["editorial_action_key"] == "claw")
    need(claw["attack_bonus"] == 4 and claw["damage_parts"] == [{"dice": "2d4+2", "damage_type": "slashing"}]
         and ghoul["reference_statistics"]["speed_ft"]["walk"] == 30, "COMMON_SOURCE", "Closed approved claw recipe differs")
    zombie = json.loads((SOURCES / 'stormwreck_zombie_2014.json').read_text(encoding='utf-8'))
    need(exact(zombie, base.adopted['templates']['stormwreck_zombie_2014']), 'COMMON_SOURCE', 'Zombie must be the actually approved old template')
    selected = json.loads((SOURCES / 'selected-party.json').read_text(encoding='utf-8'))
    # Selected-card text and historical paths travel inside this adopted JSON.
    # Publishing/reading it does not require a historical handoff directory.
    spells = json.loads((SOURCES / 'selected-spells.json').read_text(encoding='utf-8'))
    raw = base.source_bytes('spells5e.json')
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
            need(value_fingerprint(resolve_pointer(json.loads(source_bytes), ref['pointer'])) == ref['value_fingerprint'],
                 'COMMON_SOURCE', 'Actual selected recipe occurrence changed')
    for key in ('faerie_fire', 'hideous_laughter'):
        adoption = recipes['new_adoptions'][key]
        need(adoption['source_sha256'] == spells['source_sha256'] and resolve_pointer(actual, adoption['source_pointer']) == actual[adoption['source_name']],
             'COMMON_SOURCE', 'New selected adoption lost its actual local spell source')
    world_adoptions = json.loads((SOURCES / 'house-world-adoptions.json').read_text(encoding='utf-8'))
    need(world_adoptions['contract_version'] == 'common-world-adoptions/1' and world_adoptions['runtime_version'] == '2.2.0',
         'COMMON_SOURCE', 'Actual fixed world adoption required')
    # Adopted world-rule excerpts are installed material; original raw files are
    # authoring provenance rather than a runtime or installer checksum gate.
    world_table = (SOURCES / 'world-operation-sources.json').read_bytes()
    table = json.loads(world_table)
    need(table['schema'] == 'stormwreck-world-operation-sources/1' and len(table['rows']) == 41,
         'COMMON_SOURCE', 'Fixed world time/source metadata required; presence is not executor support')
    transit = json.loads((SOURCES / 'world-transit-adoption.json').read_text(encoding='utf-8-sig'))
    need(transit['contract_version'] == 'common-world-transit-adoption/1'
         and transit['ordinary_climb']['rule'] == 'source_easy_rigging' and transit['ordinary_climb']['check'] is None,
         'COMMON_SOURCE', 'The existing fixed routes and explicit easy-rigging source are required')
    c4 = json.loads((SOURCES / 'stormwreck-C4-abstract-arrival.json').read_text(encoding='utf-8'))
    need(c4['contract_version'] == 'stormwreck-C4-abstract-arrival/1' and c4['count'] == 2
         and c4['encounter_id'] == 'stormwreck.shipwreck.captain', 'COMMON_SOURCE', 'The source-specific C4 author placement is required')
    abilities = json.loads((SOURCES / 'selected-abilities.json').read_text(encoding='utf-8'))
    need(abilities['contract_version'] == 'common-selected-abilities/1'
         and abilities['adoption_id'] == 'root.selected-abilities.20261028', 'COMMON_SOURCE', 'Actual selected ability adoption required')
    world_spells = json.loads((SOURCES / 'world-spells-passives.json').read_text(encoding='utf-8'))
    need(world_spells['contract_version'] == 'common-world-spells-passives/1'
         and world_spells['adoption_id'] == 'root.world-spells-passives.20261029',
         'COMMON_SOURCE', 'Actual adopted world spell and passive sources required')
    templates = {'stormwreck_ghoul': ghoul, 'stormwreck_zombie_2014': zombie}
    for key in ('stormwreck_kobold', 'stormwreck_harpy', 'stormwreck_violet_fungus'):
        value = json.loads((SOURCES / (key + '.json')).read_text(encoding='utf-8'))
        need(value['editorial_template_key'] == key, 'COMMON_SOURCE', 'Actual finite full creature template required')
        templates[key] = value
    return {"ghoul": ghoul, "ghoul_fingerprint": fingerprint(ghoul), 'selected_recipes': recipes,
            'templates': templates,
            'selected_party': selected, 'selected_spells': spells, 'world_adoptions': world_adoptions,
            'world_operation_source_table': table, 'world_operation_policy_sha256': WORLD_SURVIVAL_REVISION,
            'world_transit': transit, 'c4_encounter': c4, 'selected_abilities': abilities,
            'world_spells_passives': world_spells}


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
    from .selected_abilities import compile_definitions
    extra_definitions, extra_policies, extra_operations = compile_definitions(legacy)
    definitions.update(extra_definitions); policies.update(extra_policies); operations.update(extra_operations)
    from .harpy import compile_definitions as compile_harpy
    extra_definitions,extra_policies,extra_operations=compile_harpy(legacy)
    definitions.update(extra_definitions);policies.update(extra_policies);operations.update(extra_operations)
    return definitions, policies, operations
