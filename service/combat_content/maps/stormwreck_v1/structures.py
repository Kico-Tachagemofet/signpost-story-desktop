"""Source-derived portals, finite walls, physical ceilings and active regions.

These functions author content. They never route, decide visibility, charge an
action, or substitute a second runtime geometry implementation for approved BQ.
"""
import copy
import math

import shapely as sh
from shapely.geometry import Point,LineString,Polygon,box
from shapely.ops import nearest_points
from service.combat_space.geometry import height,rounded,line_intervals
from service.combat_space.policies import Policies,SightPolicy,RegionalAmbient,PenetrationPolicy,RegionPropagation
from service.combat_rules.validator import fingerprint

from .dto import CHANNELS,ring,position
from .geometry_compile import source_shape,parts,coords,clean_polygon,exact_plane


def feature_shape(c,key):
    return sh.union_all([c.book.shapes[sid] for sid in c.book.features[key]['surface_ids']])


def nearest_anchor(c,key,source,clearance=0):
    shape=feature_shape(c,key);inner=shape.buffer(-clearance,join_style='mitre') if clearance else shape
    if inner.is_empty:inner=shape
    point=Point(source)
    if not inner.covers(point):point=nearest_points(inner,point)[0]
    # Keep the original trace in connection_audit. No hidden snap survives as
    # an unexplained endpoint: every integer candidate lies on its actual face.
    xx,yy=rounded(point.x),rounded(point.y)
    choices=[]
    for x in range(xx-3,xx+4):
        for y in range(yy-3,yy+4):
            if not shape.covers(Point(x,y)):continue
            for sid in c.book.features[key]['surface_ids']:
                if c.book.shapes[sid].covers(Point(x,y)):
                    s=next(s for s in c.book.surfaces if s['surface_id']==sid)
                    choices.append(((x-source[0])**2+(y-source[1])**2,s,x,y))
    if not choices:raise ValueError('No representable real anchor: '+key)
    _,s,x,y=min(choices,key=lambda q:(q[0],q[1]['surface_id'],q[2],q[3]))
    return position(s,x,y)


