"""Stored-snapshot player projection; initial declarations are isolated examples."""
import copy
from service.combat_space.scene import select_world
from service.combat_rules.validator import query_identity,validate_document

from .geometry_compile import source_shape
from .dto import surface,ring
from .geometry_compile import parts,coords


INITIAL_FEATURES={
    'compass_rose':('lower_floor',),
    'seagrow':('tunnel_water.swim','ledge_north','ledge_south'),
    'observatory':('overlook',),
    'dragons_rest':('shore_path','lower_plaza','dock_proposed'),
}
INITIAL_AMBIENT={'compass_rose':'dim','seagrow':'unknown','observatory':'bright','dragons_rest':'bright'}


def validation_knowledge(candidate,observer_id,*,stage='initial',observed_entity_ids=()):
    """ONE-TIME synthetic review snapshot, not a production discovery routine.

    The build explicitly declares what an isolated observer has seen. Runtime
    K3 must instead provide its actual persisted Knowledge unchanged. Neither
    select_world nor project_player below consults authority for remembered IDs.
    """
    if stage not in ('initial','revealed','remembered'):raise ValueError('UNKNOWN_REVIEW_KNOWLEDGE_STAGE')
    s=candidate.scene;meta=candidate.metadata;mid=meta['map_id'];remembered=stage=='remembered'
    if stage in ('revealed','remembered'):geometry=copy.deepcopy(s['geometry'])
    else:
        keys=set(INITIAL_FEATURES[mid]);ids={sid for k,v in meta['features'].items() if k in keys for sid in v['surface_ids']}
        # Existing terminal landings/joins are known only when their already
        # declared parent route is part of this isolated observation.
        for k,v in meta['features'].items():
            if any(k.startswith('landing.'+base+'.') for base in keys) or k=='join.shore_lower' and {'shore_path','lower_plaza'}<=keys:
                ids.update(v['surface_ids'])
        geometry=copy.deepcopy(s['geometry']);geometry['surfaces']=[v for v in geometry['surfaces'] if v['surface_id'] in ids]
        if mid=='compass_rose':
            # Truth already has this hole. The isolated observer remembers a
            # floor here until K3 encounters/reveals real support loss.
            for floor in geometry['surfaces']:
                if floor['surface_id']=='compass_rose.lower_floor' and floor['holes']:floor['holes']=floor['holes'][1:]
        from shapely.geometry import Polygon
        import shapely as sh
        from service.combat_space.geometry import polygon,height
        shapes=[polygon(v['polygon'],v['holes']) for v in geometry['surfaces']]
        known_area=sh.union_all(shapes)
        bounds=[height(v['height_plane'],p['x_u'],p['y_u']) for v in geometry['surfaces'] for p in v['polygon']]
        lo=min(bounds);hi=max(bounds)+(8000 if mid=='compass_rose' else 6000)
        geometry['obstacles']=[v for v in geometry['obstacles'] if v['z_max_u']>lo and v['z_min_u']<hi and polygon(v['polygon']).intersects(known_area)]
        geometry['connections']=[v for v in geometry['connections'] if v['from_surface_id'] in ids and v['to_surface_id'] in ids]
        if mid=='compass_rose':
            lower=next(v for v in geometry['surfaces'] if v['surface_id']=='compass_rose.lower_floor')
            main=next(v for v in s['geometry']['surfaces'] if v['surface_id']=='compass_rose.main_deck')
            geometry['surfaces'].append(surface('known.ceiling.lower','ceiling.lower',[(p['x_u'],p['y_u']) for p in lower['polygon']],
                z=8000,holes=[[(p['x_u'],p['y_u']) for p in h] for h in main['holes']],modes=()))
    visible='remembered' if remembered else 'current';oids={o['obstacle_id'] for o in geometry['obstacles']}
    # Partial initial observers receive an explicitly stored local ambient fact,
    # not full hidden room-region outlines. Unknown sources stay unknown.
    region_states=s['regions'] if stage in ('revealed','remembered') else []
    region_observations=[{'region_id':r['region_id'],'visibility':visible,'last_known_state':copy.deepcopy(r)} for r in region_states]
    if stage=='initial' and mid=='compass_rose':
        # Explicit review memory of ankle-water across the believed floor.
        # Its contour deliberately has no unknown NW hole. This is a stored,
        # possibly stale belief, not a claim that a partial region is current.
        import shapely as sh
        from service.combat_space.geometry import polygon
        lower=next(v for v in geometry['surfaces'] if v['surface_id']=='compass_rose.lower_floor')
        for i,p in enumerate(parts(sh.constrained_delaunay_triangles(polygon(lower['polygon'],lower['holes'])))):
            rid='known.lower_water.'+str(i)
            state={'region_id':rid,'effect_instance_id':'compass_rose.effect.lower_difficult',
                'area':{'shape':'polygon','vertices':ring(coords(p.exterior)),'layer_id':'lower','z_min_u':0,'z_max_u':8000},
                'blocks_floor':True,'terrain_cost_numerator':2,'terrain_cost_denominator':1}
            region_observations.append({'region_id':rid,'visibility':'remembered','last_known_state':state})
    return {'observer_id':observer_id,'revision':1,'geometry_snapshot':geometry,
        'entity_observations':[{'entity_id':e['entity_id'],'visibility':visible,'last_known_position':copy.deepcopy(e['position']),
            'last_known_footprint':copy.deepcopy(e['footprint'])} for e in s['entities'] if e['entity_id'] in observed_entity_ids],
        'object_observations':[],
        'door_observations':[{'door_id':d['door_id'],'visibility':visible,'last_known_state':copy.deepcopy(d)} for d in s['doors'] if d['obstacle_id'] in oids],
        'region_observations':region_observations,
        'light_observations':[],'ambient_light_snapshot':s['ambient_light'] if stage in ('revealed','remembered') else INITIAL_AMBIENT[mid]}


def project_player(scene,metadata,observer_id):
    """Only selected stored geometry/state and already-known feature labels."""
    world,_=select_world(scene,observer_id)
    ids={s['surface_id'] for s in world['geometry']['surfaces']}
    labels={sid:v['label'] for v in metadata['features'].values() for sid in v['surface_ids'] if sid in ids and not sid.startswith(metadata['map_id']+'.ceiling.')}
    return {'identity':query_identity(scene,observer_id),'title':metadata['title'],
            'world':world,'surface_labels':labels,'candidate_unpublished':True}
