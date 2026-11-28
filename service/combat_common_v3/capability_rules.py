"""Source facts and eligibility shared by preview, execution and rule audit."""
from . import perception
from copy import deepcopy
from .contracts import need, exact
from . import space, effects

SPELL_OPERATIONS = {'family.restore_hp', 'dissonant_whispers', 'cloud_daggers', 'vicious_mockery', 'faerie_fire', 'hideous_laughter', 'hold_person', 'minor_illusion'}
CLASS_OPERATIONS = {'cutting_words', 'uncanny_dodge', 'sneak_attack'}


def spell_range(state, aid, tid, maximum, pack):
    """The source spell range is origin-to-aim, not weapon footprint reach."""
    if aid == tid: return {'within_range': True, 'clear': True}
    from . import ABSTRACT_PROFILE
    if state['spatial']['profile_id'] == ABSTRACT_PROFILE:
        route = state['spatial']['authority']['route']['offsets_u']
        answer = perception.range_result(state, aid, tid, maximum, pack)
        from .support_geometry import center_distance
        return {**answer, 'within_range':center_distance(route[aid],route[tid],state['spatial']['authority']['route'].get('source_geometry'))<=maximum}
    from service.combat_runtime import layered2d
    from .space.map import _view
    answer = layered2d.answer(_view(perception.effective_spatial(state, aid, pack), {}, {}), aid, {'type': 'range', 'actor_id': aid, 'target_id': tid,
        'measurement': 'origin_aim_3d', 'maximum_u': maximum, 'maximum_height_delta_u': None}, pack)
    return {**answer, 'clear': perception.range_result(state, aid, tid, maximum, pack)['clear']}


def class_level(actor, class_id):
    return sum(c['level'] for c in actor['source']['profile'].get('classes', []) if c['class_id'] == class_id)


def ability(actor, definition, pack):
    # A selected high-elf cantrip keeps its own INT source; it is not Bard CHA.
    name = definition['display_name']
    if name == '小幻象' and actor['source']['kind'] == 'pc':
        from service.combat_runtime import bridge as old_bridge
        selected = actor['source']['selection']
        try:
            race, subrace = old_bridge.resolve_race(selected.get('race'), selected.get('subrace'))
        except Exception:
            race, subrace = None, None
        if race == '精灵' and subrace == '高等精灵':
            need(name in selected['spells'], 'SPELL_ABILITY', 'Actual selected high-elf cantrip source required')
            chosen = 'int'
            from service.combat_runtime.weapons import proficiency_bonus
            bonus = proficiency_bonus(actor['source']['profile'])
            return {'ability': chosen, 'modifier': actor['body']['abilities'][chosen], 'save_dc': 8 + bonus + actor['body']['abilities'][chosen], 'source': 'selected.high_elf.minor_illusion'}
    chosen = actor['body']['spell_ability']
    need(chosen in actor['body']['abilities'] and type(actor['body']['spell_save_dc']) is int, 'SPELL_ABILITY', 'Actual selected spellcasting source required')
    return {'ability': chosen, 'modifier': actor['body']['abilities'][chosen], 'save_dc': actor['body']['spell_save_dc'], 'source': 'current.saved.spellcasting'}


