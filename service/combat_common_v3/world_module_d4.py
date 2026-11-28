"""The sourced D4 journal/cache checks and actual owned tool port."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need,exact
from . import actors,world_rules,world_items

ALLOWED={'check.stormwreck.D4.journal.rune':('wis','察觉'),'check.stormwreck.D4.journal.analyze':('int','奥秘'),
    'check.stormwreck.D4.journal.disarm':(None,None),'check.stormwreck.D4.journal.pick_lock':('dex',None),
    'check.stormwreck.D4.journal.break_lock':('str',None),'check.stormwreck.D4.cache.search':('int','调查')}


def prepare(party,world,pack,scope,aid,command,permission):
    key=command['source_key'];need(key in ALLOWED,'WORLD_OPERATION_PENDING','This installed finite D4 source has no check port')
    row=next(r for r in pack.source_material['world_operation_source_table']['rows'] if r['operation_key']=='check' and r['source_key']==key)
    need(permission['contract_version']=='stormwreck-module-permission/1' and exact(permission['scope'],scope)
        and permission['actor_id']==aid and permission['source_key']==key and permission['target_id']==row['object_id']
        and permission['location_id']==row['location_id'] and permission['room_id']==row['room_id']
        and permission['party_fingerprint']==fingerprint(party) and permission['world_fingerprint']==fingerprint(world)
        and permission['source_policy_sha256']==pack.source_material['world_operation_policy_sha256']
        and permission['requirements']['declared']==row['requires'],
        'MODULE_CHECK_PERMISSION','The actual current D4 object, party, private permission and rule must agree')
    facts=permission['requirements']['facts'];values={r['fact_id']:r['value'] for r in facts}
    expected={'D4.rune_disarmed','D4.journal_open'} if '.journal.' in key else set()
    expected|={k for k in row['requires'] if k.startswith('knowledge.')}
    need(set(values)==expected and all(type(v) is bool for v in values.values()),'MODULE_CHECK_PERMISSION','Actual retained journal state and personal knowledge sources required')
    name=next(n for n,u in party.items() if u['entity_id']==aid);unit=party[name]
    from .world_start import context_id
    actor=actors.pc(name,unit,pack,scope,world.get('origin_source',{}).get('source_id') or world['transfer_anchor']['combat_id'])
    ability,skill=ALLOWED[key];method='manual' if row['manual_no_roll'] else 'jiaobei' if actor['projection']['attack_roll_method']=='jiaobei' else 'd20'
    tools=[];chosen=None;modifier=None
    if key.endswith('.pick_lock'):
        item=next((r for r in world_items.owned(unit,pack) if r['kind']=='tool' and r['key']=='thieves_tools' and r['quantity']>0),None)
        need(item is not None,'OWNED_ITEM_REQUIRED','An actual held thieves tool is required')
        chosen=item['item_instance_id'];tools=[{'instance_id':chosen,'owner_actor_id':aid,'kind':'thieves_tools','name':item['label'],
            'source_id':'equipment5e.json','source_pointer':'/tools/盗贼工具','source_value_fingerprint':fingerprint(pack.source_material['world_spells_passives']['source_excerpts']['tools']['盗贼工具']),'owned':True}]
        from service.combat_runtime.weapons import proficiency_bonus
        from .capability_rules import class_level
        bonus=proficiency_bonus(actor['source']['profile']);proficient=class_level(actor,'Rogue')>0
        modifier=actor['body']['abilities']['dex']+(bonus if proficient else bonus//2 if class_level(actor,'Bard')>=2 else 0)
    elif key.endswith('.disarm'):
        weapon=next((r for r in actor['body']['equipment'] if r.get('damage_type') in ('piercing','slashing')),None)
        need(weapon is not None,'SHARP_IMPLEMENT_REQUIRED','An actual carried sharp implement is required')
        chosen=weapon['instance_id'];tools=[{'instance_id':chosen,'owner_actor_id':aid,'kind':'sharp_implement','name':'实际锐物',
            'source_id':weapon['source_id'],'source_pointer':weapon['source_pointer'],'source_value_fingerprint':weapon['source_value_fingerprint'],'owned':True}]
    elif method=='d20':
        if skill is not None:modifier=(unit.get('skills') or {}).get(skill)
        else:modifier=(unit.get('abilities') or {}).get(world_rules.ABILITY_NAMES[ability])
        need(type(modifier) is int,'WORLD_CHECK_MODIFIER_REQUIRED','Actual saved check total required; selected proficiency is already included')
    rule={'check_id':'main','actor_id':aid,'ability':ability,'skill':skill,'dc':row['dc'],'method':method,'tool_instance_id':chosen}
    original={'source_key':key,'target_id':row['object_id'],'source_method':row['method'],'checks':[rule],
        'tool_instances':tools,'module_context':deepcopy(facts),'source_row_fingerprint':fingerprint(row)}
    return {'row':deepcopy(row),'permission':deepcopy(permission),'check':original,'modifier':modifier,
        'trap_armed':not values.get('D4.rune_disarmed',True),'journal_was_open':values.get('D4.journal_open',False)}


def resolve(unit,plan,tape):
    original=plan['check'];rule=original['checks'][0]
    if rule['method']=='manual':success=True;total=None;refs=[]
    else:
        spec={'method':'jiaobei','purpose':'ability_check'} if rule['method']=='jiaobei' else {'method':'d20','modifier':plan['modifier']}
        if rule['method']=='d20' and any(c in unit.get('conditions',{}) for c in ('poisoned','中毒','frightened','恐慌')):spec['selection']='lower'
        value,ref=tape.roll('module.D4.ability_check',spec);success=value['success'] if rule['method']=='jiaobei' else value['total']>=rule['dc'];total=value.get('total') if rule['method']=='d20' else None;refs=[ref]
    return {'kind':'module_check','source_key':original['source_key'],'actor_id':rule['actor_id'],'target_id':original['target_id'],'attempt_completed':True,
        'checks':[{**rule,'success':success,'total':total,'roll_refs':refs}],'tool_uses':[r['instance_id'] for r in original['tool_instances']],
        'hp_changes':[],'spatial_resolution':{'kind':'not_instantiated','object_id':original['target_id'],'map_door_id':None,
            'before_state':None,'after_state':None,'before_spatial_fingerprint':None,'after_spatial_fingerprint':None}}


def apply_trap(context,plan,result,pack,provider,request_id):
    key=plan['row']['source_key']
    if key not in ('check.stormwreck.D4.journal.pick_lock','check.stormwreck.D4.journal.break_lock') or not result['checks'][0]['success'] or not plan['trap_armed']:return result
    need(not plan['journal_was_open'],'JOURNAL_ALREADY_OPEN','The original journal cannot newly open twice')
    from .world_actions import _frame,_receipt
    from .state import roll
    from .contracts import make,identity
    from .rule_effects import commit_packet
    aid=result['actor_id'];source=pack.source_material['world_spells_passives']['module_checks']['D4.journal_trap']
    frame=_frame(context,request_id,aid,'source.D4.journal_trap','module_trap',[aid],{});receipt=_receipt(frame,context)
    value,ref=roll(context,receipt,frame,'D4.poison_gas',{'method':'dice','notations':[source['dice']]},provider,phase='damage_roll')
    packet=make('CommonDamagePacket',damage_id=identity('common.world.D4.poison',[context['scope'],request_id]),source_actor_id=aid,target_id=aid,
        amount=value['total'],raw_amount=value['total'],damage_type='poison',critical=False,source_roll_refs=[ref],attack_roll_ref=None,
        damage_scale={'numerator':1,'denominator':1},packet_binding={'type':'action_packet','ordinal':0},reductions=[])
    commit_packet(context,receipt,frame,packet,provider,pack=pack);actual=context['damage_resolutions'][-1]
    result['hp_changes']=[{'actor_id':aid,'source_key':key,'damage_type':'poison','amount':actual['amount'],
        'hp_before':actual['hp_before'],'hp_after':actual['hp_after'],'temp_before':actual['temp_before'],'temp_after':actual['temp_after'],'roll_refs':[ref]}]
    return result
