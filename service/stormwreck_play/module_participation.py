"""Narrow server-owned source for the adopted two-PC common walking group.

This proves current cohort/movement, not stealth success, assistance, a statue
operator choice or NPC state. C's same-attempt rolls and effects remain needed.
"""
from copy import deepcopy
from . import journey
from .policies import CURRENT_SHA256
from .world_gate import validate_world,host_binding

def group_walk_fact(state,a):
    from . import service as b
    b._authority(state,a)
    b._need(a.actor_name=='Ada' and {p.name for p in a.party}=={'Ada','Leon'} and len(a.party)==2,
        'MODULE_GROUP_SCOPE','共同安静通行采用玩家明确选择与当前两人队伍，不能由同伴独立动作强行带动玩家。')
    material=validate_world(state,a)
    b._need(material is not None,'MODULE_GROUP_SOURCE','需要已核定的当前人物与世界来源，旧原始HP不提供通行许可。')
    from .traversal import _movement
    movement=_movement(state,a,'walk')
    expected=host_binding(material);latest=material['latest_source']
    owners=[e for e in a.effective_events if type(e) is dict and e.get('game_id')==a.game_id and e.get('source')=='engine'
        and e.get('type')==latest['owner_kind'] and (e.get('payload') or {}).get('world_binding')==expected]
    b._need(len(owners)==1,'MODULE_GROUP_SOURCE','共同通行缺少当前有效的原Host世界来源。')
    return {'fact_id':'party.common_walking_group','value':{'participant_actor_ids':[p.actor_id for p in a.party],
            'movement_mode':'walk','assistance_authorized':False,'independent_operator_authorized':False},
        'source_kind':'world_material',
        'source_ref':{'adoption':'root.approved.common_two_PC_journey.v1','journey_policy_sha256':journey.POLICY_SHA256,
            'traversal_policy_sha256':CURRENT_SHA256,'world_binding':deepcopy(expected),'movement_evidence_fingerprints':movement},
        'receipt_id':latest['world_receipt_id'],'source_event_id':owners[0]['event_id']}
