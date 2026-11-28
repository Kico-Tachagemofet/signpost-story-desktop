"""One verified world context supplies all source-backed public choices."""
from copy import deepcopy
from itertools import combinations
from service.combat_runtime.common import RuntimeRule
from .contracts import need
from . import perception,capability_rules,world_items
from . import MAP_PROFILE
from service.party_control import controller


def view(party,world,record,pack,scope,observer_id,context):
    from .world_view import _preview,_identity
    from .projection import _features
    actor=context['actors'][observer_id];name=context['world_links'][observer_id];unit=party[name]
    control=controller(party,observer_id);authority='player' if control=='player' else 'engine'
    visible=set(perception.ids(context,observer_id,pack));scene=context['world_scene'];casts=[];actions=[]
    def option(command,label,group,**metadata):
        command={**command,'actor_id':observer_id,'expected_world_revision':world['revision']}
        preview=_preview(party,world,record,pack,scope,command,authority=authority,context=context)
        row={'key':group+'.'+str(len(casts) if group=='cast' else len(actions)),'label':label,
            'command':command,'preview':preview,'can_submit':control=='player' and preview['legal'],**metadata}
        (casts if group=='cast' else actions).append(row);return row
    targets=[]
    for aid in sorted(visible):
        current=context['actors'][aid];body=current['body'];source=current['source'];label=party[context['world_links'][aid]].get('name',context['world_links'][aid]) if aid in context['world_links'] else next((p['name'] for p in scene['presences'].values() if p['entity_id']==aid),None)
        if label is None:
            template=pack.source_material['templates'].get(source['profile'].get('template_key'),{})
            label=template.get('name_zh') or template.get('display_name') or {'stormwreck_zombie_2014':'僵尸','stormwreck_ghoul':'食尸鬼','stormwreck_harpy':'鹰身女妖','stormwreck_violet_fungus':'紫菌','stormwreck_kobold':'狗头人'}.get(source['profile'].get('template_key'),'当前生物')
        targets.append({'entity_id':aid,'name':label,'kind':'party' if aid in context['world_links'] else 'creature',
            'relation':'party' if aid in context['world_links'] else scene['factions'][aid],
            'visible':True,'audible':'deafened' not in actor['body']['conditions'],
            'body':{'creature_type':body['creature_type'],'hp':body['hp'],'max_hp':body['max_hp'],'conditions':deepcopy(body['conditions'])}})
    mapped=context['spatial']['profile_id']==MAP_PROFILE
    anchors=[] if mapped else [{'anchor_id':r['anchor_id'],'label':r['label'],'support_id':r['support_id'],'modes':[r['mode']],'known':True} for r in scene['anchors'].values()]
    from .world_scenes import movement
    for row in anchors:
        try:row['modes']=[movement(context,observer_id,row['anchor_id'],pack)['mode']]
        except RuntimeRule:pass
    known=[]
    for did in actor['projection']['known_spell_ids']:
        if did not in pack._data('operations.json'):continue
        op=pack.operation(did);minimum=pack.policy(did)['minimum_slot'];area=op in ('cloud_daggers','faerie_fire','minor_illusion')
        mode='anchor' if area else 'multi_target' if op=='hold_person' else 'single_target'
        known.append({'definition_id':did,'name':pack.definition(did)['display_name'],'world_available':not(mapped and area),'combat_available':True,'input_mode':mode,
            'reason':'地图终场位置已保留；这项场外范围选择仍需固定地图落点，战斗中可正常点选。' if mapped and area else None})
        levels=[0] if minimum==0 else [int(k) for k,count in unit.get('slots',{}).items() if int(k)>=minimum and count>0]
        for level in sorted(levels):
            eligible=[row['entity_id'] for row in targets if row['body']['hp']>0
                or op=='family.restore_hp' and not context['actors'][row['entity_id']]['body']['death']['dead']]
            choices=[{'anchor_id':r['anchor_id']} for r in anchors] if area else [{'target_id':tid} for tid in eligible]
            if op=='hold_person' and level>2:
                humanoids=[r['entity_id'] for r in targets if r['body']['hp']>0 and r['body']['creature_type']=='humanoid']
                choices += [{'target_ids':list(combo)} for size in range(2,min(level-1,len(humanoids))+1) for combo in combinations(humanoids,size)]
            for target in choices:
                command={'action':'cast','definition_id':did,**target}
                if minimum:command['slot_level']=level
                option(command,pack.definition(did)['display_name'],'cast',definition_id=did,name=pack.definition(did)['display_name'],input_mode=mode)
    for key in scene['rule'].get('contacts',{}):
        if not scene['presences']:option({'action':'contact','contact_id':key},'与两位居民交谈','action')
    for presence in scene['presences'].values():
        if presence['entity_id'] in visible:option({'action':'listen_sample','presence_id':presence['presence_id']},'听'+presence['name']+'交谈一分钟','action')
    for sample in scene['voice_samples'].values():
        if sample['listener_id']!=observer_id:continue
        for target in targets:
            if target['entity_id']!=observer_id:option({'action':'mimic','sample_id':sample['sample_id'],'listener_id':target['entity_id'],'purpose':'voice_likeness'},'向'+target['name']+'模仿'+sample['label'],'action')
    inventory=world_items.owned(unit,pack)
    if (unit.get('build') or {}).get('background') in ('Charlatan','骗子'):
        option({'action':'create_identity','label':'远行旅人'},'建立自选的假身份','action',input_schema={'label':{'type':'string','min_length':1,'max_length':80}})
    tools=[r for r in inventory if r['quantity']>0 and r['kind']=='tool']
    for claim in scene['identities'].values():
        if claim['actor_id']!=observer_id:continue
        for tool in tools:
            if tool['key']=='disguise_kit':option({'action':'prepare_disguise','identity_id':claim['identity_id'],'tool_instance_id':tool['item_instance_id']},'为'+claim['label']+'准备简单易容','action')
    for disguise in scene['disguises'].values():
        if disguise['actor_id']==observer_id and not disguise['worn']:option({'action':'wear_disguise','disguise_id':disguise['disguise_id']},'穿戴准备好的易容','action')
    for kit in (r for r in tools if r['key']=='forgery_kit'):
        for exemplar in (r for r in inventory if r['kind']=='document_exemplar' and r['quantity']>0):
            paper=next((r for r in inventory if r['kind']=='paper' and r['quantity']>0),None);ink=next((r for r in inventory if r['kind']=='ink' and r['quantity']>0),None)
            if paper is not None and ink is not None:option({'action':'forge','exemplar_id':exemplar['item_instance_id'],'tool_instance_id':kit['item_instance_id'],'paper_instance_id':paper['item_instance_id'],'ink_instance_id':ink['item_instance_id']},'用实际材料仿写一页文书','action')
    for item in (r for r in inventory if r['kind']=='spell_scroll' and r['quantity']>0):
        for anchor in anchors:option({'action':'use_item','item_instance_id':item['item_instance_id'],'anchor_id':anchor['anchor_id']},'使用'+item['label'],'action')
    for eid,effect in context['effects'].items():
        if effect['status']=='active' and effect.get('recipe_key')=='minor_illusion' and effect['source_actor_id']!=observer_id:
            if effect['parameters'].get('world_scene_instance_id')==scene['instance_id']:option({'action':'investigate_illusion','effect_id':eid},'调查眼前的小幻象','action')
    from .world_survival import enabled as survival_enabled
    if survival_enabled(pack) and any(context['actors'][aid]['body']['hp']==0 and not context['actors'][aid]['body']['death']['dead'] for aid in context['world_links']):
        row=option({'action':'survival_wait'},'等待下一个生存边界','action')
        if row['preview']['duration_seconds'] is None:row['label']='等待自然恢复（先实际掷1d4小时确定期限）'
    if actor['body']['concentration_effect_id'] is not None:option({'action':'end_concentration'},'停止自己的专注','action')
    for anchor in anchors:
        option({'action':'relocate','anchor_id':anchor['anchor_id'],'mode':anchor['modes'][0]},'前往'+anchor['label'],'action')
    from .selected_abilities import material
    ability_commands=[{'action':'bardic_roll','enabled':not material(context,pack,observer_id)['bardic_roll_enabled']}]
    if capability_rules.class_level(actor,'Bard'):
        ability_commands += [{'action':'bardic_grant','target_id':r['entity_id']} for r in targets if r['kind']=='party' and r['entity_id']!=observer_id]
        ability_commands.append({'action':'song_of_rest'})
    equipment=material(context,pack,observer_id)['equipment']
    ability_commands += [{'action':'equip','weapon_instance_ids':[w['instance_id'] for w in combo]} for count in (1,2) for combo in combinations(equipment,count)]
    ability_rows=[]
    for command in ability_commands:ability_rows.append(option(command,{'bardic_grant':'授予吟游激励','song_of_rest':'休憩曲','bardic_roll':'检定激励开关','equip':'更换持用武器'}[command['action']],'ability'))
    rest=[]
    for kind in ('short','long'):
        row=option({'action':'rest','kind':kind},'短休' if kind=='short' else '长休','rest');rest.append({**row,'kind':kind,'duration_seconds':3600 if kind=='short' else 28800})
    stand_command={'action':'stand','actor_id':observer_id,'expected_world_revision':world['revision']}
    stand={'command':stand_command,'preview':_preview(party,world,record,pack,scope,stand_command,authority=authority,context=context)}
    stand['can_submit']=control=='player' and stand['preview']['legal']
    return {'contract_version':'common-world-view/1','scope':deepcopy(scope),'observer_id':observer_id,'world_revision':world['revision'],
        'identity':_identity(party,world,pack),'control':control,'own_body':{'hp':unit['hp'],'max_hp':unit['max'],'temp_hp':unit.get('temp_hp',0),
            'dead':unit.get('dead',False),'down':unit.get('down',False),'conditions':deepcopy(actor['body']['conditions']),
            'selected_abilities':material(context,pack,observer_id)},
        'own_resources':{key:deepcopy(unit[key]) for key in ('slots','slots_max','bardic','pools','pact') if key in unit},
        'known_spells':known,'known_features':_features(actor,pack,state=context,actor_id=observer_id),
        'party':[{'entity_id':r['entity_id'],'name':r['name'],'body':r['body']} for r in targets if r['kind']=='party'],
        'targets':targets,'anchors':anchors,'objects':list(deepcopy(scene['objects']).values()),
        'presences':[{**deepcopy(p),'can_listen':p['entity_id'] in visible,'can_observe':p['entity_id'] in visible} for p in scene['presences'].values()],
        'voice_samples':[deepcopy(s) for s in scene['voice_samples'].values() if s['listener_id']==observer_id],
        'identities':[deepcopy(s) for s in scene['identities'].values() if s['actor_id']==observer_id],
        'disguises':[deepcopy(s) for s in scene['disguises'].values() if s['actor_id']==observer_id],
        'documents':[deepcopy(s) for s in scene['documents'].values() if s['actor_id']==observer_id],'owned_items':inventory,
        'spatial':{'profile_id':world['spatial']['profile_id'],'position_status':'sourced',
            'reason':{'code':'WORLD_MAP_ANCHOR_REQUIRED','detail':'地图终场位置已保留；前往别的房间沿当前已知路线旅行。'} if mapped else None,
            'placement_anchors':anchors,'regroup_required':False},
        'options':{'casts':casts,'actions':[r for r in actions if not r['key'].startswith(('ability.','rest.'))],'rest':rest,'checks':[],
            'abilities':ability_rows,'stand':stand},'stage':'world_read_only'}
