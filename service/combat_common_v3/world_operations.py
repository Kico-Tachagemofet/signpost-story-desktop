"""Closed mechanical owners. B clock and final world publication stay separate."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION, EXECUTION_PROFILE
from .contracts import closed, exact, identity, need, scoped, ID
from .installation import verified
from .world_random import Tape
from . import actors, effects, world_effects, world_rules, capability_rules, world_module_checks
from service.party_control import controller, member

WORD = 'spell.c0fdff40aefc5d04833329f0'
MECHANICAL_FIELDS = set('contract_version runtime_version execution_profile content_pin scope request_id transaction_id operation_key source_key '
    'before_world_fingerprint before_party_fingerprint source_evidence duration_seconds command rolls costs result after_party after_effects '
    'after_baseline_conditions after_spatial'.split())
TIME_FIELDS = set('kind op_id request_id owner_request_id scope owner_kind operation_key source_key owner_receipt_id '
    'owner_result_fingerprint clock_receipt_id duration_seconds source_evidence_fingerprint'.split())
BINDING_FIELDS = {'op_id', 'request_id', 'owner_request_id', 'owner_receipt_id', 'clock_receipt_id', 'owner_result_fingerprint'}


def operation_id(scope, host_request_id, transaction_id):
    return identity('common.world_operation_time', [scope, host_request_id, transaction_id])


def query_context(party, world, record, pack, scope):
    """Detached spatial facts, not an initiative state or a fabricated combat."""
    if world['scene_source'].get('kind')=='world_scene':
        from .world_scenes import context
        return context(party,world,record,pack,scope)
    need(world['spatial'] is not None and exact(world['scene_source']['scope'], scope),
         'WORLD_POSITION_REQUIRED', 'Actual current position source is required; a shared room alone proves no range')
    result = {'spatial': deepcopy(world['spatial']), 'actors': deepcopy(record['state']['actors']),
        'combat': {'participants': deepcopy(record['state']['combat']['participants'])}, 'effects': world_effects.ability_effects(world['effects'])}
    for name, unit in party.items():
        actor = actors.pc(name, unit, pack, scope, record['combat_id'])
        result['actors'][unit['entity_id']] = actor
    return result


def _actor(party, actor_id, authority):
    matches = [(name, unit) for name, unit in party.items() if unit.get('entity_id') == actor_id]
    need(len(matches) == 1, 'WORLD_ACTOR', 'One actual selected party member required')
    name, unit = matches[0]
    need(authority == 'engine' or authority == 'player' and controller(party, actor_id) == 'player', 'AUTONOMOUS_SEAT', 'A companion chooses their own mechanical action')
    return name, unit


def preflight(party, world, record, pack, scope, command, *, authority='player', module_permission=None,_context=None):
    scoped(scope)
    need(type(command) is dict, 'WORLD_COMMAND', 'Closed world action required')
    action = command.get('action'); primary = member({'party': party})
    actor_id = command.get('actor_id') or (primary or {}).get('actor_id')
    name, unit = _actor(party, actor_id, authority)
    if 'expected_world_revision' in command:
        need(type(command['expected_world_revision']) is int and command['expected_world_revision'] == world['revision'], 'STALE_WORLD_REVISION', 'Current world revision changed')
    optional = set(command) & {'actor_id', 'expected_world_revision'}
    common = {'actor_id': actor_id, 'actor_name': name, 'duration_adoption': 'author.ordinary_operation.6sec.v1'}
    if action != 'check':
        need(module_permission is None, 'MODULE_PERMISSION_UNEXPECTED', 'Only a fixed module check uses private module permission')
    from .world_scenes import enabled
    if action=='survival_wait' and enabled(pack) and (world['scene_source'].get('kind')=='world_scene' or 'retained_scene_source' in world['scene_source']):
        from .world_survival import preflight as passive_wait
        if _context is None and 'retained_scene_source' in world['scene_source']:
            from .world_scenes import context
            place=world['scene_source']['retained_scene_source']
            _context=context(party,{**world,'scene_source':place,'spatial':world['scene_source']['retained_spatial']},record,pack,place['scope'])
        return passive_wait(_context or query_context(party,world,record,pack,scope),common,command,optional,pack)
    from .world_social import TIMES
    if enabled(pack) and world['scene_source'].get('kind')=='world_scene' and (action=='cast' or action in TIMES):
        from .world_actions import plan
        return plan(party,world,record,pack,scope,command,common,optional,context=_context)
    if action == 'rest':
        closed(command, {'action', 'kind'} | optional, 'WORLD_COMMAND')
        kind = command['kind']; need(kind in ('short', 'long'), 'WORLD_REST', 'Adopted short/long rest required')
        need(not world_rules.unstable_actor_ids(party), 'SURVIVAL_PENDING', 'Resolve actual unstable down/death saves or use legal rescue before a long world operation')
        return {**common, 'operation_key': 'rest.' + kind, 'source_key': 'house.rest.' + kind + '.v1',
            'duration_seconds': 3600 if kind == 'short' else 28800, 'costs': [],
            'source': {'rule': deepcopy(pack.source_material['world_adoptions']['rest']),
                'adoption': pack.source_material['world_adoptions']['authority']}, 'spatial': None}
    need(action in ('cast', 'stand', 'check','bardic_grant','song_of_rest','equip','bardic_roll'), 'WORLD_OPERATION_PENDING', 'This world action is not implemented yet')
    from .world_start import context_id
    actual = actors.pc(name, unit, pack, scope, context_id(world,record))
    need(not effects.incapacitated(actual), 'INCAPACITATED', 'Current actual survival/condition prevents this action')
    if action in ('bardic_grant','song_of_rest','equip','bardic_roll'):
        from .world_selected import preflight as prepare
        return prepare(party,world,record,pack,scope,command,common,optional,actual)
    if action == 'check':
        closed(command, {'action', 'source_key'} | optional, 'WORLD_COMMAND')
        source = world_module_checks.prepare(party, world, pack, scope, actor_id, command, module_permission)
        return {**common, 'operation_key': 'check', 'source_key': source['row']['source_key'],
            'duration_seconds': source['row']['duration_seconds'], 'costs': [],
            'source': {'module_source': source['row'], 'actor_source': actual['source']}, 'spatial': None, 'module_check': source}
    if action == 'stand':
        closed(command, {'action'} | optional, 'WORLD_COMMAND')
        need('prone' in actual['body']['conditions'], 'WORLD_STAND', 'The actual actor must be prone')
        return {**common, 'operation_key': 'stand', 'source_key': 'action.stand', 'duration_seconds': 6, 'costs': [],
            'source': {'definition': pack.definition('action.stand')}, 'spatial': None}
    closed(command, {'action', 'definition_id', 'target_id'} | optional | (set(command) & {'slot_level'}), 'WORLD_COMMAND')
    did = command['definition_id']
    need(did == WORD, 'WORLD_OPERATION_PENDING', 'Only the real current Healing Word world port is bound in this staged slice')
    context = query_context(party, world, record, pack, scope)
    minimum = pack.policy(did)['minimum_slot']; level = command.get('slot_level', minimum)
    need(type(level) is int and minimum <= level <= 9, 'SPELL_SLOT_LEVEL', 'Exact legal selected slot level required')
    need(type(unit.get('slots')) is dict and type(unit['slots'].get(str(level))) is int and unit['slots'][str(level)] > 0,
         'INSUFFICIENT_RESOURCE', 'The actual current selected spell slot is unavailable')
    target = command['target_id']
    need(target in {u['entity_id'] for u in party.values()}, 'WORLD_TARGET', 'A living actual party target is required by this world port')
    intent = {'actor_id': actor_id, 'definition_id': did, 'target': {'entity_ids': [target]}, 'choices': {'spell_slot': {'level': level}}}
    facts = capability_rules.spell_facts(context, intent, 'family.restore_hp', pack)
    return {**common, 'operation_key': 'cast', 'source_key': did, 'duration_seconds': 6,
        'costs': [{'kind': 'spell_slot', 'actor_id': actor_id, 'level': level, 'amount': 1}],
        'source': {'definition': pack.definition(did), 'facts': facts, 'actor_source': actual['source']},
        'spatial': {'profile_id': context['spatial']['profile_id'], 'spatial_fingerprint': fingerprint(context['spatial']),
            'actor_id': actor_id, 'target_id': target, 'range': capability_rules.spell_range(context, actor_id, target, 60000, pack)}}


def _mechanical(party, world, record, pack, scope, request_id, command, *, provider=None, recorded=None, authority='player', module_permission=None,continuation=None,rest_scene_source=None):
    need(type(request_id) is str and ID.fullmatch(request_id), 'WORLD_REQUEST_ID', 'A stable bounded original request is required')
    from .world_scenes import enabled
    if enabled(pack) and (world['scene_source'].get('kind')=='world_scene' or 'retained_scene_source' in world['scene_source']):
        from .world_actions import mechanical
        return mechanical(party,world,record,pack,scope,request_id,command,provider=provider,recorded=recorded,
            authority=authority,module_permission=module_permission,continuation=continuation,rest_scene_source=rest_scene_source)
    need(continuation is None,'WORLD_CONTINUATION_SOURCE','This retained installed owner has no continuation source')
    plan = preflight(party, world, record, pack, scope, command, authority=authority, module_permission=module_permission)
    after, baseline = deepcopy(party), deepcopy(world['baseline_conditions'])
    closed(recorded, {'world_saves', 'operation'}, 'WORLD_RANDOM_SOURCE') if recorded is not None else None
    now = world['settled_clock_seconds']; end = now + plan['duration_seconds']; links = record['resource_ledger']['party']
    after, active, saves = world_effects.tick(after, world['effects'], links, baseline, end,
        provider=provider, recorded_rolls=recorded['world_saves'] if recorded is not None else None)
    tape = Tape(scope, request_id, provider=provider, recorded=recorded['operation'] if recorded is not None else None)
    name, unit = _actor(after, plan['actor_id'], authority)
    operation = plan['operation_key']; transaction_id = identity('common.world_operation', [scope, request_id])
    if operation.startswith('rest.'):
        after, summary = world_rules.rest(after, operation.split('.')[1])
        if operation == 'rest.long':
            for member, row in summary.items():
                if row['restored']:
                    baseline[after[member]['entity_id']] = {}
                    after[member].pop('concentration', None)
                    after[member]['death'] = {'s': 0, 'f': 0, 'stable': False}
                    for row in active.values():
                        if row['target_id'] == after[member]['entity_id'] and row['recipe_key'] in ('bardic_inspiration','song_of_rest_used'): row['status'] = 'ended'
        result = {'kind': 'rest', 'kind_selected': operation.split('.')[1], 'actors': summary}
    elif operation in ('bardic_grant','song_of_rest','equip','bardic_roll'):
        from .world_selected import execute
        result = execute(after,active,plan,command,scope,transaction_id,pack)
    elif operation == 'stand':
        for item in active.values():
            if item['status'] == 'active' and item['target_id'] == plan['actor_id'] and item['recipe_key'] == 'survival.prone': item['status'] = 'ended'
        from service.combat_runtime.bridge import CONDITION_KEYS
        baseline[plan['actor_id']] = {key: value for key, value in baseline.get(plan['actor_id'], {}).items() if CONDITION_KEYS.get(key, key) != 'prone'}
        result = {'kind': 'stand', 'actor_id': plan['actor_id']}
    elif operation == 'check':
        result = world_module_checks.resolve(unit, plan['module_check'], tape)
        from .world_selected import check_bonus
        result = check_bonus(result,active,plan['actor_id'],tape)
    else:
        level = plan['costs'][0]['level']; unit['slots'][str(level)] -= 1
        facts = plan['source']['facts']; recipe = facts['family_recipe']; casting = facts['spell']['casting']
        count = level if recipe['count'] == 'selected_slot_level' else recipe['count']
        modifier = recipe['flat_modifier'] + (casting['modifier'] if recipe['modifier'] == 'spell_ability' else 0)
        rolled, ref = tape.roll('family.restore_hp.' + command['target_id'], {'method': 'dice', 'notations': [f"{count}d{recipe['sides']}{modifier:+d}"]})
        target_name = links[command['target_id']]; target = after[target_name]
        need(not target.get('dead', False), 'HEALING_DEAD', 'Ordinary healing cannot resurrect')
        hp = target['hp']; amount = max(0, rolled['total']); target['hp'] = min(target['max'], hp + amount)
        if hp == 0 and target['hp'] > 0:
            target['death'] = {'s': 0, 'f': 0, 'stable': False}
            eid = identity('common.world_prone', [transaction_id, command['target_id']])
            active[eid] = {'effect_id': eid, 'target_id': command['target_id'], 'source_actor_id': plan['actor_id'], 'source_kind': 'WorldRuleEffect',
                'source_data': {'contract_version': 'common-world-effect-origin/1', 'operation_id': transaction_id, 'source_key': WORD, 'roll_ref': ref},
                'origin_scope': deepcopy(scope), 'condition': 'prone', 'recipe_key': 'survival.prone', 'status': 'active',
                'expires_at_seconds': None, 'remaining_count': 0, 'next_save_seconds': None}
        result = {'kind': 'healing', 'source_actor_id': plan['actor_id'], 'target_id': command['target_id'], 'hp_before': hp,
            'hp_after': target['hp'], 'amount': amount, 'roll_refs': [ref]}
    world_effects.project_conditions(after, links, baseline, active)
    evidence = {'authority': authority, 'actor_id': plan['actor_id'], 'rule_source': plan['source'],
        'spatial_plan': plan['spatial'], 'duration_adoption': plan['duration_adoption']}
    if operation == 'check':
        source = plan['module_check']
        evidence.update(module_permission=source['permission'], module_permission_fingerprint=fingerprint(source['permission']),
            check=source['check'])
    return {'contract_version': 'common-world-mechanical/1', 'runtime_version': RUNTIME_VERSION, 'execution_profile': EXECUTION_PROFILE,
        'content_pin': pack.pin['content_fingerprint'], 'scope': deepcopy(scope), 'request_id': request_id, 'transaction_id': transaction_id,
        'operation_key': operation, 'source_key': plan['source_key'], 'before_world_fingerprint': fingerprint(world),
        'before_party_fingerprint': fingerprint(party), 'source_evidence': evidence, 'duration_seconds': plan['duration_seconds'],
        'command': deepcopy(command), 'rolls': {'world_saves': saves, 'operation': tape.finish()}, 'costs': plan['costs'], 'result': result,
        'after_party': after, 'after_effects': active, 'after_baseline_conditions': baseline, 'after_spatial': deepcopy(world['spatial'])}


def _validate(party, world, record, proposal, pack):
    newer=proposal.get('contract_version')=='common-world-mechanical/2'
    closed(proposal, MECHANICAL_FIELDS|({'status','frame','after_scene_source'} if newer else set()), 'WORLD_MECHANICAL')
    need(not newer or proposal['status']=='completed','WORLD_ACTION_PENDING','Only a completed actual world proposal can enter the B clock')
    expected = _mechanical(party, world, record, pack, proposal['scope'], proposal['request_id'], proposal['command'],
        recorded=proposal['rolls'], authority=proposal['source_evidence'].get('authority'),
        module_permission=proposal['source_evidence'].get('module_permission'),continuation=proposal.get('frame') if newer else None,
        rest_scene_source=proposal['source_evidence'].get('rest_scene_source'))
    need(exact(proposal, expected), 'WORLD_MECHANICAL', 'Actual source/roll/resource/effect result differs from deterministic resolution')
    return proposal


def propose_world_operation(host_state, pack, *, scope, request_id, command, provider, authority='player', module_permission=None,continuation=None,rest_scene_source=None):
    from .world_authority import require_world
    world, record = require_world(host_state, pack, scope)
    old = next((r for r in world['receipts'] if r['request_id'] == request_id or r['operation'] == 'operation'
                and r['source']['mechanical']['request_id'] == request_id), None)
    if old is not None:
        need(old['operation'] == 'operation' and exact(old['source']['mechanical']['command'], command)
             and exact(old['scope'], scope) and old['source']['mechanical']['source_evidence']['authority'] == authority,
             'WORLD_REQUEST_REUSE', 'Original world request source cannot change')
        return deepcopy(old['source']['mechanical'])
    verified(pack, physical=True)
    if type(command) is dict and command.get('action') == 'check':
        world_module_checks.current_permission(host_state, module_permission)
    if rest_scene_source is not None:
        need(command.get('action')=='rest' and rest_scene_source['source_revision']==(host_state.get('meta') or {}).get('host_revision'),
            'WORLD_REST_SCENE_SOURCE','Fresh actual B ordinary-rest source required')
    return _mechanical(host_state['party'], world, record, pack, scope, request_id, command, provider=provider, authority=authority,
        module_permission=module_permission,continuation=continuation,rest_scene_source=rest_scene_source)


def world_result(host_state, pack, *, scope, request_id):
    from .world_authority import require_world
    world, _ = require_world(host_state, pack, scope)
    found = next((row for row in world['receipts'] if row['request_id'] == request_id or row['operation'] == 'operation'
                  and row['source']['mechanical']['request_id'] == request_id), None)
    return {'contract_version': 'common-world-result/1', 'recorded': found is not None,
        'receipt': deepcopy(found), 'continuation_authorized': False, 'world_revision': world['revision']}


def validate_world_operation(host_state, proposal, pack):
    from .world_authority import require_world
    world, record = require_world(host_state, pack, proposal['scope'])
    return _validate(host_state['party'], world, record, proposal, pack)


def world_operation_time_source(host_state, proposal, pack, *, binding):
    validate_world_operation(host_state, proposal, pack)
    return _time_source(proposal, binding)


def _time_source(proposal, binding):
    closed(binding, BINDING_FIELDS, 'WORLD_TIME_BINDING')
    need(all(type(value) is str and value for value in binding.values()) and binding['owner_request_id'] == proposal['request_id']
         and binding['owner_receipt_id'] == proposal['transaction_id'] and binding['owner_result_fingerprint'] == fingerprint(proposal)
         and binding['op_id'] == operation_id(proposal['scope'], binding['request_id'], proposal['transaction_id']),
         'WORLD_TIME_BINDING', 'Actual complete C owner and separate Host request identities required')
    source = {'kind': 'stormwreck.world_operation/1', **deepcopy(binding), 'scope': deepcopy(proposal['scope']), 'owner_kind': 'world.runtime',
        'operation_key': proposal['operation_key'], 'source_key': proposal['source_key'], 'duration_seconds': proposal['duration_seconds'],
        'source_evidence_fingerprint': fingerprint(proposal['source_evidence'])}
    closed(source, TIME_FIELDS, 'WORLD_TIME_BINDING')
    return source
