"""Current module knowledge and location permission, independent of C mechanics.

Public choices use opaque option identities. The server resolves a selected
choice again; C still supplies real tools, checks, rolls and mechanical result.
"""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import world_operation_time as wt
JOURNAL_CLUE_TEXT='日志里划线的古旧通用语提示：四位学者应望向巨龙之光，它会引导向知识深处下降。'
COUPLED_PENDING={'check.stormwreck.D5.quiet_passage','check.stormwreck.D5.statue.north.quiet',
    'check.stormwreck.D5.statue.east.quiet','check.stormwreck.D5.statue.detent'}

def _b():
    from . import service
    return service

def knowledge_key(actor_id,name):return 'knowledge.'+actor_id+'.'+name.removeprefix('knowledge.')

def knows(c,actor_id,name):
    value=c['facts'].get(knowledge_key(actor_id,name))
    return type(value) is dict and value.get('actor_id')==actor_id and value.get('knowledge_key')==name

def _requirements(c,a,row):
    b=_b()
    for name in row.get('requires',[]):
        if name.startswith('knowledge.'):
            b._need(knows(c,a.actor_id,name),'MODULE_KNOWLEDGE_REQUIRED','这位人物尚未从实际来源得知这条线索。')
    source=row['source_key']
    if source=='check.stormwreck.D4.journal.rune':
        b._need(not knows(c,a.actor_id,'knowledge.D4.rune_seen'),'MODULE_ALREADY_KNOWN','这位人物已经辨认出该处痕迹。')
    if source=='check.stormwreck.D4.journal.analyze':
        b._need(not knows(c,a.actor_id,'knowledge.D4.disarm_known'),'MODULE_ALREADY_KNOWN','这位人物已经知道原符文的处理方式。')
    if source in ('check.stormwreck.D4.journal.pick_lock','check.stormwreck.D4.journal.break_lock'):
        b._need('D4.journal_open' not in c['facts'],'OBJECT_ALREADY_APPLIED','这本日志已经实际打开。')
    if source=='check.stormwreck.D4.journal.disarm':
        b._need('D4.rune_disarmed' not in c['facts'],'OBJECT_ALREADY_APPLIED','符文已实际刮除。')
    if source=='check.stormwreck.C4.force_door':
        b._need('door.C4.unbarred' not in c['facts'],'OBJECT_ALREADY_APPLIED','门杠已经实际解除，可以选择穿门。')
    if source=='check.stormwreck.D6.treasure.search':
        from .module_objects import POLICY
        b._need(any('D6.treasure.located.'+oid not in c['facts'] for oid in POLICY['ordinary_D6_search_order']),
            'MODULE_TREASURE_EXHAUSTED','本版这两件固定物件已各找到；不为另一次请求生成新实体。')
    if source in ('check.stormwreck.B2.heart_caps.nature','check.stormwreck.B2.heart_caps.survival'):
        b._need('B2.heart_caps_found' not in c['facts'],'MODULE_ALREADY_APPLIED',
            '这次菌圃已按原书 15 分钟/DC12 搜索取得心帽菇；总库存与重复采集规则原文未给，本版只记录一次成功。')
    if source=='check.stormwreck.C3.wheel':
        b._need('ship.wheel_caught' not in c['facts'] and 'ship.wheel_dropped' not in c['facts'],
            'MODULE_ALREADY_APPLIED','这枚船舵已经实际处理过，不重复掷豁免或再次触发警觉。')

def _row(state,a,source_key,policy_revision=None):
    b=_b();c=b._core(state,a)
    row=wt.allowed_for_policy(policy_revision).get(('check',source_key))
    b._need(row is not None and row.get('module') is True,'MODULE_OPERATION_UNKNOWN','这项固定模组尝试尚未列入当前版本。')
    b._need(a.location_id==row['location_id'] and b._room(c,a)==row['room_id'],
        'MODULE_OPERATION_LOCATION','请先到实际房间和可交互的位置。')
    _requirements(c,a,row)
    return c,row

