"""Actual finite support prefixes, region entry and their single world time."""
from copy import deepcopy
from .contracts import need


def _intervals(context,region,actor_id):
    from .areas import dimensions
    from .support_geometry import point
    proof=region['area_proof'];route=context['spatial']['authority']['route'];segments=route.get('source_geometry',[])
    ox,oz,_=point(proof['origin']['offset_u'],segments);shape=dimensions(proof['area_kind']);half=shape.get('radius_u',shape.get('edge_u',0)//2)
    body=context['actors'][actor_id]['body']['physical_template'];radius=body['radius_u'];height=body['height_u']
    if not segments:return [(proof['origin']['offset_u']-half-radius,proof['origin']['offset_u']+half+radius)]
    result=[]
    for row in segments:
        if row['axis']=='horizontal':
            if row['z_u']>oz+shape.get('height_u',shape.get('edge_u',0)) or row['z_u']+height<oz:continue
            shift=row['x_u']-row['start_u'];low=ox-half-radius-shift;high=ox+half+radius-shift
        else:
            if abs(row['x_u']-ox)>half+radius:continue
            shift=row['z_u']-row['start_u'];low=oz-height-shift;high=oz+shape.get('height_u',shape.get('edge_u',0))-shift
        low=max(low,row['minimum_u']);high=min(high,row['maximum_u'])
        if low<=high:result.append((low,high))
    return result


def preflight(context,plan,pack):
    from .support_geometry import center_distance
    aid=plan['actor_id'];start=plan['from_u'];end=plan['to_u'];route=context['spatial']['authority']['route'];geometry=route.get('source_geometry',[])
    for other,pid in context['world_scene'].get('actor_pending',{}).items():
        actor=context['actors'][other]
        if actor['body']['death']['dead'] or actor['body']['hp']==0:continue
        reaches=[w['reach_u'] for w in actor['body']['equipment'] if w['equipped'] and not w.get('ranged')]
        reach=max(reaches,default=0)+actor['body']['physical_template']['radius_u']+context['actors'][aid]['body']['physical_template']['radius_u']
        nearest=min((center_distance(offset,route['offsets_u'][other],geometry) for offset in (start,end)),default=10**12)
        need(nearest>reach and not min(start,end)<route['offsets_u'][other]<max(start,end),
             'WORLD_ENCOUNTER_REQUIRED','Enter the actual initiative encounter before crossing a current hostile reach')
    return guard_climb_hazard(context,plan)


def guard_climb_hazard(context,plan):
    aid=plan['actor_id'];start=plan['from_u'];end=plan['to_u']
    geometry=context['spatial']['authority']['route'].get('source_geometry',[])
    climbing=any(row['axis']=='vertical' and max(min(start,end),row['minimum_u'])<min(max(start,end),row['maximum_u']) for row in geometry)
    if climbing:
        for region in context['effect_regions'].values():
            if context['effects'][region['effect_instance_id']]['status']!='active':continue
            need(not any(max(min(start,end),low)<=min(max(start,end),high) for low,high in _intervals(context,region,aid)),
                 'CLIMB_HAZARD_UNSUPPORTED','This climb intersects a harmful region whose high fall continuation is not installed')
    return plan


def execute(context,party,selected,pack,provider,request_id,started):
    from . import world_spell_effects as we
    from .support_geometry import cost
    from .space.routes import _refresh
    from .world_passives import record_contact
    aid=selected['actor_id'];plan=selected['source'];start=plan['from_u'];end=plan['to_u'];direction=1 if end>start else -1
    duration=selected['duration_seconds'];total=abs(end-start);speed=context['actors'][aid]['projection']['movement_speed_u']
    meta=context['spatial']['source']['declaration']['setup']['world_scene'];scene=context['world_scene'];stops=[]
    for rid,region in context['effect_regions'].items():
        if context['effects'][region['effect_instance_id']]['status']!='active':continue
        for low,high in _intervals(context,region,aid):
            if low<=start<=high:continue
            entry=low if direction>0 else high;distance=(entry-start)*direction
            if 0<distance<=total:stops.append((distance,rid))
    stops.append((total,None));limit=0
    def position_at(seconds):
        budget=max(0,seconds-started)*speed//6;low=0;high=limit
        while low<high:
            mid=(low+high+1)//2
            if cost(start,start+direction*mid,meta,context['actors'][aid],pack)<=budget:low=mid
            else:high=mid-1
        _position(start+direction*low)
    def _position(offset):
        spatial=context['spatial'];spatial['authority']['route']['offsets_u'][aid]=offset
        spatial['authority']['revision']+=1
        for observer in spatial['authority']['observers'].values():observer['revision']+=1
        _refresh(spatial['authority']);spatial['revision']=spatial['authority']['revision'];scene['offsets_u'][aid]=offset
    for distance,rid in sorted(set(stops),key=lambda row:(row[0],row[1] or '')):
        limit=distance;endpoint=start+direction*distance
        seconds=(cost(start,endpoint,meta,context['actors'][aid],pack)*6+speed-1)//speed
        we.tick_context(context,started+seconds,pack,provider,advance_position=position_at,stop_actor_id=aid)
        if '_world_interrupted_at' in context:break
        _position(endpoint)
        if rid is not None:
            we.region_damage(context,rid,aid,'world_entry.'+str(distance),pack,provider)
            from .effects import incapacitated
            if incapacitated(context['actors'][aid]):context['_world_interrupted_at']=started+seconds;break
    actual=context['_world_epoch_seconds'];offset=context['spatial']['authority']['route']['offsets_u'][aid]
    interrupted=offset!=end
    actual_plan={**deepcopy(plan),'to_u':offset,'distance_u':abs(offset-start),
        'movement_cost_u':cost(start,offset,meta,context['actors'][aid],pack),'duration_seconds':actual-started}
    if not interrupted:record_contact(context,party,actual_plan,pack,request_id,actual)
    selected['duration_seconds']=actual-started
    return {'kind':'relocate',**actual_plan,'completed':not interrupted,'interrupted':interrupted}
