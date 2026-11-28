"""Source-bound hearing, imitation, identities and finite tool work."""
from copy import deepcopy
from .contracts import need, closed, identity
from . import world_items

TIMES={'contact':('scene.A1.contact',6),'listen_sample':('feature.actor.listen',60),
    'mimic':('feature.actor.mimic',6),'create_identity':('background.charlatan.identity',6),
    'prepare_disguise':('tool.disguise.small_change',600),'wear_disguise':('tool.disguise.wear',60),
    'forge':('tool.forgery.one_page',3600),'investigate_illusion':('action.investigate_illusion',6),
    'end_concentration':('action.end_concentration',0),'relocate':('action.world_relocate',None),
    'use_item':('item.scroll.sleep.2014',6)}


def _unit(party,aid):return next(u for u in party.values() if u['entity_id']==aid)


def _hear(context,listener,speaker,maximum,pack):
    from .capability_rules import spell_range
    from .support_geometry import center_distance
    need('deafened' not in context['actors'][listener]['body']['conditions'] and 'silenced' not in context['actors'][speaker]['body']['conditions'],
         'HEARING_REQUIRED','Actual speaker and listener must be able to speak/hear')
    from . import MAP_PROFILE
    if context['spatial']['profile_id']==MAP_PROFILE:
        from service.combat_space.geometry import distance_3d
        positions={e['entity_id']:e['position'] for e in context['spatial']['authority']['entities']}
        distance=distance_3d(positions[listener],positions[speaker])
    else:
        route=context['spatial']['authority']['route'];offsets=route['offsets_u']
        distance=center_distance(offsets[listener],offsets[speaker],route.get('source_geometry'))
    need(distance<=maximum,
         'OUT_OF_RANGE','Actual current voice source is out of audible contact range')


