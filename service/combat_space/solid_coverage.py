"""Continuous volume visibility using convex shadow subtraction.

A convex prism casts a convex, unbounded shadow from a point source. Keep its
source-facing cap planes and its silhouette edge planes. Subtract those halfspace
intersections from the area/cylinder overlap polytope. No angular or height sample
set can establish a negative result. Polygonal curve error is <= .5u combined,
inside the separately declared 1u comparison tolerance.
"""
import math

import shapely as sh
from shapely.geometry import Point,LineString,Polygon

from .geometry import xy,xyz,disk,plane_value

EPS=1e-7


def sub(a,b):return tuple(x-y for x,y in zip(a,b))
def dot(a,b):return sum(x*y for x,y in zip(a,b))
def cross(a,b):return (a[1]*b[2]-a[2]*b[1],a[2]*b[0]-a[0]*b[2],a[0]*b[1]-a[1]*b[0])
def norm(a):return math.sqrt(dot(a,a))
def scale(a,k):return tuple(x*k for x in a)
def value(plane,p):return dot(plane[:3],p)+plane[3]


def unique(points):
    result=[];seen=set()
    for p in points:
        key=tuple(round(c,7) for c in p)
        if key not in seen:seen.add(key);result.append(tuple(p))
    return result


def dimension(faces):
    pts=unique(p for f in faces for p in f)
    if not pts:return -1
    basis=[];o=pts[0]
    for p in pts[1:]:
        v=sub(p,o)
        for b in basis:v=sub(v,scale(b,dot(v,b)))
        n=norm(v)
        if n>EPS:
            basis.append(scale(v,1/n))
            if len(basis)==3:return 3
    return len(basis)


def _face_plane(face,center):
    if len(face)<3:return None
    o=face[0];normal=None
    for a,b in zip(face[1:],face[2:]):
        candidate=cross(sub(a,o),sub(b,o));length=norm(candidate)
        if length>EPS:normal=scale(candidate,1/length);break
    if normal is None:return None
    d=-dot(normal,o)
    if dot(normal,center)+d>0:normal=scale(normal,-1);d=-d
    return (*normal,d)


def prism_faces(coords,zlo,zhi):
    coords=list(coords)
    if len(coords)>1 and coords[0]==coords[-1]:coords.pop()
    bottom=[(x,y,zlo(x,y) if callable(zlo) else zlo) for x,y in coords]
    top=[(x,y,zhi(x,y) if callable(zhi) else zhi) for x,y in coords]
    if len(coords)==1:return [unique([bottom[0],top[0]])]
    if len(coords)==2:return [unique([*bottom,*reversed(top)])]
    return [bottom,list(reversed(top)),*[unique([bottom[i],bottom[(i+1)%len(coords)],top[(i+1)%len(coords)],top[i]]) for i in range(len(coords))]]


def convex_parts(shape):
    if shape.is_empty:return []
    if shape.geom_type=='Polygon':
        if not shape.interiors and shape.equals(shape.convex_hull):return [shape]
        return list(sh.constrained_delaunay_triangles(shape).geoms)
    if shape.geom_type in ('Point','LineString'):return [shape]
    return [p for child in shape.geoms for p in convex_parts(child)]


def shape_faces(shape,zlo,zhi):
    result=[]
    for part in convex_parts(shape):
        coords=list(part.exterior.coords) if part.geom_type=='Polygon' else list(part.coords)
        result.append(prism_faces(coords,zlo,zhi))
    return result


def shadow_planes(faces,origin):
    """None denotes a source strictly inside the blocker: every ray is blocked."""
    pts=unique(p for f in faces for p in f)
    center=tuple(sum(p[k] for p in pts)/len(pts) for k in range(3))
    planes=[_face_plane(f,center) for f in faces]
    front={i for i,p in enumerate(planes) if p is not None and value(p,origin)>=-EPS}
    if not front:return None
    result=[planes[i] for i in sorted(front)]
    edges={}
    for i,face in enumerate(faces):
        for a,b in zip(face,face[1:]+face[:1]):
            if norm(sub(a,b))<EPS:continue
            edges.setdefault(tuple(sorted((a,b))),set()).add(i)
    for (a,b),adjacent in edges.items():
        if not (adjacent & front) or adjacent<=front:continue
        normal=cross(sub(b,a),sub(origin,a));length=norm(normal)
        if length<EPS:continue
        normal=scale(normal,1/length);d=-dot(normal,origin)
        if dot(normal,center)+d>0:normal=scale(normal,-1);d=-d
        plane=(*normal,d)
        # Valid silhouette planes contain the complete blocker on their inside.
        if max(value(plane,p) for p in pts)>1e-5:continue
        result.append(plane)
    seen=set();out=[]
    for plane in result:
        key=tuple(round(x,9) for x in plane)
        if key not in seen:seen.add(key);out.append(plane)
    return out


