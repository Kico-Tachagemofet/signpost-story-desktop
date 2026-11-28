"""Author modelling primitives. Routing/collision always remain in approved BQ.

Polygon operations construct explicit content geometry; invalid quantized outputs
are rejected, never repaired. Generated face adjacency follows actual shared edges.
"""
import copy
from fractions import Fraction
import math
from functools import reduce

from service import combat_space
import shapely as sh
from shapely import affinity
from shapely.geometry import Polygon,LineString,Point,box
from shapely.ops import nearest_points,split
from service.combat_space.geometry import rounded,plane_value
from service.combat_space.geometry import ring_error

from .dto import surface,position,connection


def parts(shape):
    if shape.is_empty:return []
    if shape.geom_type=='Polygon':return [shape]
    return [p for g in getattr(shape,'geoms',()) for p in parts(g)]


def source_shape(row):return Polygon(row['world_ring_mft'],row.get('world_holes_mft',[]))


def coords(ring):
    result=[]
    for x,y in list(ring.coords)[:-1]:
        p=(rounded(x),rounded(y))
        if not result or p!=result[-1]:result.append(p)
    if result and result[0]==result[-1]:result.pop()
    if len(result)<3:raise ValueError('Quantization collapsed an authored polygon')
    # Stable cyclic order and winding, without changing geometry.
    area=sum(a[0]*b[1]-b[0]*a[1] for a,b in zip(result,result[1:]+result[:1]))
    if area<0:result.reverse()
    at=min(range(len(result)),key=lambda i:result[i]);return result[at:]+result[:at]


def clean_polygon(shape):
    value=Polygon(coords(shape.exterior),[coords(r) for r in shape.interiors])
    if not value.is_valid or value.area<=0:raise ValueError('Invalid quantized author polygon; no automatic repair')
    return value


