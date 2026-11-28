"""Source-qualified hiding on the declared route, without invented map cover."""
from .contracts import need, closed
from . import ABSTRACT_PROFILE


def validate_sources(setup, actors):
    zones = setup.get('hide_zones', [])
    need(type(zones) is list, 'HIDE_SOURCE_REQUIRED', 'Actual source concealment list required')
    for zone in zones:
        closed(zone, {'source_ref', 'minimum_u', 'maximum_u', 'obscurity', 'observer_ids'}, 'HIDE_SOURCE_REQUIRED')
        need(type(zone['source_ref']) is str and zone['source_ref'] and zone['obscurity'] == 'heavy'
             and type(zone['minimum_u']) is type(zone['maximum_u']) is int
             and -10_000_000 <= zone['minimum_u'] < zone['maximum_u'] <= 10_000_000
             and type(zone['observer_ids']) is list and len(zone['observer_ids']) == len(set(zone['observer_ids']))
             and set(zone['observer_ids']) <= set(actors), 'HIDE_SOURCE_REQUIRED', 'Bounded declared concealment and actual observer sources required')


def passive(actor, pack):
    if actor['source']['kind'] == 'pc':
        modifier = actor['source'].get('skills', {}).get('perception')
        need(type(modifier) is int, 'SKILL_SOURCE_REQUIRED', 'Observer needs actual saved Perception total')
        return 10 + modifier
    template = pack.source_material['templates'][actor['source']['profile']['template_key']]
    value = template.get('senses', {}).get('passive_perception')
    need(type(value) is int, 'SKILL_SOURCE_REQUIRED', 'Observer needs actual source passive Perception')
    return value


def qualification(state, actor_id, pack):
    from . import perception, effects
    need(state['spatial']['profile_id'] == ABSTRACT_PROFILE, 'HIDE_SOURCE_REQUIRED', 'This scene has no connected source concealment port')
    actor = state['actors'][actor_id]
    need('faerie_fire' not in actor['body']['conditions'], 'HIDE_REVEALED', 'Faerie Fire prevents hiding from actual sight')
    faction = next(p['faction_id'] for p in state['combat']['participants'] if p['entity_id'] == actor_id)
    observers = sorted(p['entity_id'] for p in state['combat']['participants'] if p['faction_id'] != faction
        and not effects.incapacitated(state['actors'][p['entity_id']]) and 'blinded' not in state['actors'][p['entity_id']]['body']['conditions'])
    need(observers, 'HIDE_SOURCE_REQUIRED', 'An actual opposing observer and source concealment are required')
    setup = state['spatial']['source']['declaration']['setup']; validate_sources(setup, state['actors'])
    offset = state['spatial']['authority']['route']['offsets_u'][actor_id]
    zones = [z for z in setup.get('hide_zones', []) if z['minimum_u'] <= offset <= z['maximum_u'] and set(observers) <= set(z['observer_ids'])]
    need(zones, 'HIDE_OBSERVED', 'This clear scene provides no actual qualifying concealment from the observers')
    modifier = actor['source'].get('skills', {}).get('stealth')
    need(type(modifier) is int, 'SKILL_SOURCE_REQUIRED', 'Actual saved Stealth total is required; proficiency is already included')
    zone = sorted(zones, key=lambda z: z['source_ref'])[0]
    return {'observer_ids': observers, 'dc': max(passive(state['actors'][aid], pack) for aid in observers),
        'modifier': modifier, 'source': dict(zone)}


def execute(state, receipt, frame, pack, provider):
    from .state import roll, emit
    from . import rule_effects, selected_abilities
    aid = frame['intent']['actor_id']; facts = frame['facts']['selected_ability']
    actor = state['actors'][aid]
    method = actor['projection']['attack_roll_method']
    spec = {'method': 'jiaobei', 'purpose': 'ability_check'} if method == 'jiaobei' else {'method':'d20', 'modifier': facts['modifier']}
    if method == 'd20' and set(actor['body']['conditions']) & {'poisoned','frightened','frightened_frozen'}: spec['selection'] = 'lower'
    outcome, ref = roll(state, receipt, frame, 'hide', spec, provider, phase='ability_check')
    addition = selected_abilities.auto_check(state, receipt, frame, aid, ref, pack, provider)
    success = outcome['success'] if method == 'jiaobei' else outcome['total'] + addition >= facts['dc']
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type':'hide_resolved', 'actor_id':aid, 'roll_ref':ref,
        'success':success, 'observer_ids':facts['observer_ids'], 'dc':facts['dc'], 'source_ref':facts['source']['source_ref']}, receipt=receipt, phase='effect_apply')
    old = selected_abilities.active_effect(state, aid, 'hidden')
    if old is not None: rule_effects.end(state, receipt, frame, old['effect_id'], 'configuration_changed')
    if success: rule_effects.add(state, receipt, frame, aid, 'hidden', condition='hidden',
        parameters={'observer_ids':facts['observer_ids'], 'source':facts['source'], 'roll_ref':ref},
        expiry={'kind':'permanent','actor_id':None,'boundary':None,'remaining_count':0})


def reveal_after_move(state, receipt, frame):
    from .selected_abilities import active_effect
    from .rule_effects import end
    aid = frame['intent']['actor_id']; effect = active_effect(state, aid, 'hidden')
    if effect is None: return
    zone = effect['parameters']['source']; offset = state['spatial']['authority']['route']['offsets_u'][aid]
    if not zone['minimum_u'] <= offset <= zone['maximum_u']: end(state, receipt, frame, effect['effect_id'], 'left_concealment')