def spell_facts(state, intent, operation, pack):
    aid = intent['actor_id']; actor = state['actors'][aid]; d = pack.definition(intent['definition_id'])
    source = pack.source_material['selected_spells']['spells'][d['display_name']]
    need(intent['definition_id'] in actor['projection']['known_spell_ids'], 'SPELL_NOT_KNOWN', 'Spell must retain its actual selected grant')
    need(not source['components'].get('v') or 'silenced' not in actor['body']['conditions'], 'CASTING_SILENCED', 'Actual verbal components are blocked by Silence')
    casting = ability(actor, d, pack)
    targets = intent['target'].get('entity_ids', [])
    maximum = 30000 if operation == 'hideous_laughter' else 60000
    need(bool(targets) and len(targets) == len(set(targets)), 'INVALID_TARGET', 'Distinct observed source targets or one placement anchor required')
    area_operation=operation in ('cloud_daggers','faerie_fire','minor_illusion')
    for tid in ([] if area_operation else targets):
        need(tid in state['actors'] and not state['actors'][tid]['body']['death']['dead'] and perception.visible(state, aid, tid, pack), 'INVALID_TARGET', 'Currently observed actual living source target required')
        result = spell_range(state, aid, tid, maximum, pack)
        need(result['within_range'] and result['clear'], 'OUT_OF_RANGE', 'Source spell range and actual effect line required')
    if operation == 'family.restore_hp':
        recipe = pack._legacy.family_recipe(intent['definition_id'])
        need(recipe is not None and all(state['actors'][tid]['body']['creature_type'] not in recipe['excludes_types'] for tid in targets), 'INVALID_TARGET', 'Healing source excludes these creature types')
    if operation == 'hold_person':
        need(all(state['actors'][tid]['body']['creature_type'] == 'humanoid' for tid in targets), 'INVALID_TARGET', 'Actual humanoid category required for Hold Person')
        need(len(targets) <= intent['choices']['spell_slot']['level'] - 1, 'INVALID_TARGET', 'Actual selected slot limits Hold Person targets')
        for first in targets:
            for second in targets:
                if first != second: need(spell_range(state, first, second, 30000, pack)['within_range'], 'OUT_OF_RANGE', 'Hold Person targets must be within30ft of one another')
    if operation == 'hideous_laughter':
        # Stored body modifiers are floor((score-10)/2): INT4 =>-3, INT5=>-3.
        # Read the actual score source where available; never infer score5 from-3.
        for tid in targets:
            target = state['actors'][tid]
            if target['source']['kind'] == 'pc': score = target['source']['profile']['abilities']['int']
            else:
                template = pack.source_material['templates'][target['source']['profile']['template_key']]
                score = template.get('reference_statistics', {}).get('ability_scores', {}).get('INT')
                if score is None: score = template.get('ability_scores', {}).get('INT')
            need(type(score) is int and score > 4, 'INVALID_TARGET', 'Hideous Laughter requires a real source Intelligence above4')
    need(operation != 'vicious_mockery' or all('deafened' not in state['actors'][tid]['body']['conditions'] for tid in targets), 'INVALID_TARGET', 'Mockery requires the actual target to hear')
    facts = {'spell': {'operation': operation, 'source_name': d['display_name'], 'casting': casting, 'maximum_range_u': maximum}}
    if operation == 'family.restore_hp': facts['family_recipe'] = deepcopy(recipe)
    if operation in ('cloud_daggers', 'faerie_fire', 'minor_illusion'):
        from . import areas
        need(len(targets) == 1, 'AREA_SOURCE_REQUIRED', 'One real placement anchor is required, not a hit list')
        facts['area'] = areas.plan(state, aid, targets[0], operation, pack)
    from .support_geometry import require_supported_targets
    require_supported_targets(state,facts['area']['covered_entity_ids'] if 'area' in facts else targets,operation)
    return facts


def attack_selection(state, aid, tid, weapon, pack=None):
    from .world_passives import enabled,attack_reasons
    if pack is not None and enabled(pack):
        reasons=attack_reasons(state,aid,tid,weapon,pack);low=bool(reasons['lower']);high=bool(reasons['higher'])
        return 'single' if low==high else 'lower' if low else 'higher'
    actor, target = state['actors'][aid], state['actors'][tid]
    low = weapon['disadvantage'] or bool(set(actor['body']['conditions']) & {'prone', 'poisoned', 'blinded', 'frightened', 'frightened_frozen', 'restrained'})
    high = bool(set(target['body']['conditions']) & {'prone', 'paralyzed', 'blinded', 'unconscious', 'restrained', 'faerie_fire'})
    high |= any(e['status'] == 'active' and e['target_id'] == aid and e.get('recipe_key') == 'hidden'
        and tid in e['parameters']['observer_ids'] for e in state.get('effects', {}).values())
    low = low or 'mockery_disadvantage' in actor['body']['conditions']
    return 'single' if low == high else 'lower' if low else 'higher'


def held(state, tid):
    return any(e['status'] == 'active' and e['target_id'] == tid and e.get('recipe_key') == 'hold_person' for e in state['effects'].values())


def sneak_eligible(state, frame, pack):
    aid = frame['intent']['actor_id']; actor = state['actors'][aid]
    weapon = frame['facts'].get('weapon')
    if 'sneak_attack' not in actor['projection']['capabilities'] or weapon is None: return False
    selected = next(w for w in actor['body']['equipment'] if w['instance_id'] == frame['intent']['choices']['weapon_instance_id'])
    if not (selected.get('finesse') or selected.get('ranged')) or frame['resolution']['attack_selection'] == 'lower': return False
    if frame['resolution']['attack_selection'] == 'higher': return True
    tid = frame['intent']['target']['entity_ids'][0]
    faction = next(p['faction_id'] for p in state['combat']['participants'] if p['entity_id'] == aid)
    for participant in state['combat']['participants']:
        ally = participant['entity_id']
        if ally in (aid, tid) or participant['faction_id'] != faction or effects.incapacitated(state['actors'][ally]): continue
        if perception.visible(state, ally, tid, pack) and perception.range_result(state, ally, tid, 5000, pack)['within_range']: return True
    return False


def critical(state, aid, tid, attack, pack):
    if attack['method'] == 'jiaobei' and not attack['success']: return False
    if attack['method'] == 'd20' and attack['faces'][attack['kept_index']] == 20: return True
    target = state['actors'][tid]
    held = any(e['status'] == 'active' and e['target_id'] == tid and e.get('recipe_key') == 'hold_person' for e in state['effects'].values())
    maximum = 10000 if held else 5000
    return 'paralyzed' in target['body']['conditions'] and perception.range_result(state, aid, tid, maximum, pack)['within_range']
