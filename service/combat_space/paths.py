"""Immutable paths, ordered spatial candidates and non-replaying prefix cursors.

These functions never commit costs, OA, damage or discovery. K3 owns transaction
and processed-event persistence. Returned cursor is the shared PathCursor DTO.
"""
from dataclasses import dataclass
import copy
from fractions import Fraction
import math

from service.combat_rules.validator import fingerprint
from service.combat_rules.path_costs import segment_prefix_cost,path_prefix_cost,path_cost_errors,PathCostError
from .geometry import xy,xyz,rounded,interpolate,distance_3d,cylinder_distance
from .navigation import region_intervals,terrain_spans
from .scene import SpatialError
from .traversal import selected_policy,bind_path_id,VOLUNTARY


@dataclass(frozen=True)
class Threat:
    entity_id: str
    reach_u: int


@dataclass(frozen=True)
class Prefix:
    position: dict
    cursor: dict | None
    completed_segments: tuple
    partial_segment: dict | None
    unexecuted_segments: tuple
    newly_reached_boundaries: tuple


def _path_key(query,scene):
    return fingerprint({'identity':query['identity'],'input':query['input'],'spatial_policy':scene.policy_fingerprint}).split(':')[1][:24]


def _segment_base(a,b,mode,actions,caps,cid,auths,distance,cost,key,index):
    return {'segment_id':f'seg.{key}.{index}','start':copy.deepcopy(a),'end':copy.deepcopy(b),
            'distance_u':distance,'movement_cost_u':cost,'movement_mode':mode,
            'required_capabilities':list(caps),'required_action_ids':list(actions),
            'connection_id':cid,'movement_authorization_ids':list(auths),'boundaries':[],
            'cost_spans':[] if not distance else [{'start_offset_u':0,'end_offset_u':distance,
                'cost_numerator':cost,'cost_denominator':distance}]}


def movement_cost_spans(scene,a,b,footprint,distance,mode):
    """One geometry edge/authorization, with exact1.2 rate intervals inside it."""
    if not distance:return []
    raw=[(0.,1.,Fraction(0))] if mode in ('jump','forced','teleport','fall') else terrain_spans(scene,a,b,footprint,movement_mode=mode)
    spans=[];offset=0
    for lo,hi,ratio in raw:
        end=min(distance,max(offset,rounded(hi*distance)))
        if end==offset:continue
        if spans and spans[-1]['cost_numerator']==ratio.numerator and spans[-1]['cost_denominator']==ratio.denominator:
            spans[-1]['end_offset_u']=end
        else:spans.append({'start_offset_u':offset,'end_offset_u':end,'cost_numerator':ratio.numerator,'cost_denominator':ratio.denominator})
        offset=end
    if offset!=distance:raise SpatialError('PATH_COST_COVERAGE')
    return spans


def make_path(scene,query,raw_route,*,threats=()):
    """Keep geometry edges intact; exact spans bind every reached-prefix cost."""
    fp=scene.entity(query['input']['actor_id'])['footprint'];key=_path_key(query,scene);segments=[]
    policy=selected_policy(scene,query['input']['actor_id'])
    policy=policy if all(row[2] in VOLUNTARY for row in raw_route) else None
    for a,b,mode,actions,caps,cid,auths in raw_route:
        if xyz(a)==xyz(b):
            if a['surface_id']==b['surface_id'] and a['layer_id']==b['layer_id']:continue
            segments.append(_segment_base(a,b,mode,actions,caps,cid,auths,0,0,key,len(segments)))
            continue
        distance=distance_3d(a,b)
        if not distance:continue
        segment=_segment_base(a,b,mode,actions,caps,cid,auths,distance,0,key,len(segments))
        segment['cost_spans']=movement_cost_spans(scene,a,b,fp,distance,mode)
        segment['movement_cost_u']=segment_prefix_cost(segment,distance)
        segments.append(segment)
    path={'path_id':bind_path_id('path.'+key,policy),'input_fingerprint':fingerprint(query['input']),
          'identity':copy.deepcopy(query['identity']),'segments':segments,
          'distance_u':sum(s['distance_u'] for s in segments),
          'movement_cost_u':sum(s['movement_cost_u'] for s in segments)}
    _attach_boundaries(scene,path,fp,threats)
    path['path_fingerprint']=fingerprint(path)
    return path


def _union(intervals):
    merged=[]
    for lo,hi in sorted(intervals):
        if hi-lo<1e-8:continue # tangent / along-boundary contact is not a traversal
        if merged and lo<=merged[-1][1]+1:
            merged[-1]=(merged[-1][0],max(merged[-1][1],hi))
        else:merged.append((lo,hi))
    return merged


