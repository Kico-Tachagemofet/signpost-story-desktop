"""Source-sized C4 check port. Module permission is private Host/B material."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import closed, exact, need
from . import world_rules

C4 = 'check.stormwreck.C4.force_door'
PERMISSION_FIELDS = set('contract_version scope source_revision actor_id location_id room_id source_key target_id '
    'party_fingerprint world_fingerprint module_state_fingerprint source_policy_sha256 requirements'.split())


def current_permission(host_state, permission):
    """Admission against current Host state; historical replay uses its original source."""
    closed(permission, PERMISSION_FIELDS, 'MODULE_CHECK_PERMISSION')
    need(type(permission['source_revision']) is int
         and permission['source_revision'] == (host_state.get('meta') or {}).get('host_revision')
         and permission['location_id'] == (host_state.get('campaign') or {}).get('location'),
         'MODULE_CHECK_PERMISSION', 'Module permission must belong to the current Host revision and location')


def prepare(party, world, pack, scope, actor_id, command, permission):
    closed(permission, PERMISSION_FIELDS, 'MODULE_CHECK_PERMISSION')
    if 'world_spells_passives' in pack.source_material and command['source_key'].startswith('check.stormwreck.D4.'):
        from .world_module_d4 import prepare as d4_prepare
        return d4_prepare(party,world,pack,scope,actor_id,command,permission)
    row = next((row for row in pack.source_material['world_operation_source_table']['rows']
                if row['operation_key'] == 'check' and row['source_key'] == C4), None)
    need(row is not None and command['source_key'] == C4, 'WORLD_OPERATION_PENDING', 'Only the installed C4 strong-door check is bound')
    need(permission['contract_version'] == 'stormwreck-module-permission/1'
         and type(permission['source_revision']) is int and permission['source_revision'] >= 0
         and exact(permission['scope'], scope) and permission['actor_id'] == actor_id
         and permission['source_key'] == row['source_key'] and permission['target_id'] == row['object_id']
         and permission['location_id'] == row['location_id'] and permission['room_id'] == row['room_id']
         and permission['party_fingerprint'] == fingerprint(party) and permission['world_fingerprint'] == fingerprint(world)
         and permission['source_policy_sha256'] == pack.source_material['world_operation_policy_sha256']
         and exact(permission['requirements'], {'declared': row['requires'], 'facts': []})
         and type(permission['module_state_fingerprint']) is str and bool(permission['module_state_fingerprint']),
         'MODULE_CHECK_PERMISSION', 'The fixed object, current party/world and private module permission must agree')
    need(row['method'] == 'Strength' and row['dc'] == 10 and row['duration_seconds'] == 6,
         'WORLD_CHECK_SOURCE', 'The adopted C4 Strength DC10 six-second source is required')
    # Physical maps need an actual source-bound door operation. This slice has
    # only the logical room port and therefore stops before any random call.
    need((world.get('spatial') or {}).get('profile_id') != 'layered_2d.v1',
         'MODULE_CHECK_MAP_REQUIRED', 'An instantiated map needs the actual C4 door mapping before a check')
    unit = next(unit for unit in party.values() if unit['entity_id'] == actor_id)
    method = 'jiaobei' if (unit.get('build') or {}).get('attack_mode', 'd20') == 'jiaobei' else 'd20'
    if method == 'd20':
        values = unit.get('abilities'); key = world_rules.ABILITY_NAMES['str']
        need(type(values) is dict and type(values.get(key)) is int, 'WORLD_CHECK_MODIFIER_REQUIRED', 'An actual declared Strength modifier is required')
    check = {'check_id': 'main', 'actor_id': actor_id, 'ability': 'str', 'skill': None,
             'dc': row['dc'], 'method': method, 'tool_instance_id': None}
    original = {'source_key': C4, 'target_id': row['object_id'], 'source_method': row['method'],
                'checks': [check], 'tool_instances': [], 'module_context': [], 'source_row_fingerprint': fingerprint(row)}
    return {'row': deepcopy(row), 'permission': deepcopy(permission), 'check': original}


def resolve(unit, plan, tape):
    if plan['row']['source_key']!=C4:
        from .world_module_d4 import resolve as d4_resolve
        return d4_resolve(unit,plan,tape)
    original = plan['check']; rule = original['checks'][0]
    check = {**rule, **world_rules.resolve_check(unit, rule, tape)}
    return {'kind': 'module_check', 'source_key': C4, 'actor_id': rule['actor_id'], 'target_id': original['target_id'],
            'attempt_completed': True, 'checks': [check], 'tool_uses': [], 'hp_changes': [],
            'spatial_resolution': {'kind': 'not_instantiated', 'object_id': original['target_id'], 'map_door_id': None,
                'before_state': None, 'after_state': None, 'before_spatial_fingerprint': None, 'after_spatial_fingerprint': None}}