def exact_plane(points):
    (x0,y0,z0),(x1,y1,z1),(x2,y2,z2)=points
    d=(x1-x0)*(y2-y0)-(x2-x0)*(y1-y0)
    if d==0:raise ValueError('Degenerate authored face')
    a=(z1-z0)*(y2-y0)-(z2-z0)*(y1-y0)
    b=(x1-x0)*(z2-z0)-(x2-x0)*(z1-z0);c=z0*d-a*x0-b*y0
    if d<0:a,b,c,d=-a,-b,-c,-d
    common=reduce(math.gcd,(abs(a),abs(b),abs(c),d))
    exact=dict(a_num=a//common,b_num=b//common,c_num=c//common,denominator=d//common)
    if max(abs(exact['a_num']),abs(exact['b_num']),exact['denominator'])<=1000000:return exact
    # Author mesh coefficients must fit the closed approved HeightPlane limits.
    # This is a measured content representation approximation, not a change to
    # BQ's 1u predicate tolerance. Anchor one vertex and bound the other two.
    den=max(1,min(1000000,math.floor(999999/max(1,abs(a/d),abs(b/d)))))
    aa=rounded(a/d*den);bb=rounded(b/d*den);cc=z0*den-aa*x0-bb*y0
    approximation=dict(a_num=aa,b_num=bb,c_num=cc,denominator=den)
    error=max(abs(aa*x+bb*y+cc-z*den)/math.sqrt(aa*aa+bb*bb+den*den) for x,y,z in points)
    if error>.25:raise ValueError(f'Author plane representation error exceeds .25u: {error}')
    return approximation


def axis_plane(shape,a,b,z0,z1):
    a=tuple(Fraction(str(v)) for v in a);b=tuple(Fraction(str(v)) for v in b)
    dx,dy=b[0]-a[0],b[1]-a[1]
    projections=[(Fraction(str(x))-a[0])*dx+(Fraction(str(y))-a[1])*dy for x,y in list(shape.exterior.coords)[:-1]]
    lo,hi=min(projections),max(projections)
    if hi==lo:raise ValueError('Stair profile has no run')
    slope=Fraction(z1-z0,hi-lo);aa=slope*dx;bb=slope*dy;cc=Fraction(z0)-slope*(lo+a[0]*dx+a[1]*dy)
    denominator=math.lcm(aa.denominator,bb.denominator,cc.denominator)
    value=dict(a_num=int(aa*denominator),b_num=int(bb*denominator),c_num=int(cc*denominator),denominator=denominator)
    if max(abs(value['a_num']),abs(value['b_num']),value['denominator'])<=1000000:return value
    den=max(1,min(1000000,math.floor(999999/max(1,abs(float(aa)),abs(float(bb))))))
    ap,bp=rounded(float(aa)*den),rounded(float(bb)*den)
    anchor=min(list(shape.exterior.coords)[:-1],key=lambda q:(Fraction(str(q[0]))-a[0])*dx+(Fraction(str(q[1]))-a[1])*dy)
    cp=z0*den-ap*rounded(anchor[0])-bp*rounded(anchor[1])
    result=dict(a_num=ap,b_num=bp,c_num=cp,denominator=den)
    error=max(abs((ap*x+bp*y+cp)/den-float(aa*x+bb*y+cc))/math.sqrt(1+(ap/den)**2+(bp/den)**2) for x,y in list(shape.exterior.coords)[:-1])
    if error>.25:raise ValueError('Author axis-plane approximation exceeds .25u')
    return result


def paired_centerline(shape):
    cs=list(shape.exterior.coords)[:-1]
    if len(cs)%2:raise ValueError('Profile boundary needs explicit centreline; odd paired outline')
    line=[((cs[i][0]+cs[-1-i][0])/2,(cs[i][1]+cs[-1-i][1])/2) for i in range(len(cs)//2)]
    return LineString(line)


def profile_parts(shape,line,stations=()):
    """Compile author piecewise profile breakpoints into actual polygon faces."""
    distances=set(stations)
    distances.update(line.project(Point(p)) for p in list(line.coords)[1:-1])
    result=parts(shape);reach=max(shape.bounds[2]-shape.bounds[0],shape.bounds[3]-shape.bounds[1])*4+10000
    for distance in sorted(distances):
        if not 0<distance<line.length:continue
        p=line.interpolate(distance);a=line.interpolate(max(0,distance-1));b=line.interpolate(min(line.length,distance+1))
        dx,dy=b.x-a.x,b.y-a.y;length=math.hypot(dx,dy)
        if not length:continue
        nx,ny=-dy/length,dx/length
        cross=LineString([(p.x-nx*reach,p.y-ny*reach),(p.x+nx*reach,p.y+ny*reach)])
        result=[part for polygon in result for part in parts(split(polygon,cross))]
    return result


def rigid_gap(fixed,moving,target):
    pa,pb=nearest_points(fixed,moving);vx,vy=pb.x-pa.x,pb.y-pa.y
    length=math.hypot(vx,vy);ux,uy=vx/length,vy/length
    lo,hi=(-target*2,target*2)
    for _ in range(70):
        t=(lo+hi)/2;distance=fixed.distance(affinity.translate(moving,xoff=t*ux,yoff=t*uy))
        if distance<target:lo=t
        else:hi=t
    t=(lo+hi)/2;delta=(rounded(t*ux),rounded(t*uy))
    out=affinity.translate(moving,xoff=delta[0],yoff=delta[1])
    if abs(fixed.distance(out)-target)>1:raise ValueError('Integer author translation missed approved gap')
    return delta,{'target_gap_u':target,'before_minimum_u':rounded(fixed.distance(moving)),
                  'after_minimum_u':rounded(fixed.distance(out)),'dx_u':delta[0],'dy_u':delta[1]}


def translate_row(row,delta):
    q=copy.deepcopy(row);dx,dy=delta
    for field in ('world_ring_mft','world_polyline_mft'):
        if field in q:q[field]=[[x+dx,y+dy] for x,y in q[field]]
    if 'world_holes_mft'in q:q['world_holes_mft']=[[[x+dx,y+dy] for x,y in h] for h in q['world_holes_mft']]
    return q


class FloorBook:
    def __init__(self,map_id):
        self.map_id=map_id;self.surfaces=[];self.features={};self.shapes={};self.face_feature={}

    def _add(self,logical,layer,shape,*,z=0,height_plane=None,modes=('walk',),blocks=('movement','vision','effect'),label='',provenance='SOURCE_TRACE',private=False):
        polygons=sorted(parts(shape),key=lambda p:(p.bounds,p.area));created=[]
        feature=self.features.setdefault(logical,{'source_id':logical,'label':label or logical,'layer':layer,
            'surface_ids':[],'provenance':provenance,'private':private})
        for poly in polygons:
            poly=clean_polygon(poly);sid=f'{self.map_id}.{logical}'
            if feature['surface_ids'] or len(polygons)>1:sid+=f'.p{len(feature["surface_ids"]):03d}'
            value=surface(sid,layer,coords(poly.exterior),holes=[coords(r) for r in poly.interiors],
                          z=z,height_plane=height_plane,modes=modes,blocks=blocks)
            self.surfaces.append(value);self.shapes[sid]=poly;self.face_feature[sid]=logical
            feature['surface_ids'].append(sid);created.append(value)
        return created

    def flat(self,logical,layer,shape,z,**kwargs):return self._add(logical,layer,shape,z=z,**kwargs)

    def planar(self,logical,layer,shape,p,**kwargs):return self._add(logical,layer,shape,height_plane=p,**kwargs)

    def mesh(self,logical,layer,shape,zfun,**kwargs):
        triangles=[]
        for p in parts(shape):
            p=clean_polygon(p)
            triangles.extend(parts(sh.constrained_delaunay_triangles(p)))
        triangles.sort(key=lambda p:coords(p.exterior));created=[]
        for poly in triangles:
            poly=clean_polygon(poly);cs=coords(poly.exterior)
            p=exact_plane([(x,y,rounded(zfun(x,y))) for x,y in cs])
            created.extend(self.planar(logical,layer,poly,p,**kwargs))
        return created

    def face_at(self,logical,point):
        choices=[s for s in self.surfaces if self.face_feature[s['surface_id']]==logical and self.shapes[s['surface_id']].distance(Point(point))<=1]
        if not choices:raise ValueError(f'Authored point outside feature {logical}: {point}')
        return min(choices,key=lambda s:s['surface_id'])

    def replace_shape(self,logical,shape,*,triangulate=False):
        old=[s for s in self.surfaces if self.face_feature[s['surface_id']]==logical]
        if not old:raise ValueError('Missing floor '+logical)
        if any(s['height_plane']!=old[0]['height_plane'] for s in old):raise ValueError('Only one-plane authored floor can be partitioned')
        info=copy.deepcopy(self.features[logical]);surface=old[0]
        ids=set(info['surface_ids']);self.surfaces=[s for s in self.surfaces if s['surface_id'] not in ids]
        for sid in ids:del self.shapes[sid];del self.face_feature[sid]
        del self.features[logical]
        pieces=parts(sh.constrained_delaunay_triangles(shape)) if triangulate else parts(shape)
        for poly in sorted(pieces,key=lambda p:coords(p.exterior)):
            self.planar(logical,info['layer'],poly,surface['height_plane'],modes=surface['traversal_modes'],blocks=surface['floor_blocks'],
                        label=info['label'],provenance=info['provenance'],private=info['private'])

    def cut_flat(self,logical,cut,z):
        """Existing physical stair footprint owns its existing overlapping area."""
        old=[s for s in self.surfaces if self.face_feature[s['surface_id']]==logical]
        info=copy.deepcopy(self.features[logical]);values=[];removed=0
        for s in old:
            p=self.shapes[s['surface_id']];hp=s['height_plane']
            if hp['a_num']==hp['b_num']==0 and abs(hp['c_num']/hp['denominator']-z)<1e-8:
                out=p.difference(cut);removed+=p.area-out.area
            else:out=p
            values.extend((s,part) for part in parts(out))
        if removed==0:return 0
        ids=set(info['surface_ids']);self.surfaces=[s for s in self.surfaces if s['surface_id'] not in ids]
        for sid in ids:del self.shapes[sid];del self.face_feature[sid]
        del self.features[logical]
        for s,p in values:
            self.planar(logical,s['layer_id'],p,s['height_plane'],modes=s['traversal_modes'],blocks=s['floor_blocks'],
                        label=info['label'],provenance=info['provenance'],private=info['private'])
        return removed

    def adjacency(self):
        result=[]
        # Content seams follow actual shared geometry. No grid or authored dense landmarks.
        for i,a in enumerate(self.surfaces):
            if not a['traversal_modes']:continue
            for b in self.surfaces[i+1:]:
                common=set(a['traversal_modes'])&set(b['traversal_modes'])
                if not common:continue
                meet=self.shapes[a['surface_id']].intersection(self.shapes[b['surface_id']])
                if meet.is_empty:continue
                cs=sh.get_coordinates(meet)
                if len(cs)<2:continue
                if not all(abs(plane_value(a['height_plane'],x,y)-plane_value(b['height_plane'],x,y))<=1 for x,y in cs):continue
                candidates=list(getattr(meet,'geoms',[meet]))
                candidate=max(candidates,key=lambda p:(p.area,p.length))
                p=candidate.representative_point() if candidate.area else candidate.interpolate(.5,normalized=True)
                # A rational shared edge need not contain an integer midpoint.
                # Choose actual integer points inside the two original faces,
                # rather than round a point outside one face or widen a polygon.
                def inside(surface):
                    shape=self.shapes[surface['surface_id']];x,y=rounded(p.x),rounded(p.y)
                    choices=[(xx,yy) for xx in range(x-2,x+3) for yy in range(y-2,y+3)
                             if shape.covers(Point(xx,yy))]
                    if not choices:return None
                    return min(choices,key=lambda c:((c[0]-p.x)**2+(c[1]-p.y)**2,c))
                ac,bc=inside(a),inside(b)
                if ac is None or bc is None:continue
                pa,pb=position(a,*ac),position(b,*bc)
                if ac==bc and pa['z_u']!=pb['z_u']:continue
                mode=next(m for m in ('walk','swim','climb') if m in common)
                result.append(connection(f'seam.{len(result):04d}',pa,pb,mode=mode))
        return result