def _threat_intervals(segment,actor_fp,target,reach):
    a,b=segment['start'],segment['end']
    def f(t):
        mover={'position':interpolate(a,b,t),'footprint':actor_fp}
        return cylinder_distance(mover,target)-reach
    # Distance to a convex stationary cylinder is convex along a segment. Golden
    # section locates its minimum, then monotone bisection locates both boundaries.
    lo,hi=0.,1.
    for _ in range(54):
        p=lo+(hi-lo)/3;q=hi-(hi-lo)/3
        if f(p)<=f(q):hi=q
        else:lo=p
    mid=(lo+hi)/2
    if f(mid)>1:return []
    if f(0)<=1:left=0.
    else:
        lo,hi=0.,mid
        for _ in range(54):
            t=(lo+hi)/2
            if f(t)<=0:hi=t
            else:lo=t
        left=hi
    if f(1)<=1:right=1.
    else:
        lo,hi=mid,1.
        for _ in range(54):
            t=(lo+hi)/2
            if f(t)<=0:lo=t
            else:hi=t
        right=lo
    return [(left,right)]


def _attach_boundaries(scene,path,fp,threats):
    segments=path['segments'];total=path['distance_u'];events=[]
    if not segments:return
    zero_events=[]
    for rid,region in sorted(scene.regions.items()):
        intervals=[];base=0
        for segment in segments:
            length=segment['distance_u']
            if segment['movement_mode']=='teleport':
                start_in=bool(region_intervals(scene,region,segment['start'],segment['start'],fp['radius_u'],fp['height_u']))
                end_in=bool(region_intervals(scene,region,segment['end'],segment['end'],fp['radius_u'],fp['height_u']))
                if start_in and not end_in:events.append((base,'exit',rid))
                if end_in and not start_in:events.append((base+length,'enter',rid))
                base+=length;continue
            intervals.extend((base+lo*length,base+hi*length) for lo,hi in
                             region_intervals(scene,region,segment['start'],segment['end'],fp['radius_u'],fp['height_u'],traversal_only=True))
            base+=length
        for i,segment in enumerate(segments):
            if segment['distance_u']!=0:continue
            a,b=segment['start'],segment['end']
            in_a=bool(region_intervals(scene,region,a,a,fp['radius_u'],fp['height_u']))
            in_b=bool(region_intervals(scene,region,b,b,fp['radius_u'],fp['height_u']))
            if in_a!=in_b:zero_events.append((i,'enter' if in_b else 'exit',rid))
        merged=_union(intervals)
        start_in=bool(region_intervals(scene,region,segments[0]['start'],segments[0]['start'],fp['radius_u'],fp['height_u']))
        end_in=bool(region_intervals(scene,region,segments[-1]['end'],segments[-1]['end'],fp['radius_u'],fp['height_u']))
        contact_throughout=not merged and start_in and end_in
        if total and segments[0]['distance_u'] and segments[0]['movement_mode']!='teleport':
            start=segments[0]['start']
            starts_in=bool(region_intervals(scene,region,start,start,fp['radius_u'],fp['height_u']))
            if starts_in and not contact_throughout and not any(lo<=1 for lo,_ in merged):events.append((0,'exit',rid))
        if total and segments[-1]['distance_u'] and segments[-1]['movement_mode']!='teleport':
            end=segments[-1]['end']
            ends_in=bool(region_intervals(scene,region,end,end,fp['radius_u'],fp['height_u']))
            if ends_in and not contact_throughout and not any(hi>=total-1 for _,hi in merged):events.append((total,'enter',rid))
        for lo,hi in merged:
            if lo>1:events.append((rounded(lo),'enter',rid))
            if hi<total-1:events.append((rounded(hi),'exit',rid))
    for threat in sorted(threats,key=lambda t:t.entity_id):
        target=scene.entity(threat.entity_id)
        if threat.reach_u<0:raise SpatialError('INVALID_REACH')
        intervals=[];base=0
        for segment in segments:
            length=segment['distance_u']
            if segment['movement_mode']!='teleport':
                intervals.extend((base+lo*length,base+hi*length) for lo,hi in
                                 _threat_intervals(segment,fp,target,threat.reach_u))
            base+=length
        for _,hi in _union(intervals):
            if hi<total-1:events.append((rounded(hi),'opportunity',threat.entity_id))
    # Stable order at a shared coordinate is exit, opportunity, enter, fall,
    # discovery; within each class lexical subject ID. K3 may pause before any.
    priority={'exit':0,'opportunity':1,'enter':2,'fall':3,'discovery':4}
    zero_positions={};base=0
    for i,s in enumerate(segments):zero_positions[i]=base;base+=s['distance_u']
    seam_events={(zero_positions[i],kind,subject) for i,kind,subject in zero_events}
    events=[event for event in events if event not in seam_events]
    events=sorted(set(events),key=lambda e:(e[0],priority[e[1]],e[2]))
    key=path['path_id'].split('.',1)[1]
    for order,(at,kind,subject) in enumerate(events):
        base=0
        for i,s in enumerate(segments):
            if at<=base+s['distance_u'] or i==len(segments)-1:
                suffix=f'{key}.{order}'
                s['boundaries'].append({'boundary_id':'boundary.'+suffix,'event_id':'spatial.'+suffix,
                    'offset_u':min(s['distance_u'],max(0,at-base)),'type':kind,'subject_id':subject})
                break
            base+=s['distance_u']
    for order,(i,kind,subject) in enumerate(sorted(set(zero_events),key=lambda e:(e[0],priority[e[1]],e[2]))):
        suffix=f'{key}.seam.{order}'
        segments[i]['boundaries'].append({'boundary_id':'boundary.'+suffix,'event_id':'spatial.'+suffix,
            'offset_u':0,'type':kind,'subject_id':subject})
    for segment in segments:
        segment['boundaries'].sort(key=lambda b:(b['offset_u'],priority[b['type']],b['subject_id'],b['event_id']))


