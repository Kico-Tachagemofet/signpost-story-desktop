"""Execution-side geometry for explicit displacement and encountered blockers.

Authority-only collision candidates are never an observer preview serializer.
K3 decides discovery, falling damage, OA, cost and whether to continue.
"""
from dataclasses import dataclass,replace
import copy
import math
from fractions import Fraction

from service.combat_rules import CONTRACT_VERSION
from service.combat_rules.validator import fingerprint,validate_document
from .geometry import rounded,xyz,xy,line_intervals,scalar_interval,intersect_intervals,plane_value,quad_segments,signed_plane_distance
from .navigation import trajectory_hits,point_legal,terrain_spans
from .paths import make_path,prefix_at,verify_path,movement_cost_spans
from .scene import SpatialError,require_issues
from .traversal import selected_policy,bind_path_id,occupied,VOLUNTARY,verify_traversal_binding


@dataclass(frozen=True)
class CollisionCandidate:
    distance_u: int
    subject_id: str
    subject_kind: str
    event_id: str
    prefix: object


def build_trajectory(compiled,actor_id,positions,*,mode,source_id,required_capabilities=()):
    """Explicit selected trajectory; never an automatic navigation fallback.

    Teleport checks endpoints and records no physical intermediate crossings.
    Jump/climb trajectory selection and payment remain K1/K3 responsibilities.
    The source and exact positions are bound into input_fingerprint.
    """
    if mode not in ('walk','jump','climb','swim','fly','forced','teleport','fall'):
        raise SpatialError('UNKNOWN_TRAJECTORY_MODE')
    if len(positions)<2:raise SpatialError('TRAJECTORY_ENDPOINTS')
    compiled.entity(actor_id)
    policy=selected_policy(compiled,actor_id)
    if policy is not None and positions[0]!=compiled.entity(actor_id)['position']:raise SpatialError('TRAVERSAL_START_BINDING')
    if mode in VOLUNTARY and occupied(compiled,positions[-1],actor_id,compiled.entity(actor_id)['footprint']):
        raise SpatialError('VOLUNTARY_ENDPOINT_OCCUPIED')
    for p in positions:compiled.position(p)
    inp={'type':'explicit_trajectory','actor_id':actor_id,'positions':copy.deepcopy(positions),
         'movement_mode':mode,'source_id':source_id,'required_capabilities':list(required_capabilities)}
    query={'identity':compiled.identity,'input':inp}
    route=[(a,b,mode,[],list(required_capabilities),None,[]) for a,b in zip(positions,positions[1:]) if a!=b]
    path=make_path(compiled,query,route)
    if mode in ('forced','teleport','fall'):
        for s in path['segments']:s['movement_cost_u']=0
        path['movement_cost_u']=0
    if mode=='fall' and path['segments']:
        s=path['segments'][-1];subject=s['end']['surface_id']
        if subject is not None:
            suffix=path['path_id'].split('.',1)[1]+'.fall'
            s['boundaries'].append({'boundary_id':'boundary.'+suffix,'event_id':'spatial.'+suffix,
                'offset_u':s['distance_u'],'type':'fall','subject_id':subject})
    path['path_fingerprint']=fingerprint({k:v for k,v in path.items() if k!='path_fingerprint'})
    return path


def first_collision(authority,path,actor_id,*,cursor=None):
    """Trace the ORIGINAL path against present authority; never replan it.

    It is valid for a formerly unknown wall to stop an observer-planned route.
    The caller can reveal only this encountered subject through K3 discovery.
    """
    return _trace_original(authority,path,actor_id,cursor=cursor)


