"""Continuous polygon routing; graphs are compiled geometry, never authored grids.

The fast pass uses conservative polygon corners. If disconnected it retries the
full <=.25u offset boundary. Every selected edge is checked against the actual
clearance geometry. Weighted cost uses exact interval integration; optimality is
over these continuous visibility candidates, not a global weighted-path proof.
"""
import copy
from fractions import Fraction
import heapq
import math

import numpy as np
import shapely as sh
from shapely.geometry import Point, LineString, Polygon, box

from service.combat_rules.validator import fingerprint
from .geometry import (xy,xyz,height,rounded,disk,quad_segments,area_shape,prism_hit,floor_hit,on_plane,
                       scalar_interval,line_intervals,segment_circle_intervals,
                       intersect_intervals,interpolate,distance_3d)
from .scene import SpatialError
from .traversal import may_pass,occupied,selected_policy


def polygon_parts(g):
    if g.geom_type=='Polygon':return [g]
    return [p for part in getattr(g,'geoms',()) for p in polygon_parts(part)]


def vertices(g):
    return sorted({(rounded(x),rounded(y)) for p in polygon_parts(g)
                   for r in [p.exterior,*p.interiors] for x,y in list(r.coords)[:-1]})


def _clip_halfplane(bounds,plane,low,high):
    """Convex clipping of an oversized bounding rectangle by a rational plane band."""
    xmin,ymin,xmax,ymax=bounds
    ring=[(xmin-1,ymin-1),(xmax+1,ymin-1),(xmax+1,ymax+1),(xmin-1,ymax+1)]
    a,b,c,d=plane['a_num'],plane['b_num'],plane['c_num'],plane['denominator']
    for threshold,sign in ((low,1),(high,-1)):
        if threshold is None:continue
        def value(p):return sign*(a*p[0]+b*p[1]+c-threshold*d)
        out=[]
        for p,q in zip(ring,ring[1:]+ring[:1]):
            vp,vq=value(p),value(q)
            if vp>=0:out.append(p)
            if (vp>=0)!=(vq>=0):
                t=vp/(vp-vq);out.append((p[0]+(q[0]-p[0])*t,p[1]+(q[1]-p[1])*t))
        ring=out
        if not ring:return Polygon()
    return Polygon(ring)


def free_space(scene,sid,actor_id,footprint,permitted_modes=None):
    selected_policy(scene,actor_id)
    permitted_modes=set(scene.surfaces[sid]['traversal_modes'] if permitted_modes is None else permitted_modes)
    key=(sid,actor_id,footprint['radius_u'],footprint['height_u'],tuple(sorted(permitted_modes)))
    if key in scene._nav_cache:return scene._nav_cache[key]
    s=scene.surfaces[sid];center_face=scene.surface_shapes[sid]
    surface,support_ids=scene.support(sid,permitted_modes)
    r,h=footprint['radius_u'],footprint['height_u'];plane=s['height_plane'];erode_radius=max(0,r-1)
    blockers=[];coarse=[];subjects=[]
    for oid,o in scene.obstacles.items():
        if 'movement' not in o['blocks']:continue
        p=scene.obstacle_shapes[oid]
        band=_clip_halfplane(surface.bounds,plane,o['z_min_u']-h+1,o['z_max_u']-1)
        p=p.intersection(band)
        if p.is_empty:continue
        blockers.append(p.buffer(erode_radius,quad_segs=quad_segments(erode_radius)) if erode_radius else p)
        coarse.append(p.buffer(r+1,join_style='mitre'))
        subjects.append((oid,p,r,'obstacle'))
    for oid,o in scene.objects.items():
        if 'movement' not in o['blocks']:continue
        p=o['position'];f=o['footprint']
        band=_clip_halfplane(surface.bounds,plane,p['z_u']-h+1,p['z_u']+f['height_u']-1)
        shape=disk(xy(p),f['radius_u']).intersection(band)
        if shape.is_empty:continue
        rr=r+f['radius_u'];b=disk(xy(p),rr-1)
        blockers.append(b);coarse.append(box(p['x_u']-rr-1,p['y_u']-rr-1,p['x_u']+rr+1,p['y_u']+rr+1))
        subjects.append((oid,disk(xy(p),f['radius_u']),r,'object'))
    for eid,e in scene.entities.items():
        if eid==actor_id:continue
        if may_pass(scene,actor_id,eid,'walk'):continue
        p=e['position'];f=e['footprint']
        band=_clip_halfplane(surface.bounds,plane,p['z_u']-h+1,p['z_u']+f['height_u']-1)
        if band.is_empty or not band.intersects(disk(xy(p),r+f['radius_u'])):continue
        rr=r+f['radius_u'];b=disk(xy(p),rr-1).intersection(band)
        blockers.append(b);coarse.append(box(*b.bounds))
        subjects.append((eid,disk(xy(p),f['radius_u']),r,'entity'))
    # Another surface is a ceiling/slab. A cylinder cannot pass through it or fit
    # underneath a slab lower than its height. Its own supporting floor is excluded.
    for fsid,floor in scene.surfaces.items():
        if fsid in support_ids or 'movement' not in floor['floor_blocks']:continue
        fp=floor['height_plane'];diff={
            'a_num':fp['a_num']*plane['denominator']-plane['a_num']*fp['denominator'],
            'b_num':fp['b_num']*plane['denominator']-plane['b_num']*fp['denominator'],
            'c_num':fp['c_num']*plane['denominator']-plane['c_num']*fp['denominator'],
            'denominator':fp['denominator']*plane['denominator']}
        band=_clip_halfplane(surface.bounds,diff,2,h-1)
        p=scene.surface_shapes[fsid].intersection(band)
        if not p.is_empty:
            blockers.append(p.buffer(erode_radius,quad_segs=quad_segments(erode_radius)) if erode_radius else p)
            coarse.append(p.buffer(r+1,join_style='mitre'));subjects.append((fsid,p,r,'floor'))
    # GEOS polygon buffers drop a just-fitting 0-width center line. Include the
    # already approved 1u predicate tolerance BEFORE erosion, then recheck every
    # candidate/edge against the original radius and boundaries. The body is not resized.
    inset=surface.buffer(-erode_radius,quad_segs=quad_segments(erode_radius)) if erode_radius else surface
    fastinset=surface.buffer(-r-1,join_style='mitre')
    free=(inset.difference(sh.union_all(blockers)) if blockers else inset).intersection(center_face)
    fast=(fastinset.difference(sh.union_all(coarse)) if coarse else fastinset).intersection(center_face)
    # Predicate tolerance is independent from curve construction; no snapping or repair.
    tolerant=free.buffer(1,quad_segs=2)
    sh.prepare(tolerant);sh.prepare(surface)
    value=(free,tolerant,fast,subjects)
    scene._nav_cache[key]=value
    return value