def verify_path(path):
    expected=fingerprint({k:v for k,v in path.items() if k!='path_fingerprint'})
    if path.get('path_fingerprint')!=expected:raise SpatialError('PATH_FINGERPRINT')
    segs=path['segments']
    if sum(s['distance_u'] for s in segs)!=path['distance_u'] or sum(s['movement_cost_u'] for s in segs)!=path['movement_cost_u']:
        raise SpatialError('PATH_TOTAL')
    if any(a['end']!=b['start'] for a,b in zip(segs,segs[1:])):raise SpatialError('PATH_SEGMENT_CHAIN')
    if any(s['distance_u']<0 or s['movement_cost_u']<0 for s in segs):raise SpatialError('NEGATIVE_PATH')
    errors=path_cost_errors(path)
    if errors:raise SpatialError(errors[0][0])


def _position_at(segment,offset):
    if offset==0:return copy.deepcopy(segment['start'])
    if offset==segment['distance_u']:return copy.deepcopy(segment['end'])
    return interpolate(segment['start'],segment['end'],offset/segment['distance_u'])


def _boundary_positions(path):
    base=0
    for i,s in enumerate(path['segments']):
        for boundary in s['boundaries']:
            yield base+boundary['offset_u'],i,boundary
        base+=s['distance_u']


