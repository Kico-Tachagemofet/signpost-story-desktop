"""Real supported end caps for already authored piecewise stair/path profiles."""
import math
import copy
import shapely as sh
from shapely.geometry import LineString,Point,Polygon
from service.combat_space.geometry import rounded,height
from .geometry_compile import coords,parts
from .structures import feature_shape,nearest_anchor


def _cap(c,key,end):
    info=c.extra_metadata['profile_geometry'][key];line=LineString(info['centerline_u'])
    points=list(line.coords);p=points[-1] if end else points[0]
    q=points[-2] if end else points[1];dx,dy=p[0]-q[0],p[1]-q[1]
    length=math.hypot(dx,dy);ux,uy=dx/length,dy/length;nx,ny=-uy,ux
    shape=feature_shape(c,key)
    vertices=sh.get_coordinates(shape)
    near=[(x,y) for x,y in vertices if abs((x-p[0])*ux+(y-p[1])*uy)<=2]
    if len(near)<2:raise ValueError('Missing physical profile cap '+key)
    a=min(near,key=lambda v:(v[0]-p[0])*nx+(v[1]-p[1])*ny)
    b=max(near,key=lambda v:(v[0]-p[0])*nx+(v[1]-p[1])*ny)
    return (a,b),p,(ux,uy),info['endpoints_z_u'][int(end)]


def _landing(c,key,end):
    cap,p,(ux,uy),z=_cap(c,key,end)
    poly=Polygon([cap[0],cap[1],(cap[1][0]+ux*2500,cap[1][1]+uy*2500),(cap[0][0]+ux*2500,cap[0][1]+uy*2500)])
    logical='landing.'+key+('.end' if end else '.start')
    face=next(s for s in c.book.surfaces if s['surface_id'] in c.book.features[key]['surface_ids'])
    c.book.flat(logical,face['layer_id'],poly,z,label=c.book.features[key]['label']+'接平台',provenance='EXACT_PROFILE_CAP_CONTINUATION_NOT_TELEPORT')
    return logical,poly,z,cap


def compile_profile_joins(c):
    if c.map_id!='dragons_rest':return
    joins=[('lower_east','lower_east_stairs',False,'lower_plaza'),
        ('east_bend','lower_east_stairs',True,'east_switchback'),
        ('upper_bend','east_switchback',True,'upper_path'),
        ('upper_temple_route','upper_switchback',False,'upper_path'),
        ('temple_bend','upper_switchback',True,'temple_path'),
        ('shore_lower','shore_path',True,'lower_plaza')]
    made={}
    for source,key,end,other in joins:
        if (key,end) not in made:made[key,end]=_landing(c,key,end)
        landing,shape,z,cap=made[key,end]
        if other in c.extra_metadata['profile_geometry']:
            # Two existing profiles meet via real flat terminal landing faces.
            if (other,False) not in made:made[other,False]=_landing(c,other,False)
            dest,dshape,dz,dcap=made[other,False]
            if dz!=z:raise ValueError('Source profile heights do not close')
            bridge=sh.union_all([shape,dshape]).convex_hull
        else:
            row=next(a for a in c.author['connections'] if a['id']==source)
            sourcepoint=row['world_endpoints_mft'][0 if row['from_surface']==other else 1]
            anchor=nearest_anchor(c,other,sourcepoint,2500)
            if abs(anchor['z_u']-z)>1:
                faces=[s for s in c.book.surfaces if s['surface_id'] in c.book.features[other]['surface_ids'] and s['height_plane']['a_num']==s['height_plane']['b_num']==0 and height(s['height_plane'],0,0)==z]
                if not faces:raise ValueError('No matching actual path landing '+source)
                candidate=min(faces,key=lambda s:c.book.shapes[s['surface_id']].distance(Point(sourcepoint)))
                p=c.book.shapes[candidate['surface_id']].representative_point();anchor=nearest_anchor(c,other,(p.x,p.y))
            dx,dy=cap[1][0]-cap[0][0],cap[1][1]-cap[0][1];length=math.hypot(dx,dy);nx,ny=dx/length*2500,dy/length*2500
            bridge=sh.union_all([shape,LineString([(anchor['x_u']-nx,anchor['y_u']-ny),(anchor['x_u']+nx,anchor['y_u']+ny)]).buffer(1,cap_style='flat')]).convex_hull
            # Remove only the already-modelled elevated profile overlap from
            # its terminal level floor. No unchanged hidden floor is ignored.
            removed=c.book.cut_flat(other,feature_shape(c,key),z)
            if removed:c.corrections.append({'classification':'AUTHOR_PROFILE_OVERLAP_PARTITION','source_connection':source,'floor':other,'profile':key,'removed_area_square_u':rounded(removed)})
        # A flat landing must stop at the physical sloped profile cap, not
        # overlap and conceal the rising profile beneath an invented slab.
        profiles=[feature_shape(c,k) for k in (key,other) if k in c.extra_metadata['profile_geometry']]
        bridge=bridge.difference(sh.union_all(profiles))
        face=next(s for s in c.book.surfaces if s['surface_id'] in c.book.features[landing]['surface_ids'])
        c.book.flat('join.'+source,face['layer_id'],bridge,z,label='原路径接面',provenance='SOURCE_ANNOTATED_JOIN_REAL_FLOOR')
        audit=next(a for a in c.connection_audit if a['source_id']==source)
        audit.update(status='REAL_PROFILE_LANDINGS_AND_GEOMETRIC_SEAMS',profile=key,landing_features=[landing,'join.'+source],height_u=z)
