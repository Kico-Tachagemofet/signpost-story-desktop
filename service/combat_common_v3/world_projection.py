"""One current party projection from actual terminal mechanical facts."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from service.combat_runtime import bridge as legacy
from .contracts import need, exact

MECHANICAL_KEYS = {'entity_id', 'build', 'hp', 'max', 'temp_hp', 'ac', 'init', 'speed', 'attack', 'spell_dc', 'spell_mod', 'spells',
    'slots', 'slots_max', 'bardic', 'pools', 'pact', 'saves', 'abilities', 'skills', 'conditions', 'dead', 'down', 'death',
    'concentration', 'equipment', 'active_weapons', 'reaction_used', 'cunning_action','owned_items'}


def mechanical_party(party):
    need(type(party) is dict, 'WORLD_PARTY_SOURCE', 'Actual party source required')
    return {name: {key: deepcopy(value) for key, value in unit.items() if key in MECHANICAL_KEYS} for name, unit in party.items()}


def terminal_party(runtime, source_party, links, *, pack=None):
    """Historical source is preserved; actual HP/resources are written once here."""
    after = {'party': deepcopy(source_party)}
    need(type(links) is dict and set(links) == {aid for aid, actor in runtime['actors'].items() if actor['source']['kind'] == 'pc'},
         'WORLD_PARTY_SOURCE', 'Complete actual party links required')
    from .bridge import write_back_resources
    write_back_resources(runtime, after, {'party': links}, pack=pack)
    reverse = {value: key for key, value in legacy.CONDITION_KEYS.items()}
    for aid, name in links.items():
        actor = runtime['actors'][aid]; body = actor['body']; unit = after['party'].get(name)
        need(type(unit) is dict and unit.get('entity_id') == aid, 'WORLD_PARTY_SOURCE', 'Stable actual party identity required')
        unit['dead'] = body['death']['dead']; unit['down'] = body['hp'] == 0 and not body['death']['dead']
        unit['death'] = {'s': body['death']['successes'], 'f': body['death']['failures'], 'stable': body['death']['stable']}
        old = source_party[name].get('conditions') or {}
        conditions = {}
        for condition in body['conditions']:
            name_key = reverse.get(condition, condition)
            ids = [effect['effect_id'] for effect in runtime['effects'].values() if effect['status'] == 'active'
                   and effect['target_id'] == aid and effect['condition'] == condition]
            if body['hp'] == 0 and condition in ('unconscious', 'prone'): ids.append('survival.zero_hp')
            conditions[name_key] = {'common_world_sources': sorted(ids)} if ids else deepcopy(old.get(name_key, old.get(condition, {'legacy_condition': True})))
        unit['conditions'] = conditions
        if body['concentration_effect_id'] is None: unit.pop('concentration', None)
        else:
            # The current adopted terminal cleanup must have removed all
            # actual source concentration before world authority is granted.
            need(False, 'WORLD_CONCENTRATION_REQUIRED', 'Actual terminal source concentration is still unsettled')
    return after['party']


def party_fingerprints(party):
    return {'party_fingerprint': fingerprint(party), 'mechanical_party_fingerprint': fingerprint(mechanical_party(party))}
