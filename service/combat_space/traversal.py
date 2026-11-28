"""Trusted, closed installation adapters; never a client authorization document.

K3 supplies known relationship/size decisions and installed body/posture sources.
The geometry service binds their complete selected projection and retains bodies.
Restoration requires independently pinned source AND saved snapshot fingerprints.
"""
from dataclasses import dataclass,asdict
import json

from service.combat_rules.validator import canonical_json,fingerprint,query_identity
from .geometry import xy

VOLUNTARY=frozenset(('walk','swim','climb','fly','jump'))


def _hash(value):
    return isinstance(value,str) and len(value)==71 and value.startswith('sha256:') and all(c in '0123456789abcdef' for c in value[7:])


def actor_state(entity):
    return {'entity_id':entity['entity_id'],'position':entity['position'],'footprint':entity['footprint']}


@dataclass(frozen=True)
class PassageGrant:
    entity_id: str
    basis: str
    condition_id: str
    condition_fingerprint: str
    entity_snapshot_json: str

    def __post_init__(self):
        if self.basis not in ('nonhostile','hostile_size_difference') or not self.entity_id or not self.condition_id:
            raise ValueError('INVALID_TRUSTED_PASSAGE_GRANT')
        if not _hash(self.condition_fingerprint):raise ValueError('PASSAGE_CONDITION_FINGERPRINT')
        value=json.loads(self.entity_snapshot_json)
        if set(value)!= {'entity_id','position','footprint'} or value['entity_id']!=self.entity_id:
            raise ValueError('PASSAGE_ENTITY_SNAPSHOT')
        object.__setattr__(self,'entity_snapshot_json',canonical_json(value))


@dataclass(frozen=True)
class TraversalPolicy:
    version: int
    source_id: str
    source_fingerprint: str
    profile_id: str
    posture_id: str
    actor_id: str
    actor_snapshot_json: str
    identity_json: str
    world_fingerprint: str
    geometry_policy_fingerprint: str
    terrain_snapshot_json: str
    squeeze_extra: int
    grants: tuple[PassageGrant,...] = ()

    def __post_init__(self):
        if type(self.version) is not int or self.version!=1 or not all(isinstance(v,str) and v for v in
                (self.source_id,self.profile_id,self.posture_id,self.actor_id)):
            raise ValueError('INVALID_TRUSTED_TRAVERSAL_POLICY')
        if not all(_hash(v) for v in (self.source_fingerprint,self.world_fingerprint,self.geometry_policy_fingerprint)):raise ValueError('TRAVERSAL_SOURCE_FINGERPRINT')
        if type(self.squeeze_extra) is not int or self.squeeze_extra not in (0,1):raise ValueError('TRAVERSAL_SQUEEZE_EXTRA')
        grants=tuple(self.grants)
        if any(type(g) is not PassageGrant for g in grants) or len({g.entity_id for g in grants})!=len(grants):
            raise ValueError('TRAVERSAL_GRANTS')
        if any(g.entity_id==self.actor_id for g in grants):raise ValueError('TRAVERSAL_SELF_GRANT')
        actor=json.loads(self.actor_snapshot_json)
        if set(actor)!={'entity_id','position','footprint'} or actor['entity_id']!=self.actor_id:raise ValueError('TRAVERSAL_ACTOR_SNAPSHOT')
        object.__setattr__(self,'actor_snapshot_json',canonical_json(actor))
        object.__setattr__(self,'identity_json',canonical_json(json.loads(self.identity_json)))
        terrain=json.loads(self.terrain_snapshot_json)
        if type(terrain) is not list:raise ValueError('TRAVERSAL_TERRAIN_SNAPSHOT')
        object.__setattr__(self,'terrain_snapshot_json',canonical_json(terrain))
        object.__setattr__(self,'grants',tuple(sorted(grants,key=lambda g:g.entity_id)))

    @property
    def snapshot_fingerprint(self):return fingerprint(self.to_snapshot())

    def to_snapshot(self):
        """Persist privately beside the immutable path, never in player HTML."""
        result=asdict(self);result['grants']=[asdict(g) for g in self.grants];return result

    @classmethod
    def restore(cls,snapshot,*,expected_source_fingerprint,expected_snapshot_fingerprint):
        if type(snapshot) is not dict or set(snapshot)!=set(cls.__dataclass_fields__):raise ValueError('TRAVERSAL_SNAPSHOT_FIELDS')
        if not _hash(expected_source_fingerprint) or not _hash(expected_snapshot_fingerprint):raise ValueError('TRUSTED_TRAVERSAL_PINS_REQUIRED')
        if snapshot['source_fingerprint']!=expected_source_fingerprint or fingerprint(snapshot)!=expected_snapshot_fingerprint:
            raise ValueError('TRAVERSAL_SNAPSHOT_PIN')
        raw=dict(snapshot)
        if type(raw['grants']) is not list or any(type(g) is not dict or set(g)!=set(PassageGrant.__dataclass_fields__) for g in raw['grants']):
            raise ValueError('TRAVERSAL_GRANT_FIELDS')
        raw['grants']=tuple(PassageGrant(**g) for g in raw['grants'])
        return cls(**raw)


