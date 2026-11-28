"""Selected non-solid cat proxy; observed investigation never commands actors."""
from . import perception
from copy import deepcopy
from .contracts import need, exact
from .state import emit, roll
from . import areas, space, rule_effects


def create(state, receipt, frame, pack):
    aid = frame['intent']['actor_id']; proof = frame['facts']['area']
    areas.require_proof(state, proof, pack)
    previous = [e for e in state['effects'].values() if e['status'] == 'active' and e.get('recipe_key') == 'minor_illusion' and e['source_actor_id'] == aid]
    token = previous[-1]['parameters']['interest_token'] if previous else frame['action_id']
    for effect in previous: rule_effects.end(state, receipt, frame, effect['effect_id'], 'illusion_recast')
    known = sorted(observer for observer in state['actors'] if perception.visible(state, observer, proof['anchor_id'], pack))
    rule_effects.add(state, receipt, frame, aid, 'minor_illusion', parameters={'area': deepcopy(proof),
        'proxy': {'form': 'cat', 'hp': 1, 'ac': 10, 'speed_u': 0, 'ability_scores': {k: 0 for k in ('str', 'dex', 'con', 'int', 'wis', 'cha')},
                  'solid': False, 'emits_light': False, 'has_mass': False},
        'save_dc': frame['facts']['spell']['casting']['save_dc'], 'known_by': known, 'disbelieved_by': [], 'interest_token': token})


def facts(state, actor_id, effect_id, pack):
    effect = state['effects'].get(effect_id)
    need(effect is not None and effect['status'] == 'active' and effect.get('recipe_key') == 'minor_illusion'
         and actor_id in effect['parameters']['known_by'], 'ILLUSION_NOT_OBSERVED', 'Actual currently retained observed cat proxy required')
    need(actor_id != effect['source_actor_id'], 'ILLUSION_KNOWN', 'The actual caster already knows their own created image')
    need('blinded' not in state['actors'][actor_id]['body']['conditions'], 'ILLUSION_NOT_OBSERVED', 'Actual visual Investigation requires sight')
    need(actor_id not in effect['parameters']['disbelieved_by'], 'ILLUSION_KNOWN', 'This observer already discerned this image')
    proof = effect['parameters']['area']
    from . import ABSTRACT_PROFILE
    if state['spatial']['profile_id'] == ABSTRACT_PROFILE:
        distance = abs(state['spatial']['authority']['route']['offsets_u'][actor_id] - proof['origin']['offset_u'])
        need(distance <= state['actors'][actor_id]['body']['perception']['sight_range_u'], 'ILLUSION_NOT_OBSERVED', 'Observer must still be able to see the fixed image location')
    else:
        from service.combat_runtime import layered2d
        from .areas import _map_view
        point = proof['origin']['position']
        view = _map_view(state)
        line = layered2d.answer(view, actor_id, {'type': 'line_of_effect', 'actor_id': actor_id, 'target': point, 'penetration_rule_id': 'runtime.solid.v1'}, pack)
        need(line['clear'], 'ILLUSION_NOT_OBSERVED', 'Actual current source geometry must permit investigating the fixed image')
    actor = state['actors'][actor_id]
    modifier = actor['source'].get('skills', {}).get('investigation') if actor['source']['kind'] == 'pc' else actor['body']['abilities']['int']
    need(type(modifier) is int, 'SKILL_SOURCE_REQUIRED', 'Actual saved Investigation total required; no inferred proficiency')
    return {'illusion': {'effect_id': effect_id, 'dc': effect['parameters']['save_dc'], 'modifier': modifier}}


def roll_investigation(state, receipt, frame, provider, *, pack):
    aid = frame['intent']['actor_id']; info = frame['facts']['illusion']; actor = state['actors'][aid]
    if actor['projection']['attack_roll_method'] == 'jiaobei': spec = {'method': 'jiaobei', 'purpose': 'ability_check'}
    else:
        spec = {'method': 'd20', 'modifier': info['modifier']}
        if set(actor['body']['conditions']) & {'poisoned', 'frightened', 'frightened_frozen'}: spec['selection'] = 'lower'
    _, ref = roll(state, receipt, frame, 'illusion_investigation', spec, provider, phase='ability_check')
    from .selected_abilities import auto_check
    # auto_check uses only the recipient's saved pre-roll configuration.
    auto_check(state, receipt, frame, aid, ref, pack, provider)


def investigate(state, receipt, frame, pack, provider=None):
    aid = frame['intent']['actor_id']; info = frame['facts']['illusion']; effect = state['effects'][info['effect_id']]
    ref = frame['resolution']['roll_ids']['illusion_investigation']; result = state['random_facts'][ref]['outcome']
    reduction = frame['resolution']['check_adjustment']
    need(result['method'] != 'jiaobei' or reduction == 0, 'ROLL_METHOD', 'CW cannot alter an actual cup check result')
    from .selected_abilities import adjustment
    success = result['success'] if result['method'] == 'jiaobei' else result['total'] + adjustment(state, ref) - reduction >= info['dc']
    if success: effect['parameters']['disbelieved_by'].append(aid)
    emit(state, receipt['action_id'], frame['intent']['request_id'], {'type': 'illusion_investigated', 'actor_id': aid,
        'effect_id': info['effect_id'], 'roll_ref': ref, 'success': success}, receipt=receipt, phase='effect_apply')


def public(state, observer_id):
    return [{'effect_id': e['effect_id'], 'name': '小幻象（猫形）', 'shape': 'image_proxy',
             'solid': False, 'disbelieved': observer_id == e['source_actor_id'] or observer_id in e['parameters']['disbelieved_by'],
             'remaining_ms': max(0, e['expires_elapsed_ms'] - state['clock']['elapsed_ms']),
             'investigable': observer_id != e['source_actor_id'] and observer_id not in e['parameters']['disbelieved_by']}
            for e in state['effects'].values() if e['status'] == 'active' and e.get('recipe_key') == 'minor_illusion'
            and observer_id in e['parameters']['known_by']]