def compile_flat_portals(c):
    c.wall_apertures=[]
    if c.map_id=='dragons_rest':
        c.wall_apertures.append(('winch_loading',box(233964,50815,238964,55815),50000,7000))
    for row in c.author['connections']:
        akey,bkey=row['from_surface'],row['to_surface'];kind=row['kind']
        audit={'source_id':row['id'],'kind':kind,'source_endpoints_u':copy.deepcopy(row['world_endpoints_mft']),
               'from_feature':akey,'to_feature':bkey,'condition':row['condition_annotation']}
        c.connection_audit.append(audit)
        if bkey is None:
            c.exit_metadata.append(copy.deepcopy(audit));audit['status']='EXTERNAL_OR_DYNAMIC_HOOK'
            continue
        if akey not in c.book.features or bkey not in c.book.features:
            audit['status']='CONDITIONAL_OR_TRAJECTORY';continue
        a=nearest_anchor(c,akey,row['world_endpoints_mft'][0])
        b=nearest_anchor(c,bkey,row['world_endpoints_mft'][1])
        audit['compiled_initial_anchors']=[a,b]
        if kind not in ('door','open_portal','walk_bridge') or a['z_u']!=b['z_u']:
            audit['status']='PHYSICAL_PROFILE_OR_TRAJECTORY';continue
        width=4000 if c.map_id=='compass_rose' and kind=='door' else 5000
        if kind=='walk_bridge':
            # The actual separately traced bridge remains the floor; source
            # annotations merely identify its endpoints, not a teleport edge.
            audit['status']='TRACED_BRIDGE_AND_GEOMETRIC_SEAMS'
            c.wall_apertures.append((row['id'],LineString([(a['x_u'],a['y_u']),(b['x_u'],b['y_u'])]).buffer(width/2+4,cap_style='square'),a['z_u'],15000))
            continue
        aa=a;bb=b
        line=LineString([(aa['x_u'],aa['y_u']),(bb['x_u'],bb['y_u'])])
        existing=sh.union_all([feature_shape(c,akey),feature_shape(c,bkey)])
        spans=line_intervals((aa['x_u'],aa['y_u']),(bb['x_u'],bb['y_u']),existing)
        gaps=[];previous=0
        for lo,hi in spans:
            if lo>previous+1e-10:gaps.append((previous,lo))
            previous=max(previous,hi)
        if previous<1-1e-10:gaps.append((previous,1))
        footprint=sh.union_all([LineString([line.interpolate(lo,normalized=True),line.interpolate(hi,normalized=True)]).buffer(width/2,cap_style='flat',join_style='mitre') for lo,hi in gaps])
        floor_key='portal.'+row['id']
        if not footprint.is_empty:
            c.book.flat(floor_key,a['layer_id'],footprint,a['z_u'],label=row['label'],provenance='APPROVED_CLEAR_WIDTH_SOURCE_GAP_ONLY',private=not row.get('public_candidate',True))
        c.portal_shapes[row['id']]=footprint
        opening_h=6000 if c.map_id=='compass_rose' else 7000 if c.map_id=='dragons_rest' else 15000
        aperture=line.buffer(width/2+4,cap_style='square',join_style='mitre')
        c.wall_apertures.append((row['id'],aperture,a['z_u'],opening_h))
        audit.update(status='REAL_PORTAL_FLOOR_AND_GEOMETRIC_SEAMS',compiled_floor_feature=floor_key,
                     compiled_anchors=[aa,bb],clear_width_u=width,clear_height_u=opening_h)
        if kind=='door':
            at=sum(max(gaps,key=lambda t:t[1]-t[0]))/2 if gaps else .5
            mx,my=line.interpolate(at,normalized=True).coords[0];dx=bb['x_u']-aa['x_u'];dy=bb['y_u']-aa['y_u'];length=math.hypot(dx,dy)
            nx,ny=-dy/length,dx/length;tx,ty=dx/length,dy/length
            leaf=Polygon([(mx+nx*width/2-tx,my+ny*width/2-ty),(mx-nx*width/2-tx,my-ny*width/2-ty),
                          (mx-nx*width/2+tx,my-ny*width/2+ty),(mx+nx*width/2+tx,my+ny*width/2+ty)])
            ids=c._add_obstacle('door.'+row['id'],leaf,a['z_u'],a['z_u']+opening_h,kind='operable_source_door',source_id=row['id'])
            if len(ids)!=1:raise ValueError('Door leaf must be one explicit prism')
            door_state=c.state.get('doors',{}).get(row['id'],'closed' if row['id']=='captain_door' else 'open')
            if door_state not in ('open','closed','locked'):raise ValueError('Invalid source door state')
            c.doors.append({'door_id':c.map_id+'.'+row['id'],'obstacle_id':ids[0],'state':door_state,'destructible':True})


def compile_energy(c):
    if c.map_id!='observatory':return
    location=c.state.get('moonstone','carried')
    if location not in ('carried','overlook_socket','rotunda_west_socket','rotunda_southwest_socket'):raise ValueError('One unique moonstone location is required')
    for key,on in [('west_energy',location in ('overlook_socket','rotunda_west_socket')),('study_energy',location=='rotunda_southwest_socket')]:
        if not on:continue
        row=next(q for q in c.author['connections'] if q['id']==('west_key_bridge' if key=='west_energy' else 'study_key_bridge'))
        # Recompute from corrected real platform edges, preserving approved10ft width.
        a=nearest_anchor(c,row['from_surface'],row['world_endpoints_mft'][0],5000)
        b=nearest_anchor(c,row['to_surface'],row['world_endpoints_mft'][1],5000)
        shape=LineString([(a['x_u'],a['y_u']),(b['x_u'],b['y_u'])]).buffer(5000,cap_style='flat',join_style='mitre')
        c.book.flat(key,'surface',shape,30000,label=c.source_rows[key]['label'],provenance='APPROVED10FT_BRIDGE_CORRECTED_ENDPOINTS',private=True)
        c.portal_shapes[row['id']]=shape
        c.wall_apertures.append((row['id'],shape.buffer(4,join_style='mitre'),30000,15000))
    c.dynamic_hooks.append({'id':'moonstone','kind':'unique_item_location','location':location,
        'west_active':location in ('overlook_socket','rotunda_west_socket'),'study_active':location=='rotunda_southwest_socket',
        'cost_and_transaction':'K3_REQUIRED_NO_FREE_OPERATION'})


