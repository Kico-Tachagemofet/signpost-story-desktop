"""Five independent spatial queries over one pinned, selected-world kernel."""
from dataclasses import dataclass,replace
import copy
import math

from shapely.geometry import Point
from shapely.ops import nearest_points

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.validator import (validate_document,validate_bundle,fingerprint,query_identity)
from . import APPROVED_BASELINE
from .geometry import (xy,xyz,distance_3d,cylinder_distance,rounded,area_shape,disk)
from .scene import compile_scene,require_issues,SpatialError
from .navigation import navigate,free_space,point_legal,polygon_parts,entity_overlap_intervals
from .paths import make_path,prefix_at
from .solid_coverage import any_reachable_volume
from .policies import PenetrationPolicy
from .traversal import occupied


@dataclass(frozen=True)
class SpatialAnswer:
    document: dict
    reasons: tuple
    alternative_positions: tuple=()


def _alternatives(compiled,request,path=None):
    """Known-world legal suggestions; never silently replace the selected intent."""
    if path is not None:
        budget=request['movement_profile']['remaining_movement_u'];lo,hi=0,path['distance_u']
        while lo<hi:
            mid=(lo+hi+1)//2
            if prefix_at(path,mid,start_position=request['start']).cursor['movement_spent_u']<=budget:lo=mid
            else:hi=mid-1
        actor=compiled.entity(request['actor_id']);blocked=[];base=0
        for segment in path['segments']:
            for eid,target in compiled.entities.items():
                if eid==actor['entity_id']:continue
                blocked.extend((base+a*segment['distance_u'],base+b*segment['distance_u']) for a,b in
                    entity_overlap_intervals(segment['start'],segment['end'],actor['footprint'],target))
            base+=segment['distance_u']
        # Budget exhaustion is not permission to willingly end inside a friend.
        # Walk back through exact original overlap intervals, never replan.
        for _ in range(len(blocked)+1):
            position=prefix_at(path,lo,start_position=request['start']).position
            if not occupied(compiled,position,actor['entity_id'],actor['footprint']):return (position,)
            entries=[a for a,b in blocked if a-1<=lo<=b+1]
            if not entries:return ()
            earlier=max(0,min(lo-1,math.floor(min(entries))))
            if earlier==lo:return ()
            lo=earlier
        return ()
    actor=compiled.entity(request['actor_id']);start=request['start'];sid=start['surface_id']
    if sid is None:return () if occupied(compiled,start,actor['entity_id'],actor['footprint']) else (copy.deepcopy(start),)
    permitted={m for m in request['allowed_movement_modes'] if 'move.'+m in request['movement_profile']['capability_ids']}
    free,_,_,_=free_space(compiled,sid,actor['entity_id'],actor['footprint'],permitted)
    component=next((p for p in polygon_parts(free) if p.buffer(1).covers(Point(xy(start)))),None)
    if component is None:return ()
    target=nearest_points(component,Point(xy(request['destination'])))[0]
    surface=compiled.surfaces[sid]
    from .geometry import height
    for pad in (0,1,2,4):
        delta=math.dist((target.x,target.y),xy(start));t=min(1,pad/delta) if delta else 0
        x=rounded(target.x+(start['x_u']-target.x)*t);y=rounded(target.y+(start['y_u']-target.y)*t)
        candidate={'x_u':x,'y_u':y,'z_u':height(surface['height_plane'],x,y),'surface_id':sid,'layer_id':surface['layer_id']}
        if point_legal(compiled,candidate,actor['entity_id'],actor['footprint'],permitted):return (candidate,)
    return (copy.deepcopy(start),) if point_legal(compiled,start,actor['entity_id'],actor['footprint'],permitted) else ()


def center(entity,eye=False):
    p=entity['position'];f=entity['footprint']
    return p['x_u'],p['y_u'],p['z_u']+rounded(f['height_u']*(.9 if eye else .5))


def range_result(compiled,request):
    actor=compiled.entity(request['actor_id']);target=compiled.entity(request['target_id'])
    measurement=request['measurement'];a,b=actor['position'],target['position']
    if measurement=='footprint_edge_3d':distance=cylinder_distance(actor,target)
    elif measurement=='origin_aim_3d':distance=rounded(math.dist(center(actor),center(target)))
    else:distance=rounded(max(0,math.dist(xy(a),xy(b))-actor['footprint']['radius_u']-target['footprint']['radius_u']))
    within=distance<=request['maximum_u']+1
    if request['maximum_height_delta_u'] is not None:
        within=within and abs(a['z_u']-b['z_u'])<=request['maximum_height_delta_u']+1
    return {'type':'range','distance_u':distance,'within_range':within}


