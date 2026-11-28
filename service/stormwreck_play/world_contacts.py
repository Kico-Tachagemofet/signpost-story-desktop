"""Finite ordinary contact sources; C owns presence, hearing and mechanics."""
from copy import deepcopy
from pathlib import Path
from service.combat_rules.validator import strict_loads

DATA = strict_loads(Path(__file__).with_name('world_interactions_data.json').read_text(encoding='utf-8-sig'))
if (DATA.get('schema') != 'stormwreck-world-interactions/1'
        or {row.get('npc_ref') for row in DATA.get('npcs', [])} != {'npc.kilnip', 'npc.frub'}
        or DATA.get('contact', {}).get('duration_seconds') != 6
        or DATA.get('voice_sample', {}).get('duration_seconds') != 60):
    raise RuntimeError('WORLD_INTERACTION_SOURCE_INVALID')


def _b():
    from . import service
    return service


def current_room_source(state, a, c=None):
    """The actual saved room/arrival, rather than the request's chosen target."""
    b = _b(); c = b._core(state, a) if c is None else c; room = b._room(c, a)
    position = c['position'] or {}
    if position.get('scene_id') == a.scene_id and position.get('location_id') == a.location_id:
        from .consequences import _anchor
        event = _anchor(a, position['receipt_id'])
        return {'owner_event_id': event['event_id'], 'owner_receipt_id': position['receipt_id'],
            'owner_type': 'engine.play', 'room_id': room}
    from .consequences import _events
    values = []
    for event in _events(a).values():
        receipt = event.get('payload', {}).get('receipt') or {}; move = receipt.get('scene_transition') or {}
        if (event.get('type') == 'engine.journey' and move.get('destination_scene_id') == a.scene_id
                and move.get('to_location_id') == a.location_id and move.get('arrival_room_id') == room):
            values.append(event)
        origin = receipt.get('source', {}).get('initial_source') or {}
        if (event.get('type') == 'world.runtime' and receipt.get('operation') == 'initial_author'
                and origin.get('scope', {}).get('scene_id') == a.scene_id
                and origin.get('location_id') == a.location_id and origin.get('room_id') == room):
            values.append(event)
    b._need(bool(values), 'CONTACT_ARRIVAL_REQUIRED', '先沿正常路线抵达当前接触地点。')
    event = max(values, key=lambda value: value['seq'])
    return {'owner_event_id': event['event_id'], 'owner_receipt_id': event['payload']['receipt']['receipt_id'],
        'owner_type': event['type'], 'room_id': room}


def contact_source(state, a, *, contact_id):
    """Private B input for C's source-bound ordinary A1 contact."""
    b = _b(); c = b._core(state, a); source = DATA['contact']
    b._need(contact_id == 'scene.A1.contact' and a.location_id == source['location_id']
        and b._room(c, a) == source['room_id'], 'CONTACT_LOCATION_REQUIRED', '请在A1僧房接触点与这两位实际居民交谈。')
    b._writable(state, a)
    return {'contract_version': 'stormwreck-contact-source/1',
        'scope': {'game_id': a.game_id, 'branch_id': a.branch_id, 'scene_id': a.scene_id},
        'source_revision': a.revision, 'actor_id': a.actor_id, 'contact_id': contact_id,
        'arrival': current_room_source(state, a, c), 'contact': deepcopy(source),
        'npcs': deepcopy(DATA['npcs']), 'source_refs': deepcopy(DATA['sources']['residents'])}