def _trace_original(authority,path,actor_id,*,cursor=None,voluntary_policy=False):
    verify_path(path)
    if authority.identity['audience']!='authority':raise SpatialError('AUTHORITY_REQUIRED')
    for field in ('scope','rules','spatial_contract_version'):
        if path['identity'][field]!=authority.identity[field]:raise SpatialError('PATH_AUTHORITY_SCOPE')
    if cursor is not None:
        prefix_at(path,cursor['distance_travelled_u'],cursor=cursor)
    start_distance=cursor['distance_travelled_u'] if cursor else 0
    actor=authority.entity(actor_id);base=0
    for segment in path['segments']:
        length=segment['distance_u']
        if base+length<start_distance or segment['movement_mode']=='teleport':base+=length;continue
        candidates=trajectory_hits(authority,segment['start'],segment['end'],actor_id,actor['footprint'],connection=segment.get('connection_id') is not None,
                                   movement_mode=segment['movement_mode'] if voluntary_policy else None)
        lost=_support_loss(authority,segment,actor['footprint'],max(0,(start_distance-base)/length) if length else 0,
                           permitted_modes=actor['movement_modes'])
        if lost is not None:candidates.append(lost)
        for t,subject,kind in sorted(candidates,key=lambda h:(h[0],h[2],h[1])):
            at=base+rounded(t*length)
            if at+1<start_distance:continue
            at=max(start_distance,min(path['distance_u'],at))
            event='discovery.'+fingerprint({'path':path['path_fingerprint'],'subject':subject,'distance_u':at}).split(':')[1][:24]
            return CollisionCandidate(at,subject,kind,event,prefix_at(path,at,cursor=cursor))
        base+=length
    return None


def revalidate_original_path(authority,path,actor_id,*,original_policy,expected_source_fingerprint,
                              expected_policy_fingerprint,cursor=None):
    """Validate saved authorization separately from current truth and exact costs.

    The scene revision may legitimately advance. Unknown/new permissions do not
    authorize the old quote. A condition/cost change returns the first original
    prefix requiring K3 discovery or renewed choice; no replacement path exists.
    The caller must keep the complete privately saved policy and trusted pins.
    """
    import json
    verify_traversal_binding(path,original_policy,expected_source_fingerprint=expected_source_fingerprint,
                             expected_policy_fingerprint=expected_policy_fingerprint)
    if actor_id!=original_policy.actor_id:raise SpatialError('TRAVERSAL_ACTOR_BINDING')
    current=selected_policy(authority,actor_id)
    if current is None:raise SpatialError('TRAVERSAL_CURRENT_POLICY_REQUIRED')
    if authority.identity['audience']!='authority':raise SpatialError('AUTHORITY_REQUIRED')
    for field in ('scope','rules','spatial_contract_version'):
        if path['identity'][field]!=authority.identity[field]:raise SpatialError('PATH_AUTHORITY_SCOPE')
    start=cursor['distance_travelled_u'] if cursor else 0
    original_actor=json.loads(original_policy.actor_snapshot_json)
    prefix=prefix_at(path,start,cursor=cursor,start_position=original_actor['position'])
    actor=authority.entity(actor_id)
    if actor['position']!=prefix.position:raise SpatialError('PATH_CURRENT_POSITION')
    def candidate(at,kind='traversal_conditions',subject=actor_id):
        event='discovery.'+fingerprint({'path':path['path_fingerprint'],'subject':subject,'kind':kind,'distance_u':at}).split(':')[1][:24]
        return CollisionCandidate(at,subject,kind,event,prefix_at(path,at,cursor=cursor,start_position=original_actor['position']))
    if any(getattr(current,k)!=getattr(original_policy,k) for k in ('source_id','source_fingerprint','profile_id','posture_id','squeeze_extra')) or actor['footprint']!=original_actor['footprint']:
        return candidate(start)
    old={g.entity_id:g for g in original_policy.grants}
    grants=tuple(g for g in current.grants if g.entity_id in old and
                 all(getattr(g,k)==getattr(old[g.entity_id],k) for k in ('basis','condition_id','condition_fingerprint')))
    kernel=copy.copy(authority);kernel.traversal_policy=replace(current,grants=grants)
    collision=_trace_original(kernel,path,actor_id,cursor=cursor,voluntary_policy=True)
    unchanged_costs=(current.terrain_snapshot_json==original_policy.terrain_snapshot_json
        and current.geometry_policy_fingerprint==original_policy.geometry_policy_fingerprint
        and current.grants==original_policy.grants)
    if unchanged_costs:return collision
    changes=[];base=0
    for segment in path['segments']:
        length=segment['distance_u'];mode=segment['movement_mode']
        if base+length<start or not length or mode not in VOLUNTARY or mode=='jump':base+=length;continue
        if mode not in actor.get('movement_modes',[mode]):changes.append(candidate(max(start,base)));break
        old_spans=segment['cost_spans'];new_spans=movement_cost_spans(kernel,segment['start'],segment['end'],actor['footprint'],length,mode)
        cuts=sorted({s[k] for spans in (old_spans,new_spans) for s in spans for k in ('start_offset_u','end_offset_u')})
        for lo,hi in zip(cuts,cuts[1:]):
            if base+hi<start:continue
            def rate(spans):
                s=next(s for s in spans if s['start_offset_u']<=lo and s['end_offset_u']>=hi)
                return Fraction(s['cost_numerator'],s['cost_denominator'])
            if rate(old_spans)!=rate(new_spans):
                changes.append(candidate(max(start,base+lo)));break
        if changes:break
        base+=length
    return min([v for v in (collision,*changes) if v is not None],key=lambda c:(c.distance_u,c.subject_kind,c.subject_id),default=None)


