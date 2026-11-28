"""Deterministic Stormwreck proposals; persistence belongs to the existing Host."""
from .catalog import catalog, CATALOG_SHA256
from .models import Actor, Authority, PlayError, NpcPresence, BattleBinding
from .service import initial, view, preview, propose, request_status, current_room
from .consequences import guard, POLICY_SHA256
from .owned_time import declaration_preflight, begin_source, declare_clock, RoomTimeSource, BeginTimeSource
from .traversal import POLICY_SHA256 as TRAVERSAL_POLICY_SHA256
from .combat_time import CombatTimeSource,CombatSegment,combat_preflight,combat_binding,source_from_c,propose_combat_time,consumed_combat_segments

__all__ = ["catalog", "initial", "view", "preview", "propose", "request_status", "current_room",
           "Actor", "Authority", "PlayError", "NpcPresence", "BattleBinding", "guard", "POLICY_SHA256", "CATALOG_SHA256",
           "declaration_preflight", "begin_source", "declare_clock", "RoomTimeSource", "BeginTimeSource", "TRAVERSAL_POLICY_SHA256",
           "CombatTimeSource","CombatSegment","combat_preflight","combat_binding","source_from_c","propose_combat_time","consumed_combat_segments"]


from .world_operation_time import WorldOperationTimeSource,world_operation_preflight_clock,world_operation_binding,world_source_from_c,propose_world_operation_time
__all__ += ["WorldOperationTimeSource","world_operation_preflight_clock","world_operation_binding","world_source_from_c","propose_world_operation_time"]
from .module_operations import world_operation_options,world_operation_preflight
from .module_materials import module_materials
__all__ += ['world_operation_options','world_operation_preflight','module_materials']
from .world_operation_consequences import propose_world_operation_consequence
__all__ += ['propose_world_operation_consequence']
from .encounter_begin import propose_encounter_begin
__all__ += ['propose_encounter_begin']
from .world_rest_consequences import propose_world_rest_consequence,world_rest_scene_source
from .world_contacts import contact_source
__all__ += ['propose_world_rest_consequence','world_rest_scene_source','contact_source']
from .world_contact_consequences import propose_world_contact_consequence,resident_presences
__all__ += ['propose_world_contact_consequence','resident_presences']
from .initial_world import declare_initial_world_clock
__all__ += ['declare_initial_world_clock']