def point_legal(scene,p,actor_id,footprint,permitted_modes=None,*,allow_transit=False):
    selected_policy(scene,actor_id)
    if not allow_transit and occupied(scene,p,actor_id,footprint):return False
    try:scene.position(p)
    except SpatialError:return False
    sid=p['surface_id']
    if sid is None:return False
    permitted_modes=set(scene.surfaces[sid]['traversal_modes'] if permitted_modes is None else permitted_modes)
    if not permitted_modes & set(scene.surfaces[sid]['traversal_modes']):return False
    _,free,_,subjects=free_space(scene,sid,actor_id,footprint,permitted_modes)
    pt=Point(xy(p));r=footprint['radius_u']
    if not free.covers(pt):return False
    if scene.support(sid,permitted_modes)[0].boundary.distance(pt)<r-1-1e-7:return False
    return all(pt.distance(poly)>=radius-1-1e-7 for _,poly,radius,_ in subjects)


def segment_legal(scene,a,b,actor_id,footprint,permitted_modes=None):
    if a['surface_id']!=b['surface_id']:return False
    sid=a['surface_id']
    if sid is None:return False
    permitted_modes=set(scene.surfaces[sid]['traversal_modes'] if permitted_modes is None else permitted_modes)
    _,free,_,subjects=free_space(scene,sid,actor_id,footprint,permitted_modes)
    line=LineString([xy(a),xy(b)]);r=footprint['radius_u']
    if not free.covers(line):return False
    if not scene.surface_shapes[sid].covers(line) or scene.support(sid,permitted_modes)[0].boundary.distance(line)<r-1-1e-7:
        return False
    return all(line.distance(poly)>=radius-1-1e-7 for _,poly,radius,_ in subjects)