def _support_loss(authority,segment,footprint,minimum_t=0,*,permitted_modes=None):
    """First loss of the original grounded footprint; never authority re-routing."""
    if segment['movement_mode'] not in ('walk','forced','swim') or segment.get('connection_id') is not None:return None
    a,b=segment['start'],segment['end'];sid=a['surface_id']
    if sid is None or sid!=b['surface_id']:return None
    surface=authority.surfaces.get(sid)
    if surface is None or segment['movement_mode'] not in surface['traversal_modes'] and segment['movement_mode']!='forced':return (minimum_t,sid,'support_loss')
    # Erode the *current* footprint support, including holes and a retracted bridge.
    # This is execution-side only; observer navigation still uses its old snapshot.
    support=authority.support(sid,set(permitted_modes or surface['traversal_modes']))[0]
    supported=support.buffer(-max(0,footprint['radius_u']-1),quad_segs=quad_segments(footprint['radius_u']))
    intervals=line_intervals(xy(a),xy(b),supported)
    plane=surface['height_plane']
    d0=signed_plane_distance(plane,a);d1=signed_plane_distance(plane,b)
    zi=scalar_interval(d0,d1,-1,1,tolerance=0)
    if zi is None:return (minimum_t,sid,'support_loss')
    intervals=[v for interval in intervals if (v:=intersect_intervals(interval,zi)) is not None]
    interval=next((i for i in intervals if i[0]-1e-10<=minimum_t<=i[1]+1e-10),None)
    if interval is None:return (minimum_t,sid,'support_loss')
    if interval[1]<1-1e-10:return (interval[1],sid,'support_loss')
    return None


