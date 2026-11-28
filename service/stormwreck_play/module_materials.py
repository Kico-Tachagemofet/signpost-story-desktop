"""Source-identity intersection of current, individually known module facts."""
from copy import deepcopy
from dataclasses import replace
from service.combat_rules.validator import fingerprint

def _b():
    from . import service
    return service

def _atom(key,text,origin):
    # Identity describes the fixed fact/source, not its wording or observer's
    # independent discovery receipt. Each personal receipt is checked by _core.
    return {'fact_id':key,'source_identity':fingerprint({'contract_version':'stormwreck-module-fact/1','fact_id':key,'source':origin}),
        'text':text}

def _journal(c,a,obj):
    from .module_operations import knows,JOURNAL_CLUE_TEXT
    origin={'catalog_sha256':_b().CATALOG_SHA256,'object_id':obj['id'],'source':obj['source']}
    opened=c['facts'].get('D4.journal_open')
    rows=[_atom('object.D4.scholar_journal.open' if opened else 'object.D4.scholar_journal.locked',
        '这本黑色小日志已经实际打开。' if opened else '黑色小日志上有旧锁，封皮和锁孔都还没有打开。',
        {**origin,'physical_source':opened} if opened else origin)]
    if knows(c,a.actor_id,'knowledge.D4.rune_seen'):
        rows.append(_atom('knowledge.D4.rune_seen','锁孔上方有一个已发现的符文。',{**origin,'finding':'rune_seen'}))
    if knows(c,a.actor_id,'knowledge.D4.disarm_known'):
        rows.append(_atom('knowledge.D4.disarm_known','可用实际锐物将符文刮除。',{**origin,'finding':'disarm_known'}))
    if knows(c,a.actor_id,'knowledge.D4.journal_clue'):
        rows.append(_atom('knowledge.D4.journal_clue',JOURNAL_CLUE_TEXT,{**origin,'finding':'journal_clue'}))
    erased=c['facts'].get('D4.rune_disarmed')
    if erased:
        # Everyone present can see scratches. The former rune remains personal.
        rows.append(_atom('object.D4.scholar_journal.scratched','锁孔上方留下了新近刮痕。',{**origin,'physical_source':erased}))
    if knows(c,a.actor_id,'knowledge.D4.cache_found'):
        rows.append(_atom('knowledge.D4.cache_found','这位人物已经找到书房里的隐藏壁龛。',
            {**origin,'finding':'cache_found'}))
    return rows

def _one(state,a,c):
    b=_b();value=b.view(state,a);room=b._room(c,a)
    flat=value['materials']['player']['fixed_facts'];offset=0;rows=[]
    rows.append(_atom('location.'+a.location_id,flat[offset],{'catalog_sha256':b.CATALOG_SHA256,'location_id':a.location_id}));offset+=1
    if room:
        rows.append(_atom('room.'+room,flat[offset],{'catalog_sha256':b.CATALOG_SHA256,'room_id':room}));offset+=1
    for obj in value['objects']:
        if obj['id']=='object.D4.scholar_journal':rows.extend(_journal(c,a,b.OBJECTS[obj['id']]))
        else:
            physical_key={'object.B6.orange_crystal':'seagrow_vented','object.D6.aidron':'aidron_freed'}.get(obj['id'])
            rows.append(_atom('object.'+obj['id'],obj['public_text'],{'catalog_sha256':b.CATALOG_SHA256,'object_id':obj['id'],'source':obj['source'],
                'physical_fact':c['facts'].get(physical_key) if physical_key else None}))
        offset+=1
    keys=[]
    if 'captain_journal_read' in c['facts']:keys.append('captain_journal_read')
    if room=='room.B5' and 'sinensa_awake' in c['facts']:
        try:
            from .consequences import _presence
            _presence(c,a,'npc.sinensa');keys.append('sinensa_awake')
        except b.PlayError:pass
    if room=='room.C8' and 'ship.harpy_landing_heard' in c['facts']:keys.append('ship.harpy_landing_heard')
    if room=='room.C1' and any(p.get('encounter_id')=='stormwreck.shipwreck.harpy' for p in value['pending_encounters']):keys.append('ship.harpy_visible')
    from .module_objects import own_noise
    if own_noise(c,a):keys.append('pending.observatory.noise')
    # Physical facts that unlock source-layer gates.  The order here must match
    # the order of the matching clues appended in service.view.
    for key in ('captain_desk_open','captain_chest_open','seagrow_vented',
                'B2.heart_caps_found','observatory.rubble_cleared'):
        if key in c['facts']:keys.append(key)
    b._need(len(flat)-offset==len(keys),'MODULE_MATERIAL_SOURCE','新增可知文本须先有明确事实及来源身份，不能按人话猜交集。')
    for key,text in zip(keys,flat[offset:]):
        origin=c['facts'].get(key) or {'pending':[p for p in value['pending_encounters'] if p.get('encounter_id')=='stormwreck.shipwreck.harpy']}
        rows.append(_atom('fact.'+key,text,origin))
    # D6 treasure is personal knowledge.  Emit one aggregate id only when the
    # actor has found at least one archive item; the source identity includes
    # the exact set so two actors only share the gate when they found the same
    # items.
    from .module_operations import knows
    from .module_objects import ROWS
    d6 = sorted(row['knowledge_key'] for row in ROWS.values()
                if str(row.get('knowledge_key', '')).startswith('knowledge.D6.')
                and knows(c, a.actor_id, row['knowledge_key']))
    if d6:
        rows.append(_atom('knowledge.D6.treasure_found','这位人物已经从密室档案中找到物件。',
            {'catalog_sha256':b.CATALOG_SHA256,'finding':d6}))
    return rows,value['position']

def shared_facts(by_character):
    first=next(iter(by_character.values()))['facts']
    sets=[{(r['fact_id'],r['source_identity']) for r in row['facts']} for row in by_character.values()]
    return [deepcopy(r) for r in first if all((r['fact_id'],r['source_identity']) in ids for ids in sets)]

def module_materials(state,a):
    b=_b();c=b._core(state,a);by_character={};position=None
    for person in a.party:
        current=replace(a,actor_id=person.actor_id,actor_name=person.name)
        facts,position=_one(state,current,c)
        by_character[person.name]={'actor_id':person.actor_id,'known_by':[person.name],
            'fixed_facts':[r['text'] for r in facts],'facts':facts}
    shared=shared_facts(by_character)
    return {'contract_version':'stormwreck-module-materials/1','schema':b.SCHEMA,'catalog_sha256':b.CATALOG_SHA256,
        'position':deepcopy(position),'known_by':[p.name for p in a.party],
        'shared':{'fixed_facts':[r['text'] for r in shared],'facts':deepcopy(shared)},'by_character':by_character,'read_only':True}