def trajectory_hits(scene,a,b,actor_id,footprint,*,connection=False,movement_mode=None):
    """Swept cylinder versus explicit world prisms and floors; private hit list."""
    # An identity-only seam has no swept displacement. Both endpoint volumes
    # must still be legal; this does not excuse a real ceiling or unsupported
    # endpoint. Movement capabilities are checked by the connection caller.
    if connection and xyz(a)==xyz(b) and a['surface_id'] in scene.surfaces and b['surface_id'] in scene.surfaces:
        modes=set(scene.surfaces[a['surface_id']]['traversal_modes'])|set(scene.surfaces[b['surface_id']]['traversal_modes'])
        if modes and all(point_legal(scene,p,actor_id,footprint,modes,allow_transit=True) for p in (a,b)):
            return []
    hits=[];r=footprint['radius_u'];h=footprint['height_u']
    for oid,o in scene.obstacles.items():
        if 'movement' not in o['blocks']:continue
        shape=scene.obstacle_shapes[oid].buffer(max(0,r-1),quad_segs=quad_segments(r))
        # Integer1u interior bounds match free_space/point_legal. Adding the
        # ray primitive's default tolerance again would turn mere feet/head
        # tangency into a movement collision. Closed effect rays are unchanged.
        hit=prism_hit(xyz(a),xyz(b),shape,o['z_min_u']-h+1,o['z_max_u']-1,vertical_tolerance=0)
        if hit is not None:hits.append((hit[0],oid,'obstacle'))
    for field,key in ((scene.objects,'object'),(scene.entities,'entity')):
        for oid,o in field.items():
            if key=='entity' and oid==actor_id or key=='object' and 'movement' not in o['blocks']:continue
            if key=='entity' and may_pass(scene,actor_id,oid,movement_mode):continue
            p=o['position'];f=o['footprint']
            shape=disk(xy(p),max(0,r+f['radius_u']-1))
            hit=prism_hit(xyz(a),xyz(b),shape,p['z_u']-h+1,p['z_u']+f['height_u']-1,vertical_tolerance=0)
            if hit is not None:hits.append((hit[0],oid,key))
    supporting=set()
    if a['surface_id']==b['surface_id'] and a['surface_id'] in scene.surfaces:
        sid=a['surface_id'];surface=scene.surfaces[sid]
        if on_plane(surface['height_plane'],a) and on_plane(surface['height_plane'],b):
            modes={m for source in scene.surfaces.values() for m in source['traversal_modes']}
            supporting=scene.support(sid,modes)[1]
    for sid,s in scene.surfaces.items():
        if 'movement' not in s['floor_blocks']:continue
        if sid in supporting:continue
        if connection and sid in (a['surface_id'],b['surface_id']):continue
        shape=scene.surface_shapes[sid].buffer(max(0,r-1),quad_segs=quad_segments(r))
        t=floor_hit(xyz(a),xyz(b),s,scene.surface_shapes[sid].buffer(max(0,r-1),quad_segs=quad_segments(r)))
        if connection and sid==b['surface_id'] and t is not None and t>=1-1e-10:continue
        if t is not None:hits.append((t,sid,'floor'))
        plane=s['height_plane']
        from .geometry import plane_value
        d0=plane_value(plane,*xy(a))-a['z_u'];d1=plane_value(plane,*xy(b))-b['z_u']
        vertical=scalar_interval(d0,d1,2,h-2)
        if vertical is not None:
            for interval in line_intervals(xy(a),xy(b),shape):
                overlap=intersect_intervals(interval,vertical)
                if overlap is not None:hits.append((overlap[0],sid,'ceiling'))
    return sorted(hits,key=lambda x:(x[0],x[2],x[1]))