def plan_selected_jump(compiled,intent,definition,movement_profile,*,apex_rise_u=None,
                       installed_content=None):
    """Select an arbitrary legal landing, with a profile-bounded parabolic arc.

    This is an explicitly selected Jump action, NOT normal navigation choosing a
    free jump. K1 quotes its fixed 10ft movement + bonus at cost_commit; K3 commits
    and retains those costs even if the path later stops. Every jump segment's
    movement_cost_u is zero, preventing distance/terrain double charging.
    """
    require_issues(validate_document(intent,installed_content=installed_content))
    require_issues(validate_document(definition,installed_content=installed_content))
    if not {'jump','movement.jump'} & set(definition['tags']):raise SpatialError('JUMP_DEFINITION_REQUIRED')
    if (intent['definition_id']!=definition['definition_id'] or intent['definition_version']!=definition['definition_version']
        or intent['rules']!=definition['rules'] or intent['rules']!=compiled.identity['rules']
        or intent['scope']!=compiled.identity['scope'] or intent['scene_revision']!=compiled.identity['scene_revision']):
        raise SpatialError('JUMP_INTENT_BINDING')
    actor=compiled.entity(intent['actor_id']);start=copy.deepcopy(actor['position'])
    target=intent['target']
    if target['type']=='path' and not target['waypoints']:end=copy.deepcopy(target['destination'])
    else:raise SpatialError('JUMP_LANDING_REQUIRED')
    # Reuse the approved profile schema via its actual containing DTO, no shadow.
    profile_query={'kind':'SceneQuery','contract_version':CONTRACT_VERSION,'query_id':'internal.jump.profile',
        'identity':compiled.identity,'input':{'type':'navigation','actor_id':intent['actor_id'],'start':start,'destination':end,
        'waypoints':[],'allowed_movement_modes':['jump'],'allow_extra_action_costs':False,'movement_profile':movement_profile}}
    require_issues(validate_document(profile_query,installed_content=installed_content))
    if 'move.jump' not in movement_profile['capability_ids']:raise SpatialError('CAPABILITY_REQUIRED')
    if not point_legal(compiled,end,actor['entity_id'],actor['footprint']):raise SpatialError('JUMP_LANDING_BLOCKED')
    if math.dist(xyz(start),xyz(end))>movement_profile['maximum_jump_distance_u']+1:
        raise SpatialError('JUMP_DISTANCE_LIMIT')
    maxrise=movement_profile['maximum_jump_rise_u'];dz=end['z_u']-start['z_u']
    if dz>maxrise+1:raise SpatialError('JUMP_RISE_LIMIT')
    if start==end:raise SpatialError('JUMP_ZERO_DISPLACEMENT')
    # Trusted ability profile limits the apex. Explicit values cannot exceed it.
    if apex_rise_u is not None and (type(apex_rise_u) is not int or not max(0,dz)<=apex_rise_u<=maxrise):
        raise SpatialError('JUMP_APEX_LIMIT')
    candidates=[apex_rise_u] if apex_rise_u is not None else sorted({maxrise,max(0,dz),
        *(o['z_max_u']-start['z_u']+2 for o in compiled.obstacles.values()
          if max(0,dz)<=o['z_max_u']-start['z_u']+2<=maxrise)},reverse=True)
    for rise in candidates:
        apex=start['z_u']+rise
        if not -1000000000<=apex<=1000000000:raise SpatialError('COORDINATE_RANGE')
        u=math.sqrt(max(0,apex-start['z_u']));v=math.sqrt(max(0,apex-end['z_u']))
        curvature=(u+v)**2;peak_t=u/(u+v) if u+v else .5
        # Chord error <= .1u + <=.866u endpoint quantization => <1u total.
        count=max(1,math.ceil(math.sqrt(curvature/.4)))
        if count>4096:raise SpatialError('CURVE_COMPLEXITY_LIMIT')
        points=[start]
        for i in range(1,count):
            t=i/count;p={key:rounded(start[key]+(end[key]-start[key])*t) for key in ('x_u','y_u')}
            p.update(z_u=rounded(apex-curvature*(t-peak_t)**2),surface_id=None,layer_id=start['layer_id']);points.append(p)
        points.append(end)
        if any(trajectory_hits(compiled,a,b,actor['entity_id'],actor['footprint'],movement_mode='jump') for a,b in zip(points,points[1:])):
            continue
        query={'identity':compiled.identity,'input':{'actor_id':actor['entity_id'],
            'intent_fingerprint':fingerprint(intent),'apex_rise_u':rise}}
        route=[(a,b,'jump',[],['move.jump'],None,[]) for a,b in zip(points,points[1:]) if a!=b]
        path=make_path(compiled,query,route)
        # Outside SceneQueryResult: the whole selected ActionIntent is the source
        # identity. K1's quote/ActionPreview and K3's Receipt bind this exact path.
        path['input_fingerprint']=fingerprint(intent)
        path['path_id']=bind_path_id('jump.'+fingerprint({'intent':intent,'apex_rise_u':rise,'spatial_policy':compiled.policy_fingerprint}).split(':')[1][:24],selected_policy(compiled,actor['entity_id']))
        if start['z_u']-end['z_u']>movement_profile['maximum_safe_fall_u'] and path['segments'] and end['surface_id'] is not None:
            last=path['segments'][-1];suffix=path['path_id'].split('.',1)[1]+'.fall'
            last['boundaries'].append({'boundary_id':'boundary.'+suffix,'event_id':'spatial.'+suffix,
                'offset_u':last['distance_u'],'type':'fall','subject_id':end['surface_id']})
        path['path_fingerprint']=fingerprint({k:v for k,v in path.items() if k!='path_fingerprint'})
        return path
    raise SpatialError('JUMP_TRAJECTORY_BLOCKED')
