"""Real author-initial world authority; no invented terminal battle."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import RUNTIME_VERSION,EXECUTION_PROFILE
from .contracts import need,closed,exact,identity,scoped

ORIGIN_FIELDS={'contract_version','source_id','kind','request_id','scope','content_pin','fixture_id','location_id','room_id',
    'author_source','party_fingerprint','clock_receipt'}


def context_id(world,record):
    return record['combat_id'] if record is not None else world['origin_source']['source_id']


def _initial(party,pack,origin):
    from . import world_authority as wa,world_scenes
    closed(origin,ORIGIN_FIELDS,'WORLD_INITIAL_SOURCE');scope=origin['scope'];scoped(scope)
    from .world_items import author_fixture_spec
    spec=author_fixture_spec(pack,fixture_id=origin['fixture_id']);definition=spec['definition'];clock=origin['clock_receipt']
    need(origin['contract_version']=='common-world-initial-source/1' and origin['kind']=='author_initial'
        and origin['content_pin']==pack.pin['content_fingerprint'] and origin['party_fingerprint']==fingerprint(party)
        and exact(origin['author_source'],{'contract_version':'host-author-initial-source/1','fixture_id':origin['fixture_id'],
            'content_pin':pack.pin['content_fingerprint'],'definition':spec})
        and origin['location_id']==definition['location_id'] and origin['room_id']==definition['room_id'],
        'WORLD_INITIAL_SOURCE','Actual declared author source, initial party and installed starting place required')
    need(type(clock) is dict and clock.get('duration_seconds')==0 and clock.get('game_id')==scope['game_id']
        and clock.get('branch_id')==scope['branch_id'] and clock.get('commit_scene_id')==scope['scene_id']
        and type(clock.get('clock_after')) is dict and clock['clock_after'].get('schema')=='world-clock/1',
        'WORLD_INITIAL_CLOCK','Actual zero-second B initial declaration and same scope required')
    owner=clock.get('owned_source') or {}
    need(owner.get('kind')=='stormwreck.initial_world/1' and owner.get('fixture_id')==origin['fixture_id']
        and owner.get('content_pin')==origin['content_pin'] and owner.get('initial_source_fingerprint')==fingerprint(origin['author_source'])
        and owner.get('request_id')==clock.get('request_id')==origin['request_id'] and owner.get('scene_id')==scope['scene_id'],
        'WORLD_INITIAL_CLOCK','The actual B declaration must be owned by this same author initial source')
    source_id=identity('common.world.initial',[scope,origin['request_id'],origin['fixture_id']])
    need(origin['source_id']==source_id,'WORLD_INITIAL_SOURCE','Stable actual initial source identity required')
    after=clock['clock_after'];baseline={u['entity_id']:deepcopy(u.get('conditions') or {}) for u in party.values()}
    world={'contract_version':'common-world/3','runtime_version':RUNTIME_VERSION,'execution_profile':EXECUTION_PROFILE,
        'content_pin':pack.pin['content_fingerprint'],'scope':{k:scope[k] for k in ('game_id','branch_id')},'revision':1,
        'origin_source':deepcopy(origin),'transfer_party_source':deepcopy(party),'baseline_conditions':baseline,'effects':{},'receipts':[],
        'latest_source':{},'settled_clock_seconds':after['seconds'],'clock_declaration_id':after['declaration']['id'],
        'scene_source':{'scope':deepcopy(scope),'kind':'author_origin','spatial_fingerprint':None},'spatial':None}
    arrival={'scope':deepcopy(scope),'kind':'author_initial_arrival','location_id':origin['location_id'],'room_id':origin['room_id'],
        'participants':sorted(u['entity_id'] for u in party.values()),'receipt_id':source_id,'spatial_fingerprint':None}
    source={'contract_version':'common-world-position-source/2','kind':'author_initial','receipt':deepcopy(origin),
        'participants':arrival['participants'],'author_scene_key':definition['scene_key']}
    place,spatial=world_scenes.bind_arrival(party,world,pack,scope,arrival,source);world.update(scene_source=place,spatial=spatial)
    receipt={'contract_version':'common-world-receipt/4','receipt_id':source_id,'operation':'initial_author','scope':deepcopy(scope),
        'request_id':origin['request_id'],'source':{'initial_source':deepcopy(origin)},'rolls':[],
        'result':wa._result(party,{},baseline,after['seconds'],after['declaration']['id'])}
    world['receipts']=[receipt];world['latest_source']=wa._latest(receipt,'world.runtime',source_id,fingerprint(origin))
    return deepcopy(party),world,receipt


def prepare_world_start(host_state,pack,*,scope,request_id,fixture_id,clock_proposal):
    from . import world_authority as wa
    from .world_items import author_fixture_spec
    need(host_state.get('combat_runtime') is None and host_state.get('common_world') is None,'WORLD_INITIAL_ONLY','This source is used only during actual new-game creation')
    spec=author_fixture_spec(pack,fixture_id=fixture_id);definition=spec['definition'];author=(host_state.get('campaign') or {}).get('author_initial_source')
    need(exact(author,{'contract_version':'host-author-initial-source/1','fixture_id':fixture_id,'content_pin':pack.pin['content_fingerprint'],'definition':spec}),
        'AUTHOR_FIXTURE','Actual server-selected initial source must be present')
    proposed=clock_proposal['state'];clock=clock_proposal['receipt'];party=host_state['party']
    need(exact(proposed.get('party'),party) and proposed.get('common_world') is None and proposed.get('combat_runtime') is None
        and exact(proposed.get('world_clock'),clock.get('clock_after')),'WORLD_INITIAL_CLOCK','B initial clock cannot replace actual party/world')
    origin={'contract_version':'common-world-initial-source/1','source_id':identity('common.world.initial',[scope,request_id,fixture_id]),
        'kind':'author_initial','request_id':request_id,'scope':deepcopy(scope),'content_pin':pack.pin['content_fingerprint'],'fixture_id':fixture_id,
        'location_id':definition['location_id'],'room_id':definition['room_id'],'author_source':deepcopy(author),
        'party_fingerprint':fingerprint(party),'clock_receipt':deepcopy(clock)}
    _,world,receipt=_initial(party,pack,origin);work=deepcopy(proposed);work['common_world']=world
    material=wa._material(work,pack,scope);binding=wa.host_world_binding(material)
    draft={'type':'world.runtime','source':'engine','payload_v':1,'causation_id':None,'call_id':None,
        'payload':{'schema':'common-world-event/4','kind':'initial_author','initial_source':origin,'receipt':receipt,
            'world_binding':binding,'clock_binding':deepcopy(clock.get('owned_source'))}}
    return {'state':work,'receipt':receipt,'world_party':material,'world_binding':binding,'drafts':[draft],
        'replayed':False,'continuation_authorized':True,'stage':'common_world_initial_proposal_not_saved'}


def source_world(host_state,pack,scope,wanted=None):
    from . import world_authority as wa
    world=host_state['common_world'];closed(world,(wa.WORLD_FIELDS-{'transfer_anchor'})|{'origin_source'},'WORLD_AUTHORITY')
    need(world['content_pin']==pack.pin['content_fingerprint'] and world['scope']=={k:scope[k] for k in ('game_id','branch_id')}
        and world['contract_version']=='common-world/3' and world['runtime_version']==RUNTIME_VERSION and world['execution_profile']==EXECUTION_PROFILE
        and type(world['revision']) is int and 1<=world['revision']<=4096 and len(world['receipts'])==world['revision'],
        'WORLD_AUTHORITY','Actual same-scope initial-author world history required')
    party,rebuilt,first=_initial(world['transfer_party_source'],pack,world['origin_source'])
    need(exact(first,world['receipts'][0]) and exact((host_state.get('campaign') or {}).get('author_initial_source'),world['origin_source']['author_source']),
        'WORLD_INITIAL_SOURCE','Initial source and actual game declaration differ')
    found=(deepcopy(party),deepcopy(rebuilt)) if fingerprint(rebuilt)==wanted else None
    original=None;seen={first['request_id']}
    for receipt in world['receipts'][1:]:
        need(receipt['request_id'] not in seen,'WORLD_REQUEST_REUSE','Actual world request cannot be replayed as new work')
        if receipt['operation']=='operation':
            party,rebuilt,expected=wa._operation(party,rebuilt,original,receipt['source']['mechanical'],receipt['source']['clock_receipt'],pack)
        elif receipt['operation'] in ('tick','transit'):
            party,rebuilt,expected=wa._tick(party,rebuilt,original,receipt['scope'],receipt['request_id'],receipt['source']['clock_receipt'],
                recorded_rolls=receipt['rolls'],position_source=receipt['source'].get('position_source'),pack=pack,continuation=receipt['source'].get('frame'))
        else:
            need(receipt['operation']=='transfer','WORLD_RECEIPT','Only actual implemented world operations are admitted')
            original=wa._transaction_record(host_state,receipt['source']['transaction'],pack)
            party,rebuilt,expected=wa._transfer_again(party,rebuilt,original,pack,receipt['source']['transaction'],receipt['source']['clock_receipt'],receipt['source']['consumed_segments'])
        need(exact(receipt,expected),'WORLD_RECEIPT','Current world result differs from actual retained source')
        seen.add(receipt['request_id'])
        if fingerprint(rebuilt)==wanted:found=(deepcopy(party),deepcopy(rebuilt))
    need(exact(rebuilt,world),'WORLD_AUTHORITY','Current initial-author world differs from source history')
    return party,world,original,found
