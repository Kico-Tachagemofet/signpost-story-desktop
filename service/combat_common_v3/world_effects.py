"""Independent source effects projected onto the single party authority."""
from copy import deepcopy
from service.combat_runtime import bridge as legacy
from .contracts import need


def baseline_conditions(runtime, source_party, links):
    result = {}
    for aid, name in links.items():
        active = set(runtime['actors'][aid]['body']['conditions']); original = source_party[name].get('conditions') or {}
        result[aid] = {key: deepcopy(value) for key, value in original.items() if legacy.CONDITION_KEYS.get(key, key) in active
                       and not (type(value) is dict and 'common_world_sources' in value)}
    return result


def from_runtime(runtime, links, now_seconds, catalogue, *, pack=None):
    origin = now_seconds - sum(row['seconds'] for row in catalogue)
    need(origin >= 0, 'WORLD_CLOCK_SOURCE', 'Actual clock cannot precede this real combat elapsed source')
    result = {}; extended=pack is not None and 'world_spells_passives' in pack.source_material
    carried=runtime['initial_resource_import']['report'].get('world_import') or {}
    if extended and carried.get('contract_version')=='common-world-begin-source/2':
        imported_ids=set(runtime['effects'])
        for eid,row in carried['effects'].items():
            if eid in imported_ids:continue
            keep=deepcopy(row);root=keep['source_data'].get('dependent_on')
            owner=runtime['effects'].get(root)
            if keep['expires_at_seconds'] is not None and keep['expires_at_seconds']<=now_seconds or owner is not None and owner['status']=='ended':
                keep['status']='ended';keep['next_save_seconds']=None
            result[eid]=keep
    for eid, effect in runtime['effects'].items():
        if effect['status'] != 'active' or not extended and effect['target_id'] not in links: continue
        need(effect.get('concentration_owner_id') is None and effect.get('dependent_on') is None,
             'WORLD_CONCENTRATION_REQUIRED', 'Concentration dependencies must settle before world transfer')
        expiry = effect.get('expiry')
        permanent = expiry is not None and expiry['kind'] in ('permanent','until_long_rest')
        deadline = None if permanent else origin + (effect['expires_elapsed_ms'] + 999) // 1000
        if expiry is not None and expiry['kind'] == 'turn_boundary': deadline = min(deadline, now_seconds + expiry['remaining_count'] * 6)
        recipe = effect.get('recipe_key', 'ghoul_paralysis')
        result[eid] = {'effect_id': eid, 'target_id': effect['target_id'], 'source_actor_id': effect['source_actor_id'],
            'source_kind': effect['kind'], 'source_data': deepcopy(effect), 'origin_scope': deepcopy(runtime['scope']),
            'condition': effect['condition'], 'recipe_key': recipe, 'status': 'active', 'expires_at_seconds': deadline,
            'remaining_count': effect['remaining_turns'], 'next_save_seconds': now_seconds + 6 if effect['kind'] == 'CommonEffect'
                or extended and (expiry is not None and expiry['kind']=='turn_boundary' or recipe=='cloud_daggers') else None}
        if extended and recipe in ('cloud_daggers','minor_illusion') and carried.get('scene_source',{}).get('kind')=='world_scene':
            result[eid]['source_data']['parameters']['world_scene_instance_id']=carried['scene_source']['scene']['instance_id']
    return result


def ability_effects(effects):
    """Only selected ability metadata is needed by a detached world preview."""
    result = {}
    for eid, row in effects.items():
        if row['recipe_key'] not in ('bardic_inspiration','bardic_roll_setting','song_of_rest_used'): continue
        source = row['source_data']
        result[eid] = {**row, 'parameters': deepcopy(source['parameters'])}
    return result


def project_conditions(party, links, baseline, effects):
    reverse = {value: key for key, value in legacy.CONDITION_KEYS.items()}
    for aid, name in links.items():
        unit = party[name]; values = deepcopy(baseline.get(aid, {})); managed = {}
        for eid, effect in effects.items():
            if effect['status'] == 'active' and effect['target_id'] == aid and effect['condition'] is not None:
                managed.setdefault(effect['condition'], []).append(eid)
        if unit['hp'] == 0:
            for condition in ('unconscious', 'prone'): managed.setdefault(condition, []).append('survival.zero_hp')
        for condition, sources in managed.items(): values[reverse.get(condition, condition)] = {'common_world_sources': sorted(sources)}
        unit['conditions'] = values
        unit['down'] = unit['hp'] == 0 and not unit['dead']
    return party


def tick(party, effects, links, baseline, after_seconds, *, provider=None, recorded_rolls=None):
    """Only expired independent sources end; saves remain explicit work."""
    from service.combat_runtime.randomness import FixedRandom, outcome
    from .contracts import exact, identity, closed
    work = deepcopy(effects); rolls = []; supplied = list(recorded_rolls or [])
    for eid, effect in work.items():
        if effect['status'] != 'active': continue
        deadline = effect['expires_at_seconds']; when = effect['next_save_seconds']
        while when is not None and when <= after_seconds and (deadline is None or when < deadline):
            unit = party[links[effect['target_id']]]; key = '体质'
            modifier = (unit.get('saves') or {}).get(key)
            need(type(modifier) is int, 'WORLD_SAVE_SOURCE', 'Actual source Constitution saving modifier required')
            spec = {'method': 'd20', 'modifier': modifier}; rid = identity('common.world_save', [eid, when])
            if recorded_rolls is not None:
                need(supplied and supplied[0]['roll_id'] == rid and exact(supplied[0]['spec'], spec), 'WORLD_RANDOM_SOURCE', 'Exact recorded world save required')
                row = supplied.pop(0)
                closed(row, {'roll_id', 'effect_id', 'at_seconds', 'spec', 'outcome'}, 'WORLD_RANDOM_SOURCE')
                need(row['effect_id'] == eid and type(row['at_seconds']) is int and row['at_seconds'] == when,
                     'WORLD_RANDOM_SOURCE', 'World save must retain its actual source and boundary')
                result = outcome(FixedRandom(row['outcome']['faces']), spec)
                need(exact(result, row['outcome']), 'WORLD_RANDOM_SOURCE', 'World save result differs from actual recorded input')
            else:
                need(provider is not None, 'WORLD_SAVE_REQUIRED', 'Source save boundary requires an explicit real/fixed provider')
                result = outcome(provider, spec); row = {'roll_id': rid, 'effect_id': eid, 'at_seconds': when, 'spec': spec, 'outcome': result}
            rolls.append(row); effect['remaining_count'] -= 1
            if result['total'] >= 10 or effect['remaining_count'] == 0:
                effect['status'] = 'ended'; effect['next_save_seconds'] = None; break
            when += 6; effect['next_save_seconds'] = when
        if effect['status'] == 'active' and deadline is not None and after_seconds >= deadline:
            effect['status'] = 'ended'; effect['next_save_seconds'] = None
    need(not supplied, 'WORLD_RANDOM_SOURCE', 'No orphan world random facts allowed')
    project_conditions(party, links, baseline, work)
    return party, work, rolls
