"""Deterministic frozen-author-data compiler. All outputs are unpublished candidates.

The source ledger remains in the author package. This module records exact source
feature -> actual shared DTO faces/obstacles/portals, including approved corrections.
"""
import copy
from fractions import Fraction
import math

from service import combat_space
import shapely as sh
from shapely import affinity
from shapely.geometry import Polygon,Point,LineString,box
from shapely.ops import nearest_points
from service.combat_space.geometry import rounded,height,plane_value
from service.combat_rules.validator import fingerprint,validate_document

from . import ROOT
from .inputs import author_data,read
from .dto import scene,obstacle,position,connection,CHANNELS
from .geometry_compile import (FloorBook,source_shape,parts,coords,clean_polygon,
    axis_plane,paired_centerline,rigid_gap,translate_row,profile_parts)
from .structures import compile_flat_portals,compile_energy,compile_walls,compile_ceilings,compile_regions
from .profile_joins import compile_profile_joins
from .mechanisms import compile_mechanisms
from .ship_stairs import compile_ship_stairs
from .cave_stairs import compile_cave_stairs

DECISIONS=read(ROOT/'author-decisions.json')


def _constant(value):return lambda x,y:value


def _profile_function(line,z0,z1,knots=()):
    markers=sorted([(0,z0),(line.length,z1),*knots])
    def f(x,y):
        t=line.project(Point(x,y))
        for (a,za),(b,zb) in zip(markers,markers[1:]):
            if t<=b:return za+(zb-za)*max(0,t-a)/max(1e-9,b-a)
        return z1
    return f