def compile_walls(c):
    floors=[s for s in c.book.surfaces if s['traversal_modes']]
    full_xy=sh.union_all([c.book.shapes[s['surface_id']] for s in floors if s['layer_id']!='external'])
    def wall(logical,shape,z0,z1,opening_ids=()):
        cuts=[(p,z,h) for cid,p,z,h in c.wall_apertures if not opening_ids or cid in opening_ids]
        levels=sorted({z0,z1,*[max(z0,min(z1,z+h)) for p,z,h in cuts]})
        for lo,hi in zip(levels,levels[1:]):
            if hi<=lo:continue
            cut=[p for p,z,h in cuts if lo<z+h and hi>z]
            value=shape.difference(sh.union_all(cut)) if cut else shape
            c._add_obstacle(logical+f'.z{lo}',value,lo,hi,kind='source_wall_outside_floor_2u_representation',source_id=logical)
    for sid,row in c.source_rows.items():
        if sid not in c.book.features:continue
        shape=feature_shape(c,sid);face=next(s for s in c.book.surfaces if s['surface_id'] in c.book.features[sid]['surface_ids'])
        if face['height_plane']['a_num'] or face['height_plane']['b_num']:continue
        z=height(face['height_plane'],0,0);wallheight=None;edge=None
        if c.map_id=='compass_rose':
            if sid in ('captain','galley','crew','mess','lower_floor','hold_floor'):wallheight=8000
            elif sid in ('quarterdeck','forecastle'):wallheight=3000
            elif sid=='main_deck':
                q=source_shape(row);xmin,ymin,xmax,ymax=q.bounds
                edge=sh.union_all([LineString([(xmin,ymin),(xmax,ymin)]),LineString([(xmin,ymax),(xmax,ymax)])]).buffer(1,cap_style='flat')
                wallheight=3000
        elif c.map_id=='seagrow' and row['kind']=='floor':
            wallheight=row.get('ceiling_above_floor_mft') or (50000 if sid=='farm_lower' else 15000 if 'passage' in sid else 20000)
            edge=shape.buffer(2,join_style='mitre').difference(full_xy)
        elif c.map_id=='observatory' and sid in ('overlook','rotunda','camp','study','tower'):wallheight=3000
        elif c.map_id=='observatory' and sid=='library':wallheight=15000
        elif c.map_id=='dragons_rest':
            if sid.startswith('cell') or sid in ('winch_house','library','kitchen_dining'):wallheight=10000
            elif sid=='temple':
                xmin,ymin,xmax,ymax=shape.bounds;edge=box(xmin,ymin-2,xmax,ymin);wallheight=10000
        if wallheight is not None:
            if edge is None:
                outline=sh.union_all([Polygon(p.exterior) for p in parts(shape)])
                edge=outline.buffer(2,join_style='mitre').difference(outline)
            # Exterior-only finite walls. Source holes never become filled hulls.
            if c.map_id=='compass_rose' and sid=='hold_floor':
                ex=next(q for q in c.author['connections'] if q['id']=='hold_stern_exit')
                edge=edge.difference(LineString(ex['world_endpoints_mft']).buffer(2500,cap_style='square'))
            wall('wall.'+sid,edge,z,z+wallheight)
    if c.map_id=='observatory':
        # The sea holes name real basalt spires, not transparent vertical air.
        sea=c.extras['sea_surface_proposed']
        for i,hole in enumerate(sea['world_holes_mft']):
            top=20000 if i==3 else 30000
            c._add_obstacle('spire.'+str(i),Polygon(hole),0,top,kind='approved_spire_base_no_seabed')
        below=feature_shape(c,'study_below_proposed')
        c._add_obstacle('wall.study_below',below.buffer(2,join_style='mitre').difference(below),20000,30000,kind='approved_below_chamber_wall')


