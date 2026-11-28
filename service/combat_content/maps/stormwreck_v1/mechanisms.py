"""Physical mechanism states and source trajectories, never action execution."""
import math
import copy
from fractions import Fraction
from shapely.geometry import LineString,box
from shapely import affinity
from service.combat_space.geometry import rounded
from .structures import nearest_anchor


def compile_mechanisms(c):
    if c.map_id!='observatory':return
    profile=c.proposal['connection_and_section_profiles'][0]
    a,b=profile['path_centerline_mft'];t=Fraction(c.state.get('lift_progress_milli',0),1000)
    x,y,z=[rounded(Fraction(aa)+(bb-aa)*t) for aa,bb in zip(a,b)]
    angle=math.degrees(math.atan2(b[1]-a[1],b[0]-a[0]))
    platform=affinity.rotate(box(x-2500,y-2500,x+2500,y+2500),angle,origin=(x,y))
    c.book.flat('tower_lift_platform','lift_carrier',platform,z,label='高塔滑轮载台',provenance='APPROVED5FT_LIFT_SOURCE_PROFILE')
    source=next(q for q in c.author['connections'] if q['id']=='tower_lift')
    source_a=nearest_anchor(c,'rotunda',source['world_endpoints_mft'][0])
    entry=LineString([(source_a['x_u'],source_a['y_u']),(a[0],a[1]),(b[0],b[1])]).buffer(2504,cap_style='square',join_style='mitre')
    c.wall_apertures.append(('tower_lift',entry,30000,21000))
    c.dynamic_hooks.append({'id':'tower_lift','kind':'dynamic_carrier','source_profile':copy.deepcopy(profile),
        'current_position_u':[x,y,z],'progress_milli':c.state.get('lift_progress_milli',0),
        'condition':'selected paid operation from trusted K3, not free walking',
        'capacity_and_operation':'UNBOUND_K3_REQUIRED'})
    c.extra_metadata['tower_lift_model']={'profile_u':[a,b],'width_u':5000,'platform_rotation_degrees':angle,
        'physical_entry_apertures':True,'approved_fixed_floor_notch':True,'reference_headroom_u':6000}