def fly_route(scene,actor,request,start,end,*,vertical_detour=False):
    """Free airborne endpoints with geometry-derived sideways / height detours.

    It first solves at the supplied altitude levels, then adds blocker top/bottom
    levels if needed. These are obstacle planes, never a sampled altitude grid.
    Every edge is a swept 3D cylinder, including zero-XY vertical edges.
    """
    fp=actor['footprint'];eid=actor['entity_id'];r,h=fp['radius_u'],fp['height_u']
    levels={start['z_u'],end['z_u']};shapes=[]
    for oid,o in scene.obstacles.items():
        if 'movement' not in o['blocks']:continue
        shapes.append((scene.obstacle_shapes[oid].buffer(r+2,join_style='mitre'),o['z_min_u'],o['z_max_u']))
        if vertical_detour:levels.update((o['z_min_u']-h-2,o['z_max_u']+2))
    for oid,o in scene.objects.items():
        if 'movement' not in o['blocks']:continue
        p=o['position'];rr=r+o['footprint']['radius_u']+2
        shapes.append((box(p['x_u']-rr,p['y_u']-rr,p['x_u']+rr,p['y_u']+rr),p['z_u'],p['z_u']+o['footprint']['height_u']))
        if vertical_detour:levels.update((p['z_u']-h-2,p['z_u']+o['footprint']['height_u']+2))
    for tid,target in scene.entities.items():
        if tid==eid:continue
        if may_pass(scene,eid,tid,'fly'):continue
        p=target['position'];rr=r+target['footprint']['radius_u']+2
        shapes.append((box(p['x_u']-rr,p['y_u']-rr,p['x_u']+rr,p['y_u']+rr),p['z_u'],p['z_u']+target['footprint']['height_u']))
    for sid,surface in scene.surfaces.items():
        if 'movement' not in surface['floor_blocks']:continue
        heights=[height(surface['height_plane'],*xy(p)) for p in surface['polygon']]
        shapes.append((scene.surface_shapes[sid].buffer(r+2,join_style='mitre'),min(heights),max(heights)))
        if vertical_detour:levels.update((min(heights)-h-2,max(heights)+2))
    levels=sorted(z for z in levels if -1000000000<=z<=1000000000-h)
    nodes=[copy.deepcopy(start),copy.deepcopy(end)];keys={(p['x_u'],p['y_u'],p['z_u'],p['surface_id']):i for i,p in enumerate(nodes)}
    def put(x,y,z):
        if not -1000000000<=x<=1000000000 or not -1000000000<=y<=1000000000:return
        key=(x,y,z,None)
        if key in keys:return
        p={'x_u':x,'y_u':y,'z_u':z,'surface_id':None,'layer_id':start['layer_id']}
        if trajectory_hits(scene,p,p,eid,fp,movement_mode='fly'):return
        keys[key]=len(nodes);nodes.append(p)
    for z in levels:
        put(*xy(start),z);put(*xy(end),z)
        for shape,zlo,zhi in shapes:
            # Supporting floors at exactly the feet do not block the body.
            if z>=zhi or z+h<=zlo:continue
            for x,y in vertices(shape):put(x,y,z)
    adj=[[] for _ in nodes]
    for i,a in enumerate(nodes):
        for j in range(i+1,len(nodes)):
            b=nodes[j]
            if xyz(a)==xyz(b):continue
            if trajectory_hits(scene,a,b,eid,fp,movement_mode='fly'):continue
            cost=edge_cost(scene,a,b,fp);adj[i].append((j,cost));adj[j].append((i,cost))
    queue=[(0.,0)];costs={0:0.};prev={}
    while queue:
        cost,i=heapq.heappop(queue)
        if cost!=costs[i]:continue
        if i==1:break
        for j,w in adj[i]:
            new=cost+w
            if new<costs.get(j,math.inf)-1e-8:
                costs[j]=new;prev[j]=i;heapq.heappush(queue,(new,j))
    if 1 not in costs:
        if not vertical_detour:return fly_route(scene,actor,request,start,end,vertical_detour=True)
        return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
    chain=[1]
    while chain[-1]!=0:chain.append(prev[chain[-1]])
    chain.reverse()
    return [(nodes[i],nodes[j],'fly',[],['move.fly'],None,[]) for i,j in zip(chain,chain[1:])],None


def _region_envelope(scene,region,radius,traversal_only):
    cache=getattr(scene,'_region_envelope_cache',None)
    if cache is None:cache=scene._region_envelope_cache={}
    key=(region['region_id'],radius,traversal_only)
    expanded=cache.get(key)
    if expanded is None:
        shape=scene.area_shapes[region['region_id']][0]
        interior=1e-6 if traversal_only else 0
        expanded=shape.buffer(radius-interior,quad_segs=quad_segments(radius)) if radius or interior else shape
        if len(cache)<2048:cache[key]=expanded
    return expanded


def region_intervals(scene,region,a,b,radius,height_u,*,traversal_only=False):
    """Cylinder/area overlap parameter intervals; volume contact is closed."""
    shape,z,layer=scene.area_shapes[region['region_id']]
    area=region['area']
    interior=1e-6 if traversal_only else 0
    zi=scalar_interval(a['z_u'],b['z_u'],z[0]-height_u+interior,z[1]-interior,tolerance=0 if traversal_only else 1)
    if zi is None:return []
    if area['shape']=='circle':
        intervals=segment_circle_intervals(xy(a),xy(b),xy(area['center']),area['radius_u']+radius-interior)
    else:
        # The selected compiled world is immutable. Reuse its same exact
        # cylinder envelope across the many visibility-graph cost edges.
        expanded=_region_envelope(scene,region,radius,traversal_only)
        intervals=line_intervals(xy(a),xy(b),expanded)
    intervals=[v for i in intervals if (v:=intersect_intervals(i,zi)) is not None]
    from .region_geometry import floor_limited_intervals
    return floor_limited_intervals(scene,region,a,b,radius,height_u,intervals)


