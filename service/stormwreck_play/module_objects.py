"""Fixed once-only discovered objects; no check or magical item execution."""
from copy import deepcopy
import hashlib,json
from pathlib import Path
from service.combat_rules.validator import strict_loads
POLICY_SHA256='f848153e9ea3542c5b3f407ae5aa752f35687ca3feb227ed9ce2771064b120ba'
raw=Path(__file__).with_name('module_object_data.json').read_bytes()
POLICY=strict_loads(raw.decode('utf-8-sig'))
if type(POLICY) is not dict or POLICY.get('schema')!='stormwreck-module-objects/1' or type(POLICY.get('objects')) is not list:
    raise RuntimeError('MODULE_OBJECT_POLICY_DATA')
if any(type(row) is not dict or type(row.get('id')) is not str for row in POLICY['objects']):
    raise RuntimeError('MODULE_OBJECT_POLICY_DATA')
ROWS={r['id']:r for r in POLICY['objects']}
if len(ROWS)!=len(POLICY['objects']):raise RuntimeError('MODULE_OBJECT_SOURCE_DUPLICATE')

def _b():
    from . import service
    return service

def handles(intent):
    return intent['target_id'] in ROWS and intent['action_id'] in ('object.inspect','object.take') or intent['target_id']=='object.D4.scholar_journal' and intent['action_id']=='object.read'

def _finder(c,a,row):
    from .module_operations import knows,knowledge_key
    _b()._need(knows(c,a.actor_id,row['knowledge_key']),'MODULE_OBJECT_NOT_DISCOVERED','这位人物还没有找到这个物件的实际来源。')
    return c['facts'][knowledge_key(a.actor_id,row['knowledge_key'])]

def visible_objects(c,a):
    from .consequences import source
    from .module_operations import knows
    result=[]
    for row in ROWS.values():
        if a.location_id==row['location_id'] and _b()._room(c,a)==row['room_id'] and knows(c,a.actor_id,row['knowledge_key']):
            result.append({'id':row['id'],'name':row['name'],'room_id':row['room_id'],'location_id':row['location_id'],
                'visibility':'room','condition':None,'public_text':row['public_text'],'take':True,'source':source(row['uid'])})
    return result

def exit_source(c):
    # The new cleared-wall fact is produced by the real D5 exterior work. Keep
    # the old source-backed wall spelling as an explicit legacy read, not an
    # invented conversion or a requirement to kill the blue dragon.
    for key in ('secret_stair_open','observatory.rubble_cleared','D6_wall_cleared'):
        if key in c['facts']:return key,c['facts'][key]
    _b()._need(False,'PASSAGE_SOURCE_REQUIRED','需要当前实际开启的楼梯或已清通的塌墙出口。')

def own_noise(c,a):
    noise=c['facts'].get('pending.observatory.noise')
    if noise is None or a.location_id!='clifftop':return None
    from .consequences import _anchor
    original=_anchor(a,noise['receipt_id'])['payload']['receipt']
    if original.get('actor_id')!=a.actor_id:return None
    return {'fact':deepcopy(noise),'text':a.actor_name+'清理碎石时曾发出响声。'}

def run(work,c,a,intent,rid):
    b=_b();from . import consequences as fixed
    from .module_operations import knows,knowledge_key,JOURNAL_CLUE_TEXT
    fixed._cap(work,a)
    target=intent['target_id'];action=intent['action_id']
    if target=='object.D4.scholar_journal':
        b._need(a.location_id=='clifftop' and b._room(c,a)=='room.D4','OBJECT_NOT_VISIBLE','先到实际书房面对这本日志。')
        opened=c['facts'].get('D4.journal_open');b._need(opened is not None,'JOURNAL_LOCKED','需要先实际打开原日志。')
        key='knowledge.D4.journal_clue';name=knowledge_key(a.actor_id,key)
        if not knows(c,a.actor_id,key):
            event=fixed._anchor(a,opened['receipt_id'])
            fixed._set(c,name,rid,41,[event['event_id']],actor_id=a.actor_id,knowledge_key=key)
        return {'kind':'journal_clue_read','knowledge_key':key,'known_by_actor_ids':[a.actor_id],
            'text':JOURNAL_CLUE_TEXT}
    row=ROWS[target]
    b._need(a.location_id==row['location_id'] and b._room(c,a)==row['room_id'],'OBJECT_NOT_VISIBLE','先到实际找到物件的房间。')
    _finder(c,a,row)
    if action=='object.inspect':
        c['observed'].setdefault(target,{'receipt_id':rid,'source':fixed.source(row['uid'])})
        return {'kind':'object_observed','object_id':target,'text':row['public_text']}
    return grant_once(work,c,row,rid)

def grant_once(work,c,row,rid):
    """Quantity allocator only; caller establishes discovery/location/actor."""
    b=_b();from .consequences import source
    claim='take.'+row['id'];existed=claim in c['claims']
    result=b._grant(c,work,claim,row['items'],rid,source(row['uid']))
    if not existed:
        gold=(work.get('inventory') or {}).get('gold',0)
        b._need(type(gold) is int and gold>=0,'INVENTORY_GOLD','当前金币数需要是合法原整数。')
        work['inventory']['gold']=gold+row['gold'];c['claims'][claim]['gold']=row['gold']
        for iid in result['instance_ids']:
            c['instances'][iid]['module_object_id']=row['id']
            c['instances'][iid]['mechanical_use_supported']=False
    return {'kind':'fixed_object_taken','object_id':row['id'],**result,'gold_delta':0 if existed else row['gold'],
        'mechanical_use_supported':False,'additional_seconds':0}

def source_events(c,a,intent):
    from .consequences import _anchor
    if intent['target_id'] in ROWS:fact=_finder(c,a,ROWS[intent['target_id']])
    else:fact=c['facts']['D4.journal_open']
    return [_anchor(a,fact['receipt_id'])['event_id']]

def validate_saved(a,receipt):
    if not handles(receipt['intent']):return
    b=_b()
    b._need(receipt.get('schema')=='stormwreck-play-receipt/6' and receipt.get('module_object_policy_sha256')==POLICY_SHA256,
        'MODULE_OBJECT_SOURCE','新物件后果须保留本版准确来源与数量政策。')
    from .consequences import _events
    events=_events(a);refs=receipt.get('source_event_ids') or []
    b._need(bool(refs) and all(eid in events for eid in refs),'MODULE_OBJECT_SOURCE','物件的发现或原打开来源已不在有效链。')
    target=receipt['target_id'];key=ROWS[target]['knowledge_key'] if target in ROWS else 'D4.journal_open'
    if target in ROWS:
        from .module_operations import knowledge_key
        key=knowledge_key(receipt['actor_id'],key)
    b._need(any(key in (((events[eid].get('payload') or {}).get('receipt') or {}).get('effects') or {}).get('facts',{})
        and events[eid].get('seq',0)<next(e['seq'] for e in events.values() if e.get('type')=='engine.play' and (e.get('payload') or {}).get('receipt_id')==receipt['receipt_id']) for eid in refs),
        'MODULE_OBJECT_SOURCE','物件取得或阅读必须引用先前真实发现／打开回执。')
