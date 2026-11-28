"""Read-only scene compilation with closed contract and geometry validation."""
from collections import OrderedDict
from dataclasses import dataclass
import copy
from functools import lru_cache

from shapely.geometry import Point, LineString
from shapely.validation import explain_validity

from service.combat_rules.validator import (
    Issue, canonical_json, fingerprint, query_identity, rules_pin,
    validate_document, require_mechanical_content, projected_geometry,
)
from service.combat_rules.baseline import verify_baseline
from . import APPROVED_BASELINE
from .geometry import polygon, ring_error, area_shape, xy, xyz, height, floor_hit, prism_hit, disk,on_plane
from .policies import Policies, demo_policies


class SpatialError(ValueError):
    def __init__(self,code,path='',message='Spatial input is invalid'):
        self.issue=Issue(code,path,message)
        super().__init__(f'{code} {path}: {message}')


def require_issues(issues):
    if issues:
        e=issues[0]
        raise SpatialError(e.code,e.path,e.message)


@lru_cache(maxsize=4)
def verify_contract(expected=APPROVED_BASELINE):
    result=verify_baseline(expected_fingerprint=expected)
    if not result['ok']:
        raise SpatialError('CONTRACT_BASELINE_GATE','', 'Approved combat_rules baseline is unavailable; obtain a newly approved fingerprint')
    return result


def select_world(scene,observer_id):
    """Never dereference known IDs against present-day hidden authority."""
    if observer_id is None:
        return {key:copy.deepcopy(scene[key]) for key in
                ('geometry','entities','objects','doors','regions','lights','ambient_light')},{}
    known=next((k for k in scene['knowledge'] if k['observer_id']==observer_id),None)
    if known is None: raise SpatialError('OBSERVER_UNKNOWN')
    world={'geometry':copy.deepcopy(known['geometry_snapshot']),
           'ambient_light':known['ambient_light_snapshot']}
    visibility={o['entity_id']:o['visibility'] for o in known['entity_observations']}
    world['entities']=[{'entity_id':o['entity_id'],'position':copy.deepcopy(o['last_known_position']),
                        'footprint':copy.deepcopy(o['last_known_footprint'])} for o in known['entity_observations']]
    for field in ('objects','doors','regions','lights'):
        obsfield={'objects':'object_observations','doors':'door_observations',
                  'regions':'region_observations','lights':'light_observations'}[field]
        world[field]=[copy.deepcopy(o['last_known_state']) for o in known[obsfield]]
    return world,visibility


def geometry_issues(world):
    result=[];g=world['geometry'];surfaces={s['surface_id']:s for s in g['surfaces']}
    shapes={}
    def add(code,path,msg): result.append(Issue(code,path,msg))
    for i,s in enumerate(g['surfaces']):
        at=f'/geometry/surfaces/{i}'
        for j,ring in enumerate([s['polygon'],*s['holes']]):
            error=ring_error(ring)
            if error:add('INVALID_RING',at+f'/rings/{j}',error)
        p=polygon(s['polygon'],s['holes']);shapes[s['surface_id']]=p
        if not p.is_valid:add('INVALID_SURFACE',at,explain_validity(p))
        outer=polygon(s['polygon'])
        for j,h in enumerate(s['holes']):
            if not outer.contains(polygon(h)):
                add('HOLE_CONTAINMENT',at+f'/holes/{j}','Hole must lie strictly inside its exterior')
        # Explicit height planes can otherwise overflow allowed coordinates at far vertices.
        for point in s['polygon']:
            if abs(height(s['height_plane'],*xy(point)))>1000000000:
                add('SURFACE_HEIGHT_RANGE',at,'Surface plane exceeds coordinate range')
    for i,o in enumerate(g['obstacles']):
        error=ring_error(o['polygon'])
        if error:add('INVALID_OBSTACLE',f'/geometry/obstacles/{i}',error)
        if not polygon(o['polygon']).is_valid:
            add('INVALID_OBSTACLE',f'/geometry/obstacles/{i}',explain_validity(polygon(o['polygon'])))
    for i,r in enumerate(world['regions']):
        p,_,_=area_shape(r['area'])
        if p.is_empty or not p.is_valid:add('INVALID_AREA',f'/regions/{i}/area',explain_validity(p))
    def poscheck(p,path,walkable=False):
        sid=p['surface_id']
        if sid is None:return
        if sid not in surfaces:
            add('SURFACE_REFERENCE',path,'Unknown surface in selected world');return
        s=surfaces[sid]
        if p['layer_id']!=s['layer_id']:add('SURFACE_LAYER',path,'Layer differs from surface')
        if not on_plane(s['height_plane'],p):
            add('SURFACE_HEIGHT',path,'Position differs from its rational height plane')
        if not shapes[sid].covers(Point(xy(p))):
            add('POSITION_OUTSIDE_SURFACE',path,'Grounded point is outside its surface or in a hole')
        if walkable and not s['traversal_modes']:add('SPAWN_NOT_TRAVERSABLE',path,'Spawn needs a declared traversable surface')
    for field in ('entities','objects','lights'):
        for i,e in enumerate(world[field]):
            p=e['position'];poscheck(p,f'/{field}/{i}/position',field=='entities')
            if field=='entities' and p['surface_id'] in shapes:
                shape=shapes[p['surface_id']];pt=Point(xy(p))
                if all(g.is_valid for g in shapes.values()):
                    permitted=set(e.get('movement_modes',[m for s in surfaces.values() for m in s['traversal_modes']]))
                    support=joint_support(world,p['surface_id'],permitted)
                    if support.boundary.distance(pt)<e['footprint']['radius_u']-1:
                        add('SPAWN_CLEARANCE',f'/{field}/{i}/position','Cylinder footprint is outside the traversable face or crosses a hole')
    for i,c in enumerate(g['connections']):
        at=f'/geometry/connections/{i}'
        poscheck(c['from_position'],at+'/from_position',True)
        poscheck(c['to_position'],at+'/to_position',True)
        if c['from_position']==c['to_position']:
            add('ZERO_CONNECTION',at,'A connection must change world position or surface')
    return result