def compile_ceilings(c):
    for sid,row in c.source_rows.items():
        if sid not in c.book.features:continue
        h=row.get('ceiling_above_floor_mft')
        if c.map_id=='seagrow':
            if sid=='tunnel_water':z=14000;h=None
            elif row['kind']=='floor':
                h=h or (15000 if 'passage' in sid else 20000)
                base=c.review[sid]['candidate_floor_datum_mft'];z=base+h
            else:continue
        elif c.map_id=='dragons_rest' and (sid.startswith('cell') or sid in ('winch_house','library','kitchen_dining')):
            z=c.review[sid]['candidate_floor_datum_mft']+10000
        elif c.map_id=='compass_rose' and sid in ('captain','galley','crew','mess'):
            z=c.review[sid]['candidate_floor_datum_mft']+8000
        else:continue
        roof=sh.union_all([Polygon(p.exterior) for p in parts(feature_shape(c,sid))])
        if c.map_id=='seagrow' and sid=='tunnel_water':
            roof=sh.union_all([roof,feature_shape(c,'ledge_north'),feature_shape(c,'ledge_south')])
        if c.map_id=='compass_rose':
            existing=[c.book.shapes[s['surface_id']] for s in c.book.surfaces if s['traversal_modes'] and s['height_plane']['a_num']==s['height_plane']['b_num']==0 and height(s['height_plane'],0,0)==z]
            roof=roof.difference(sh.union_all(existing))
        if z in c.ceiling_cuts:roof=roof.difference(sh.union_all(c.ceiling_cuts[z]))
        if c.map_id=='dragons_rest' and sid=='winch_house':
            roof=source_shape(next(s for s in c.original['surfaces'] if s['id']=='winch_house'))
        c.book.flat('ceiling.'+sid,'ceiling.'+row['layer'],roof,z,modes=(),label=row['label']+'真实顶面',provenance='SOURCE_OR_APPROVED_FINITE_CEILING',private=not row.get('public_candidate',True))
    if c.map_id=='observatory':
        below=feature_shape(c,'study_below_proposed');holes=[Polygon(h) for h in c.review['study']['world_holes_mft']]
        roof=below.difference(sh.union_all(holes))
        c.book.flat('ceiling.study_below','ceiling.study_below',roof,30000,modes=(),label='下室顶面与真实塌孔',provenance='APPROVED_CHAMBER20_TO30_FT',private=True)


def _region(c,key,shape,layer,zmin,zmax,effect,ratio=1,*,blocks_floor=False,supports=()):
    for i,p in enumerate(parts(shape)):
        # Areas have no holes. Triangulate holes instead of covering an unseen
        # gap with a bounding rectangle or changing the authority surface.
        pieces=parts(sh.constrained_delaunay_triangles(p)) if p.interiors else [p]
        for j,piece in enumerate(pieces):
            rid=c.map_id+'.'+key+f'.{i}.{j}'
            c.regions.append({'region_id':rid,'effect_instance_id':effect,
                'area':{'shape':'polygon','vertices':ring(coords(piece.exterior)),'layer_id':layer,'z_min_u':zmin,'z_max_u':zmax},
                'blocks_floor':blocks_floor,'terrain_cost_numerator':ratio,'terrain_cost_denominator':1})
            if supports:
                c.extra_metadata.setdefault('region_propagation',[]).append({'region_id':rid,
                    'effect_instance_id':effect,'source_id':c.map_id+'.content.'+key,
                    'source_fingerprint':fingerprint({'map':c.map_id,'effect':effect,'supports':sorted(supports)}),
                    'mode':'ground_contact','support_surface_ids':sorted(supports)})