def make_traversal_policy(scene,actor_id,*,observer_id=None,source_id,source_fingerprint,
                          profile_id,posture_id='standing',squeeze=False,passage_grants=(),policies=None):
    """K3-only factory. Unknown facts are filtered BEFORE policy identity exists.

    passage_grants are closed trusted tuples(entity_id,basis,condition_id,
    condition_fingerprint). The caller resolves known relationship/size rules;
    a grant's label or a client approval string has no authority in this module.
    """
    from .scene import select_world,SpatialError
    from .policies import selected_policy_fingerprint,demo_policies
    if type(squeeze) is not bool:raise ValueError('EXPLICIT_SQUEEZE_SELECTION_REQUIRED')
    world,_=select_world(scene,observer_id);entities={e['entity_id']:e for e in world['entities']}
    if actor_id not in entities:raise SpatialError('UNKNOWN_SELECTED_ENTITY')
    grants=[]
    for eid,basis,condition_id,condition_fp in passage_grants:
        if eid not in entities:continue
        grants.append(PassageGrant(eid,basis,condition_id,condition_fp,canonical_json(actor_state(entities[eid]))))
    return TraversalPolicy(1,source_id,source_fingerprint,profile_id,posture_id,actor_id,
        canonical_json(actor_state(entities[actor_id])),canonical_json(query_identity(scene,observer_id)),fingerprint(world),
        selected_policy_fingerprint(policies or demo_policies(),world),canonical_json(world['regions']),int(squeeze),tuple(grants))


def validate_selected_policy(policy,world,identity,policies):
    from .scene import SpatialError
    if type(policy) is not TraversalPolicy:raise SpatialError('TRUSTED_TRAVERSAL_POLICY_REQUIRED')
    entities={e['entity_id']:e for e in world['entities']}
    if policy.identity_json!=canonical_json(identity) or policy.world_fingerprint!=fingerprint(world):raise SpatialError('STALE_TRAVERSAL_POLICY')
    from .policies import selected_policy_fingerprint
    if policy.geometry_policy_fingerprint!=selected_policy_fingerprint(policies,world) or policy.terrain_snapshot_json!=canonical_json(world['regions']):
        raise SpatialError('TRAVERSAL_SPATIAL_POLICY_BINDING')
    if policy.actor_id not in entities or policy.actor_snapshot_json!=canonical_json(actor_state(entities[policy.actor_id])):
        raise SpatialError('TRAVERSAL_ACTOR_BINDING')
    for grant in policy.grants:
        if grant.entity_id not in entities or grant.entity_snapshot_json!=canonical_json(actor_state(entities[grant.entity_id])):
            raise SpatialError('TRAVERSAL_ENTITY_BINDING')


def selected_policy(compiled,actor_id=None):
    from .scene import SpatialError
    policy=getattr(compiled,'traversal_policy',None)
    if policy is not None and actor_id is not None and actor_id!=policy.actor_id:raise SpatialError('TRAVERSAL_ACTOR_BINDING')
    return policy


def may_pass(compiled,actor_id,entity_id,mode):
    policy=selected_policy(compiled,actor_id)
    return mode in VOLUNTARY and policy is not None and any(g.entity_id==entity_id for g in policy.grants)


def occupied(compiled,position,actor_id,footprint):
    """Positive 3D body overlap; boundary contact keeps the approved1u rule."""
    import math
    for eid,e in compiled.entities.items():
        if eid==actor_id:continue
        p=e['position'];f=e['footprint']
        if position['z_u']>=p['z_u']+f['height_u'] or position['z_u']+footprint['height_u']<=p['z_u']:continue
        if math.dist(xy(position),xy(p))<footprint['radius_u']+f['radius_u']-1-1e-7:return True
    return False


def bind_path_id(path_id,policy):
    return path_id if policy is None else path_id+'.traversal.'+policy.snapshot_fingerprint[7:]


def verify_traversal_binding(path,policy,*,expected_source_fingerprint,expected_policy_fingerprint):
    """Verify the SAVED original binding, independently of a later scene revision."""
    from .scene import SpatialError
    from .paths import verify_path
    verify_path(path)
    if type(policy) is not TraversalPolicy or policy.source_fingerprint!=expected_source_fingerprint or policy.snapshot_fingerprint!=expected_policy_fingerprint:
        raise SpatialError('TRAVERSAL_SNAPSHOT_PIN')
    if policy.identity_json!=canonical_json(path['identity']):raise SpatialError('TRAVERSAL_PATH_IDENTITY')
    if not path['path_id'].endswith('.traversal.'+policy.snapshot_fingerprint[7:]):raise SpatialError('TRAVERSAL_PATH_BINDING')
    if path['segments'] and path['segments'][0]['start']!=json.loads(policy.actor_snapshot_json)['position']:
        raise SpatialError('TRAVERSAL_PATH_ACTOR_ORIGIN')
    return policy
