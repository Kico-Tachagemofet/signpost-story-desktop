"""Trusted content compiler entry, not an app mutation or a new rules authority."""
from dataclasses import dataclass
import copy

from service.combat_rules.validator import validate_document,fingerprint
from service.combat_space.scene import compile_scene

from . import MAP_IDS,APPROVED_RULES,APPROVED_SPACE
from .inputs import verify_inputs
from .compiler import MapCompiler
from .structures import policies_for


@dataclass(frozen=True)
class MapCandidate:
    scene: dict
    metadata: dict
    policies: object
    installed_content: dict|None


def normalize_state(map_id,state=None):
    if map_id not in MAP_IDS:raise ValueError('UNKNOWN_MAP')
    state=copy.deepcopy(state or {})
    allowed={'time','doors'}|{'compass_rose':{'crate_shifted'},'seagrow':{'tide','vent'},
        'observatory':{'moonstone','statues_aligned','archive_exit_cleared','lift_progress_milli'},
        'dragons_rest':{'winch_height_u','winch_locked'}}[map_id]
    if set(state)-allowed:raise ValueError('UNKNOWN_MAP_STATE_FIELD')
    if state.get('time','day') not in ('day','night'):raise ValueError('TIME_REQUIRES_TRUSTED_DAY_OR_NIGHT')
    if not isinstance(state.get('doors',{}),dict):raise ValueError('DOOR_STATES_OBJECT_REQUIRED')
    if map_id=='compass_rose' and type(state.get('crate_shifted',False)) is not bool:raise ValueError('CRATE_STATE_BOOLEAN')
    if map_id=='seagrow':
        if state.get('tide','low') not in ('low','high') or state.get('vent','blocked') not in ('blocked','open'):raise ValueError('CAVE_STATE_ENUM')
    if map_id=='observatory':
        if state.get('moonstone','carried') not in ('carried','overlook_socket','rotunda_west_socket','rotunda_southwest_socket'):raise ValueError('ONE_PHYSICAL_MOONSTONE_LOCATION')
        if any(type(state.get(k,False)) is not bool for k in ('statues_aligned','archive_exit_cleared')):raise ValueError('STATUE_OR_CAVEIN_STATE_BOOLEAN')
        p=state.get('lift_progress_milli',0)
        if type(p) is not int or not 0<=p<=1000:raise ValueError('LIFT_PROGRESS_BOUND')
    if map_id=='dragons_rest':
        h=state.get('winch_height_u',50000)
        if type(h) is not int or not 0<=h<=50000:raise ValueError('WINCH_HEIGHT_BOUND')
        if type(state.get('winch_locked',True)) is not bool:raise ValueError('WINCH_LOCK_BOOLEAN')
    return state


def load_map(map_id,*,state=None,installed_content=None,scope=None,revision=1,allow_demo=False,verify=True):
    """Return a fresh full-authority candidate plus PRIVATE content metadata.

    K3 supplies actual entities, trusted body/mode/stance policies, stored
    Knowledge, scope/revision and installed content. No monster is spawned and
    no demo identity is silently promoted into an installed new-game ruleset.
    verify=False is only for a build process that just verified the exact inputs.
    """
    if verify:verify_inputs()
    if type(revision) is not int or revision<0:raise ValueError('TRUSTED_REVISION_REQUIRED')
    state=normalize_state(map_id,state);compiler=MapCompiler(map_id,state)
    known_doors={c['id'] for c in compiler.author['connections'] if c['kind']=='door'}
    if set(state.get('doors',{}))-known_doors:raise ValueError('UNKNOWN_SOURCE_DOOR')
    s,meta=compiler.build(installed_content=installed_content,scope=scope,allow_demo=allow_demo)
    s['revision']=revision
    meta['input_gate']={'rules':APPROVED_RULES,'space':APPROVED_SPACE}
    meta['geometry_fingerprint']=s['geometry_fingerprint']
    meta['candidate_unpublished']=True
    policies=policies_for(meta)
    compile_scene(s,installed_content=installed_content,allow_demo=allow_demo,policies=policies)
    return MapCandidate(s,meta,policies,copy.deepcopy(installed_content))


def with_runtime_entities(candidate,entities,knowledge=()):
    """Copy only explicitly supplied K3 entities and stored observer snapshots.

    This does not infer knowledge by known IDs, derive a default player radius,
    resolve friend/enemy passage, or authorize a carrier/action.
    """
    s=copy.deepcopy(candidate.scene);s['entities']=copy.deepcopy(list(entities));s['knowledge']=copy.deepcopy(list(knowledge))
    problems=validate_document(s,installed_content=candidate.installed_content)
    if problems:raise ValueError(str(problems[0]))
    return s