class MapCompiler:
    def __init__(self,map_id,state=None):
        self.map_id=map_id;self.author,self.proposal=author_data(map_id)
        self.state=copy.deepcopy(state or {});self.book=FloorBook(map_id)
        self.original=copy.deepcopy(self.author);self.corrections=[];self.extra_metadata={}
        self.source_rows={s['id']:s for s in self.author['surfaces']}
        self.review={s['source_trace_id']:s for s in self.proposal['geometry_review_variant']}
        self.extras={s['id']:s for s in self.proposal.get('additional_footprints',[])}
        self.dimensions={q['id']:q['values_mft'] for q in self.proposal['rows']}
        self.obstacles=[];self.obstacle_metadata={};self.doors=[];self.regions=[]
        self.source_connections=[];self.connection_audit=[];self.dynamic_hooks=[];self.exit_metadata=[]
        self.private_hole_shapes=[];self.portal_shapes={};self.light_rules=[]
        self.extra_connections=[];self.ceiling_cuts={}
        if map_id=='observatory':self._align_observatory()
        if map_id=='observatory':self._prepare_lift_notch()
        if map_id=='seagrow':self._correct_banks()
        if map_id=='dragons_rest':self._correct_rest_widths()
        if map_id=='dragons_rest':self._prepare_winch()

    def _prepare_winch(self):
        # Separately approved A2 author supplement, preserving the original
        # source annotation and winch obstacle unchanged.
        slot=box(233964,50815,238964,55815);row=self.review['winch_house'];old=source_shape(row)
        new=old.difference(slot);row['world_ring_mft']=[list(p) for p in coords(new.exterior)];row['world_holes_mft']=[list(map(list,coords(r))) for r in new.interiors]
        self.source_rows['winch_house']['world_ring_mft']=copy.deepcopy(row['world_ring_mft'])
        self.source_rows['winch_house']['world_holes_mft']=copy.deepcopy(row['world_holes_mft'])
        self.corrections.append({'classification':'APPROVED_AUTHOR_A2_LOADING_SLOT','source_anchor_u':[236464,50000,50000],
            'compiled_anchor_u':[236464,53315,50000],'dy_u':3315,'source_floor_ring_u':list(map(list,coords(old.exterior))),
            'compiled_floor_ring_u':row['world_ring_mft'],'cut_area_square_u':rounded(old.area-new.area),
            'slot_ring_u':list(map(list,coords(slot.exterior))),'opening_height_u':7000,'winch_source_footprint_unchanged':True})
        self.extra_metadata['winch_model']={'center_u':[236464,53315],'width_u':5000,'min_height_u':0,'max_height_u':50000,
            'per_action_rise_u':10000,'loading_slot_u':[233964,50815,238964,55815],'opening_height_u':7000,
            'capacity_and_paid_operation':'UNBOUND_K3_REQUIRED'}

    def _prepare_lift_notch(self):
        profile=self.proposal['connection_and_section_profiles'][0];a,b=profile['path_centerline_mft']
        t=Fraction(39000-a[2],b[2]-a[2]);start=[float(Fraction(aa)+(bb-aa)*t) for aa,bb in zip(a[:2],b[:2])]
        # The square-capped5ft sweep includes the actual rotated platform's
        # corners, not only the representative cylindrical passenger.
        sweep=LineString([start,b[:2]]).buffer(2500,cap_style='square',join_style='mitre')
        row=self.review['tower'];old=source_shape(row);new=clean_polygon(old.difference(sweep))
        row['world_ring_mft']=[list(p) for p in coords(new.exterior)];row['world_holes_mft']=[list(map(list,coords(r))) for r in new.interiors]
        self.corrections.append({'classification':'APPROVED_AUTHOR_D5_LIFT_ENTRY_NOTCH','source_floor_ring_u':list(map(list,coords(old.exterior))),
            'compiled_floor_ring_u':row['world_ring_mft'],'removed_area_square_u':rounded(old.area-new.area),
            'sweep_ring_u':list(map(list,coords(sweep.exterior))),'sweep_width_u':5000,'square_caps_match_rotated_platform':True,
            'source_profile_u':copy.deepcopy(profile['path_centerline_mft']),'reference_headroom_u':6000,
            'fixed_geometry_not_expanded_for_taller_actor':True})
        self.extra_metadata['lift_notch']={'fixed_reference_headroom_u':6000,'sweep_ring_u':list(map(list,coords(sweep.exterior))),
            'permanent_even_when_lift_absent':True,'author_choice_not_source_dimension':True}

    def _correct_banks(self):
        for sid in ('ledge_north','ledge_south'):
            row=self.source_rows[sid];old=source_shape(row)
            if sid=='ledge_south':
                # The source has seven vertices along one bank and six along
                # the other. Pair by normalized bank arclength at every source
                # vertex, retaining both bends rather than dropping a vertex.
                ring=row['world_ring_mft'];banks=(LineString(ring[:7]),LineString(list(reversed(ring[7:]))))
                stations=sorted({bank.project(Point(p))/bank.length for bank in banks for p in bank.coords})
                line=LineString([tuple((a+b)/2 for a,b in zip(banks[0].interpolate(t,normalized=True).coords[0],
                                                           banks[1].interpolate(t,normalized=True).coords[0])) for t in stations])
                pairing='UNION_OF_SOURCE_BANK_VERTEX_ARCLENGTH_STATIONS_7_AND_6'
            else:
                line=paired_centerline(old);pairing='SOURCE_OPPOSITE_VERTEX_PAIRS'
            new=clean_polygon(line.buffer(2500,cap_style='flat',join_style='mitre'))
            before=min(old.boundary.distance(line.interpolate(t,normalized=True))*2 for t in (.15,.3,.5,.7,.85))
            self.corrections.append({'classification':'APPROVED_SOURCE_B1_5FT_BANK_WIDTH_PRIORITY','source_id':sid,
                'source_ring_u':copy.deepcopy(row['world_ring_mft']),'source_measured_width_u':rounded(before),
                'preserved_centerline_u':[[rounded(x),rounded(y)] for x,y in line.coords],
                'source_bank_pairing':pairing,
                'compiled_ring_u':[list(p) for p in coords(new.exterior)],'clear_width_u':5000,
                'area_delta_square_u':rounded(new.area-old.area)})
            for target in (row,self.review[sid]):target['world_ring_mft']=[list(p) for p in coords(new.exterior)];target['world_holes_mft']=[]

    def _correct_rest_widths(self):
        """Commander-approved 5ft clear-width priority over source tracing error."""
        path_ids={'lower_east_stairs','east_switchback','upper_path','upper_switchback','temple_path','temple_steps','shore_path'}
        room_ids={'cell1','cell2','cell3','cell4','cell5','cell6','library','kitchen_dining'}
        for sid in sorted(path_ids|room_ids):
            row=self.source_rows[sid];old=source_shape(row)
            if sid in path_ids:
                line=paired_centerline(old)
                new=line.buffer(2500,cap_style='flat',join_style='mitre')
                samples=[line.interpolate(line.length*t) for t in (.15,.3,.5,.7,.85)]
                before_width=min(2*old.boundary.distance(p) for p in samples)
                basis='APPROVED_5FT_PATH_CENTERLINE_SYMMETRIC_REBUILD'
            else:
                # All room entrance necks point south on this source plan. Keep
                # the body of each room and change only the existing neck span.
                con=next(c for c in self.author['connections'] if c['to_surface']==sid)
                x=con['world_endpoints_mft'][1][0];cs=row['world_ring_mft'];ys=sorted({y for _,y in cs})
                neck_start=ys[-2];neck_end=ys[-1]
                left=max(xx for xx,yy in cs if yy==neck_end and xx<=x)
                right=min(xx for xx,yy in cs if yy==neck_end and xx>=x)
                before_width=right-left;line=LineString([(x,neck_start),(x,neck_end)])
                new=old.union(line.buffer(2500,cap_style='flat',join_style='mitre'))
                basis='APPROVED_5FT_ENTRANCE_NECK_ONLY_ROOM_BODY_PRESERVED'
            new=clean_polygon(new)
            correction={'component':sid,'classification':'AUTHOR_CORRECTION_5FT_CLEAR_WIDTH_PRIORITY',
                'basis':basis,'source_ring_u':copy.deepcopy(row['world_ring_mft']),
                'source_holes_u':copy.deepcopy(row.get('world_holes_mft',[])),
                'original_measured_width_u':rounded(before_width),'new_clear_width_u':5000,
                'preserved_centerline_u':[[rounded(x),rounded(y)] for x,y in line.coords],
                'compiled_ring_u':[list(p) for p in coords(new.exterior)],
                'area_delta_square_u':rounded(new.area-old.area)}
            self.corrections.append(correction)
            self.extra_metadata.setdefault('width_centerlines',{})[sid]=correction['preserved_centerline_u']
            for target in (row,self.review[sid]):
                target['world_ring_mft']=copy.deepcopy(correction['compiled_ring_u'])
                target['world_holes_mft']=[list(map(list,coords(h))) for h in new.interiors]

    def _align_observatory(self):
        fixed=source_shape(self.source_rows['rotunda']);transforms={}
        for logical,target in [('camp',15000),('study',22000)]:
            delta,record=rigid_gap(fixed,source_shape(self.source_rows[logical]),target)
            transforms[logical]=delta;record.update(component=logical,classification='AUTHOR_CORRECTION_SOURCE_GAP_PRIORITY')
            original_c=next(c for c in self.author['connections'] if c['id']==('camp_crossing' if logical=='camp' else 'study_key_bridge'))
            a,b=original_c['world_endpoints_mft'];v=(b[0]-a[0],b[1]-a[1]);axis=LineString([(a[0]-v[0]*5,a[1]-v[1]*5),(b[0]+v[0]*5,b[1]+v[1]*5)])
            record['before_axis_gap_u']=rounded(axis.intersection(fixed).distance(axis.intersection(source_shape(self.source_rows[logical]))))
            self.corrections.append(record)
        for key,delta in transforms.items():
            self.source_rows[key]=translate_row(self.source_rows[key],delta)
            self.review[key]=translate_row(self.review[key],delta)
            for i,obj in enumerate(self.author['objects']):
                if obj['surface']==key:self.author['objects'][i]=translate_row(obj,delta)
            for i,row in enumerate(self.author['spawns']):
                if row['surface']==key:self.author['spawns'][i]=translate_row(row,delta)
            if key=='study':self.extras['study_below_proposed']=translate_row(self.extras['study_below_proposed'],delta)
        for c in self.author['connections']:
            for i,side in enumerate(('from_surface','to_surface')):
                if c[side] in transforms:
                    dx,dy=transforms[c[side]];p=c['world_endpoints_mft'][i]
                    c['world_endpoints_mft'][i]=[p[0]+dx,p[1]+dy]
        # The fixed wood bridge's camp endpoint follows the same rigid component.
        original_camp=source_shape(next(s for s in self.original['surfaces'] if s['id']=='camp'))
        original_rotunda=source_shape(next(s for s in self.original['surfaces'] if s['id']=='rotunda'))
        bridge=self.review['camp_bridge'];dx,dy=transforms['camp']
        bridge['world_ring_mft']=[[x+dx,y+dy] if original_camp.distance(Point(x,y))<original_rotunda.distance(Point(x,y)) else [x,y] for x,y in bridge['world_ring_mft']]
        sea=self.extras['sea_surface_proposed'];holes=[]
        for h in sea.get('world_holes_mft',[]):
            hp=Polygon(h);owner=min(('overlook','rotunda','camp','study','tower'),key=lambda k:hp.centroid.distance(source_shape(next(s for s in self.original['surfaces'] if s['id']==k)).centroid))
            dx,dy=transforms.get(owner,(0,0));holes.append([[x+dx,y+dy] for x,y in h])
        sea['world_holes_mft']=holes
        for record in self.corrections:
            key=record['component'];c=next(c for c in self.author['connections'] if c['id']==('camp_crossing' if key=='camp' else 'study_key_bridge'))
            a,b=c['world_endpoints_mft'];v=(b[0]-a[0],b[1]-a[1]);axis=LineString([(a[0]-v[0]*5,a[1]-v[1]*5),(b[0]+v[0]*5,b[1]+v[1]*5)])
            record['after_axis_gap_u']=rounded(axis.intersection(fixed).distance(axis.intersection(source_shape(self.source_rows[key]))))
        self.extra_metadata['rigid_components']=transforms

    def _floors(self):
        special=set()
        if self.map_id=='dragons_rest':
            for profile in self.proposal['connection_and_section_profiles']:
                sid=profile['footprint_source_id'];special.add(sid);row=self.source_rows[sid]
                shape=source_shape(row);line=LineString(self.extra_metadata['width_centerlines'][sid]);z0,z1=profile['candidate_elevation_endpoints_mft']
                # temple steps rise westwards from the80ft path toward the90ft temple.
                if sid=='temple_steps' and line.coords[0][0]<line.coords[-1][0]:line=LineString(list(line.coords)[::-1])
                knots=[]
                if sid=='east_switchback':
                    branch=next(c for c in self.author['connections'] if c['id']=='winch_landing_access')['world_endpoints_mft'][0]
                    middle=line.project(Point(branch));knots=[(middle-2500,50000),(middle+2500,50000)]
                self.extra_metadata.setdefault('profile_geometry',{})[sid]={'centerline_u':[list(p) for p in line.coords],'endpoints_z_u':[z0,z1],'knots':knots}
                if sid=='temple_steps':
                    # The stair trace is a subregion of the same5ft path, not
                    # an overlapping second floor. Partition the actual path.
                    path=source_shape(self.source_rows['temple_path']);lo=min(p[0] for p in line.coords);hi=max(p[0] for p in line.coords)
                    shape=path.intersection(box(lo,-1000000,hi,1000000))
                    xfun=lambda x,y:90000-(min(hi,max(lo,x))-lo)*10000/(hi-lo)
                    self.book.mesh(sid,row['layer'],shape,xfun,label=row['label'],provenance='APPROVED_PROFILE_PARTITION_OF5FT_PATH')
                    self.extra_metadata['temple_steps_partition']={'x_limits_u':[rounded(lo),rounded(hi)],'original_trace_ring_u':self.original['surfaces'][next(i for i,s in enumerate(self.original['surfaces']) if s['id']==sid)]['world_ring_mft'],'source_overlap_not_two_floors':True}
                    continue
                for piece in profile_parts(shape,line,[p[0] for p in knots]):
                    self.book.mesh(sid,row['layer'],piece,_profile_function(line,z0,z1,knots),
                        label=row['label'],provenance='APPROVED_AUTHOR_PROFILE',private=not row.get('public_candidate',True))
        if self.map_id=='seagrow':
            sid='circle_larder_stair';special.add(sid);row=self.source_rows[sid]
            c=next(c for c in self.author['connections'] if c['id']=='larder_circle')
            line=LineString(c['world_endpoints_mft'])
            self.book.planar(sid,row['layer'],source_shape(row),axis_plane(source_shape(row),line.coords[0],line.coords[-1],0,10000),label=row['label'],provenance='APPROVED_AUTHOR_PROFILE_CAP_HEIGHTS')
        for sid,row in self.source_rows.items():
            if sid in special:continue
            if self.map_id=='observatory' and sid in ('west_energy','study_energy'):continue
            model=self.review[sid];z=model['candidate_floor_datum_mft']
            if z is None:raise ValueError('Unbound floor height '+sid)
            modes=('walk',);blocks=CHANNELS;shape=source_shape(model)
            if self.map_id=='dragons_rest' and sid=='temple_path':
                line=LineString(self.extra_metadata['width_centerlines']['temple_steps']);lo=min(p[0] for p in line.coords);hi=max(p[0] for p in line.coords)
                self.book.flat(sid,row['layer'],shape.intersection(box(-1000000,-1000000,lo,1000000)),90000,label=row['label'],provenance='APPROVED_PROFILE_WEST_LANDING')
                self.book.flat(sid,row['layer'],shape.intersection(box(hi,-1000000,1000000,1000000)),80000,label=row['label'],provenance='APPROVED_PROFILE_EAST_LANDING')
                continue
            if self.map_id=='seagrow' and row['kind'] in ('water_volume_footprint','pool'):modes=()
            if self.map_id=='compass_rose' and sid=='hold_floor':modes=()
            if self.map_id=='seagrow' and row['kind']=='tidal_ledge' and self.state.get('tide','low')=='high':modes=()
            if self.map_id=='observatory' and sid=='tower' and self.state.get('statues_aligned',False):
                aperture=next(q for q in self.author['zones'] if q['id']=='tower_stair_aperture')
                shape=shape.difference(source_shape(aperture))
            for hindex in row.get('private_hole_indexes',[]):self.private_hole_shapes.append(Polygon(model['world_holes_mft'][hindex]))
            self.book.flat(sid,row['layer'],shape,z,modes=modes,blocks=blocks,label=row['label'],
                provenance='SOURCE_TRACE_WITH_APPROVED_HEIGHT',private=not row.get('public_candidate',True))
        for sid,row in self.extras.items():
            if 'external_flight' in sid or 'external_landing' in sid:continue
            z=row.get('candidate_floor_datum_mft')
            if z is None:raise ValueError('Unbound supplement '+sid)
            modes=('swim',) if row.get('kind')=='SWIM_SURFACE_NOT_WALK_FLOOR' else ('walk',)
            self.book.flat(sid,row['layer'],source_shape(row),z,modes=modes,blocks=() if modes==('swim',) else CHANNELS,
                label=row['label'],provenance=row['provenance'],private=sid=='study_below_proposed')
        if self.map_id=='seagrow':self._external_stairs()
        self._water_strata()
        if self.map_id=='dragons_rest':
            h=self.state.get('winch_height_u',50000)
            self.book.flat('winch_pallet','winch_carrier',box(233964,50815,238964,55815),h,label='绞盘活动载台',provenance='APPROVED_A2_LOADING_SLOT_MODEL')
            self.dynamic_hooks.append({'id':'winch_pallet','kind':'dynamic_carrier','height_u':h,'locked':self.state.get('winch_locked',True),
                'release':'FALL_TO_WATER_AND_FLOAT_K3_EVENT','per_action_rise_u':10000,'boarding_only_when_geometrically_docked':True,
                'cost_capacity_transaction':'UNBOUND_NOT_A_FREE_WALK_CONNECTION'})

    def _external_stairs(self):
        for profile in self.proposal['connection_and_section_profiles']:
            if 'external_stairs' not in profile['id']:continue
            side=profile['id'].split('_')[0];points=profile['path_centerline_mft'];w=profile['landing_width_mft']
            landings=[]
            for i,(x,y,z) in enumerate(points):
                # Finite terminal landings use the already approved5ft landing width,
                # making a supported entry/exit body at each exact0/200ft datum.
                logical=f'{side}_external_landing{i}'
                lp=box(x-w/2,y-w/2,x+w/2,y+w/2);landings.append(lp)
                self.book.flat(logical,'external',lp,z,label=f'{side}外阶平台{i}',provenance='APPROVED5FT_LANDING_DERIVED_FROM_PROFILE')
            for i,(a,b) in enumerate(zip(points,points[1:])):
                src=self.extras[f'{side}_external_flight{i+1}_proposed'];shape=source_shape(src).difference(sh.union_all(landings))
                if len(parts(shape))!=1:raise ValueError('Unexpected stair partition')
                p=axis_plane(parts(shape)[0],a,b,a[2],b[2])
                self.book.planar(f'{side}_external_flight{i+1}','external',shape,p,label=src['label'],provenance='APPROVED_FLIGHT_PARTITION_EXACT_WIDTH')
            self.dynamic_hooks.append({'id':side+'.external.exit','kind':'outside_scene','bottom_xyz_u':points[0],'top_xyz_u':points[-1],
                'source_profile':profile['id'],'total_rise_u':200000,'terminal_landing_width_u':w})

    def _water_strata(self):
        if self.map_id=='compass_rose':
            row=self.review['hold_floor']
            self.book.flat('hold_swimming_stratum','hold',source_shape(row),-8000,modes=('swim',),blocks=(),
                label='浸没货舱游泳层',provenance='AUTHOR_EXPLICIT_SUBMERGED_STRATUM_NOT_SEA_DATUM')
        if self.map_id=='seagrow':
            for logical,level in [('tunnel_water',-11000 if self.state.get('tide','low')=='low' else -1000),('farm_pool_lower',0),('farm_pool_upper',10000)]:
                src=self.source_rows[logical];shape=source_shape(src)
                if logical=='tunnel_water':
                    banks=sh.union_all([source_shape(self.source_rows[s]) for s in ('ledge_north','ledge_south')])
                    shape=shape.difference(banks) if self.state.get('tide','low')=='low' else shape.union(banks)
                self.book.flat(logical+'.swim',src['layer'],shape,level,modes=('swim',),blocks=(),label=src['label']+'水面',
                               provenance='APPROVED_TIDE_OR_POOL_PROFILE')

    def _add_obstacle(self,logical,shape,z0,z1,*,kind='source_object',blocks=CHANNELS,opacity='opaque',source_id=None):
        if z1<=z0:return []
        made=[]
        for poly in parts(shape):
            poly=clean_polygon(poly)
            pieces=parts(sh.constrained_delaunay_triangles(poly)) if poly.interiors else [poly]
            for p in pieces:
                oid=f'{self.map_id}.{logical}.{len(made):03d}'
                if oid in self.obstacle_metadata:oid+=f'.{len(self.obstacles):04d}'
                item=obstacle(oid,coords(p.exterior),z0,z1,blocks=blocks,opacity=opacity)
                self.obstacles.append(item);self.obstacle_metadata[oid]={'source_id':source_id or logical,'kind':kind,
                    'classification':'SOURCE_FOOTPRINT_WITH_APPROVED_AUTHOR_HEIGHT','mass_and_action':'UNBOUND_NO_AUTO_PUSH_OR_DEBIT'}
                made.append(oid)
        return made

    def _objects(self):
        approved=DECISIONS['additional_commander_approvals']['furniture_height_u']
        for row in self.author['objects']:
            sid=row['surface'];logical=row['id'];shape=source_shape(row)
            if self.map_id=='compass_rose' and logical in ('lower_mast','main_mast'):continue
            feature=self.book.features[sid]
            # A pillar trace may occupy a deliberate hole in its room floor.
            # Its source floor datum still anchors the obstacle; no floor is
            # silently created beneath it and no object footprint is moved.
            faces=[s for s in self.book.surfaces if s['surface_id'] in feature['surface_ids']]
            face=min(faces,key=lambda s:self.book.shapes[s['surface_id']].distance(shape.centroid))
            z=height(face['height_plane'],rounded(shape.centroid.x),rounded(shape.centroid.y))
            h=row.get('height_mft')
            if self.map_id=='seagrow':
                if logical.startswith('crystal_rock'):h=20000
                elif logical=='upper_crystals':h=0 # Decoration is not a guessed full-height wall.
            if self.map_id=='compass_rose':
                if logical=='lower_crate':h=3000
                elif logical=='lower_barrels':h=4000
            if self.map_id=='observatory':
                if logical=='camp_internal_wall':h=8000
                elif logical=='orrery':h=3000
            if h is None:h=approved.get(self.map_id+'.'+logical)
            if h is None:raise ValueError('Object height remains unbound: '+self.map_id+'.'+logical)
            if h:
                if self.state.get('crate_shifted') and logical=='lower_crate':shape=affinity.translate(shape,yoff=-5000)
                self._add_obstacle(logical,shape,z,z+h)
                if logical in ('rubble','camp_ruined_stair'):
                    self.book.flat(logical+'.top',face['layer_id'],shape,z+h,label=row['label']+'低顶面',provenance='APPROVED_LOW_CLIMBABLE_TOP')
            if self.map_id=='observatory' and logical=='orrery':self._orrery(shape,z)
        if self.map_id=='compass_rose':self._mast()

    def _orrery(self,shape,z):
        q=DECISIONS['additional_commander_approvals']['orrery'];c=shape.centroid;r=min(c.distance(shape.boundary),10000)
        self._add_obstacle('orrery.post',c.buffer(q['post_radius_u'],quad_segs=64),z+3000,z+15000,source_id='orrery',kind='open_sculpture_support')
        thickness=q['arm_thickness_u']
        for i,level in enumerate(q['cross_arm_z_u']):
            bar=box(c.x-r,c.y-thickness/2,c.x+r,c.y+thickness/2) if i==0 else box(c.x-thickness/2,c.y-r,c.x+thickness/2,c.y+r)
            self._add_obstacle('orrery.arm'+str(i),bar,z+level,z+level+thickness,source_id='orrery',kind='open_sculpture_arm')
        self.extra_metadata['orrery_model']={**q,'world_center_u':[rounded(c.x),rounded(c.y)],'arm_length_u':rounded(r*2)}

    def _mast(self):
        q=DECISIONS['additional_commander_approvals']['inclined_mast'];src=next(o for o in self.author['objects'] if o['id']=='main_mast')
        shape=source_shape(src);center=shape.centroid;x0,y0,zbase=q['main_axis_start_u'];rise=q['axis_rise_u'];north=q['axis_north_offset_u'];step=q['band_height_u']
        # The traced lower section follows the same axis; no separate vertical pole.
        z0,z1=0,zbase+rise
        def placed(z):return affinity.translate(shape,xoff=x0-center.x,yoff=y0-Fraction((z-zbase)*north,rise)-center.y)
        for lo in range(z0,z1,step):
            hi=min(z1,lo+step);shell=sh.union_all([placed(lo),placed(hi)]).convex_hull
            self._add_obstacle(f'mast.band{lo:06d}',shell,lo,hi,source_id='inclined_mast',kind='APPROVED_AUTHOR49U_ENVELOPE_NOT_NUMERIC_TOLERANCE')
        self.extra_metadata['mast_model']={**q,'lower_traced_extension_bottom_u':0,'band_count':(z1-z0)//step,
                                          'axis_end_u':[x0,y0-north,zbase+rise]}

    def build(self,*,installed_content=None,scope=None,allow_demo=False):
        self._floors();compile_flat_portals(self);compile_profile_joins(self);compile_ship_stairs(self);compile_cave_stairs(self);compile_energy(self);compile_mechanisms(self);self._objects()
        compile_walls(self);compile_ceilings(self);compile_regions(self)
        s=scene(self.map_id,self.book.surfaces,obstacles=self.obstacles,connections=self.book.adjacency()+self.extra_connections,
            doors=self.doors,regions=self.regions,ambient='unknown',installed_content=installed_content,scope=scope,allow_demo=allow_demo)
        errors=validate_document(s,installed_content=installed_content)
        if errors:raise ValueError(str(errors[0]))
        metadata={'map_id':self.map_id,'title':self.author['title'],'state':self.state,
            'source_page':self.author['source_page'],'features':self.book.features,'obstacles':self.obstacle_metadata,
            'corrections':self.corrections,'hooks':self.dynamic_hooks,'source_connections_pending':self.author['connections'],
            'source_spawns':self.author['spawns'],'source_lighting':self.author['light_facts'],
            'extra_models':self.extra_metadata,'connection_audit':self.connection_audit,'exits':self.exit_metadata,
            'regional_ambient':[dict(effect_instance_id=r.effect_instance_id,lighting=r.lighting,priority=r.priority) for r in self.light_rules],
            'construction_stage':'physical floors, objects, finite walls, portals, ceilings, active regions; profiles and knowledge in progress',
            'source_facts_and_author_choices_distinct':True,'formal_registration':False}
        return s,metadata