def illumination(compiled,point,policy=None,*,layer_id=None):
    if policy is None:return 'unknown'
    ambient=compiled.world['ambient_light'];rank={'unknown':-1,'dark':0,'dim':1,'bright':2}
    best=ambient
    matches=[];pt=Point(point[:2])
    # Presence in the selected world's Region list is the active-state authority.
    # A known/remembered ID never dereferences an unobserved current region.
    for order,rule in enumerate(policy.regional_ambient):
        for rid,region in compiled.regions.items():
            if region['effect_instance_id']!=rule.effect_instance_id:continue
            shape,z,layer=compiled.area_shapes[rid]
            # Ambient is an authored finite volume. Airborne layer labels do
            # not move a point out of the actual selected-world xy/z field.
            if point[2]<z[0]-1 or point[2]>z[1]+1:continue
            if shape.distance(pt)>1:continue
            matches.append((rule.priority,-order,rule.lighting))
            break
    if matches:best=max(matches,key=lambda row:row[:2])[2]
    for light in compiled.world['lights']:
        if not light['active']:continue
        p=xyz(light['position']);d=math.dist(p,point)
        value='bright' if d<=light['bright_radius_u']+1 else 'dim' if d<=light['dim_radius_u']+1 else None
        if value and rank[value]>rank[best] and not compiled.ray_hits(p,point,'vision'):
            best=value
    return best


def visibility_result(compiled,request):
    actor=compiled.entity(request['actor_id']);target=compiled.entity(request['target_id'])
    context=request['perception_context']
    policy=compiled.policies.sight(context) if context is not None else None
    light=illumination(compiled,center(target),policy,layer_id=target['position']['layer_id'])
    unknown={'type':'visibility','visibility':'unknown','lighting':light}
    if policy is None:return unknown
    if compiled.visibility.get(request['target_id'])=='remembered':return unknown
    if request['target_id'] not in context['detected_entity_ids']:
        return {'type':'visibility','visibility':'not_visible','lighting':light}
    distance=math.dist(center(actor,eye=True),center(target))
    if distance<=context['blindsight_range_u']+1:
        visible=not compiled.ray_hits(center(actor),center(target),'effect')
    elif light=='unknown':return unknown
    else:
        limit=context['darkvision_range_u'] if light=='dark' else context['sight_range_u']
        visible=False
        if distance<=limit+1:
            visible=not compiled.ray_hits(center(actor,eye=True),center(target),'vision',partial_blocks=policy.partial_blocks)
            if not visible:
                p=target['position'];f=target['footprint']
                visible=any_reachable_volume(compiled,disk(xy(p),f['radius_u']),(p['z_u'],p['z_u']+f['height_u']),
                    target,center(actor,eye=True),PenetrationPolicy('internal.sight'),False,
                    channel='vision',partial_blocks=policy.partial_blocks)
    return {'type':'visibility','visibility':'visible' if visible else 'not_visible','lighting':light}


def effect_result(compiled,request):
    actor=compiled.entity(request['actor_id']);compiled.position(request['target'])
    policy=compiled.policies.penetration(request['penetration_rule_id'])
    return {'type':'line_of_effect','clear':not compiled.ray_hits(center(actor),xyz(request['target']),'effect',policy)}


def _area_overlap(area,shape,z,entity):
    p=entity['position'];f=entity['footprint']
    if p['z_u']>z[1]+1 or p['z_u']+f['height_u']<z[0]-1:return None
    # Analytic circle predicate includes exact external tangency.
    if area['shape']=='circle' and math.dist(xy(p),xy(area['center']))>area['radius_u']+f['radius_u']+1:
        return None
    overlap=shape.intersection(disk(xy(p),f['radius_u']))
    if overlap.is_empty:
        # <=1u independent comparison tolerance; never a large repair/snap.
        if shape.distance(Point(xy(p)))>f['radius_u']+1:return None
        overlap=nearest_points(shape,Point(xy(p)))[0]
    return overlap