def preflight(context,party,world,aid,command,pack,optional):
    action=command['action'];scene=context['world_scene'];unit=_unit(party,aid);actor=context['actors'][aid]
    fields={'contact':{'contact_id'},'listen_sample':{'presence_id'},'mimic':{'sample_id','listener_id'},
        'create_identity':{'label'},'prepare_disguise':{'identity_id','tool_instance_id'},'wear_disguise':{'disguise_id'},
        'forge':{'exemplar_id','tool_instance_id','paper_instance_id','ink_instance_id'},
        'investigate_illusion':{'effect_id'},'end_concentration':set(),'relocate':{'anchor_id'},'use_item':{'item_instance_id','anchor_id'}}
    extra={'purpose'} if action=='mimic' and 'purpose' in command else {'mode'} if action=='relocate' and 'mode' in command else set()
    closed(command,{'action'}|fields[action]|optional|extra,'WORLD_COMMAND')
    source={};costs=[]
    if action=='contact':
        need(command['contact_id'] in scene['rule'].get('contacts',{}),'WORLD_CONTACT_REQUIRED','Current actual A1 contact source required')
        source={'contact_id':command['contact_id'],'scene_instance_id':scene['instance_id']}
    elif action=='listen_sample':
        presence=scene['presences'].get(command['presence_id'])
        need(presence is not None and presence['entity_id'] in context['actors'],'NPC_PRESENCE_REQUIRED','This actual current speaker is not present')
        _hear(context,aid,presence['entity_id'],60000,pack)
        from .effects import incapacitated
        need(not incapacitated(context['actors'][presence['entity_id']]),'NPC_PRESENCE_REQUIRED','The actual source speaker cannot converse')
        source={'presence':deepcopy(presence),'speech_adoption':'author.A1.ordinary_common_conversation.60sec'}
    elif action=='mimic':
        sample=scene['voice_samples'].get(command['sample_id']);listener=command['listener_id']
        need(sample is not None and sample['listener_id']==aid and sample['heard_seconds']>=60,'VOICE_SAMPLE_REQUIRED','One actual heard minute of this source voice is required')
        need(listener in context['actors'] and listener!=aid,'NPC_PRESENCE_REQUIRED','Actual current listener required')
        need(command.get('purpose','voice_likeness')=='voice_likeness','MIMIC_PURPOSE','This finite source check demonstrates the heard voice')
        _hear(context,listener,aid,60000,pack)
        source={'sample':deepcopy(sample),'listener_id':listener,'purpose':'voice_likeness',
            'check_modifier':actor['source'].get('skills',{}).get('deception'),'advantage_source':'Actor' if '演员' in actor['source'].get('selection',{}).get('feats',[]) else None}
        need(type(source['check_modifier']) is int,'SKILL_SOURCE_REQUIRED','Actual saved Deception total required')
    elif action=='create_identity':
        need((unit.get('build') or {}).get('background') in ('Charlatan','骗子'),'CHARLATAN_SOURCE','Actual selected Charlatan background required')
        need(type(command['label']) is str and 1<=len(command['label'].strip())<=80,'IDENTITY_CLAIM','A bounded chosen alias label required')
        source={'background':'Charlatan','body_identity_retained':True}
    elif action=='prepare_disguise':
        claim=scene['identities'].get(command['identity_id'])
        need(claim is not None and claim['actor_id']==aid,'IDENTITY_CLAIM','One actual self-created alias required')
        item=world_items.require_item(unit,pack,command['tool_instance_id'],'tool','disguise_kit')
        source={'identity':deepcopy(claim),'tool':item,'change':'small','runtime_body_change':False}
    elif action=='wear_disguise':
        disguise=scene['disguises'].get(command['disguise_id'])
        need(disguise is not None and disguise['actor_id']==aid and disguise['prepared'],'DISGUISE_REQUIRED','One actually prepared owned disguise required')
        source={'disguise':deepcopy(disguise)}
    elif action=='forge':
        kit=world_items.require_item(unit,pack,command['tool_instance_id'],'tool','forgery_kit')
        paper=world_items.require_item(unit,pack,command['paper_instance_id'],'paper')
        ink=world_items.require_item(unit,pack,command['ink_instance_id'],'ink')
        exemplar=world_items.require_item(unit,pack,command['exemplar_id'],'document_exemplar')
        need(exemplar.get('format_observed') is True and exemplar.get('handwriting_observed') is True,
             'FORGERY_EXEMPLAR_REQUIRED','Actual observed format and handwriting sample required')
        from service.combat_runtime.weapons import proficiency_bonus
        proficient=(unit.get('build') or {}).get('background') in ('Charlatan','骗子')
        bonus=proficiency_bonus(actor['source']['profile']);from .capability_rules import class_level
        total=actor['body']['abilities']['int']+(bonus if proficient else bonus//2 if class_level(actor,'Bard')>=2 else 0)
        source={'tool':kit,'paper':paper,'ink':ink,'exemplar':exemplar,'ability':'int','modifier':total,
            'proficient':proficient,'expertise_applied':False,'work_is_rest':False}
        costs=[{'kind':'item','actor_id':aid,'item_instance_id':r['item_instance_id'],'amount':1} for r in (paper,ink)]
    elif action=='investigate_illusion':
        from .illusions import facts
        source=facts(context,aid,command['effect_id'],pack)
    elif action=='end_concentration':
        root=actor['body']['concentration_effect_id'];need(root is not None and context['effects'][root]['status']=='active','CONCENTRATION_REQUIRED','No actual own concentration root remains')
        source={'effect_id':root}
    elif action=='relocate':
        from .world_scenes import movement
        source=movement(context,aid,command['anchor_id'],pack,command.get('mode'))
    else:
        from . import MAP_PROFILE
        need(context['spatial']['profile_id']!=MAP_PROFILE,'WORLD_MAP_ANCHOR_REQUIRED',
            '地图终场位置已保留；这份卷轴的一维固定锚点尚无地图对应。')
        item=world_items.require_item(unit,pack,command['item_instance_id'],'spell_scroll','sleep_scroll')
        classes={row['class_id'] for row in actor['source']['profile']['classes']}
        need(bool(classes & set(item['class_list'])),'SCROLL_CLASS_LIST','This scroll spell must be on an actual selected class spell list')
        need('silenced' not in actor['body']['conditions'],'CASTING_SILENCED','Actual scroll verbal source requires speech')
        anchor=scene['anchors'].get(command['anchor_id']);need(anchor is not None,'WORLD_ANCHOR','A current known actual sleep origin required')
        from .support_geometry import center_distance
        route=context['spatial']['authority']['route'];need(center_distance(route['offsets_u'][aid],anchor['offset_u'],route.get('source_geometry'))<=90000,'OUT_OF_RANGE','Actual Sleep scroll origin beyond90ft')
        from .world_passives import fey
        from .support_geometry import require_supported_targets
        covered=[tid for tid,entry in context['actors'].items() if entry['body']['hp']>0 and not entry['body']['death']['dead']
            and center_distance(route['offsets_u'][tid],anchor['offset_u'],route.get('source_geometry'))<=item['radius_u']+entry['body']['physical_template']['radius_u']
            and not fey(entry) and entry['body']['creature_type']!='undead' and 'charmed' not in entry['body']['condition_immunities']]
        require_supported_targets(context,covered,'sleep')
        need(all(tid in context['world_links'] for tid in covered),'WORLD_ITEM_ENCOUNTER_REQUIRED',
             'An external hostile scroll target needs its actual combat item port before consumption')
        source={'item':item,'anchor':deepcopy(anchor),'spell':pack.source_material['world_spells_passives']['source_excerpts']['sleep']}
        costs=[{'kind':'item','actor_id':aid,'item_instance_id':item['item_instance_id'],'amount':1}]
    key,seconds=TIMES[action]
    return {'operation_key':action,'source_key':key,'duration_seconds':source['duration_seconds'] if seconds is None else seconds,
        'costs':costs,'source':source,'spatial':None}


def execute(context,party,plan,command,pack,tape,request_id,started,finished):
    scene=context['world_scene'];aid=plan['actor_id'];unit=_unit(party,aid);action=command['action'];info=plan['source']
    if action=='contact':
        from .world_scenes import add_contact,create_spatial
        value=add_contact(context,pack,command['contact_id'],finished)
        context['spatial']=create_spatial(party,{'scene':scene},pack,context['scope']);return value
    if action=='listen_sample':
        presence=info['presence'];sid=identity('common.voice_sample',[scene['instance_id'],aid,presence['presence_id']])
        sample={'sample_id':sid,'speaker_id':presence['entity_id'],'presence_id':presence['presence_id'],'listener_id':aid,
            'label':presence['name']+' 的声音','language':presence['language'],'heard_seconds':60,
            'started_at_seconds':started,'finished_at_seconds':finished,'source_ref':identity('common.voice_source',[context['scope'],request_id])}
        scene['voice_samples'][sid]=sample;return {'kind':'voice_sample','sample':deepcopy(sample)}
    if action=='mimic':
        method=context['actors'][aid]['projection']['attack_roll_method']
        low=bool(set(context['actors'][aid]['body']['conditions'])&{'poisoned','frightened','frightened_frozen'});high=bool(info['advantage_source'])
        spec={'method':'jiaobei','purpose':'ability_check'} if method=='jiaobei' else {'method':'d20','modifier':info['check_modifier'],'selection':'single' if low==high else 'lower' if low else 'higher'}
        outcome,ref=tape.roll('voice_mimic',spec);refs=[ref];opposed=None
        if method=='jiaobei':success=outcome['success']
        else:
            listener=context['actors'][info['listener_id']]
            modifier=listener['source'].get('skills',{}).get('insight',listener['body']['abilities']['wis'])
            opposed,other=tape.roll('voice_listener',{'method':'d20','modifier':modifier});refs.append(other);success=outcome['total']>=opposed['total']
        return {'kind':'mimic','actor_id':aid,'sample_id':command['sample_id'],'listener_id':command['listener_id'],
            'success':success,'method':method,'roll_refs':refs,'source_refs':[info['sample']['source_ref']],
            'purpose':'voice_likeness','opposed_total':opposed['total'] if opposed else None}
    if action=='create_identity':
        iid=identity('common.identity',[context['scope']['game_id'],context['scope']['branch_id'],aid,command['label'].strip()])
        claim={'identity_id':iid,'actor_id':aid,'label':command['label'].strip(),'source':'selected.Charlatan','confers_authority':False}
        scene['identities'][iid]=claim;return {'kind':'identity','identity':deepcopy(claim)}
    if action=='prepare_disguise':
        did=identity('common.disguise',[context['scope'],request_id,aid]);value={'disguise_id':did,'actor_id':aid,
            'identity_id':command['identity_id'],'tool_instance_id':command['tool_instance_id'],'prepared':True,'worn':False,
            'change':'small','prepared_at_seconds':finished,'body_unchanged':True}
        scene['disguises'][did]=value;return {'kind':'disguise_prepared','disguise':deepcopy(value)}
    if action=='wear_disguise':
        for value in scene['disguises'].values():
            if value['actor_id']==aid:value['worn']=value['disguise_id']==command['disguise_id']
        return {'kind':'disguise_worn','disguise':deepcopy(scene['disguises'][command['disguise_id']])}
    if action=='forge':
        method=context['actors'][aid]['projection']['attack_roll_method'];spec={'method':'jiaobei','purpose':'ability_check'} if method=='jiaobei' else {'method':'d20','modifier':info['modifier']}
        if method=='d20' and set(context['actors'][aid]['body']['conditions'])&{'poisoned','frightened','frightened_frozen'}:spec['selection']='lower'
        outcome,ref=tape.roll('forgery_work',spec);debits=[world_items.consume(unit,pack,command[k]) for k in ('paper_instance_id','ink_instance_id')]
        doc={'document_id':identity('common.forgery',[context['scope'],request_id]),'actor_id':aid,'exemplar_id':command['exemplar_id'],
            'pages':1,'language':info['exemplar']['language'],'quality':'convincing' if method=='jiaobei' and outcome['success'] else 'flawed' if method=='jiaobei' else 'numeric_check',
            'success':outcome['success'] if method=='jiaobei' else None,'inspection_dc':outcome['total'] if method=='d20' else None,
            'roll_ref':ref,'source_ref':info['exemplar']['source_ref'],'confers_authority':False,'finished_at_seconds':finished}
        scene['documents'][doc['document_id']]=doc;return {'kind':'forgery','document':doc,'consumed':debits,'work_is_rest':False}
    if action=='end_concentration':
        from .rule_effects import end
        frame={'root_action_id':identity('common.world.action',[context['scope'],request_id]),'intent':{'request_id':request_id}}
        end(context,None,frame,info['effect_id'],'voluntary_concentration_end')
        return {'kind':'concentration_ended','effect_id':info['effect_id'],'actor_id':aid}
    if action=='relocate':
        from .space.routes import _refresh
        spatial=context['spatial'];spatial['authority']['route']['offsets_u'][aid]=info['to_u'];spatial['authority']['revision']+=1
        for value in spatial['authority']['observers'].values():value['revision']+=1
        _refresh(spatial['authority']);spatial['revision']=spatial['authority']['revision'];scene['offsets_u'][aid]=info['to_u']
        from .world_passives import record_contact
        record_contact(context,party,info,pack,request_id,finished)
        return {'kind':'relocate',**deepcopy(info)}
    need(False,'WORLD_OPERATION','This social executor requires its actual implemented action')
