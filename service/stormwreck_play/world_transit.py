"""Finite reader for C receipt/3 logical arrivals paired to actual B owners."""
from service.combat_rules.validator import fingerprint


def validate_source(a, receipt):
    from . import service as b
    source = receipt['source']; position = source['position_source']; clock = source['clock_receipt']
    b._need(type(position) is dict and set(position) == {'contract_version', 'kind', 'receipt', 'participants'}
        and position['contract_version'] == 'common-world-position-source/1' and position['kind'] in ('room', 'journey'),
        'WORLD_POSITION_SOURCE', '实际逻辑到达需要已实现的完整位置来源。')
    owner = position['receipt']; scope = receipt['scope']; ids = position['participants']
    b._need(type(owner) is dict and type(ids) is list and ids == sorted(set(ids))
        and sorted(clock.get('travelers') or []) == ids and owner.get('request_id') == receipt['request_id']
        and owner.get('game_id') == scope['game_id'] and owner.get('branch_id') == scope['branch_id']
        and type(owner.get('source_revision')) is int and owner['source_revision'] == clock.get('source_revision'),
        'WORLD_POSITION_SOURCE', '同次到达、实际全队、唯一钟和提交修订不一致。')
    if position['kind'] == 'room':
        binding = clock.get('owned_source') or {}
        b._need(owner.get('schema') == 'stormwreck-play-receipt/6' and owner.get('action_id') == 'room.enter'
            and owner.get('scene_id') == scope['scene_id'] and owner.get('time_source') == binding
            and binding.get('owner_receipt_id') == owner.get('receipt_id') and binding.get('kind') == 'stormwreck.room_operation/3',
            'WORLD_POSITION_SOURCE', '房间到达必须指向同次实际通行与时钟。')
        owner_type = 'engine.play'
    else:
        b._need(owner == clock and owner.get('schema') == 'stormwreck-journey-receipt/6'
            and (owner.get('intent') or {}).get('action_id') == 'journey.travel'
            and type(owner.get('scene_transition')) is dict and owner.get('commit_scene_id') == scope['scene_id'],
            'WORLD_POSITION_SOURCE', '场景到达必须指向实际旅行与进场。')
        owner_type = 'engine.journey'
    events = [e for e in a.effective_events if type(e) is dict and e.get('source') == 'engine' and e.get('game_id') == a.game_id]
    def find(typ, value):
        rows = [e for e in events if e.get('type') == typ and (e.get('payload') or {}).get('receipt') == value]
        b._need(len(rows) == 1, 'WORLD_POSITION_SOURCE', '实际到达、唯一钟与C位置结果须同次完整保存。')
        return rows[0]
    owner_event = find(owner_type, owner)
    clock_event = find('engine.journey', clock)
    world_event = find('world.runtime', receipt)
    b._need(all(e.get('branch_id') == scope['branch_id'] and e.get('scene_id') == scope['scene_id']
        and e.get('request_id') == receipt['request_id'] and e.get('engine_revision') == owner['source_revision'] + 1
        and type(e.get('seq')) is int and e['seq'] > 0 for e in (owner_event, clock_event, world_event))
        and (world_event.get('payload') or {}).get('schema') == ('common-world-event/5'
            if receipt.get('contract_version') == 'common-world-receipt/5' else 'common-world-event/3')
        and world_event['payload'].get('kind') == 'transit'
        and world_event['payload'].get('world_binding', {}).get('world_receipt_id') == receipt['receipt_id']
        and world_event['payload']['world_binding'].get('world_result_fingerprint') == fingerprint(receipt),
        'WORLD_POSITION_SOURCE', '逻辑到达原件不属于同一实际Host提交。')