def coverage_result(compiled,request):
    area=request['area'];shape,z,layer=area_shape(area);prop=request['propagation']
    compiled.position(prop['origin']);policy=compiled.policies.penetration(prop['penetration_rule_id'])
    policy=replace(policy,cross_floors=prop['floor_policy']=='cross_floor')
    origin=xyz(prop['origin']);covered=[]
    for eid in sorted(request['candidate_entity_ids']):
        entity=compiled.entity(eid);p=entity['position'];f=entity['footprint']
        overlap=_area_overlap(area,shape,z,entity)
        if overlap is None:continue
        # Floor policy applies even when this effect does not need an obstacle LoE.
        cross_floor=prop['floor_policy']=='cross_floor'
        if not prop['requires_line_of_effect']:
            if cross_floor or any_reachable_volume(compiled,shape,z,entity,origin,policy,False,floors_only=True):covered.append(eid)
            continue
        # Closed cylinder overlap plus deterministic LoE witnesses in that overlap.
        # The nearest-overlap witness makes an exposed rim count even when center
        # aim is outside the shape; all witnesses use the SAME explicit 3D blocker kernel.
        nearest=nearest_points(Point(origin[:2]),overlap)[1]
        representative=overlap.representative_point()
        witnesses=[nearest,representative,overlap.centroid]
        centerpoint=Point(xy(p))
        if overlap.covers(centerpoint):witnesses.append(centerpoint)
        for geom in ([overlap] if overlap.geom_type=='Polygon' else getattr(overlap,'geoms',())):
            if geom.geom_type=='Polygon':
                coords=list(geom.exterior.coords)
                for direction in ((1,0),(-1,0),(0,1),(0,-1)):
                    c=max(coords,key=lambda c:c[0]*direction[0]+c[1]*direction[1]);witnesses.append(Point(c))
        targetz=max(z[0],min(z[1],p['z_u']+f['height_u']/2))
        if any(not compiled.ray_hits(origin,(w.x,w.y,targetz),'effect',policy,cross_floors=cross_floor) for w in witnesses) or any_reachable_volume(compiled,shape,z,entity,origin,policy,cross_floor):
            covered.append(eid)
    return {'type':'coverage','covered_entity_ids':covered}


def query_with_diagnostics(scene,request,*,installed_content=None,allow_demo=False,
                           policies=None,traversal_policy=None,use_cache=True,threats=(),approved_baseline=APPROVED_BASELINE):
    """Consume shared DTOs; diagnostics are already safe for the selected observer.

    K3 turns reasons into ActionPreview alongside K1 costs and timing. This module
    does not invent a rules budget or claim a spatial route makes an action legal.
    """
    require_issues(validate_document(request,installed_content=installed_content))
    identity=request['identity'];observer=identity['observer']
    observer_id=observer['observer_id'] if observer else None
    compiled=compile_scene(scene,observer_id,installed_content=installed_content,allow_demo=allow_demo,
                           policies=policies,traversal_policy=traversal_policy,use_cache=use_cache,approved_baseline=approved_baseline)
    if identity!=compiled.identity:raise SpatialError('STALE_QUERY_IDENTITY')
    # Full shared semantic context first, not schema-only validation.
    require_issues(validate_bundle([scene,request],installed_content=installed_content))
    inp=request['input'];kind=inp['type'];reasons=[];alternatives=()
    if kind=='navigation':
        raw,diagnostic=navigate(compiled,inp)
        path=make_path(compiled,request,raw,threats=threats) if raw is not None else None
        if path is not None and path['movement_cost_u']>inp['movement_profile']['remaining_movement_u']:
            alternatives=_alternatives(compiled,inp,path)
            path=None;diagnostic={'code':'INSUFFICIENT_RESOURCE','required_action_ids':[]}
        if diagnostic:
            messages={'KNOWN_BLOCKED':'No legal route exists in the selected known geometry.',
                      'NEEDS_CHOICE':'Select the required movement action for this connection.',
                      'CAPABILITY_REQUIRED':'The supplied movement profile has no allowed movement capability.',
                      'INSUFFICIENT_RESOURCE':'The complete route exceeds the supplied movement budget.'}
            reasons=[{'code':diagnostic['code'],'message':messages[diagnostic['code']],'subject_id':None}]
            if not alternatives:alternatives=_alternatives(compiled,inp)
        result={'type':'navigation','status':'route' if path is not None else
                'needs_choice' if diagnostic and diagnostic['code'] in ('NEEDS_CHOICE','CAPABILITY_REQUIRED','INSUFFICIENT_RESOURCE') else 'known_blocked',
                'path':path,'required_action_ids':diagnostic['required_action_ids'] if diagnostic else []}
    elif kind=='range':result=range_result(compiled,inp)
    elif kind=='visibility':result=visibility_result(compiled,inp)
    elif kind=='line_of_effect':result=effect_result(compiled,inp)
    elif kind=='coverage':result=coverage_result(compiled,inp)
    else:raise SpatialError('UNSUPPORTED_SPATIAL_QUERY')
    output={'kind':'SceneQueryResult','contract_version':CONTRACT_VERSION,'query_id':request['query_id'],
            'identity':copy.deepcopy(identity),'input_fingerprint':fingerprint(inp),'result':result}
    require_issues(validate_document(output,installed_content=installed_content))
    require_issues(validate_bundle([scene,request,output],installed_content=installed_content))
    return SpatialAnswer(output,tuple(reasons),alternatives)


def query(scene,request,**kwargs):
    return query_with_diagnostics(scene,request,**kwargs).document

