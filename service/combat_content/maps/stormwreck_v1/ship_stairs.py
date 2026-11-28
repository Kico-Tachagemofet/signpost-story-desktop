"""5ft source companionways with physical treads/landings, not teleport edges."""
import copy
import math
import shapely as sh
from shapely.geometry import box,LineString,Polygon
from .geometry_compile import axis_plane,coords,parts
from .structures import feature_shape
from .dto import position,connection


def _flight(c,key,a,b,za,zb,layer,mode='walk'):
    p=LineString([a,b]).buffer(2500,cap_style='flat',join_style='mitre')
    c.book.planar(key,layer,p,axis_plane(p,a,b,za,zb),modes=(mode,),label='舱梯',provenance='AUTHOR_COMPANIONWAY_WITH_APPROVED5FT_WIDTH')
    return p


def compile_ship_stairs(c):
    if c.map_id!='compass_rose':return
    models=[]
    # Existing visible openings are retained. The two descending companionways
    # are staggered within the existing C8 opening and have8ft vertical spacing.
    for source,center,y0,z0,layer,mode in [('main_lower_stair',33098,15775,8000,'main_lower_stair','walk'),
                                        ('lower_hold_stair',31691,10704,0,'lower_hold_stair','swim')]:
        y1=y0+1443;y2=y0+4788
        first=_flight(c,'stairs.'+source+'.upper',(center,y0),(center,y1),z0,z0-6000,layer,mode)
        second=_flight(c,'stairs.'+source+'.lower',(center,y1),(center,y2),z0-6000,z0-8000,layer,mode)
        top_key='stairs.'+source+'.top';bottom_key='stairs.'+source+'.bottom'
        c.book.flat(top_key,layer,box(center-2500,y0-2500,center+2500,y0),z0,
                    label='舱梯上接台',provenance='EXACT_PHYSICAL_COMPANIONWAY_CAP')
        c.book.flat(bottom_key,layer,box(center-2500,y2,center+2500,y2+2500),z0-8000,modes=(mode,),
                    label='舱梯下接台',provenance='EXACT_PHYSICAL_COMPANIONWAY_CAP')
        if mode=='swim':
            # Exact zero-distance land→water identity change; only an explicit
            # swim capability/mode can enter the submerged stair stratum.
            top=c.book.face_at(top_key,(center,y0));water=c.book.face_at('stairs.'+source+'.upper',(center,y0))
            c.extra_connections.append(connection(c.map_id+'.water_entry.'+source,position(top,center,y0),position(water,center,y0),mode='swim'))
        audit=next(q for q in c.connection_audit if q['source_id']==source)
        audit.update(status='PHYSICAL5FT_COMPANIONWAY_STAGGERED_IN_EXISTING_OPENINGS',
            compiled_profile_u=[[center,y0,z0],[center,y1,z0-6000],[center,y2,z0-8000]],
            actual_top_feature=top_key,actual_bottom_feature=bottom_key,source_footprints_and_holes_unchanged=True)
        models.append(copy.deepcopy(audit))
    for source,a,b,upper,room in [('aft_steps',(23627,4754),(16655,4754),'quarterdeck','captain'),
                                  ('fore_steps',(53556,4754),(61092,4754),'forecastle','crew')]:
        profile=_flight(c,'stairs.'+source,a,b,8000,16000,'upper_access')
        old=feature_shape(c,upper);removed=c.book.cut_flat(upper,profile,16000)
        c.ceiling_cuts.setdefault(16000,[]).append(profile)
        ux=1 if b[0]>a[0] else -1
        c.book.flat('stairs.'+source+'.low','main',box(min(a[0],a[0]-ux*2500),2254,max(a[0],a[0]-ux*2500),7254),8000,label='上甲板梯下平台',provenance='SOURCE_STAIR_CAP')
        c.book.flat('stairs.'+source+'.high','upper',box(min(b[0],b[0]+ux*2500),2254,max(b[0],b[0]+ux*2500),7254),16000,label='上甲板梯上平台',provenance='SOURCE_STAIR_CAP')
        c.corrections.append({'classification':'AUTHOR5FT_SOURCE_STAIRWELL_COMPILATION','source_id':source,
            'source_annotated_endpoints_u':next(q['world_endpoints_mft'] for q in c.author['connections'] if q['id']==source),
            'compiled_profile_u':[[*a,8000],[*b,16000]],'source_upper_floor_ring_u':[list(p) for p in coords(old.exterior)],
            'compiled_upper_floor_rings_u':[[list(p) for p in coords(s.exterior)] for s in parts(feature_shape(c,upper))],
            'removed_stairwell_area_square_u':round(removed),'width_u':5000,'rise_u':8000,
            'source_room_body_unchanged':True,'source_roof_slot_matches_real_stair_floor':room})
        audit=next(q for q in c.connection_audit if q['source_id']==source)
        audit.update(status='REAL5FT_UPPER_STAIR_FLOOR_SLOT_AND_CAPS',compiled_profile_u=[[*a,8000],[*b,16000]])
        # The actual staircase cuts the3ft rail at its physical entry, with
        # finite source rail height; the opening does not remove unrelated walls.
        c.wall_apertures.append((source,profile.buffer(4,join_style='mitre'),8000,11000))
    c.extra_metadata['ship_companionways']=models
