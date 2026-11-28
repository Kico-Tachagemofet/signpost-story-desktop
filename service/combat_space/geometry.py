"""Planar primitives plus explicit rational height / 3D clipping.

Public coordinates stay integer 1/1000ft. GEOS doubles are private; no set_precision,
make_valid or buffer(0) repair is used. Curves use <= 0.25u chord error, leaving
room for integer serialization. Predicate tolerance is independently 1u.
"""
from fractions import Fraction
import math

import shapely as sh
from shapely.geometry import Point, Polygon, LineString, box
from shapely.validation import explain_validity

TOL = 1
CURVE_ERROR = .25


def rounded(value):
    if isinstance(value, Fraction):
        sign = -1 if value < 0 else 1
        q, r = divmod(abs(value.numerator), value.denominator)
        return sign * (q + (2*r >= value.denominator))
    if not math.isfinite(value):
        raise ValueError('NONFINITE_GEOMETRY')
    return int(math.floor(value+.5)) if value >= 0 else -int(math.floor(-value+.5))


def xy(p): return p['x_u'], p['y_u']
def xyz(p): return p['x_u'], p['y_u'], p['z_u']


def height(plane, x, y):
    return rounded(Fraction(plane['a_num']*x+plane['b_num']*y+plane['c_num'], plane['denominator']))


def plane_value(plane, x, y):
    return (plane['a_num']*x+plane['b_num']*y+plane['c_num']) / plane['denominator']


def plane_residual(plane,p):
    return plane['a_num']*p['x_u']+plane['b_num']*p['y_u']+plane['c_num']-plane['denominator']*p['z_u']


def on_plane(plane,p,tolerance=TOL):
    residual=plane_residual(plane,p)
    normal_squared=plane['a_num']**2+plane['b_num']**2+plane['denominator']**2
    return residual*residual<=tolerance*tolerance*normal_squared


def signed_plane_distance(plane,p):
    return plane_residual(plane,p)/math.sqrt(plane['a_num']**2+plane['b_num']**2+plane['denominator']**2)


def quad_segments(radius):
    if radius <= CURVE_ERROR: return 2
    return max(2, math.ceil(math.pi/(4*math.acos(1-CURVE_ERROR/radius))))


def disk(center, radius):
    return Point(center).buffer(radius, quad_segs=quad_segments(radius))


def polygon(ring, holes=()):
    return Polygon([xy(p) for p in ring], [[xy(p) for p in r] for r in holes])


def ring_error(ring):
    coords = [xy(p) for p in ring]
    if len(set(coords)) != len(coords): return 'Repeated vertices are not an implicit ring closure'
    if any(a == b for a, b in zip(coords, coords[1:]+coords[:1])): return 'Zero length edge'
    if not Polygon(coords).is_valid: return explain_validity(Polygon(coords))
    if Polygon(coords).area == 0: return 'Zero area ring'
    return None


def area_shape(area):
    """Return planar shape, closed height interval and declared layer.

    Cube origin is its minimum x/y/z corner; line has flat end caps; direction is
    counterclockwise from +world-x in millidegrees. No image coordinates enter here.
    """
    shape = area['shape']
    if shape == 'circle':
        g = disk(xy(area['center']), area['radius_u']); layer = area['center']['layer_id']
    elif shape == 'cone':
        o = xy(area['origin']); length = area['length_u']
        angle = math.radians(area['angle_mdeg']/1000)
        mid = math.radians(area['direction_mdeg']/1000)
        count = max(1, math.ceil(angle/max(1e-9, 2*math.acos(max(-1,1-CURVE_ERROR/length)))))
        if area['angle_mdeg'] == 360000:
            g = disk(o,length)
        else:
            arc = [(o[0]+length*math.cos(mid-angle/2+angle*i/count),
                    o[1]+length*math.sin(mid-angle/2+angle*i/count)) for i in range(count+1)]
            g = Polygon([o,*arc])
        layer = area['origin']['layer_id']
    elif shape == 'line':
        a,b=xy(area['start']),xy(area['end']); width=area['width_u']
        g = disk(a,width/2) if a == b else LineString([a,b]).buffer(width/2,cap_style='flat')
        layer=area['start']['layer_id']
    elif shape == 'polygon':
        g=polygon(area['vertices']);layer=area['layer_id']
    elif shape == 'cube':
        o=area['origin'];e=area['edge_u'];g=box(o['x_u'],o['y_u'],o['x_u']+e,o['y_u']+e)
        return g,(o['z_u'],o['z_u']+e),o['layer_id']
    else:
        raise ValueError('UNSUPPORTED_AREA')
    return g,(area['z_min_u'],area['z_max_u']),layer


def scalar_interval(start,end,lower,upper,*,tolerance=TOL):
    """Parameter interval in [0,1] where a linearly varying scalar is closed-in."""
    lower-=tolerance;upper+=tolerance
    if start == end: return (0.,1.) if lower <= start <= upper else None
    a,b=(lower-start)/(end-start),(upper-start)/(end-start)
    lo,hi=max(0.,min(a,b)),min(1.,max(a,b))
    return (lo,hi) if lo <= hi+1e-12 else None


