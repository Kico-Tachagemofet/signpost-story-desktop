"""One serializable world proposal prefix and the existing owning-seat boundary."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need,closed,exact,identity,ID
from .world_random import Tape


class PendingWorldSave(Exception): pass


def world_roll(state,receipt,frame,key,spec,provider,phase):
    from .state import emit
    tape=state['_world_tape'];logical=frame['action_id']+'.'+key
    rid=identity('common.world_roll',[tape.scope,tape.request_id,logical])
    if rid in state['random_facts']:
        fact=state['random_facts'][rid];need(exact(fact['spec'],spec),'WORLD_RANDOM_SOURCE','Original world random source cannot change')
        frame['resolution']['roll_ids'][key]=rid;return deepcopy(fact['outcome']),rid
    value,rid=tape.roll(logical,spec)
    event=emit(state,frame['root_action_id'],frame['intent']['request_id'],{'type':'roll_recorded','actor_id':frame['intent']['actor_id'],
        'action_id':frame['action_id'],'roll_ref':rid,'spec':deepcopy(spec),'result':value,'result_fingerprint':fingerprint(value),'phase':phase},receipt=receipt,phase=phase)
    state['random_facts'][rid]={'spec':deepcopy(spec),'outcome':deepcopy(value),'event_id':event['event_id'],
        'actor_id':frame['intent']['actor_id'],'action_id':frame['action_id'],'root_action_id':frame['root_action_id'],'key':key}
    frame['resolution']['roll_ids'][key]=rid
    if receipt is not None:receipt['roll_refs'].append({'roll_ref':rid,'action_id':frame['action_id'],'method':value['method'],'phase':phase,
        'result_fingerprint':fingerprint(value),'event_id':event['event_id']})
    return value,rid


def checkpoint(state):
    from .world_spell_effects import write_party
    write_party(state,state['_world_party'])
    return {'costs':deepcopy(state['_world_costs']),'after_party':deepcopy(state['_world_party']),
        'after_effects':deepcopy(state['effects']),
        'processed_targets':[e['payload']['target_id'] for e in state['events'] if e['payload']['type']=='source_save_resolved'],
        'result_prefix':{'events':deepcopy(state['events']),'actor_bodies':{aid:deepcopy(row['body']) for aid,row in state['actors'].items()},
            **({'survival':deepcopy(state['_world_survival'])} if '_world_survival' in state else {})}}


def save_total(state,receipt,frame,target_id,roll_ref,ability,dc,pack):
    from .selected_abilities import token,use,adjustment
    raw=state['random_facts'][roll_ref]['outcome'];inspiration=token(state,target_id)
    if inspiration is None:return raw['total']+adjustment(state,roll_ref)
    wid=identity('common.world.window',[state['scope'],state['_world_request_id'],roll_ref,inspiration['effect_id']])
    oid=identity('common.world.bardic.option',[wid,target_id,inspiration['effect_id']])
    window={'window_id':wid,'kind':'bardic_save','responder_id':target_id,'roll_ref':roll_ref,'ability':ability,
        'rolled_total':raw['total'],'dc':dc,'options':[{'option_id':oid,'definition_id':'action.bardic_use','label':'使用已获吟游激励'}],'can_decline':True}
    previous=state.get('_world_continuation')
    if previous is not None and previous['window'] is not None and previous['window']['window_id']==wid:
        need(exact(previous['checkpoint'],checkpoint(state)),'WORLD_CONTINUATION_SOURCE','Original paid/rolled/processed world prefix differs')
    response=next((r for r in state['_world_responses'] if r['window_id']==wid),None)
    if response is None:
        state['_world_pending_window']=window;state['_world_pending_stage']=frame['operation']+'.'+ability+'.post_roll'
        raise PendingWorldSave()
    need(response['responder_id']==target_id and (response['decision']=='accept' and response['option_id']==oid
        or response['decision']=='decline' and response['option_id'] is None),'WORLD_RESPONSE_OPTION','Actual owning recipient must choose its offered option or decline')
    state['_world_used_responses'].append(response['request_id'])
    if response['decision']=='accept':use(state,receipt,frame,target_id,roll_ref,'bardic_save',state['_world_tape'].provider)
    return raw['total']+adjustment(state,roll_ref)


def pending_frame(state,world,party,pack,scope,request_id,command,kind='operation'):
    return {'contract_version':'common-world-action-frame/1','kind':kind,'owner_request_id':request_id,'scope':deepcopy(scope),
        'content_pin':pack.pin['content_fingerprint'],'command':deepcopy(command),'command_fingerprint':fingerprint(command),
        'before_world_fingerprint':fingerprint(world),'before_party_fingerprint':fingerprint(party),
        'stage':state['_world_pending_stage'],'status':'pending','roll_facts':{'world_saves':[],'operation':deepcopy(state['_world_tape'].rows)},
        'responses':deepcopy(state['_world_responses']),'checkpoint':checkpoint(state),'window':deepcopy(state['_world_pending_window'])}


def _frame(pending,pack):
    closed(pending,{'contract_version','kind','owner_request_id','scope','content_pin','command','command_fingerprint',
        'before_world_fingerprint','before_party_fingerprint','stage','status','roll_facts','responses','checkpoint','window'},'WORLD_ACTION_FRAME')
    need(pending['contract_version']=='common-world-action-frame/1' and pending['kind'] in ('operation','tick')
        and pending['content_pin']==pack.pin['content_fingerprint'] and pending['status'] in ('pending','ready','completed')
        and pending['command_fingerprint']==fingerprint(pending['command']) and ID.fullmatch(pending['owner_request_id']),
        'WORLD_ACTION_FRAME','Actual installed original world action frame required')
    return pending


def continue_world_action(host_state,pack,*,scope,pending,response,request_id,authority='player'):
    from .world_authority import require_world
    pending=_frame(pending,pack);world,_=require_world(host_state,pack,scope)
    need(exact(scope,pending['scope']) and pending['before_world_fingerprint']==fingerprint(world)
        and pending['before_party_fingerprint']==fingerprint(host_state['party']) and ID.fullmatch(request_id),
        'WORLD_CONTINUATION_SOURCE','The original scoped world source must still own this response')
    closed(response,{'window_id','responder_id','decision','option_id'},'WORLD_RESPONSE');w=pending['window']
    need(w is not None and response['window_id']==w['window_id'] and response['responder_id']==w['responder_id'],
        'WORLD_RESPONSE_WINDOW','One actual pending owning recipient window required')
    name=next((name for name,u in host_state['party'].items() if u['entity_id']==w['responder_id']),None)
    from service.party_control import controller
    need(name is not None and (authority=='engine' or authority=='player' and controller(host_state['party'],w['responder_id'])=='player'),'AUTONOMOUS_SEAT','The companion explicitly chooses their own response')
    need(response['decision']=='decline' and response['option_id'] is None or response['decision']=='accept'
        and response['option_id'] in {r['option_id'] for r in w['options']},'WORLD_RESPONSE_OPTION','Actual offered choice or exact decline required')
    value={**deepcopy(response),'request_id':request_id};old=next((r for r in pending['responses'] if r['request_id']==request_id or r['window_id']==response['window_id']),None)
    if old is not None:need(exact(old,value),'WORLD_REQUEST_REUSE','Original response cannot change')
    result=deepcopy(pending)
    if old is None:result['responses'].append(value)
    result['status']='ready';return result


def world_pending_view(host_state,pack,*,scope,pending,observer_id):
    pending=_frame(pending,pack);w=pending['window'];need(w is not None and observer_id==w['responder_id'],'WORLD_RESPONSE_OBSERVER','Only the actual recipient sees this own response')
    need(exact(scope,pending['scope']) and pending['before_world_fingerprint']==fingerprint(host_state.get('common_world'))
        and pending['before_party_fingerprint']==fingerprint(host_state.get('party')),'WORLD_CONTINUATION_SOURCE','This pending owner belongs to the current unchanged world and party')
    body=pending['checkpoint']['result_prefix']['actor_bodies'][observer_id]
    return {'contract_version':'common-world-pending-view/1','owner_request_id':pending['owner_request_id'],'scope':deepcopy(pending['scope']),
        'pending_window':{key:deepcopy(w[key]) for key in ('window_id','kind','responder_id','options','can_decline','ability','rolled_total','roll_ref')},
        'pending_facts':{'own_body':{key:deepcopy(body[key]) for key in ('hp','max_hp','temp_hp','conditions','death','concentration_effect_id')},
            'own_costs':[deepcopy(row) for row in pending['checkpoint']['costs'] if row.get('actor_id')==observer_id]},'stage':pending['stage']}