def entity_overlap_intervals(a,b,footprint,target):
    """Analytic continuous moving/stationary cylinders; mere z contact is free."""
    p=target['position'];f=target['footprint']
    if xy(a)==xy(b) and math.dist(xy(a),xy(p))>=footprint['radius_u']+f['radius_u']-1e-7:return []
    zi=scalar_interval(a['z_u'],b['z_u'],p['z_u']-footprint['height_u']+1e-7,
                       p['z_u']+f['height_u']-1e-7,tolerance=0)
    if zi is None:return []
    return [v for interval in segment_circle_intervals(xy(a),xy(b),xy(p),footprint['radius_u']+f['radius_u'])
            if (v:=intersect_intervals(interval,zi)) is not None and v[1]-v[0]>1e-12]


def _terrain_groups(scene):
    groups=getattr(scene,'_terrain_cost_groups',None)
    if groups is not None:return groups
    rows=tuple((r,Fraction(r['terrain_cost_numerator'],r['terrain_cost_denominator'])) for r in scene.regions.values())
    # Keep unit fields wherever a subunit field could make their max relevant.
    if all(ratio>=1 for _,ratio in rows):rows=tuple((r,ratio) for r,ratio in rows if ratio!=1)
    by_key={}
    for region,ratio in rows:
        z=scene.area_shapes[region['region_id']][1];supports=None;merge=not region['blocks_floor']
        rule=scene.policies.regions.get(region['region_id'])
        if region['blocks_floor'] and rule is not None and rule.mode=='ground_contact' and rule.effect_instance_id==region['effect_instance_id'] and rule.support_surface_ids<=set(scene.surfaces):
            supports=rule.support_surface_ids;merge=True
        # Circles keep their analytic boundary; floor-shadow volumes retain
        # the full existing per-region kernel. Only equivalent polygon cost
        # envelopes can merge, independent from their original effect events.
        key=(ratio,tuple(z),supports) if merge and region['area']['shape']=='polygon' else ('single',region['region_id'])
        by_key.setdefault(key,[ratio,z,supports,[]])[3].append(region)
    groups=tuple(by_key.values());scene._terrain_cost_groups=groups
    return groups


def _terrain_envelope(scene,regions,r):
    cache=getattr(scene,'_terrain_envelope_cache',None)
    if cache is None:cache=scene._terrain_envelope_cache={}
    key=(tuple(region['region_id'] for region in regions),r)
    shape=cache.get(key)
    if shape is None:
        # Union the exact same individually buffered shapes, not a newly
        # approximated union buffer. max of equal rates has identical support.
        shape=sh.union_all([_region_envelope(scene,region,r,True) for region in regions])
        if len(cache)<512:cache[key]=shape
    return shape


def _terrain_intervals(scene,group,a,b,footprint):
    ratio,z,supports,regions=group;r=footprint['radius_u'];h=footprint['height_u']
    if len(regions)==1:return region_intervals(scene,regions[0],a,b,r,h,traversal_only=True)
    if supports is not None and (a['surface_id'] not in supports or b['surface_id'] not in supports):return []
    zi=scalar_interval(a['z_u'],b['z_u'],z[0]-h+1e-6,z[1]-1e-6,tolerance=0)
    if zi is None:return []
    shape=_terrain_envelope(scene,regions,r)
    return [v for interval in line_intervals(xy(a),xy(b),shape) if (v:=intersect_intervals(interval,zi)) is not None]


def _constant_surface_cost(scene,sid,footprint):
    """Prove a uniform rate over a whole real face before skipping edge clips."""
    policy=selected_policy(scene)
    if policy is not None and policy.grants:return None
    cache=getattr(scene,'_surface_cost_cache',None)
    if cache is None:cache=scene._surface_cost_cache={}
    key=(sid,footprint['radius_u'],footprint['height_u'])
    if key in cache:return cache[key]
    surface=scene.surfaces[sid];shape=scene.surface_shapes[sid];rates=[]
    plane=surface['height_plane']
    elevations=[(plane['a_num']*p['x_u']+plane['b_num']*p['y_u']+plane['c_num'])/plane['denominator'] for p in surface['polygon']]
    # Conservative integer-position tolerance: near a height boundary keep the
    # exact edge kernel instead of proving uniformity from rounded vertices.
    low,high=min(elevations)-1,max(elevations)+1
    for _,z,supports,regions in _terrain_groups(scene):
        if supports is not None and sid not in supports:continue
        if high<z[0]-footprint['height_u']+1e-6 or low>z[1]-1e-6:continue
        if low<z[0]-footprint['height_u']+1e-6 or high>z[1]-1e-6:
            cache[key]=None;return None
        if any(r['area']['shape']!='polygon' or r['blocks_floor'] and supports is None for r in regions):
            cache[key]=None;return None
        envelope=_terrain_envelope(scene,regions,footprint['radius_u'])
        if envelope.disjoint(shape):continue
        if not envelope.covers(shape):cache[key]=None;return None
        rates.append(Fraction(regions[0]['terrain_cost_numerator'],regions[0]['terrain_cost_denominator']))
    result=max(rates,default=Fraction(1))+(policy.squeeze_extra if policy is not None else 0)
    cache[key]=result;return result


