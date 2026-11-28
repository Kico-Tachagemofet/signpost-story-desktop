"""Host-owned authority values; no user JSON authority or executable hooks."""
from dataclasses import dataclass


class PlayError(ValueError):
    def __init__(self, code, detail, **data):
        super().__init__(detail)
        self.code, self.detail, self.data = code, detail, data

    def public(self):
        return {"ok": False, "error": {"code": self.code, "detail": self.detail, **self.data}}


@dataclass(frozen=True)
class Actor:
    actor_id: str
    name: str
    level: int


@dataclass(frozen=True)
class NpcPresence:
    ref: str
    name: str
    location_id: str
    room_id: str
    source_event_ids: tuple[str, ...]


@dataclass(frozen=True)
class BattleBinding:
    begin_event_id: str
    host_event_id: str
    summary: dict


@dataclass(frozen=True)
class Authority:
    game_id: str
    branch_id: str
    revision: int
    scene_id: str
    location_id: str
    room_id: str | None
    actor_id: str
    actor_name: str
    party: tuple[Actor, ...]
    effective_events: tuple[dict, ...] = ()
    npc_presences: tuple[NpcPresence, ...] = ()
    party_capabilities: tuple[dict, ...] = ()
    battle_bindings: tuple[BattleBinding, ...] = ()
    traversal_capabilities: tuple[dict, ...] = ()
    world_parties: tuple[dict, ...] = ()