class CompiledScene:
    """Private snapshot; the public DTO projection contains no compiled authority."""
    def __init__(self,world,visibility,identity,policies,observer_id,traversal_policy=None):
        self.world=world;self.visibility=visibility;self.identity=copy.deepcopy(identity)
        from .policies import project_policies
        policies=project_policies(policies,world,observer=observer_id is not None)
        self.policies=copy.deepcopy(policies);self.observer_id=observer_id
        if traversal_policy is not None:
            from .traversal import validate_selected_policy
            validate_selected_policy(traversal_policy,world,identity,policies)
        self.traversal_policy=traversal_policy
        from .policies import selected_policy_fingerprint
        self.policy_fingerprint=selected_policy_fingerprint(policies,world)
        self.surfaces={s['surface_id']:s for s in world['geometry']['surfaces']}
        self.surface_shapes={k:polygon(s['polygon'],s['holes']) for k,s in self.surfaces.items()}
        self.entities={e['entity_id']:e for e in world['entities']}
        self.objects={e['object_id']:e for e in world['objects']}
        self.regions={r['region_id']:r for r in world['regions']}
        self.area_shapes={k:area_shape(r['area']) for k,r in self.regions.items()}
        doorstates={d['obstacle_id']:d['state'] for d in world['doors']}
        self.obstacles={o['obstacle_id']:o for o in world['geometry']['obstacles']
                        if doorstates.get(o['obstacle_id'])!='open'}
        self.obstacle_shapes={k:polygon(o['polygon']) for k,o in self.obstacles.items()}
        self.object_shapes={k:disk(xy(o['position']),o['footprint']['radius_u']) for k,o in self.objects.items()}
        self.fingerprint=fingerprint(world)
        self._nav_cache={}
        self._support_cache={}
        self._edge_cache={} # Only validated immutable selected-world geometry; bounded below.

    def support(self,sid,permitted_modes):
        key=(sid,tuple(sorted(permitted_modes)))
        if key not in self._support_cache:self._support_cache[key]=joint_support(self.world,sid,set(permitted_modes),return_ids=True)
        return self._support_cache[key]

    def entity(self,eid):
        if eid not in self.entities:raise SpatialError('UNKNOWN_SELECTED_ENTITY','', 'Entity is outside the selected world')
        return self.entities[eid]

    def position(self,p):
        sid=p['surface_id']
        if sid is None:return
        if sid not in self.surfaces:raise SpatialError('UNKNOWN_SELECTED_SURFACE')
        s=self.surfaces[sid]
        if s['layer_id']!=p['layer_id'] or not on_plane(s['height_plane'],p):
            raise SpatialError('INVALID_GROUNDED_POSITION')
        if not self.surface_shapes[sid].covers(Point(xy(p))):raise SpatialError('POSITION_OUTSIDE_SURFACE')

    def ray_hits(self,a,b,channel,policy=None,*,cross_floors=False,partial_blocks=True):
        """Sorted private blockers, including zero-XY rays and rational-plane floors."""
        hits=[]
        for oid,o in self.obstacles.items():
            if channel not in o['blocks']:continue
            if policy and oid in policy.pass_obstacle_ids:continue
            if channel=='vision' and (o['vision_opacity']=='none' or
                                     o['vision_opacity']=='partial' and not partial_blocks):continue
            hit=prism_hit(a,b,self.obstacle_shapes[oid],o['z_min_u'],o['z_max_u'])
            if hit is not None:hits.append((hit[0],oid,'obstacle'))
        for oid,o in self.objects.items():
            if channel not in o['blocks'] or policy and oid in policy.pass_object_ids:continue
            p=o['position'];f=o['footprint']
            hit=prism_hit(a,b,self.object_shapes[oid],p['z_u'],p['z_u']+f['height_u'])
            if hit is not None:hits.append((hit[0],oid,'object'))
        if not (cross_floors or policy and policy.cross_floors):
            for sid,s in self.surfaces.items():
                if channel not in s['floor_blocks']:continue
                t=floor_hit(a,b,s,self.surface_shapes[sid])
                if t is not None:hits.append((t,sid,'floor'))
        return sorted(hits,key=lambda h:(h[0],h[2],h[1]))