def terrain_spans(scene,a,b,footprint,*,movement_mode='walk'):
    """Cost policy: simultaneous terrain multipliers use their maximum, never stack.

    Split at every continuous volume boundary. K1/K4 may install another pinned
    adapter later; this spatial v1 rule is explicit and fixture-tested.
    """
    intervals=[];cuts={0.,1.}
    for group in _terrain_groups(scene):
        ratio=group[0]
        for lo,hi in _terrain_intervals(scene,group,a,b,footprint):
            if hi-lo<1e-12:continue
            intervals.append((lo,hi,ratio));cuts.update((lo,hi))
    policy=selected_policy(scene)
    extra=0
    if policy is not None and movement_mode in ('walk','swim','climb','fly','jump'):
        extra=policy.squeeze_extra
        for grant in policy.grants:
            target=scene.entity(grant.entity_id)
            for lo,hi in entity_overlap_intervals(a,b,footprint,target):
                intervals.append((lo,hi,Fraction(2)));cuts.update((lo,hi))
    points=sorted(cuts);spans=[]
    for lo,hi in zip(points,points[1:]):
        t=(lo+hi)/2
        ratio=max((r for a,b,r in intervals if a < t < b),default=Fraction(1))
        spans.append((lo,hi,ratio+extra))
    return spans


def edge_cost(scene,a,b,footprint):
    length=math.dist(xyz(a),xyz(b))
    if a['surface_id']==b['surface_id'] and a['surface_id'] is not None:
        rate=_constant_surface_cost(scene,a['surface_id'],footprint)
        if rate is not None:return length*float(rate)
    return sum((hi-lo)*length*float(ratio) for lo,hi,ratio in terrain_spans(scene,a,b,footprint))


def _surface_position(scene,sid,coord):
    x,y=coord;s=scene.surfaces[sid]
    return {'x_u':x,'y_u':y,'z_u':height(s['height_plane'],x,y),
            'surface_id':sid,'layer_id':s['layer_id']}