def interpolate(a,b,t,*,surface=None):
    if t<=0:return dict(a)
    if t>=1:return dict(b)
    result = {k:rounded(a[k]+(b[k]-a[k])*t) for k in ('x_u','y_u','z_u')}
    if surface:
        result['z_u']=height(surface['height_plane'],result['x_u'],result['y_u'])
    if a['surface_id']==b['surface_id'] and a['layer_id']==b['layer_id']:
        result['surface_id']=a['surface_id'];result['layer_id']=a['layer_id']
    else:
        # A flight/climb/jump or connector interior is not grounded merely
        # because its source endpoint was. Only an explicit common supporting
        # face (above/below) can justify a surface identity. Preserve the air
        # endpoint's declared layer when one is provided; never consult hidden
        # current geometry to invent support while resuming a stored path.
        result['surface_id']=None
        result['layer_id']=b['layer_id'] if b['surface_id'] is None else a['layer_id']
    if surface:
        result['surface_id']=surface['surface_id'];result['layer_id']=surface['layer_id']
    return result


def clip_line(a,b,lo,hi):
    return LineString([(a[0]+(b[0]-a[0])*lo,a[1]+(b[1]-a[1])*lo),
                       (a[0]+(b[0]-a[0])*hi,a[1]+(b[1]-a[1])*hi)])


def line_intervals(a,b,shape):
    """Closed positive-length overlap intervals; tangency is a zero interval."""
    a,b=tuple(a),tuple(b)
    line=LineString([a,b]);length=line.length
    if length == 0: return [(0.,1.)] if shape.covers(Point(a)) else []
    hit=line.intersection(shape)
    parts=list(hit.geoms) if hasattr(hit,'geoms') else [hit]
    intervals=[]
    for part in parts:
        if part.is_empty: continue
        if part.geom_type == 'Point':
            t=line.project(part)/length;intervals.append((t,t))
        elif part.geom_type in ('LineString','LinearRing'):
            ts=[line.project(Point(c))/length for c in part.coords]
            intervals.append((min(ts),max(ts)))
    return sorted(intervals)


def intersect_intervals(a,b):
    lo,hi=max(a[0],b[0]),min(a[1],b[1])
    return (lo,hi) if lo <= hi+1e-12 else None


def prism_hit(a,b,shape,zmin,zmax,*,vertical_tolerance=TOL):
    z=scalar_interval(a[2],b[2],zmin,zmax,tolerance=vertical_tolerance)
    if z is None: return None
    hits=[intersect_intervals(i,z) for i in line_intervals(a[:2],b[:2],shape)]
    hits=[i for i in hits if i is not None]
    return min(hits,key=lambda x:x[0]) if hits else None


def floor_hit(a,b,surface,shape):
    plane=surface['height_plane']
    d0=a[2]-plane_value(plane,a[0],a[1]);d1=b[2]-plane_value(plane,b[0],b[1])
    normal_scale=math.sqrt(plane['a_num']**2+plane['b_num']**2+plane['denominator']**2)/plane['denominator']
    if abs(d0)<=normal_scale*TOL:d0=0.
    if abs(d1)<=normal_scale*TOL:d1=0.
    if abs(d0-d1)<1e-12: return None  # lying along a floor is not crossing it
    t=d0/(d0-d1)
    if t < -1e-10 or t > 1+1e-10:return None
    # Aiming at the TOP of a supporting floor from above is legal. Approaching
    # its underside from below is blocked even if the aim happens to be z=plane.
    if t<=1e-10 and d1>=0:return None
    if t>=1-1e-10 and d0>=0:return None
    t=max(0.,min(1.,t))
    p=Point(a[0]+(b[0]-a[0])*t,a[1]+(b[1]-a[1])*t)
    return t if shape.covers(p) else None


def distance_3d(a,b): return rounded(math.dist(xyz(a),xyz(b)))


def cylinder_distance(a,b):
    pa,pb=a['position'],b['position'];fa,fb=a['footprint'],b['footprint']
    horizontal=max(0.,math.dist(xy(pa),xy(pb))-fa['radius_u']-fb['radius_u'])
    vertical=max(0,pa['z_u']-(pb['z_u']+fb['height_u']),pb['z_u']-(pa['z_u']+fa['height_u']))
    return rounded(math.hypot(horizontal,vertical))


def segment_circle_intervals(a,b,center,radius):
    """Analytic circular boundaries avoid curve approximation changing tangencies."""
    dx,dy=b[0]-a[0],b[1]-a[1];px,py=a[0]-center[0],a[1]-center[1]
    aa=dx*dx+dy*dy;bb=2*(px*dx+py*dy);cc=px*px+py*py-radius*radius
    if aa == 0: return [(0.,1.)] if cc <= 0 else []
    delta=bb*bb-4*aa*cc
    if delta < 0: return []
    root=math.sqrt(max(0,delta));lo=max(0.,(-bb-root)/(2*aa));hi=min(1.,(-bb+root)/(2*aa))
    return [(lo,hi)] if lo <= hi else []