def clip(faces,plane):
    """Clip a convex polytope (or planar/linear degenerate one), adding its cap."""
    if not faces:return []
    vals=[value(plane,p) for f in faces for p in f]
    if max(vals)<=EPS:return faces
    if min(vals)>EPS:return []
    out=[];intersections=[]
    for face in faces:
        if len(face)==1:
            if value(plane,face[0])<=EPS:out.append(face)
            continue
        ring=[]
        for a,b in zip(face,face[1:]+face[:1]):
            va,vb=value(plane,a),value(plane,b)
            if va<=EPS:ring.append(a)
            if (va<=0)!=(vb<=0) and abs(va-vb)>1e-15:
                t=va/(va-vb);p=tuple(a[k]+(b[k]-a[k])*t for k in range(3))
                ring.append(p);intersections.append(p)
        ring=unique(ring)
        if ring:out.append(ring)
    cap=unique(intersections)
    if len(cap)>=3:
        center=tuple(sum(p[k] for p in cap)/len(cap) for k in range(3));n=plane[:3]
        axis=(1.,0.,0.) if abs(n[0])<.9 else (0.,1.,0.)
        u=cross(n,axis);u=scale(u,1/norm(u));v=cross(n,u)
        cap.sort(key=lambda p:math.atan2(dot(sub(p,center),v),dot(sub(p,center),u)))
        out.append(cap)
    return out


def _whole_shadow_relation(faces,planes,min_dimension):
    """Prove a whole 3D piece disjoint/strictly contained before partitioning.

    Splitting against individual planes can fragment a completely disjoint
    target thousands of times. A separating halfspace or an actually empty
    clipped intersection proves the original complete piece stays intact.
    Touching and lower-dimensional intersections retain the original kernel.
    """
    if min_dimension!=3 or dimension(faces)!=3:return None
    points=unique(p for face in faces for p in face);contained=True
    for plane in planes:
        vals=[value(plane,p) for p in points]
        # ALL vertices outside this one halfspace proves no point in their
        # convex hull can belong to the intersection of ALL shadow planes.
        if min(vals)>EPS:return 'disjoint'
        if max(vals)>=-EPS:contained=False
    if contained:return 'contained'
    intersection=faces
    for plane in planes:
        intersection=clip(intersection,plane)
        if not intersection:return 'disjoint'
    return None


def subtract_shadow(faces,planes,min_dimension):
    if planes is None:return []
    relation=_whole_shadow_relation(faces,planes,min_dimension)
    if relation=='disjoint':return [faces]
    if relation=='contained':return []
    remaining=faces;outside=[]
    for plane in planes:
        if not remaining:break
        vals=[value(plane,p) for f in remaining for p in f]
        if max(vals)>EPS:
            part=clip(remaining,tuple(-x for x in plane))
            if part and dimension(part)>=min_dimension:outside.append(part)
        remaining=clip(remaining,plane)
    return outside


def _ray_envelope(overlap,lo,hi,origin):
    """Conservative finite bound for every source-to-candidate-volume ray.

    Each segment lies in the XY convex hull and between the source/candidate
    height extremes. Expanding by1u retains contacts and the existing tolerance;
    this bound may admit extra blockers but cannot establish visibility itself.
    """
    shape=sh.union_all([overlap,Point(origin[:2])]).convex_hull.buffer(1,quad_segs=2)
    return shape,min(lo,origin[2])-1,max(hi,origin[2])+1


def _outside_envelope(shape,zlo,zhi,envelope):
    if envelope is None:return False
    xy_bound,low,high=envelope
    # Strict separation only. Touching bounds remain for the original kernel.
    return zhi<low or zlo>high or shape.disjoint(xy_bound)


