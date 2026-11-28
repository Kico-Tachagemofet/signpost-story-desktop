"""One explicit author initial source and its zero-elapsed B clock."""
from service.combat_rules.validator import fingerprint

FIXTURES = frozenset(('alert.fungus.contact', 'alert.fungus.obscured', 'items.sleep_forgery', 'module.D4.author_start'))
SOURCE_FIELDS = set('kind op_id clock_receipt_id request_id scene_id fixture_id content_pin initial_source_event_id initial_source_fingerprint'.split())


def _b():
    from . import service
    return service


def declare_initial_world_clock(state, a, *, request_id, declaration_id, initial_source, source_event_id):
    from .owned_time import declaration_preflight, operation_id, clock_receipt_id, _append
    b = _b()
    declaration_preflight(state, a, request_id=request_id, declaration_id=declaration_id)
    b._need(type(initial_source) is dict and set(initial_source) == {'contract_version', 'fixture_id', 'content_pin', 'definition'}
        and initial_source.get('contract_version') == 'host-author-initial-source/1' and initial_source.get('fixture_id') in FIXTURES
        and (state.get('campaign') or {}).get('author_initial_source') == initial_source
        and state.get('common_world') is None and state.get('combat_runtime') is None
        and b._text(source_event_id) and not a.effective_events,
        'AUTHOR_INITIAL_SOURCE', '作者开局时钟只绑定新局首次真实声明，不改变现存局的来源。')
    op = operation_id(a, request_id, 'initial_world')
    source = {'kind': 'stormwreck.initial_world/1', 'op_id': op, 'clock_receipt_id': clock_receipt_id(op),
        'request_id': request_id, 'scene_id': a.scene_id, 'fixture_id': initial_source['fixture_id'],
        'content_pin': initial_source['content_pin'], 'initial_source_event_id': source_event_id,
        'initial_source_fingerprint': fingerprint(initial_source)}
    return _append(state, a, source, 0, declaration_id=declaration_id)


def validate_source(a, receipt, event):
    b = _b(); source = receipt.get('owned_source')
    rows = [e for e in a.effective_events if e.get('source') == 'engine' and e.get('type') == 'author.initial_source'
        and e.get('event_id') == (source or {}).get('initial_source_event_id')]
    b._need(type(source) is dict and set(source) == SOURCE_FIELDS and source.get('kind') == 'stormwreck.initial_world/1'
        and source['fixture_id'] in FIXTURES and len(rows) == 1,
        'AUTHOR_INITIAL_SOURCE', '初始世界钟缺少同次真实作者来源事件。')
    original = rows[0]; declaration = (original.get('payload') or {}).get('author_initial_source') or {}
    from .owned_time import clock_receipt_id
    expected_op = 'swo-' + b._sha([receipt['game_id'], receipt['branch_id'], receipt['request_id'], 'initial_world'])[:32]
    b._need(source['op_id'] == expected_op and source['clock_receipt_id'] == receipt['receipt_id'] == clock_receipt_id(expected_op)
        and source['request_id'] == receipt['request_id'] and source['scene_id'] == receipt['commit_scene_id']
        and receipt['intent'].get('action_id') == 'server.clock_declare' and receipt['intent'].get('owned_source') == source
        and receipt.get('duration_seconds') == 0 and receipt.get('clock_before') is None
        and declaration.get('contract_version') == 'host-author-initial-source/1'
        and declaration.get('fixture_id') == source['fixture_id'] and declaration.get('content_pin') == source['content_pin']
        and fingerprint(declaration) == source['initial_source_fingerprint']
        and original['seq'] < event['seq']
        and all(original.get(k) == event.get(k) == receipt[v] for k, v in (
            ('game_id', 'game_id'), ('branch_id', 'branch_id'), ('scene_id', 'commit_scene_id'), ('request_id', 'request_id')))
        and original.get('engine_revision') == event.get('engine_revision') == receipt['source_revision'] + 1,
        'AUTHOR_INITIAL_SOURCE', '零秒初始钟必须与首次作者声明同请求、同修订保存。')


def initial_room(a):
    rows = []
    for event in a.effective_events:
        if (event.get('source') != 'engine' or event.get('type') != 'author.initial_source'
                or event.get('game_id') != a.game_id or event.get('branch_id') != a.branch_id
                or event.get('scene_id') != a.scene_id): continue
        source = (event.get('payload') or {}).get('author_initial_source') or {}
        spec = source.get('definition') or {}; definition = spec.get('definition') or {}
        if (source.get('contract_version') == 'host-author-initial-source/1' and source.get('fixture_id') in FIXTURES
                and spec.get('contract_version') == 'common-author-fixture-source/1'
                and spec.get('fixture_id') == source['fixture_id'] and definition.get('location_id') == a.location_id):
            rows.append((event['seq'], definition.get('room_id')))
    return max(rows)[1] if rows else None