def compile_regions(c):
    night=c.state.get('time','day')=='night'
    grouped={}
    for key,info in list(c.book.features.items()):
        if key.startswith('ceiling.'):continue
        faces=[s for s in c.book.surfaces if s['surface_id'] in info['surface_ids']]
        lighting='unknown';priority=10
        if c.map_id=='compass_rose':lighting='dark' if night or info['layer']=='hold' else 'dim' if info['layer']=='lower' else 'bright'
        elif c.map_id=='seagrow':
            lighting='dim' if info['layer']!='external' else 'dark' if night else 'bright'
            if key=='crystal' and c.state.get('vent','blocked')=='open':lighting='dark' if night else 'bright';priority=20
        elif c.map_id=='observatory':lighting='unknown' if info['layer'] in ('library','study_below') else 'dark' if night else 'bright'
        elif c.map_id=='dragons_rest':lighting='unknown' if key.startswith('cell') or key in ('library','kitchen_dining','winch_house') else 'dark' if night else 'bright'
        # Ambient belongs to a compartment/layer volume, including the air over
        # a floor opening. It does not create a floor or difficult terrain there.
        # Union same-level rules before emitting content; do not emit hundreds
        # of duplicate ambient regions for one triangulated stair surface.
        # Enclosed ship compartments end at their actual next deck, not15ft
        # above every floor. Outdoor fields retain their declared finite15ft
        # content range; that is an illumination field, not an invented roof.
        ceiling=None
        if c.map_id=='compass_rose':
            ceiling={'hold':0,'lower':8000,'main':16000}.get(info['layer'])
        elif key in c.source_rows:
            source=c.source_rows[key];h=source.get('ceiling_above_floor_mft')
            if h is not None:ceiling=c.review[key]['candidate_floor_datum_mft']+h
            if c.map_id=='dragons_rest' and (key.startswith('cell') or key in ('library','kitchen_dining','winch_house')):
                ceiling=c.review[key]['candidate_floor_datum_mft']+10000
            if c.map_id=='seagrow' and key=='tunnel_water':ceiling=14000
        group=(info['layer'],lighting,priority,ceiling)
        bucket=grouped.setdefault(group,{'shapes':[],'zmin':1000000000,'zmax':-1000000000})
        for s in faces:
            shape=c.book.shapes[s['surface_id']];zs=[height(s['height_plane'],rounded(x),rounded(y)) for x,y in list(shape.exterior.coords)[:-1]]
            bucket['shapes'].append(Polygon(shape.exterior));bucket['zmin']=min(bucket['zmin'],min(zs));bucket['zmax']=max(bucket['zmax'],ceiling if ceiling is not None else max(zs)+15000)
    for i,((layer,lighting,priority,ceiling),bucket) in enumerate(sorted(grouped.items(),key=lambda row:str(row[0]))):
        effect=c.map_id+'.ambient.'+str(i);c.light_rules.append(RegionalAmbient(effect,lighting,priority))
        air=sh.union_all(bucket['shapes'])
        # A floor seam's enclosed air is still inside this compartment ambient
        # volume. Explicitly fill those air holes; physical floors keep theirs.
        air=sh.union_all([Polygon(p.exterior) for p in parts(air)])
        _region(c,'ambient.'+str(i),air,layer,bucket['zmin'],bucket['zmax'],effect)
    if c.map_id=='compass_rose':
        shape=feature_shape(c,'lower_floor')
        _region(c,'lower_difficult',shape,'lower',0,8000,c.map_id+'.effect.lower_difficult',ratio=2,
                blocks_floor=True,supports=c.book.features['lower_floor']['surface_ids'])
    if c.map_id=='seagrow' and c.state.get('vent','blocked')=='blocked':
        # Source thick smoke blocks the existing vision channel only. It cannot
        # become a movement wall or an invented numeric range penalty.
        shape=feature_shape(c,'crystal');c._add_obstacle('crystal.smoke',shape,10000,30000,blocks=('vision',),opacity='opaque',kind='source_thick_smoke_vision_only')


def policies_for(metadata):
    rules=tuple(RegionalAmbient(**r) for r in metadata['regional_ambient'])
    sight=SightPolicy('stormwreck.illumination','stormwreck.obscurement',regional_ambient=rules)
    # Field constructor is pinned by the approved API. No effect_id naming
    # heuristic supplies mechanical policy at runtime.
    propagation=tuple(RegionPropagation(**{**r,'support_surface_ids':frozenset(r['support_surface_ids'])})
                      for r in metadata.get('extra_models',{}).get('region_propagation',[]))
    return Policies(penetrations=(PenetrationPolicy('stormwreck.solid'),),sights=(sight,),regions=propagation)