_COMPILED=OrderedDict()


def compile_scene(scene,observer_id=None,*,installed_content=None,allow_demo=False,
                  policies=None,traversal_policy=None,use_cache=True,approved_baseline=APPROVED_BASELINE):
    """Validate then compile one authority or stored observer snapshot.

    Formal callers must supply BP-B/K3 trusted ContentInstallation and explicit
    policy adapters. allow_demo is only for isolated fixtures, never a new-game pin.
    """
    if not allow_demo:require_issues(require_mechanical_content(installed_content))
    if allow_demo and installed_content is None and scene.get('rules')!=rules_pin():
        raise SpatialError('DEMO_PIN_REQUIRED')
    require_issues(validate_document(scene,installed_content=installed_content))
    if policies is None:
        policies=demo_policies() if allow_demo else Policies()
    world,visibility=select_world(scene,observer_id)
    require_issues(geometry_issues(world))
    ident=query_identity(scene,observer_id)
    from .policies import project_policies
    policies=project_policies(policies,world,observer=observer_id is not None)
    if traversal_policy is not None:
        from .traversal import validate_selected_policy
        validate_selected_policy(traversal_policy,world,ident,policies)
    policykey=repr((policies.penetrations,policies.sights,policies.regions))
    key=(fingerprint(world),canonical_json(ident),policykey,
         traversal_policy.snapshot_fingerprint if traversal_policy is not None else None)
    if use_cache and key in _COMPILED:
        _COMPILED.move_to_end(key);return _COMPILED[key]
    compiled=CompiledScene(world,visibility,ident,policies,observer_id,traversal_policy)
    if use_cache:
        _COMPILED[key]=compiled
        while len(_COMPILED)>16:_COMPILED.popitem(last=False)
    return compiled


def clear_caches():
    _COMPILED.clear()


def joint_support(world,sid,permitted_modes,*,return_ids=False):
    """Compatible adjacent faces support a footprint jointly, not as fake ledges."""
    import shapely as sh
    from .geometry import plane_value
    surfaces={s['surface_id']:s for s in world['geometry']['surfaces']}
    shapes={k:polygon(s['polygon'],s['holes']) for k,s in surfaces.items()}
    connected={sid};queue=[sid]
    while queue:
        key=queue.pop();source=surfaces[key]
        for other,s in surfaces.items():
            if other in connected or not set(s['traversal_modes']) & permitted_modes:continue
            meeting=shapes[key].intersection(shapes[other])
            if meeting.is_empty:continue
            coords=sh.get_coordinates(meeting)
            if len(coords)<2:continue # point-touch does not create cylinder clearance
            if all(abs(plane_value(source['height_plane'],x,y)-plane_value(s['height_plane'],x,y))<=1 for x,y in coords):
                connected.add(other);queue.append(other)
    support=sh.union_all([shapes[k] for k in sorted(connected)])
    # A physical floor may have a separate coincident traversable stratum
    # (e.g. submerged swimming). It is the same supporting material, not a
    # ceiling created by extrapolating the adjacent ramp's plane. Recognize
    # only an exact occupied-shape and rational-plane match to a face already
    # reachable in the selected movement modes; never enlarge walkable space.
    support_ids=set(connected)
    for other,s in surfaces.items():
        if other in connected:continue
        p=s['height_plane']
        for key in connected:
            source=surfaces[key]
            if not set(source['traversal_modes'])&permitted_modes:continue
            q=source['height_plane']
            if all(p[k]*q['denominator']==q[k]*p['denominator'] for k in ('a_num','b_num','c_num')) and shapes[other].equals(shapes[key]):
                support_ids.add(other);break
    return (support,support_ids) if return_ids else support