def _shadows(compiled,origin,policy,cross_floors,*,floors_only=False,channel='effect',partial_blocks=True,ray_envelope=None):
    envelope_key=None if ray_envelope is None else (ray_envelope[0].wkb,*ray_envelope[1:])
    key=(origin,policy.rule_id,cross_floors,floors_only,channel,partial_blocks,envelope_key)
    cache=getattr(compiled,'_shadow_cache',None)
    if cache is None:cache=compiled._shadow_cache={}
    if key in cache:return cache[key]
    shadows=[]
    if not floors_only:
        for oid,o in compiled.obstacles.items():
            if channel not in o['blocks'] or oid in policy.pass_obstacle_ids:continue
            if channel=='vision' and (o['vision_opacity']=='none' or o['vision_opacity']=='partial' and not partial_blocks):continue
            if _outside_envelope(compiled.obstacle_shapes[oid],o['z_min_u'],o['z_max_u'],ray_envelope):continue
            for faces in shape_faces(compiled.obstacle_shapes[oid],o['z_min_u'],o['z_max_u']):
                shadows.append(shadow_planes(faces,origin))
        for oid,o in compiled.objects.items():
            if channel not in o['blocks'] or oid in policy.pass_object_ids:continue
            p=o['position'];f=o['footprint']
            if _outside_envelope(compiled.object_shapes[oid],p['z_u'],p['z_u']+f['height_u'],ray_envelope):continue
            for faces in shape_faces(compiled.object_shapes[oid],p['z_u'],p['z_u']+f['height_u']):
                shadows.append(shadow_planes(faces,origin))
    if not (cross_floors or policy.cross_floors):
        for sid,s in compiled.surfaces.items():
            if channel not in s['floor_blocks']:continue
            plane=s['height_plane'];shape=compiled.surface_shapes[sid]
            if ray_envelope is not None:
                # A linear floor plane reaches its extrema at exterior
                # vertices. Holes stay in the XY shape; no flat-floor guess.
                heights=[plane_value(plane,p['x_u'],p['y_u']) for p in s['polygon']]
                if _outside_envelope(shape,min(heights),max(heights),ray_envelope):continue
            delta=origin[2]-plane_value(plane,origin[0],origin[1])
            if abs(delta)<=EPS:
                if shape.covers(Point(origin[:2])):
                    # Along the supporting floor is allowed; negative halfspace
                    # below it is blocked from a source attached to that floor.
                    a,b,c,d=plane['a_num'],plane['b_num'],plane['c_num'],plane['denominator']
                    n=(-a,-b,d);length=norm(n)
                    shadows.append([(*scale(n,1/length),-c/length+1e-6)])
                continue
            z=lambda x,y,p=plane:plane_value(p,x,y)
            for faces in shape_faces(shape,z,z):
                planes=shadow_planes(faces,origin)
                if planes and delta>0:
                    # Top-face aiming is legal; exclude that infinitesimal cap.
                    planes=[(*p[:3],p[3]+1e-6) if abs(p[2])>EPS and abs(value(p,origin))>EPS else p for p in planes]
                shadows.append(planes)
    cache[key]=shadows
    return shadows


def _strict_positive_witness(pieces,min_dimension,shadows):
    """A strict point outside every complete shadow proves visible 3D volume.

    Candidate filtering never proves a negative. A point with positive margin
    in a real three-dimensional convex piece has a nonzero-volume neighborhood
    within that piece. Low-dimensional/contact-only cases stay in the kernel.
    """
    if min_dimension!=3 or any(shadow is None or not shadow for shadow in shadows):return False
    # NumPy is an existing pinned spatial dependency. It only narrows candidate
    # points; the original scalar halfspace predicate verifies the final proof.
    import numpy as np
    margin=max(EPS*100,1e-5);points=[]
    for piece in pieces:
        if dimension(piece)!=3:continue
        rows=unique(p for face in piece for p in face)
        vertices=np.asarray(rows,dtype=float)
        # The old iterative dimension helper can accumulate roundoff on a
        # many-sided planar cap. Require an independent conservative 3D rank
        # before using a positive-volume proof; near-flat pieces fall back.
        if len(rows)>=4 and np.linalg.matrix_rank(vertices-vertices[0],tol=margin)==3:points.extend(rows)
    if not points:return False
    candidates=np.asarray(unique(points),dtype=float)
    for shadow in shadows:
        planes=np.asarray(shadow,dtype=float)
        candidates=candidates[np.any(candidates@planes[:,:3].T+planes[:,3]>margin,axis=1)]
        if not len(candidates):return False
    for point in candidates:
        witness=tuple(float(v) for v in point)
        if all(any(value(plane,witness)>margin for plane in shadow) for shadow in shadows):return True
    return False


def any_reachable_volume(compiled,shape,z,entity,origin,policy,cross_floors,*,floors_only=False,channel='effect',partial_blocks=True):
    """Existential continuous reachable overlap, including noncentral narrow slits."""
    p=entity['position'];f=entity['footprint']
    lo=max(z[0],p['z_u']);hi=min(z[1],p['z_u']+f['height_u'])
    if lo>hi:return False
    # The circumscribed target envelope and expanded area together have <=.5u
    # curve error. This cannot swallow a 50u slit or a narrow upper-body window.
    overlap=shape.buffer(.25,quad_segs=2).intersection(disk(xy(p),f['radius_u']+.25))
    if overlap.is_empty:return False
    pieces=shape_faces(overlap,lo,hi)
    if not pieces:return False
    min_dimension=max(dimension(piece) for piece in pieces)
    envelope=_ray_envelope(overlap,lo,hi,origin)
    shadows=_shadows(compiled,tuple(origin),policy,cross_floors,floors_only=floors_only,channel=channel,partial_blocks=partial_blocks,ray_envelope=envelope)
    if _strict_positive_witness(pieces,min_dimension,shadows):return True
    for shadow in shadows:
        pieces=[part for piece in pieces for part in subtract_shadow(piece,shadow,min_dimension)]
        if not pieces:return False
    return bool(pieces)