def _route_leg(scene,actor,request,start,end,*,dense=False):
    profile=request['movement_profile'];caps=set(profile['capability_ids'])
    allowed=set(request['allowed_movement_modes']);fp=actor['footprint'];eid=actor['entity_id']
    permitted={m for m in allowed if f'move.{m}' in caps}
    mode=next((m for m in ('walk','swim','climb','fly') if m in permitted),None)
    if mode is None:return None,{'code':'CAPABILITY_REQUIRED','required_action_ids':[]}
    if mode=='fly' or start['surface_id'] is None or end['surface_id'] is None:
        if 'fly' not in allowed or 'move.fly' not in caps:return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
        for p in (start,end):
            if p['surface_id'] is not None and not point_legal(scene,p,eid,fp,allow_transit=True):return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
        if trajectory_hits(scene,start,end,eid,fp,movement_mode='fly'):return fly_route(scene,actor,request,start,end)
        return [(start,end,'fly',[],['move.fly'],None,[])],None
    for p in (start,end):
        if p['surface_id'] in scene.surfaces and not permitted & set(scene.surfaces[p['surface_id']]['traversal_modes']):
            return None,{'code':'CAPABILITY_REQUIRED','required_action_ids':[]}
        if not point_legal(scene,p,eid,fp,permitted,allow_transit=True):return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
    local_mode=next((m for m in ('walk','swim','climb') if m in permitted and m in scene.surfaces[start['surface_id']]['traversal_modes']),None)
    # Direct exact-clearance route is preferred when no weighted region can improve it.
    weighted=any(Fraction(r['terrain_cost_numerator'],r['terrain_cost_denominator'])>1 for r in scene.regions.values())
    policy=selected_policy(scene,eid)
    weighted=weighted or bool(policy and policy.grants)
    if local_mode and not weighted and segment_legal(scene,start,end,eid,fp,permitted):
        return [(start,end,local_mode,[],[f'move.{local_mode}'],None,[])],None
    pos=[start,end];index={(p['surface_id'],*xyz(p)):i for i,p in enumerate(pos)}
    def put(p):
        key=(p['surface_id'],*xyz(p))
        if key not in index:index[key]=len(pos);pos.append(p)
        return index[key]
    for sid,s in sorted(scene.surfaces.items()):
        if not set(s['traversal_modes']) & permitted:continue
        free,_,fast,_=free_space(scene,sid,eid,fp,permitted)
        for c in vertices(free if dense else fast):
            p=_surface_position(scene,sid,c)
            if point_legal(scene,p,eid,fp,permitted,allow_transit=True):put(p)
        # Uniform cost over this complete face has no internal cost corners.
        # Keep every real obstacle/support vertex and all connections; avoid
        # adding each triangulation's redundant corners to every ship deck.
        cost_regions=scene.regions.values() if _constant_surface_cost(scene,sid,fp) is None else ()
        for r in cost_regions:
            shape,z,layer=scene.area_shapes[r['region_id']]
            if Fraction(r['terrain_cost_numerator'],r['terrain_cost_denominator'])<=1:continue
            # Candidate corners compile from the terrain envelope; no sampled grid.
            pad=fp['radius_u']+2
            candidate=box(*shape.buffer(pad,join_style='mitre').bounds) if r['area']['shape'] in ('circle','cone') else shape.buffer(pad,join_style='mitre')
            for c in vertices(candidate):
                p=_surface_position(scene,sid,c)
                if point_legal(scene,p,eid,fp,permitted,allow_transit=True):put(p)
        if policy:
            for grant in policy.grants:
                target=scene.entity(grant.entity_id);p=target['position'];pad=fp['radius_u']+target['footprint']['radius_u']+2
                for coord in vertices(box(p['x_u']-pad,p['y_u']-pad,p['x_u']+pad,p['y_u']+pad)):
                    candidate=_surface_position(scene,sid,coord)
                    if point_legal(scene,candidate,eid,fp,permitted,allow_transit=True):put(candidate)
    connectors=[];missing_actions=set()
    authorizations=profile.get('selected_movement_actions',[])
    for c in sorted(scene.world['geometry']['connections'],key=lambda x:x['connection_id']):
        cmode=c['movement_mode'];required=c.get('required_action_ids',[])
        if cmode not in allowed or not set(c['required_capabilities'])<=caps:continue
        matching=[a for a in authorizations if a['connection_id']==c['connection_id'] and a['definition_id'] in required]
        if set(required)-{a['definition_id'] for a in matching}:
            missing_actions.update(required);continue
        # Legacy contract cannot distinguish generic jump ability from a selected
        # paid Jump action. It fails closed until the approved extension is loaded.
        if cmode in ('jump','climb') and 'required_action_ids' not in c:
            missing_actions.add('action.'+cmode);continue
        a,b=c['from_position'],c['to_position'];distance=distance_3d(a,b)
        if cmode=='jump' and (distance>profile['maximum_jump_distance_u'] or b['z_u']-a['z_u']>profile['maximum_jump_rise_u']):continue
        if not point_legal(scene,a,eid,fp,permitted,allow_transit=True) or not point_legal(scene,b,eid,fp,permitted,allow_transit=True):continue
        if trajectory_hits(scene,a,b,eid,fp,connection=True,movement_mode=cmode):continue
        i,j=put(a),put(b)
        authids=[a['authorization_id'] for a in matching]
        connectors.append((i,j,cmode,required,c['required_capabilities'],c['connection_id'],authids))
        if c['bidirectional']:connectors.append((j,i,cmode,required,c['required_capabilities'],c['connection_id'],authids))
    adj=[[] for _ in pos]
    for sid in sorted(scene.surfaces):
        ids=[i for i,p in enumerate(pos) if p['surface_id']==sid]
        if not ids:continue
        surface_mode=next((m for m in ('walk','swim','climb') if m in permitted and m in scene.surfaces[sid]['traversal_modes']),None)
        if surface_mode is None:continue
        _,tolerant,_,subjects=free_space(scene,sid,eid,fp,permitted)
        pairs=[(i,j) for ni,i in enumerate(ids) for j in ids[ni+1:]]
        edge_key=(sid,eid,fp['radius_u'],fp['height_u'],tuple(sorted(permitted)))
        costs={};pending=[]
        for i,j in pairs:
            key=(*edge_key,xyz(pos[i]),xyz(pos[j]))
            if key in scene._edge_cache:costs[i,j]=scene._edge_cache[key]
            else:pending.append((i,j,key))
        # Bounded batches avoid allocating unbounded n^2 geometry arrays.
        for off in range(0,len(pending),8192):
            batch=pending[off:off+8192]
            lines=sh.linestrings(np.asarray([[xy(pos[i]),xy(pos[j])] for i,j,_ in batch]))
            mask=sh.covers(tolerant,lines)
            # GEOS vector batches keep representative scenes below the preview
            # budget; checking every blocker with a Python call per edge is slow.
            boundary=scene.support(sid,permitted)[0].boundary
            active=np.flatnonzero(mask)
            if len(active):
                safe_lines=lines[active]
                safe=sh.covers(scene.surface_shapes[sid],safe_lines)
                safe &= sh.distance(boundary,safe_lines)>=fp['radius_u']-1-1e-7
                for subject,shape,radius,kind in subjects:
                    if kind in ('object','entity'):
                        obj=scene.objects[subject] if kind=='object' else scene.entities[subject]
                        safe &= sh.distance(Point(xy(obj['position'])),safe_lines)>=radius+obj['footprint']['radius_u']-1-1e-7
                    else:safe &= sh.distance(shape,safe_lines)>=radius-1-1e-7
                mask[active]=safe
            for (i,j,key),ok in zip(batch,mask):
                cost=edge_cost(scene,pos[i],pos[j],fp) if ok else None
                costs[i,j]=cost
                # Stop admitting entries at the cap. Cached geometry is immutable,
                # so no eviction or thread-sensitive LRU mutation is necessary.
                if len(scene._edge_cache)<32768:scene._edge_cache[key]=cost
        # Preserve original candidate order, including exact equal-cost tie breaks.
        for i,j in pairs:
            cost=costs[i,j]
            if cost is None:continue
            edge=(surface_mode,[],[f'move.{surface_mode}'],None,[])
            adj[i].append((j,cost,edge));adj[j].append((i,cost,edge))
    for i,j,m,actions,rcaps,cid,auths in connectors:
        adj[i].append((j,0 if m=='jump' else edge_cost(scene,pos[i],pos[j],fp),(m,actions,rcaps,cid,auths)))
    # State includes used authorizations. The same selected jump cannot be reused.
    initial=(0,frozenset());dist={initial:0.};prev={};queue=[(0.,0,(),initial)]
    goal=None;serial=0
    while queue:
        cost,_,_,state=heapq.heappop(queue)
        if cost!=dist[state]:continue
        i,used=state
        if i==1:goal=state;break
        for j,w,edge in adj[i]:
            auths=frozenset(edge[4])
            if used & auths:continue
            target=(j,used|auths);new=cost+w
            if new+1e-8<dist.get(target,math.inf):
                dist[target]=new;prev[target]=(state,edge);serial+=1
                heapq.heappush(queue,(new,serial,tuple(sorted(target[1])),target))
    if goal is None:
        if not dense:return _route_leg(scene,actor,request,start,end,dense=True)
        if 'fly' in allowed and 'move.fly' in caps:return fly_route(scene,actor,request,start,end)
        return None,{'code':'NEEDS_CHOICE' if missing_actions else 'KNOWN_BLOCKED',
                     'required_action_ids':sorted(missing_actions)}
    route=[];state=goal
    while state!=initial:
        prior,edge=prev[state];m,actions,rcaps,cid,auths=edge
        route.append((pos[prior[0]],pos[state[0]],m,actions,rcaps,cid,auths));state=prior
    return list(reversed(route)),None


def navigate(scene,request):
    actor=scene.entity(request['actor_id']);points=[request['start'],*request['waypoints'],request['destination']]
    policy=selected_policy(scene,actor['entity_id'])
    if policy is not None and points[0]!=actor['position']:raise SpatialError('TRAVERSAL_START_BINDING')
    if occupied(scene,points[-1],actor['entity_id'],actor['footprint']):return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
    route=[];used=set()
    for start,end in zip(points,points[1:]):
        if start==end:
            permitted={m for m in request['allowed_movement_modes'] if 'move.'+m in request['movement_profile']['capability_ids']}
            if not point_legal(scene,start,actor['entity_id'],actor['footprint'],permitted,allow_transit=True):
                return None,{'code':'KNOWN_BLOCKED','required_action_ids':[]}
            continue
        part,diagnostic=_route_leg(scene,actor,request,start,end)
        if part is None:return None,diagnostic
        for segment in part:
            auths=set(segment[6])
            if auths & used:return None,{'code':'NEEDS_CHOICE','required_action_ids':segment[3]}
            used |= auths
        route.extend(part)
    return route,None