def _option_id(a,source_key):
    return 'module.option.'+fingerprint([{'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id},a.actor_id,source_key])[7:39]

def _source_fact(c,a,key,value,origin,*,logical_key=None):
    from .consequences import _anchor
    fact=c['facts'].get(key)
    if fact is None:
        return {'fact_id':logical_key or key,'value':value,'source_kind':'module_initial','source_ref':deepcopy(origin),
            'receipt_id':None,'source_event_id':None}
    event=_anchor(a,fact['receipt_id'])
    return {'fact_id':logical_key or key,'value':value,'source_kind':'play_receipt',
        'source_ref':{'origin':deepcopy(fact['source']),'effect_group':'facts','effect_key':key},
        'receipt_id':fact['receipt_id'],'source_event_id':event['event_id']}

def _context(c,a,row):
    facts=[]
    if row['source_key'].startswith('check.stormwreck.D4.journal.'):
        for key in ('D4.rune_disarmed','D4.journal_open'):
            facts.append(_source_fact(c,a,key,key in c['facts'],row['source']))
    for name in row.get('requires',[]):
        if name.startswith('knowledge.'):
            key=knowledge_key(a.actor_id,name)
            _b()._need(key in c['facts'],'MODULE_KNOWLEDGE_REQUIRED','个人线索只能来自实际已知回执，不采用初始已知。')
            facts.append(_source_fact(c,a,key,True,row['source'],logical_key=name))
    return {'declared':deepcopy(row.get('requires',[])),'facts':facts}

def world_operation_options(state,a,*,policy_revision=None):
    """Pure public module candidates. This is not a mechanical legal verdict."""
    b=_b();c=b._core(state,a);room=b._room(c,a);options=[]
    for (operation,source),row in wt.allowed_for_policy(policy_revision).items():
        if operation!='check' or not row.get('module') or row['location_id']!=a.location_id or row['room_id']!=room:continue
        try:_requirements(c,a,row)
        except b.PlayError:continue
        label=row['display_label']
        if source=='check.stormwreck.D6.treasure.search':label='搜查书库'
        options.append({'option_id':_option_id(a,source),'display_label':label,'kind':'module_check',
            'duration_seconds':row['duration_seconds'],'requires_mechanical_preview':True,
            'module_preflight_ready':source not in COUPLED_PENDING,
            'block':{'code':'MODULE_COUPLED_CHECK_REQUIRED','detail':'安静通行和转动机关仍在准备，当前暂不能执行。'} if source in COUPLED_PENDING else None})
    return {'contract_version':'stormwreck-module-options/1','scope':{'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id},
        'source_revision':a.revision,'actor_id':a.actor_id,'current_room_id':room,'options':options,'read_only':True}

def world_operation_preflight(state,a,*,option_id,actor_id=None,policy_revision=None):
    """Server-only result. Renderer never supplies permission, DC or source proof."""
    b=_b();b._need(actor_id is None or actor_id==a.actor_id,'MODULE_OPERATION_ACTOR','本次选择只属于当前明确操作的人物。')
    revision=wt.POLICY_SHA256 if policy_revision is None else policy_revision
    candidates=[r for (operation,source),r in wt.allowed_for_policy(revision).items() if operation=='check' and r.get('module') and _option_id(a,source)==option_id]
    b._need(len(candidates)==1,'MODULE_OPERATION_UNKNOWN','请从这位人物当前返回的固定尝试中选择。')
    c,row=_row(state,a,candidates[0]['source_key'],revision)
    b._need(row['source_key'] not in COUPLED_PENDING,'MODULE_COUPLED_CHECK_REQUIRED',
        '这项安静操作暂未开放。')
    b._writable(state,a)
    from .consequences import _cap
    _cap(state,a)
    value={'contract_version':'stormwreck-module-permission/1',
        'scope':{'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id},'source_revision':a.revision,
        'actor_id':a.actor_id,'location_id':a.location_id,'room_id':b._room(c,a),'source_key':row['source_key'],'target_id':row['object_id'],
        'party_fingerprint':fingerprint(state['party']),'world_fingerprint':fingerprint(state.get('common_world')),
        'module_state_fingerprint':fingerprint(c),'source_policy_sha256':revision,'requirements':_context(c,a,row)}
    return {'permission':value,'command':{'action':'check','actor_id':a.actor_id,'source_key':row['source_key']},
        'mechanical_preview_required':True,'executable':False}

def object_text(c,a,obj):
    """Current observer projection; old raw catalogue and old receipts stay intact."""
    if obj['id']!='object.D4.scholar_journal':return obj['public_text']
    text='黑色小日志上有旧锁，封皮和锁孔都还没有打开。'
    if 'D4.journal_open' in c['facts']:text='这本黑色小日志已经实际打开。'
    if knows(c,a.actor_id,'knowledge.D4.rune_seen'):text+='这位人物在锁孔上方发现了一个符文。'
    if knows(c,a.actor_id,'knowledge.D4.disarm_known'):text+='这位人物已经辨明，可用实际锐物将符文刮除。'
    if knows(c,a.actor_id,'knowledge.D4.journal_clue'):text+=JOURNAL_CLUE_TEXT
    if 'D4.rune_disarmed' in c['facts']:
        text+=('锁孔上方的符文已被实际刮除。' if knows(c,a.actor_id,'knowledge.D4.rune_seen') else '锁孔上方留下了新近刮痕。')
    return text

def module_materials(state,a):
    from .module_materials import module_materials as project
    return project(state,a)
