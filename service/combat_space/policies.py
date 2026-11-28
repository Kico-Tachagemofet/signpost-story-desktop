"""Explicit spatial rule adapters. Unknown IDs fail closed, never default visible.

Production K4 registers adapters whose identities are pinned by BP-B's trusted
installed content. The demo registry below is deliberately opt-in.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class PenetrationPolicy:
    rule_id: str
    pass_obstacle_ids: frozenset[str] = frozenset()
    pass_object_ids: frozenset[str] = frozenset()
    cross_floors: bool = False


@dataclass(frozen=True)
class RegionPropagation:
    """Trusted effect-instance propagation, independent of polygon vertex order."""
    region_id: str
    effect_instance_id: str
    source_id: str
    source_fingerprint: str
    mode: str
    origin: tuple[int,int,int] | None = None
    support_surface_ids: frozenset[str] = frozenset()

    def __post_init__(self):
        from .traversal import _hash
        if not all(isinstance(v,str) and v for v in (self.region_id,self.effect_instance_id,self.source_id)) or not _hash(self.source_fingerprint):
            raise ValueError('REGION_PROPAGATION_SOURCE')
        supports=frozenset(self.support_surface_ids)
        if self.mode=='point':
            origin=tuple(self.origin) if self.origin is not None else ()
            if len(origin)!=3 or any(type(v) is not int or not -1000000000<=v<=1000000000 for v in origin) or supports:
                raise ValueError('REGION_PROPAGATION_ORIGIN')
            object.__setattr__(self,'origin',origin)
        elif self.mode=='ground_contact':
            if self.origin is not None or any(not isinstance(s,str) or not s for s in supports):raise ValueError('REGION_GROUND_SUPPORT')
        else:raise ValueError('REGION_PROPAGATION_MODE')
        object.__setattr__(self,'support_surface_ids',supports)


@dataclass(frozen=True)
class RegionalAmbient:
    """Trusted content rule for an already active Region effect instance.

    Higher priority wins; equal priorities use the policy's declaration order.
    This changes ambient illumination, not arbitrary magical darkness semantics.
    """
    effect_instance_id: str
    lighting: str
    priority: int

    def __post_init__(self):
        if not isinstance(self.effect_instance_id,str) or not self.effect_instance_id:
            raise ValueError('REGIONAL_AMBIENT_EFFECT_REQUIRED')
        if self.lighting not in ('bright','dim','dark','unknown') or type(self.priority) is not int:
            raise ValueError('INVALID_REGIONAL_AMBIENT_RULE')


@dataclass(frozen=True)
class SightPolicy:
    illumination_rule_id: str
    obscurement_rule_id: str
    partial_blocks: bool = True
    regional_ambient: tuple[RegionalAmbient,...] = ()

    def __post_init__(self):
        rules=tuple(self.regional_ambient)
        if any(not isinstance(rule,RegionalAmbient) for rule in rules):
            raise ValueError('TRUSTED_REGIONAL_AMBIENT_REQUIRED')
        if len({r.effect_instance_id for r in rules})!=len(rules):
            raise ValueError('DUPLICATE_REGIONAL_AMBIENT_EFFECT')
        object.__setattr__(self,'regional_ambient',rules)


class Policies:
    def __init__(self, penetrations=(), sights=(), regions=()):
        penetrations,sights,regions=tuple(penetrations),tuple(sights),tuple(regions)
        self.penetrations={p.rule_id:p for p in penetrations}
        self.sights={(p.illumination_rule_id,p.obscurement_rule_id):p for p in sights}
        self.regions={p.region_id:p for p in regions}
        if any(type(p) is not RegionPropagation for p in self.regions.values()):raise ValueError('TRUSTED_REGION_PROPAGATION_REQUIRED')
        if len(self.penetrations)!=len(tuple(penetrations)) or len(self.sights)!=len(tuple(sights)) or len(self.regions)!=len(tuple(regions)):
            raise ValueError('DUPLICATE_SPATIAL_POLICY')

    def penetration(self,rule_id):
        if rule_id not in self.penetrations: raise ValueError('UNSUPPORTED_PENETRATION_RULE')
        return self.penetrations[rule_id]

    def sight(self,context):
        return self.sights.get((context['illumination_rule_id'],context['obscurement_rule_id']))


def demo_policies():
    return Policies(
        (PenetrationPolicy('fixture.solid_walls'),PenetrationPolicy('demo.solid'),
         PenetrationPolicy('demo.cross_floor',cross_floors=True),
         PenetrationPolicy('demo.glass',pass_obstacle_ids=frozenset({'glass'}))),
        (SightPolicy('demo.illumination','demo.obscurement'),))


def selected_policy_fingerprint(policies,world):
    """Only selected-world policy facts enter public opaque path identities."""
    from dataclasses import asdict
    from service.combat_rules.validator import fingerprint
    obstacles={o['obstacle_id'] for o in world['geometry']['obstacles']}
    objects={o['object_id'] for o in world['objects']}
    regions={r['region_id']:r['effect_instance_id'] for r in world['regions']}
    effects=set(regions.values())
    surfaces={s['surface_id'] for s in world['geometry']['surfaces']}
    penetrations=[{'rule_id':p.rule_id,'pass_obstacle_ids':sorted(p.pass_obstacle_ids&obstacles),
        'pass_object_ids':sorted(p.pass_object_ids&objects),'cross_floors':p.cross_floors}
        for _,p in sorted(policies.penetrations.items())]
    sights=[{'illumination_rule_id':p.illumination_rule_id,'obscurement_rule_id':p.obscurement_rule_id,
        'partial_blocks':p.partial_blocks,'regional_ambient':[asdict(r) for r in p.regional_ambient if r.effect_instance_id in effects]}
        for _,p in sorted(policies.sights.items())]
    propagation=[]
    for rid,p in sorted(policies.regions.items()):
        if rid not in regions:continue
        raw=asdict(p);raw['support_surface_ids']=sorted(p.support_surface_ids&surfaces)
        raw['origin']=list(p.origin) if p.origin is not None else None;propagation.append(raw)
    return fingerprint({'penetrations':penetrations,'sights':sights,'regions':propagation})


def project_policies(policies,world,*,observer):
    """An active known effect never reveals its unobserved support associations.

    Empty known support is a real empty contact policy, not a missing emission
    origin. Authority retains and validates the complete trusted association.
    """
    from dataclasses import replace
    from .scene import SpatialError
    regions={r['region_id'] for r in world['regions']}
    surfaces={s['surface_id'] for s in world['geometry']['surfaces']}
    rules=[]
    for rid,rule in policies.regions.items():
        if rid not in regions:continue
        if rule.mode=='ground_contact':
            if observer:rule=replace(rule,support_surface_ids=rule.support_surface_ids&surfaces)
            elif not rule.support_surface_ids<=surfaces:raise SpatialError('REGION_SUPPORT_BINDING')
        rules.append(rule)
    return Policies(policies.penetrations.values(),policies.sights.values(),rules)
