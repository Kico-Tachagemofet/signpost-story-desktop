"""Closed installed author samples, selected only at normal game creation."""
from copy import deepcopy

from . import events as ev

FIXTURES = {
    'alert.fungus.contact': ('作者样本：可见真菌接触', '先沿真实接近锚移动，再明确开战；警觉沿实际观察与先攻生效。'),
    'alert.fungus.obscured': ('作者样本：重遮蔽接触', '独立规则样本，使用实际遮蔽、盲视与警觉来源。'),
    'items.sleep_forgery': ('作者样本：卷轴与文书工具', '实际初始拥有安装声明的卷轴、纸墨、工具与范本；默认剧情局不加物品。'),
    'module.D4.author_start': ('作者样本：D4室内', '临时规则样本从D4室内开始；机关、日志和检定结果仍需实际操作。')}


def installed(host):
    from . import runtime_encounters, combat_router_v3 as router
    from .combat_rules.validator import strict_loads
    data = strict_loads(runtime_encounters.SETUPS.read_text(encoding='utf-8-sig'))
    selection = deepcopy(data['selection'])
    return router.resolve_new(selection, host_state={})


def options(host, module_id):
    host._validate_module(module_id)
    result = {'ok': True, 'module_id': module_id, 'modules': host.module_list()['modules'],
              'author_fixtures': [], 'clock_declarations': []}
    if module_id != 'stormwreck' or not host.rule('v3_author_samples'):
        return result
    from .combat_runtime.common import RuntimeRule
    try:
        selected = installed(host)
    except (OSError, ImportError, RuntimeRule):
        return result
    rows = result['author_fixtures']
    if hasattr(selected.bridge, 'author_fixture_spec'):
        for fixture, (label, detail) in FIXTURES.items():
            try: selected.bridge.author_fixture_spec(selected.pack, fixture_id=fixture)
            except RuntimeRule: continue
            rows.append({'fixture_id': fixture, 'label': label, 'detail': detail})
    from .stormwreck_play.journey import DECLARATIONS
    result['clock_declarations'] = [{'id': row['id'], 'name': row['name'],
        'detail': '采用这个初始时刻；作者新局首次来源声明为零秒，不恢复人物资源。'} for row in DECLARATIONS.values()]
    return result


def prepare(host, state, body):
    from .host import HostError
    fixture = body.get('author_fixture_id')
    if fixture is None:
        if 'clock_declaration_id' in body: raise HostError('AUTHOR_SOURCE_REQUIRED', 422, '初始钟只随明确选择的作者来源创建。')
        return None
    if (type(fixture) is not str or fixture not in FIXTURES
            or body.get('module_id') != 'stormwreck' or not host.rule('v3_author_samples')):
        raise HostError('AUTHOR_SOURCE', 422, '请选择这份安装已经声明的作者初始样本。')
    selected = installed(host)
    try:
        spec = selected.bridge.author_fixture_spec(selected.pack, fixture_id=fixture)
        party = (selected.bridge.initial_inventory(state['party'], selected.pack, fixture_id=fixture)
            if spec['definition']['kind'] == 'initial_inventory' else deepcopy(state['party']))
    except host._runtime_modules()[1] as exc: host._runtime_rule_error(exc, body['request_id'])
    definition = spec['definition']; loc, room = definition['location_id'], definition['room_id']
    from .stormwreck_play.catalog import LOCATIONS, ROOMS
    if loc not in LOCATIONS or room not in ROOMS or ROOMS[room]['location_id'] != loc:
        raise HostError('AUTHOR_SOURCE', 409, '安装内作者起点尚缺实际模组地点与房间。')
    source = {'contract_version': 'host-author-initial-source/1', 'fixture_id': fixture,
        'content_pin': selected.pack.pin['content_fingerprint'], 'definition': deepcopy(spec)}
    state['party'] = party
    state['campaign'].update(location=loc, author_initial_source=source)
    from .stormwreck_play.journey import DECLARATIONS
    if body.get('clock_declaration_id') not in DECLARATIONS:
        raise HostError('CLOCK_DECLARATION_REQUIRED', 422, '创建作者样本前请先选择本模组初始时刻。')
    return selected


def start(host, session, body, selected):
    source = deepcopy(session.state['campaign']['author_initial_source'])
    event = ev.draft('author.initial_source', {'author_initial_source': source}, source='engine')
    event['event_id'] = ev.new_ulid()
    lib = host.play._lib(); authority = host.play._authority(session, lib, world=False)
    clock = host.play._call(lib, 'declare_initial_world_clock', session.state, authority,
        request_id=body['request_id'], declaration_id=body['clock_declaration_id'],
        initial_source=source, source_event_id=event['event_id'])
    try:
        proposal = selected.bridge.prepare_world_start(session.state, selected.pack,
            scope={'game_id': session.game_id, 'branch_id': session.branch_id, 'scene_id': session.scene['scene_id']},
            request_id=body['request_id'], fixture_id=source['fixture_id'], clock_proposal=clock)
    except host._runtime_modules()[1] as exc: host._runtime_rule_error(exc, body['request_id'])
    session.state = proposal['state']
    return [event, *deepcopy(clock['drafts']), *deepcopy(proposal['drafts'])]
