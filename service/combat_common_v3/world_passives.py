"""Current selected passive facts; saved totals remain the numerical source."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from .contracts import need, exact, identity


def enabled(pack):
    return 'world_spells_passives' in pack.source_material


def selected(actor, feat):
    return actor['source']['kind'] == 'pc' and feat in actor['source'].get('selection', {}).get('feats', [])


def fey(actor):
    return actor['source']['kind'] == 'pc' and actor['source'].get('selection', {}).get('race') in ('Half-Elf', 'High Elf')


def normal_climb(actor, pack):
    from .capability_rules import class_level
    return enabled(pack) and actor['source']['kind'] == 'pc' and class_level(actor, 'Rogue') >= 3 and actor['source'].get('selection',{}).get('subclass')=='Thief'


def unseen_advantage(state, aid, tid, pack):
    from .perception import visible
    return not visible(state, tid, aid, pack) and not selected(state['actors'][tid], '警觉')


def attack_reasons(state, aid, tid, weapon, pack):
    from .perception import visible, range_result
    actor, target = state['actors'][aid], state['actors'][tid]
    a, t = set(actor['body']['conditions']), set(target['body']['conditions'])
    higher, lower = [], []
    if weapon['disadvantage']: lower.append('source_weapon')
    lower += sorted(a & {'prone','poisoned','blinded','frightened','frightened_frozen','restrained','mockery_disadvantage'})
    higher += sorted(t & {'prone','paralyzed','unconscious','restrained','faerie_fire'})
    if unseen_advantage(state, aid, tid, pack): higher.append('unseen_attacker')
    if any(e['status'] == 'active' and e['target_id'] == aid and e.get('recipe_key') == 'hidden'
           and tid in e['parameters']['observer_ids'] for e in state.get('effects', {}).values()):
        if not selected(target, '警觉'): higher.append('unseen_attacker')
    template = actor['source'].get('profile', {}).get('template_key')
    if template == 'stormwreck_kobold':
        setup = state['spatial']['source']['declaration'].get('setup', {})
        from .perception import scene_source
        if (scene_source(state,pack) or {}).get('sunlight',setup.get('sunlight',False)): lower.append('sunlight_sensitivity')
        factions = {p['entity_id']: p['faction_id'] for p in state['combat']['participants']}
        from .effects import incapacitated
        if any(other not in (aid,tid) and faction == factions[aid] and not incapacitated(state['actors'][other])
               and visible(state, other, tid, pack) and range_result(state, other, tid, 5000, pack)['within_range']
               for other, faction in factions.items()): higher.append('pack_tactics')
    return {'higher':sorted(set(higher)), 'lower':sorted(set(lower)),
            'filtered': ['unseen_attacker'] if selected(target,'警觉') and not visible(state,tid,aid,pack) else []}


def contact_source(pack, fixture_id, party, scope):
    from service.combat_rules.validator import fingerprint
    rule = pack.source_material['world_spells_passives']['author_fixtures'].get(fixture_id)
    need(rule is not None and rule['kind'] == 'contact_encounter', 'CONTACT_SOURCE', 'One installed independent author contact source required')
    from service import party_control
    offsets = rule['party_offsets']
    canonical = party_control.canonical_names(offsets)
    need(len(party) == len(canonical), 'CONTACT_SOURCE', 'The actual selected party must approach this source')
    seat = party_control.canonical_map(list(party), canonical)
    return {'contract_version':'common-contact-source/1','fixture_id':fixture_id,'scope':deepcopy(scope),
        'adoption_id':pack.source_material['world_spells_passives']['adoption_id'],
        'rule':deepcopy(rule),'party_fingerprint':fingerprint(party),
        'approach':[{ 'actor_id':party[name]['entity_id'],'from_u':offsets[seat[name]],
                     'to_u':rule['approach_offsets'][seat[name]]} for name in sorted(party)],
        'stationary_actor_ids':[identity('common.author.fungus',[scope,fixture_id])],
        'recognized_by':[]}


def contact_candidates(source, actors):
    need(source['contract_version'] == 'common-contact-source/1' and source['rule']['stationary'] is True
         and source['rule']['recognition'] == 'false_appearance'
         and source['rule']['trigger'] == 'actual_approach', 'CONTACT_SOURCE', 'Actual static false-appearance approach required')
    result = []
    need(source['approach'] and all(type(row['from_u']) is type(row['to_u']) is int and row['from_u']>row['to_u']>=0
         for row in source['approach']),'CONTACT_SOURCE','An actual source approach must reach this contact')
    for aid in source.get('observer_ids',[row['actor_id'] for row in source['approach']]):
        actor = actors[aid]
        if aid in source['recognized_by']: continue
        conscious = not set(actor['body']['conditions']) & {'unconscious','incapacitated','paralyzed','stunned','petrified'} and actor['body']['hp'] > 0
        if conscious and selected(actor,'警觉'): continue
        result.append(aid)
    return sorted(result)


def record_contact(context,party,movement,pack,request_id,at_seconds):
    scene=context['world_scene'];fixture_id=scene.get('author_fixture_id')
    if fixture_id is None or scene.get('contact_source') is not None:return
    rule=pack.source_material['world_spells_passives']['author_fixtures'][fixture_id]
    approach=scene['anchors'][scene['scene_key']+'.approach']['offset_u']
    if movement['to_u']!=approach:return
    need(rule['stationary'] is True and movement['from_u']>movement['to_u']
         and len(scene['actors'])==1,'CONTACT_SOURCE','Only the actual stationary source contact can trigger here')
    stationary=next(iter(scene['actors']))
    scene['contact_source']={'contract_version':'common-contact-source/1','fixture_id':fixture_id,
        'scope':deepcopy(context['scope']),'adoption_id':pack.source_material['world_spells_passives']['adoption_id'],
        'rule':deepcopy(rule),'party_fingerprint':fingerprint(party),'owner_request_id':request_id,
        'scene_instance_id':scene['instance_id'],'at_seconds':at_seconds,
        'approach':[{'actor_id':movement['actor_id'],'from_u':movement['from_u'],'to_u':movement['to_u']}],
        'observer_ids':sorted(context['world_links']),'stationary_actor_ids':[stationary],
        'recognized_by':sorted(scene.get('recognized_by',[]))}


def initiative_spec(actor,contact):
    advantage=contact is not None and actor['source']['kind']=='creature' and actor['source']['profile']['template_key']=='stormwreck_violet_fungus'
    return {'method':'dice','notations':['1d4','1d4'] if advantage else ['1d4']}


def initiative_value(result):
    return max(sum(group['faces'])+group['modifier'] for group in result['groups']) if len(result['groups'])==2 else result['total']


def install_contact(state, root, request_id, pack):
    source = state['initial_resource_import']['report'].get('contact_source')
    if source is None: return
    from .state import emit
    from .contracts import make
    from .effects import _refresh_conditions
    candidates = contact_candidates(source,state['actors'])
    event = emit(state,root,request_id,{'type':'contact_resolved','source_ref':source['fixture_id'],
        'surprised_actor_ids':candidates,'approach':deepcopy(source['approach'])})
    for aid in candidates:
        eid = identity('common.contact.surprised',[root,aid])
        state['effects'][eid] = make('CommonRuleEffect',effect_id=eid,source_actor_id=source['stationary_actor_ids'][0],
            target_id=aid,condition='surprised',source_ref=source['fixture_id'],source_fingerprint=fingerprint(source),
            applied_event_id=event['event_id'],removed_event_id=None,status='active',remaining_turns=1,expires_elapsed_ms=60000,
            recipe_key='contact.surprised',parameters={'contact_source':deepcopy(source)},concentration_owner_id=None,dependent_on=None,
            expiry={'kind':'turn_boundary','actor_id':aid,'boundary':'end','remaining_count':1})
        _refresh_conditions(state,aid)


def contact_effect(state, event, actor_id, pack):
    from .contracts import make
    from service.combat_rules.validator import fingerprint
    source=state['initial_resource_import']['report']['contact_source']
    need(event['payload']['surprised_actor_ids']==contact_candidates(source,state['actor_origins'])
         and event['payload']['source_ref']==source['fixture_id'] and exact(event['payload']['approach'],source['approach']),
         'CONTACT_SOURCE','Saved contact result differs from actual approach, recognition and Alert source')
    return make('CommonRuleEffect',effect_id=identity('common.contact.surprised',[event['root_action_id'],actor_id]),
        source_actor_id=source['stationary_actor_ids'][0],target_id=actor_id,condition='surprised',source_ref=source['fixture_id'],
        source_fingerprint=fingerprint(source),applied_event_id=event['event_id'],removed_event_id=None,status='active',remaining_turns=1,
        expires_elapsed_ms=60000,recipe_key='contact.surprised',parameters={'contact_source':deepcopy(source)},
        concentration_owner_id=None,dependent_on=None,expiry={'kind':'turn_boundary','actor_id':actor_id,'boundary':'end','remaining_count':1})
