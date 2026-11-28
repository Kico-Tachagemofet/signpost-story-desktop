"""Small author-to-shared-DTO constructors, never a parallel schema or ruleset."""
import copy

from service import combat_space # Loads the approved package-local dependencies.
from service.combat_rules import CONTRACT_VERSION,SPATIAL_CONTRACT_VERSION
from service.combat_rules.validator import (load_schema,rules_pin,pin_from_content_manifest,
    require_mechanical_content,query_identity,fingerprint)
from service.combat_space.geometry import rounded,height

CHANNELS=['movement','vision','effect']


def ring(coords):return [{'x_u':rounded(x),'y_u':rounded(y)} for x,y in coords]


def plane(z):return {'a_num':0,'b_num':0,'c_num':z,'denominator':1}


def surface(sid,layer,coords,*,z=0,holes=(),height_plane=None,modes=('walk',),blocks=CHANNELS):
    return {'surface_id':sid,'layer_id':layer,'polygon':ring(coords),'holes':[ring(h) for h in holes],
            'height_plane':copy.deepcopy(height_plane or plane(z)),'walkable':'walk' in modes,
            'traversal_modes':list(modes),'floor_blocks':list(blocks)}


def position(s,x,y):
    x,y=rounded(x),rounded(y)
    return {'x_u':x,'y_u':y,'z_u':height(s['height_plane'],x,y),
            'surface_id':s['surface_id'],'layer_id':s['layer_id']}


def obstacle(oid,coords,zmin,zmax,*,blocks=CHANNELS,opacity='opaque'):
    return {'obstacle_id':oid,'polygon':ring(coords),'z_min_u':zmin,'z_max_u':zmax,
            'blocks':list(blocks),'vision_opacity':opacity}


def connection(cid,a,b,*,mode='walk',actions=(),bidirectional=True):
    return {'connection_id':cid,'from_surface_id':a['surface_id'],'to_surface_id':b['surface_id'],
            'from_position':copy.deepcopy(a),'to_position':copy.deepcopy(b),'movement_mode':mode,
            'required_capabilities':['move.'+mode],'required_action_ids':list(actions),'bidirectional':bidirectional}


def scene(map_id,surfaces,*,obstacles=(),connections=(),doors=(),regions=(),lights=(),
          ambient='unknown',installed_content=None,scope=None,allow_demo=False):
    if installed_content is not None:
        problems=require_mechanical_content(installed_content)
        if problems:raise ValueError(str(problems[0]))
        pin=pin_from_content_manifest(installed_content['active'])
        if scope is None:raise ValueError('Formal consumption requires an explicit trusted scope')
    elif allow_demo:pin=rules_pin()
    else:raise ValueError('Trusted installed_content required; demo must be explicit')
    # Every precision value is taken from the approved closed schema constants.
    precision={k:v['const'] for k,v in load_schema()['$defs']['Precision']['properties'].items()}
    geometry={'precision':precision,'spatial_contract_version':SPATIAL_CONTRACT_VERSION,
              'surfaces':copy.deepcopy(list(surfaces)),'obstacles':copy.deepcopy(list(obstacles)),
              'connections':copy.deepcopy(list(connections))}
    return {'kind':'SceneState','contract_version':CONTRACT_VERSION,
            'scope':copy.deepcopy(scope or {'game_id':'demo.k4c','branch_id':'isolated','scene_id':'stormwreck.'+map_id}),
            'revision':1,'rules':pin,'geometry':geometry,'geometry_fingerprint':fingerprint(geometry),
            'entities':[],'objects':[],'doors':copy.deepcopy(list(doors)),'regions':copy.deepcopy(list(regions)),
            'lights':copy.deepcopy(list(lights)),'ambient_light':ambient,'knowledge':[]}


def entity(eid,p,*,radius=2500,height_u=6000,modes=('walk','swim','climb','fly','jump')):
    return {'entity_id':eid,'position':copy.deepcopy(p),
            'footprint':{'shape':'cylinder','radius_u':radius,'height_u':height_u},'movement_modes':list(modes)}


def make_query(s,inp,*,observer=None,qid=None):
    return {'kind':'SceneQuery','contract_version':CONTRACT_VERSION,
            'query_id':qid or 'k4c.query.'+inp['type'],'identity':query_identity(s,observer),'input':copy.deepcopy(inp)}


def navigation(s,start,end,*,actor='probe.hero',modes=('walk',),budget=10000000,observer=None):
    return make_query(s,{'type':'navigation','actor_id':actor,'start':start,'destination':end,'waypoints':[],
        'allowed_movement_modes':list(modes),'allow_extra_action_costs':False,
        'movement_profile':{'revision':1,'remaining_movement_u':budget,
            'capability_ids':['move.'+m for m in modes],'maximum_jump_distance_u':20000,
            'maximum_jump_rise_u':10000,'maximum_safe_fall_u':10000,'selected_movement_actions':[]}},observer=observer)
