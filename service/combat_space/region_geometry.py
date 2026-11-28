"""Continuous floor-limited region volumes and moving-cylinder intersections.

Subtract genuine floor shadows once, then intersect every remaining convex piece
with the continuous moving cylinder. Distance to a convex feasible projection is
convex in the segment parameter, so one minimum plus monotone root brackets
finds its complete interval; this is not a finite hit-witness sampling rule.
"""
import math
from dataclasses import dataclass
import numpy as np
import shapely as sh
from shapely.geometry import Point,MultiPoint

from .geometry import xy,xyz,plane_value,scalar_interval,intersect_intervals,line_intervals,quad_segments
from .solid_coverage import (shape_faces,_shadows,subtract_shadow,dimension,unique,clip,EPS)
from .policies import PenetrationPolicy
from .scene import SpatialError


@dataclass
class _PreparedPiece:
    points: object
    edges_a: object
    edges_b: object


def _prepare_piece(piece):
    points=np.asarray(unique(p for face in piece for p in face),dtype=float)
    edges={tuple(sorted((tuple(a),tuple(b)))) for face in piece for a,b in zip(face,face[1:]+face[:1]) if a!=b}
    edges=sorted(edges)
    return _PreparedPiece(points,np.asarray([a for a,b in edges]),np.asarray([b for a,b in edges]))


def _projection(piece,bottom,top):
    """All exact clipped-polytope vertices, vectorized; no height witnesses."""
    points=piece.points;a,b=piece.edges_a,piece.edges_b
    values=[points[(points[:,2]>=bottom-EPS)&(points[:,2]<=top+EPS),:2]]
    for level in (bottom,top):
        mask=((a[:,2]<level)&(b[:,2]>level))|((b[:,2]<level)&(a[:,2]>level))
        if np.any(mask):
            aa,bb=a[mask],b[mask];t=(level-aa[:,2])/(bb[:,2]-aa[:,2])
            values.append(aa[:,:2]+(bb[:,:2]-aa[:,:2])*t[:,None])
    coords=np.concatenate(values)
    return sh.multipoints(coords).convex_hull if len(coords) else None


def _has_intervening_floor(scene,shape,z):
    for sid,s in scene.surfaces.items():
        if 'effect' not in s['floor_blocks']:continue
        overlap=scene.surface_shapes[sid].intersection(shape)
        if overlap.is_empty:continue
        import shapely as sh
        zs=[plane_value(s['height_plane'],x,y) for x,y in sh.get_coordinates(overlap)]
        if zs and min(zs)<z[1]-1 and max(zs)>z[0]+1:return True
    return False


def _region_pieces(scene,region,shape,z,rule):
    key=(region['region_id'],repr(rule))
    cache=getattr(scene,'_region_volume_cache',None)
    if cache is None:cache=scene._region_volume_cache={}
    if key in cache:return cache[key]
    if rule is not None and rule.effect_instance_id!=region['effect_instance_id']:raise SpatialError('REGION_PROPAGATION_BINDING')
    if rule is not None and rule.mode=='ground_contact':return None
    if rule is not None:origin=rule.origin
    elif not _has_intervening_floor(scene,shape,z):
        cache[key]=None
        return None
    else:
        area=region['area'];anchor={'circle':'center','cone':'origin','line':'start','cube':'origin'}.get(area['shape'])
        if anchor is None:raise SpatialError('REGION_PROPAGATION_REQUIRED')
        origin=xyz(area[anchor])
    pieces=shape_faces(shape.buffer(.25,quad_segs=2),z[0],z[1])
    min_dimension=max((dimension(p) for p in pieces),default=3)
    for shadow in _shadows(scene,tuple(origin),PenetrationPolicy('internal.region.floor'),False,floors_only=True):
        # A ray approaching a slab from below cannot reach its cap by mere
        # equality. Keep that closed blocker cap out of the surviving volume;
        # the1e-6u separation is below EPS/1u world comparisons, not an enlarged
        # authored slab or a sampled visibility test.
        if shadow is not None:shadow=[(*p[:3],p[3]-1e-6) for p in shadow]
        pieces=[out for piece in pieces for out in subtract_shadow(piece,shadow,min_dimension)]
        if not pieces:break
    prepared=[_prepare_piece(piece) for piece in pieces]
    cache[key]=prepared
    return prepared


def _piece_interval(piece,a,b,radius,height_u):
    points=piece.points
    if not len(points):return None
    zi=scalar_interval(a['z_u'],b['z_u'],float(np.min(points[:,2]))-height_u,float(np.max(points[:,2])),tolerance=0)
    if zi is None:return None
    if a['z_u']==b['z_u']:
        bottom=a['z_u'];projection=_projection(piece,bottom,bottom+height_u)
        if projection is None:return None
        offsets=line_intervals(xy(a),xy(b),projection.buffer(radius+.25,quad_segs=quad_segments(radius+.25)))
        return (min(v[0] for v in offsets),max(v[1] for v in offsets)) if offsets else None
    def distance(t):
        bottom=a['z_u']+(b['z_u']-a['z_u'])*t
        projection=_projection(piece,bottom,bottom+height_u)
        if projection is None:return math.inf
        return projection.distance(Point(a['x_u']+(b['x_u']-a['x_u'])*t,a['y_u']+(b['y_u']-a['y_u'])*t))
    left,right=zi
    lo,hi=left,right
    for _ in range(64):
        p=lo+(hi-lo)/3;q=hi-(hi-lo)/3
        if distance(p)<=distance(q):hi=q
        else:lo=p
    mid=(lo+hi)/2;threshold=radius+.25
    best=min(((distance(t),t) for t in (left,mid,right)),key=lambda v:v[0])
    if best[0]>threshold+EPS:return None
    mid=best[1]
    if distance(left)<=threshold:left_hit=left
    else:
        lo,hi=left,mid
        for _ in range(54):
            t=(lo+hi)/2
            if distance(t)<=threshold:hi=t
            else:lo=t
        left_hit=hi
    if distance(right)<=threshold:right_hit=right
    else:
        lo,hi=mid,right
        for _ in range(54):
            t=(lo+hi)/2
            if distance(t)<=threshold:lo=t
            else:hi=t
        right_hit=lo
    return left_hit,right_hit


def floor_limited_intervals(scene,region,a,b,radius,height_u,intervals):
    if not region['blocks_floor'] or not intervals:return intervals
    shape,z,_=scene.area_shapes[region['region_id']]
    rule=scene.policies.regions.get(region['region_id'])
    if rule is not None:
        if rule.effect_instance_id!=region['effect_instance_id']:raise SpatialError('REGION_PROPAGATION_BINDING')
        if rule.mode=='ground_contact':
            if not rule.support_surface_ids<=set(scene.surfaces):raise SpatialError('REGION_SUPPORT_BINDING')
            if a['surface_id'] not in rule.support_surface_ids or b['surface_id'] not in rule.support_surface_ids:return []
            return intervals
    pieces=_region_pieces(scene,region,shape,z,rule)
    if pieces is None:return intervals
    hits=[v for piece in pieces if (v:=_piece_interval(piece,a,b,radius,height_u)) is not None]
    result=[]
    for lo,hi in sorted(v for hit in hits for interval in intervals if (v:=intersect_intervals(hit,interval)) is not None):
        if result and lo<=result[-1][1]+1e-10:result[-1]=(result[-1][0],max(result[-1][1],hi))
        else:result.append((lo,hi))
    return result