def prefix_at(path,distance_u,*,cursor=None,consume_stop_boundaries=False,start_position=None,
              identity=None,segment_index=None):
    """Return an actual prefix, its cursor and unexecuted tail without any writes.

    Default stops *before* candidates exactly at the stop. K3 records processing
    then calls with consume_stop_boundaries=True. Repeated same cursor yields no
    new candidates. Zero-length seam ambiguity can be resolved by segment_index.
    """
    verify_path(path)
    if type(distance_u) is not int or not 0<=distance_u<=path['distance_u']:
        raise SpatialError('PATH_CURSOR_POSITION')
    if identity is not None and identity!=path['identity']:raise SpatialError('STALE_PATH_IDENTITY')
    segs=path['segments'];processed=set()
    prior_distance=0
    if cursor is not None:
        for key in ('path_id','path_fingerprint','input_fingerprint'):
            if cursor.get(key)!=path[key]:raise SpatialError('PATH_CURSOR_BINDING')
        if cursor['geometry_fingerprint']!=path['identity']['geometry_fingerprint']:raise SpatialError('PATH_CURSOR_BINDING')
        idx=cursor['segment_index']
        if not 0<=idx<=len(segs) or idx==len(segs) and cursor['offset_u']!=0 or idx<len(segs) and not 0<=cursor['offset_u']<=segs[idx]['distance_u']:
            raise SpatialError('PATH_CURSOR_POSITION')
        prior_distance=sum(s['distance_u'] for s in segs[:idx])+cursor['offset_u']
        expected_cost=path_prefix_cost(path,idx,cursor['offset_u'])
        if cursor['distance_travelled_u']!=prior_distance or cursor['movement_spent_u']!=expected_cost:
            raise SpatialError('PATH_CURSOR_COST')
        processed=set(cursor['processed_boundary_event_ids'])
        before={b['event_id'] for at,j,b in _boundary_positions(path) if j<idx or j==idx and b['offset_u']<cursor['offset_u']}
        reached_list=[b['event_id'] for at,j,b in _boundary_positions(path) if j<idx or j==idx and b['offset_u']<=cursor['offset_u']]
        reached=set(reached_list)
        if not before<=processed<=reached:raise SpatialError('PATH_BOUNDARY_PROGRESS')
        if cursor['processed_boundary_event_ids']!=reached_list[:len(cursor['processed_boundary_event_ids'])]:
            raise SpatialError('PATH_BOUNDARY_ORDER')
        if distance_u<prior_distance:raise SpatialError('PATH_CURSOR_BACKWARDS')
    if not segs:
        if start_position is None:raise SpatialError('NOOP_POSITION_REQUIRED')
        return Prefix(copy.deepcopy(start_position),None,(),None,(),())
    base=0;idx=len(segs)-1;offset=segs[-1]['distance_u']
    for i,s in enumerate(segs):
        if distance_u<=base+s['distance_u']:
            idx=i;offset=distance_u-base;break
        base+=s['distance_u']
    if segment_index is not None:
        if not 0<=segment_index<=len(segs):raise SpatialError('PATH_CURSOR_POSITION')
        prefix_length=sum(s['distance_u'] for s in segs[:segment_index])
        segment_length=segs[segment_index]['distance_u'] if segment_index<len(segs) else 0
        if not prefix_length<=distance_u<=prefix_length+segment_length:
            raise SpatialError('PATH_CURSOR_POSITION')
        idx=segment_index;offset=distance_u-prefix_length
    if cursor and distance_u==prior_distance and segment_index is None:
        idx=cursor['segment_index'];offset=cursor['offset_u']
    if consume_stop_boundaries:
        while idx<len(segs) and offset==segs[idx]['distance_u']:
            idx+=1;offset=0
    new=[]
    for at,j,b in _boundary_positions(path):
        if (j<idx or j==idx and (b['offset_u']<offset or consume_stop_boundaries and b['offset_u']<=offset)) and b['event_id'] not in processed:
            new.append(copy.deepcopy(b));processed.add(b['event_id'])
    spent=path_prefix_cost(path,idx,offset)
    outcursor={k:path[k] for k in ('path_id','path_fingerprint','input_fingerprint')}
    outcursor.update(geometry_fingerprint=path['identity']['geometry_fingerprint'],segment_index=idx,offset_u=offset,
                     distance_travelled_u=distance_u,movement_spent_u=spent,
                     processed_boundary_event_ids=[b['event_id'] for _,_,b in _boundary_positions(path) if b['event_id'] in processed])
    if idx==len(segs):
        return Prefix(copy.deepcopy(segs[-1]['end']),outcursor,tuple(copy.deepcopy(segs)),None,(),tuple(new))
    partial=copy.deepcopy(segs[idx]) if 0<offset<segs[idx]['distance_u'] else None
    def view(segment,start,end,cost):
        value=copy.deepcopy(segment);value.pop('cost_spans')
        value.update(view_only=True,source_path_fingerprint=path['path_fingerprint'],source_segment_id=segment['segment_id'],
                     source_start_offset_u=start,source_end_offset_u=end)
        value['start']=_position_at(segment,start);value['end']=_position_at(segment,end)
        value['distance_u']=end-start;value['movement_cost_u']=cost
        return value
    if partial:partial=view(segs[idx],0,offset,segment_prefix_cost(segs[idx],offset))
    completed=tuple(copy.deepcopy(segs[:idx+(offset==segs[idx]['distance_u'])]))
    tail=list(copy.deepcopy(segs[idx+1:]))
    if offset<segs[idx]['distance_u']:
        remainder=view(segs[idx],offset,segs[idx]['distance_u'],segs[idx]['movement_cost_u']-segment_prefix_cost(segs[idx],offset))
        tail.insert(0,remainder)
    return Prefix(_position_at(segs[idx],offset),outcursor,completed,partial,tuple(tail),tuple(new))


def next_boundaries(path,cursor=None):
    verify_path(path);processed=set(cursor['processed_boundary_event_ids']) if cursor else set()
    if cursor and path['segments']:prefix_at(path,cursor['distance_travelled_u'],cursor=cursor)
    distance=cursor['distance_travelled_u'] if cursor else 0
    return tuple((at,copy.deepcopy(b)) for at,_,b in _boundary_positions(path)
                 if at>=distance and b['event_id'] not in processed)

