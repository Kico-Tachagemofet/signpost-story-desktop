"""Selected abilities over the current party/effects and the one world clock."""
from copy import deepcopy
from .contracts import need, closed, identity
from . import selected_abilities as selected, world_effects, actors


def state(party, world, record, pack, scope):
    from service.combat_runtime.bridge import import_resources
    from .world_start import context_id
    actual = {unit['entity_id']: actors.pc(name, unit, pack, scope, context_id(world,record)) for name,unit in party.items()}
    links = {unit['entity_id']: name for name,unit in party.items()}
    import_resources(actual, party, links, pack)
    return {'actors':actual, 'effects':world_effects.ability_effects(world['effects'])}


def preflight(party, world, record, pack, scope, command, common, optional, actual):
    action, aid = command['action'], common['actor_id']
    need(selected.enabled(pack), 'WORLD_OPERATION_PENDING', 'This installed content has no selected world-ability source')
    args = {'bardic_grant':{'target_id'},'song_of_rest':set(),'equip':{'weapon_instance_ids'},'bardic_roll':{'enabled'}}[action]
    closed(command, {'action'} | args | optional, 'WORLD_COMMAND')
    current = state(party, world, record, pack, scope); unit = party[common['actor_name']]
    facts = {'actor_id':aid}; costs = []; spatial = None
    if action == 'bardic_grant':
        from .world_operations import query_context
        context = query_context(party, world, record, pack, scope)
        facts = selected.grant_facts(context,aid,command['target_id'],pack)
        pool = unit.get('bardic')
        need(type(pool) is dict and type(pool.get('left')) is int and pool['left'] > 0,
             'INSUFFICIENT_RESOURCE', 'Actual Bardic pool is empty')
        costs = [{'kind':'class_resource','actor_id':aid,'resource_id':'bardic_inspiration','amount':1}]
        spatial = {'profile_id':world['spatial']['profile_id'],'actor_id':aid,'target_id':command['target_id'],'range':facts['range']}
    elif action == 'song_of_rest':
        from .world_rules import unstable_actor_ids
        need(selected.class_level(actual,'Bard') >= 2, 'CAPABILITY_REQUIRED', 'Actual Bard2 Song of Rest source required')
        need('silenced' not in actual['body']['conditions'], 'CASTING_SILENCED', 'Song of Rest requires actual speech')
        need(not unstable_actor_ids(party), 'SURVIVAL_PENDING', 'Resolve unstable survival before taking a short rest')
        need(selected.active_effect(current,aid,'song_of_rest_used') is None, 'SONG_OF_REST_USED', 'Song of Rest has already been used since the last legal long rest')
    elif action == 'equip': facts['weapon_instance_ids'] = selected.equip_selection(actual,command['weapon_instance_ids'],pack)
    else:
        need(type(command['enabled']) is bool, 'WORLD_COMMAND', 'An actual boolean configuration is required')
        facts['enabled'] = command['enabled']
    return {**common,'operation_key':action,'source_key':selected.WORLD_SOURCE_KEYS[action],'duration_seconds':6,
        'costs':costs,'source':{'adoption':deepcopy(pack.source_material['selected_abilities']),'actor_source':actual['source'],'facts':facts},'spatial':spatial}


def add_effect(active, scope, transaction_id, plan, target_id, recipe, parameters):
    eid = identity('common.world_selected_effect',[transaction_id,target_id,recipe])
    active[eid] = {'effect_id':eid,'target_id':target_id,'source_actor_id':plan['actor_id'],'source_kind':'WorldRuleEffect',
        'source_data':{'contract_version':'common-world-effect-origin/2','operation_id':transaction_id,'source_key':plan['source_key'],
            'adoption_id':plan['source']['adoption']['adoption_id'],'parameters':deepcopy(parameters)},
        'origin_scope':deepcopy(scope),'condition':None,'recipe_key':recipe,'status':'active','expires_at_seconds':None,
        'remaining_count':0,'next_save_seconds':None}
    return eid


def execute(after, active, plan, command, scope, transaction_id, pack):
    op, aid = plan['operation_key'],plan['actor_id']; unit = after[plan['actor_name']]; facts = plan['source']['facts']
    if op == 'bardic_grant':
        unit['bardic']['left'] -= 1
        eid = add_effect(active,scope,transaction_id,plan,command['target_id'],'bardic_inspiration',
            {'die_sides':facts['die_sides'],'grant_action_id':transaction_id})
        return {'kind':'bardic_granted','actor_id':aid,'target_id':command['target_id'],'token_id':eid,'die_sides':facts['die_sides'],'expires':'long_rest'}
    if op == 'song_of_rest':
        from .world_rules import rest
        rested, report = rest(after,'short'); after.clear(); after.update(rested)
        add_effect(active,scope,transaction_id,plan,aid,'song_of_rest_used',{})
        return {'kind':'song_of_rest','actor_id':aid,'actors':report,'remaining':0}
    if op == 'bardic_roll':
        for row in active.values():
            if row['target_id'] == aid and row['recipe_key'] == 'bardic_roll_setting' and row['status'] == 'active': row['status'] = 'ended'
        add_effect(active,scope,transaction_id,plan,aid,'bardic_roll_setting',{'enabled':facts['enabled']})
        return {'kind':'bardic_roll_configured','actor_id':aid,'enabled':facts['enabled']}
    actual = actors.pc(plan['actor_name'],unit,pack,scope,transaction_id)
    unit['equipment'] = [{'weapon':w['source_pointer'].rsplit('/',1)[-1],'grip':w['grip'],'ammunition_remaining':w['ammunition_remaining']}
        for w in actual['body']['equipment'] if w['kind'] == 'weapon']
    unit['active_weapons'] = deepcopy(facts['weapon_instance_ids'])
    return {'kind':'equipment_changed','actor_id':aid,'equipped_instance_ids':deepcopy(unit['active_weapons']),
        'ammunition':[{'instance_id':w['instance_id'],'policy':w.get('ammunition_policy'),'remaining':w.get('ammunition_remaining')}
            for w in actual['body']['equipment'] if w.get('ranged')]}


def check_bonus(result, active, actor_id, tape):
    values = {'effects':world_effects.ability_effects(active)}
    row = selected.token(values,actor_id)
    if row is None or not selected.roll_enabled(values,actor_id): return result
    check = result['checks'][0]
    if check['method'] != 'd20': return result
    value, ref = tape.roll('bardic_inspiration.' + check['roll_refs'][0], {'method':'dice','notations':['1d'+str(row['parameters']['die_sides'])]})
    check['total'] += value['total']; check['success'] = check['total'] >= check['dc']; check['roll_refs'].append(ref)
    active[row['effect_id']]['status'] = 'ended'
    return result
