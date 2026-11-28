"""Source B2/B4 elevation transitions built as real finite floors."""
import math
import copy
import shapely as sh
from shapely.geometry import LineString,box,Polygon,Point
from .geometry_compile import axis_plane,coords,parts
from .structures import feature_shape,nearest_anchor


def _end_landing(c,key,p,normal,out,z,layer,width=5000):
    nx,ny=normal;ux,uy=out
    shape=Polygon([(p[0]-nx*width/2,p[1]-ny*width/2),(p[0]+nx*width/2,p[1]+ny*width/2),
        (p[0]+nx*width/2+ux*2500,p[1]+ny*width/2+uy*2500),(p[0]-nx*width/2+ux*2500,p[1]-ny*width/2+uy*2500)])
    c.book.flat(key,layer,shape,z,label='石阶接平台',provenance='SOURCE_STAIR_REAL_END_CAP')
    return shape


def compile_cave_stairs(c):
    if c.map_id!='seagrow':return
    row=next(r for r in c.author['connections'] if r['id']=='b2_raise')
    a=nearest_anchor(c,'farm_lower',row['world_endpoints_mft'][0],2500)
    b=nearest_anchor(c,'farm_upper',row['world_endpoints_mft'][1],2500)
    p,q=(a['x_u'],a['y_u']),(b['x_u'],b['y_u']);dx,dy=q[0]-p[0],q[1]-p[1];length=math.hypot(dx,dy);ux,uy=dx/length,dy/length;nx,ny=-uy,ux
    profile=LineString([p,q]).buffer(2500,cap_style='flat',join_style='mitre')
    original=sh.union_all([feature_shape(c,'farm_lower'),feature_shape(c,'farm_upper')])
    removed={sid:c.book.cut_flat(sid,profile,z) for sid,z in [('farm_lower',0),('farm_upper',10000)]}
    c.book.planar('stairs.b2_raise','lower_upper_stair',profile,axis_plane(profile,p,q,0,10000),label='菌圃上下石阶',provenance='SOURCE_STAIR_APPROVED0_TO10_FT')
    _end_landing(c,'stairs.b2_raise.low',p,(nx,ny),(-ux,-uy),0,'lower')
    _end_landing(c,'stairs.b2_raise.high',q,(nx,ny),(ux,uy),10000,'upper')
    c.corrections.append({'classification':'AUTHOR_SOURCE_B2_REAL_STAIR_FOOTPRINT','source_connection':'b2_raise',
        'source_endpoints_u':copy.deepcopy(row['world_endpoints_mft']),'compiled_endpoints_u':[a,b],
        'ring_u':list(map(list,coords(profile.exterior))),'width_u':5000,'rise_u':10000,
        'partitioned_existing_floor_area_square_u':{k:round(v) for k,v in removed.items()},
        'outside_source_room_union_area_square_u':round(profile.difference(original).area)})
    audit=next(r for r in c.connection_audit if r['source_id']=='b2_raise');audit.update(status='REAL5FT_STAIR_PROFILE_AND_END_CAPS',compiled_profile_u=[[*p,0],[*q,10000]])
    # The existing B4 stair trace is wider than5ft. Preserve it and join its
    # actual10ft north cap to the separately traced circle at the same height.
    key='circle_larder_stair';shape=feature_shape(c,key);xmin,ymin,xmax,ymax=shape.bounds;x=(xmin+xmax)/2;width=xmax-xmin
    c.book.cut_flat('larder',shape,0)
    _end_landing(c,'stairs.larder_circle.low',(x,ymax),(1,0),(0,1),0,'lower',width)
    a=nearest_anchor(c,'circle',(x,ymin),3000)
    cap=LineString([(xmin,ymin),(xmax,ymin)]);dx,dy=a['x_u']-x,a['y_u']-ymin;ll=math.hypot(dx,dy);nx,ny=-dy/ll*2500,dx/ll*2500
    end=LineString([(a['x_u']-nx,a['y_u']-ny),(a['x_u']+nx,a['y_u']+ny)])
    landing=sh.union_all([cap,end]).convex_hull.difference(shape)
    c.book.flat('stairs.larder_circle.high','interior',landing,10000,label='菌环石阶接面',provenance='SOURCE_ANNOTATED_CAP_TO_REAL_ROOM')
    c.wall_apertures.append(('larder_circle',landing.buffer(4,join_style='mitre'),10000,15000))
    audit=next(r for r in c.connection_audit if r['source_id']=='larder_circle');audit.update(status='REAL_EXISTING_STAIR_TRACE_AND_CAPS',
        actual_cap_heights_u=[0,10000],compiled_upper_anchor=a)
