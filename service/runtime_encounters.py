"""Application-owned encounter sources; HTTP selects an identity, never facts.

The optional provider is installed by the Host's module integration. It receives
the current Session under Host.lock and returns closed source records. There is
no path/module/callback selector in configuration or on the public interface.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

from . import ledger_primitives as ledger

SETUPS = Path(__file__).absolute().parent / 'data/stormwreck-encounter-setups-v4.json'
THEATER_SELECTION = {
    'runtime_version': 'theater/1',
    'execution_profile': 'theater.distance_bands.v1',
    'spatial_profile': 'distance_bands',
}


def stormwreck_sources(session):
    """Installed app declaration + current saved party, never HTTP authority."""
    if ((session.state.get('campaign') or {}).get('module_id') != 'stormwreck'
            or (session.state.get('campaign') or {}).get('location') != 'drowned_sailors'):
        return []
    from .combat_rules.validator import strict_loads
    try:
        data = strict_loads(SETUPS.read_text(encoding='utf-8-sig'))
        if set(data) != {'schema', 'origin', 'catalogue', 'selection', 'declaration'} or data['schema'] != 'stormwreck-encounter-setups/2':
            raise ValueError('setup contract')
        original = Path(__file__).absolute().parents[1] / 'packs/stormwreck/encounters.json'
        catalogue = data['catalogue']
        if (type(catalogue) is not dict or set(catalogue) != {'path', 'sha256', 'pointer'}
                or catalogue['path'] != 'packs/stormwreck/encounters.json'
                or catalogue['pointer'] != '/drowned_sailors/0' or type(catalogue['sha256']) is not str):
            raise ValueError('catalogue source reference')
        row = strict_loads(original.read_text(encoding='utf-8-sig'))['drowned_sailors'][0]
        if row.get('name') != '僵尸' or type(row.get('count')) is not int or row['count'] != 3:
            raise ValueError('source roster')
        declaration = data['declaration']
        if set(declaration) != {'route_id', 'offsets_u', 'known_by', 'area_basis'}:
            raise ValueError('declaration shape')
        basis = declaration['area_basis']
        if (type(basis) is not dict or set(basis) != {'kind', 'source_ref', 'route_id', 'support_id', 'elevation_u', 'line_of_effect'}
                or basis['kind'] != 'straight_supported_route' or basis['route_id'] != declaration['route_id']
                or type(basis['elevation_u']) is not int or basis['line_of_effect'] != 'clear'
                or any(type(basis[k]) is not str or not basis[k] for k in ('source_ref', 'support_id'))):
            raise ValueError('explicit area support source')
        party = session.state.get('party') or {}
        from . import party_control
        roles = party_control.canonical_names([key for key in declaration['offsets_u']
            if not key.startswith('zombie.')])
        if len(party) != len(roles) or len(roles) != 2: return []
        seat = party_control.canonical_map(list(party), roles)
        actual_by_seat = {canonical: actual for actual, canonical in seat.items()}
        ids = {}
        for key in declaration['offsets_u']:
            if key.startswith('zombie.'):
                ids[key] = key; continue
            unit = party.get(actual_by_seat.get(key)) or {}
            ids[key] = unit.get('entity_id')
        if any(type(aid) is not str or not aid for aid in ids.values()) or len(set(ids.values())) != 5:
            raise ValueError('saved actor identities')
        if set(declaration['offsets_u']) != set(ids) or set(declaration['known_by']) != set(ids):
            raise ValueError('full party declaration')
        digest = hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()
        ref = 'app:stormwreck-beach-placement/2#' + digest
        setup = {'source_ref': ref, 'route_id': declaration['route_id'],
                 'offsets_u': {ids[k]: v for k, v in declaration['offsets_u'].items()},
                 'known_by': {ids[k]: [ids[name] for name in values] for k, values in declaration['known_by'].items()},
                 'area_basis': {**deepcopy(basis), 'source_ref': basis['source_ref'] + '#' + digest}}
        return [{'encounter_id': 'stormwreck.drowned-sailors.0', 'title': '岸上的三名溺亡水手',
                 'source_ref': ref, 'selection': data['selection'], 'begin': {'include_party': list(party),
                 'enemies': [{'actor_id': f'zombie.{i}', 'statblock': '/僵尸'} for i in range(3)], 'abstract_setup': setup}}]
    except (OSError, UnicodeError, ValueError, KeyError, TypeError):
        _error('RUNTIME_ENCOUNTER_SOURCE_INVALID', '开场名册或应用摆位声明尚未完整核定，保留原手札。')


def c4_sources(host, session):
    """Compatible name for the finite module encounter reader."""
    record = session.state.get('combat_runtime') or {}; campaign = session.state.get('campaign') or {}
    world = session.state.get('common_world') or {}
    if (world.get('execution_profile') != 'common.dual_space.v3' or campaign.get('module_id') != 'stormwreck'
            or campaign.get('location') != 'cursed_shipwreck'
            or record and (record.get('state') or {}).get('combat', {}).get('phase') != 'ended'):
        return []
    b = host.play._lib(); authority = host.play._authority(session, b)
    view = host.play._call(b, 'view', session.state, authority)
    room = view['position'].get('current_room_id')
    titles = {'stormwreck.shipwreck.captain': '船长室的两名僵尸',
        'stormwreck.shipwreck.lower': '下层甲板的亡灵', 'stormwreck.shipwreck.harpy': '返回甲板的鹰身女妖'}
    pending = [row for row in view.get('pending_encounters') or [] if row.get('encounter_id') in titles
        and row.get('status') == 'pending' and row.get('room_id') == room]
    _, pack = host._runtime_pack(session); selected = host._runtime_executor(session, pack)
    current = {'game_id': session.game_id, 'branch_id': session.branch_id, 'scene_id': session.scene['scene_id']}
    rows = []
    for descriptor in pending:
        if pack.source_material.get('world_spells_passives') is not None and hasattr(selected, 'world_encounter_source'):
            source = selected.world_encounter_source(session.state, pack, scope=current,
                pending_id=descriptor['pending_id'], pending_source=deepcopy(descriptor))
        elif descriptor['encounter_id'] == 'stormwreck.shipwreck.captain':
            source = selected.c4_encounter_source(session.state, pack, scope=current, pending_id=descriptor['pending_id'])
        else: continue
        from .combat_common_v3.ship_story import option
        mapped, reason = option(session.state, world, pack, source)
        variants = [source] if (world.get('spatial') or {}).get('profile_id') != 'layered_2d.v1' else []
        if mapped is not None: variants.append(mapped)
        for actual in variants:
            spatial = actual['spatial_source']
            rows.append({'encounter_id': actual['module_encounter']['encounter_id'], 'title': titles[descriptor['encounter_id']],
                'summary': '沿当前房间、同一批现存角色与实际到达开战，保留伤势和资源。' + (reason or ''),
                'source_ref': spatial['source_ref'], 'selection': actual['selection'],
                'begin': {'include_party': list(session.state['party']), 'enemies': deepcopy(actual['encounter']['enemies']),
                    'abstract_setup': deepcopy(spatial['abstract_setup']), 'positions': deepcopy(spatial['positions']), 'scenario_id': spatial['scenario_id']},
                'next_begin_source': deepcopy(actual)})
    return rows


def author_sources(host, session):
    declaration = (session.state.get('campaign') or {}).get('author_initial_source') or {}
    fixture = declaration.get('fixture_id')
    if fixture not in ('alert.fungus.contact', 'alert.fungus.obscured') or session.state.get('combat_runtime') is not None:
        return []
    _, pack = host._runtime_pack(session); selected = host._runtime_executor(session, pack)
    spec = selected.author_fixture_spec(pack, fixture_id=fixture)
    selection = {'runtime_version': '2.2.0', 'execution_profile': 'common.dual_space.v3',
        'content_pin': pack.pin['content_fingerprint'], 'spatial_profile': 'abstract_space/3'}
    return [{'encounter_id': 'author.' + fixture, 'title': '作者样本：紫罗兰真菌接触',
        'summary': '先在本样本世界中沿接近锚移动；开战由真实接近、观察与所选警觉能力决定，不预写突袭结果。',
        'source_ref': 'installed-author-source:' + spec['fixture_id'], 'selection': selection,
        'begin': {'include_party': list(session.state['party']), 'enemies': []},
        'author_fixture_id': fixture}]


def next_binding(host, session, selection):
    from . import combat_router_v3 as combat_dispatch
    from .runtime_bindings import for_session
    binding = for_session(session)
    if (selection.get('runtime_version') != '2.2.0' or selection.get('execution_profile') != 'common.dual_space.v3'
            or selection.get('content_pin') != binding.pack.pin['content_fingerprint']):
        _error('RUNTIME_ENCOUNTER_CHANGED', '下一场仍需当前世界实际采用的同一规则，请重新查看。')
    combat_dispatch._approved(selection['content_pin'], selection['spatial_profile'])
    return combat_dispatch.RuntimeBinding(binding.bridge, binding.pack,
        {**binding.descriptor, 'spatial_profile': selection['spatial_profile']})


def _error(code, detail, **extra):
    from .host import HostError
    raise HostError(code, 409, detail, **extra)


def scope(session):
    return {"game_id": session.game_id, "branch_id": session.branch_id,
            "session_id": session.session_id}


def validate_scope(session, value):
    if type(value) is not dict or value != scope(session):
        _error("RUNTIME_REQUEST_SCOPE", "这次开战确认属于先前的手札或打开会话，请重新查看。")


def validate_read_scope(session, value):
    if type(value) is dict and set(value) == {"game_id", "branch_id"}:
        if value == {"game_id": session.game_id, "branch_id": session.branch_id}:
            return
        _error("RUNTIME_REQUEST_SCOPE", "这份战斗选择属于另一份手札，请重新查看。")
    validate_scope(session, value)


def pending_proposal(host, session):
    reader = getattr(getattr(host, 'narrator', None), '_find_open_encounter', None)
    return reader(session) if callable(reader) else None


def proposal_context(host, session, *, encounter_ids=None, unavailable_reason=None, proposed=None):
    proposed = proposed if proposed is not None else pending_proposal(host, session)
    if proposed is None:
        return None
    payload = proposed.get('payload') or {}
    context = {'proposal_id': payload.get('proposal_id'), 'event_id': proposed.get('event_id'),
               'status': 'unsupported', 'encounter_ids': [],
               'reason_code': 'RUNTIME_PROPOSAL_UNSUPPORTED',
               'reason': '这项遭遇尚无已接入的新规则来源，可先保留或先不开战。'}
    if proposed.get('scene_id') != (session.scene or {}).get('scene_id'):
        context.update(reason_code='ENCOUNTER_PROPOSAL_CHANGED', reason='原遭遇提议已不在当前场景。')
        return context
    if (session.state.get('combat') or {}).get('active'):
        context['reason'] = '战斗正在进行，不能重复开战。'
        return context
    index, encounter_id = payload.get('foe_index'), payload.get('encounter_id')
    group = next((row for row in ledger.potential_encounters(session.state)
                  if (type(index) is int and row['index'] == index or index is None and encounter_id is not None)
                  and (encounter_id is None or row['encounter_id'] == encounter_id)), None)
    if group is None:
        context['reason'] = '原遭遇当前已不在潜在敌情中。'
        return context
    ids = [group['encounter_id']]
    campaign = session.state.get('campaign') or {}
    if (host.rule('v3_author_samples') and campaign.get('module_id') == 'stormwreck'
            and campaign.get('location') == 'drowned_sailors' and group['index'] == 0):
        ids.append('stormwreck.drowned-sailors.0')
    if encounter_ids is not None:
        ids = [key for key in ids if key in encounter_ids]
        if not ids:
            context['reason'] = unavailable_reason or '原遭遇当前不可开战。'
            return context
    context.update(status='supported', encounter_ids=ids, reason_code=None, reason=None)
    return context


def reject_legacy_begin(host, session, proposed=None):
    context = proposal_context(host, session, proposed=proposed)
    if context is not None and context['status'] == 'supported':
        _error('RUNTIME_ENCOUNTER_SELECTION_REQUIRED', '请从原遭遇提议选择可用模式和开局时间，再确认开战；原提议已保留。', not_started=True)
    _error('RUNTIME_PROPOSAL_UNSUPPORTED', (context or {}).get('reason')
           or '这项遭遇尚无已接入的新规则来源，可先保留或先不开战。', not_started=True)


def proposal_event(host, session, body):
    proposed = pending_proposal(host, session)
    link = body.get('encounter_proposal')
    if 'encounter_proposal' not in body:
        if proposed is not None:
            reject_legacy_begin(host, session, proposed)
        return None
    if (type(link) is not dict or set(link) != {'proposal_id', 'event_id'}
            or any(type(link[key]) is not str or not link[key] for key in link)):
        _error('ENCOUNTER_PROPOSAL_CHANGED', '请从原遭遇提议重新查看可用模式；本次尚未开战。', not_started=True)
    if (proposed is None or link['event_id'] != proposed.get('event_id')
            or link['proposal_id'] != (proposed.get('payload') or {}).get('proposal_id')):
        _error('ENCOUNTER_PROPOSAL_CHANGED', '原遭遇提议已变化或已处理；本次尚未开战。', not_started=True)
    context = proposal_context(host, session, proposed=proposed)
    if context['status'] != 'supported':
        _error('RUNTIME_PROPOSAL_UNSUPPORTED', context['reason'], not_started=True)
    if body.get('encounter_id') not in context['encounter_ids']:
        _error('ENCOUNTER_PROPOSAL_SOURCE_MISMATCH', '所选来源不对应原遭遇提议；本次尚未开战。', not_started=True)
    return proposed


def _sources(host, session):
    provider = getattr(host, "runtime_encounter_source", None)
    if provider is None:
        return [], "当前场景还没有经核定的共同战斗资料。"
    values = (c4_sources(host, session) + author_sources(host, session)
        if session.state.get('common_world') is not None else provider(session))
    if type(values) is not list or len(values) > 32:
        _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "场景战斗资料形状不完整，请联系作者核对。")
    out, seen = [], set()
    for item in values:
        required = {"encounter_id", "title", "source_ref", "selection", "begin"}
        if type(item) is not dict or not required <= set(item) or not set(item) <= required | {'summary', 'next_begin_source', 'author_fixture_id'}:
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗资料缺少完整来源。")
        if any(type(item[key]) is not str or not 0 < len(item[key]) <= 200
               for key in ("encounter_id", "title", "source_ref")):
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗来源名称无效。")
        selected, begin = item["selection"], item["begin"]
        if type(selected) is not dict or set(selected) != {
                "runtime_version", "execution_profile", "content_pin", "spatial_profile"}:
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗资料缺少固定版本与模式。")
        if type(begin) is not dict or not set(begin) <= {
                "enemies", "positions", "include_party", "equipment", "scenario_id", "abstract_setup"}:
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗场景资料包含未声明的输入。")
        if selected.get('runtime_version') == '2.0.0' and set(session.state.get('party') or {}) != {'Ada'}:
            return [], '这一旧版场景仍需完整的多人战斗支持，不能省略同行队员。'
        members = begin.get('include_party')
        if (type(members) is not list or len(members) != len(set(members)) or set(members) != set(session.state.get('party') or {})
                or type(begin.get('enemies')) is not list or not begin['enemies'] and 'author_fixture_id' not in item):
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "本场景必须明确保留全部队员与实际来源对手。")
        if selected.get('runtime_version') == '2.0.0' and (members != ['Ada'] or len(begin['enemies']) != 1):
            return [], '这一旧版场景只支持明确的单人基础链，不能省略同行队员。'
        key = (item["encounter_id"], selected["spatial_profile"])
        if key in seen:
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗场景身份重复。")
        seen.add(key)
        frozen = deepcopy(item)
        identity = {"game_id": session.game_id, "branch_id": session.branch_id,
                    "scene_id": (session.scene or {}).get("scene_id"), "source": frozen}
        try:
            raw = json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf8")
        except (TypeError, ValueError):
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "战斗来源必须是可冻结的资料。")
        if len(raw) > 128 * 1024:
            _error("RUNTIME_ENCOUNTER_SOURCE_INVALID", "本场战斗资料超出可核定大小。")
        frozen["source_sha256"] = hashlib.sha256(raw).hexdigest()
        out.append(frozen)
    return out, None if out else "当前场景没有可选择的共同战斗。"


def _theater_choices(session):
    choices = []
    for group in ledger.potential_encounters(session.state):
        binding = {'scope': scope(session), 'scene_id': session.scene.get('scene_id'),
                   'encounter_id': group['encounter_id'], 'index': group['index'], 'foes': group['foes']}
        digest = hashlib.sha256(json.dumps(binding, sort_keys=True, ensure_ascii=False).encode('utf-8')).hexdigest()
        choices.append({'encounter_id': group['encounter_id'], 'title': group.get('label') or group['name'],
                        'mode_label': '文游剧场', 'summary': '按近身、近距、远距和真骰先攻进入战斗。',
                        'selection': dict(THEATER_SELECTION), 'source_sha256': digest})
    return choices


def resolve_theater(host, session, body):
    validate_scope(session, body.get('scope'))
    proposed = proposal_event(host, session, body)
    choice = next((row for row in _theater_choices(session) if row['encounter_id'] == body.get('encounter_id')
                   and row['source_sha256'] == body.get('source_sha256')), None)
    if choice is None:
        _error('ENCOUNTER_PROPOSAL_CHANGED', '开战资料已变化，请重新查看当前场景。', not_started=True)
    return choice, proposed


def options(host, session):
    def response(choices, reason):
        return {'ok': True, 'scope': scope(session), 'choices': choices, 'unavailable_reason': reason,
                'encounter_proposal': proposal_context(host, session,
                    encounter_ids=[choice['encounter_id'] for choice in choices], unavailable_reason=reason)}
    if (session.state.get('combat') or {}).get('active'):
        return response([], '原战斗仍在进行，请先继续并收束它。')
    record = session.state.get('combat_runtime') or {}
    combat = (record.get('state') or {}).get('combat') or {}
    if combat and combat.get('phase') != 'ended' and combat.get('active', True):
        return response([], '原战斗仍在进行，请先继续并收束它。')
    if not host.rule('v3_author_samples') and host.runtime_encounter_source is None:
        choices = _theater_choices(session)
        return response(choices, None if choices else '当前场景没有待开战的模组遭遇。')
    choices = []
    rows, reason = _sources(host, session)
    if rows:
        try:
            from . import combat_router_v3 as combat_dispatch
        except ModuleNotFoundError as exc:
            if exc.name != 'shapely':
                raise
            rows, reason = [], '当前场景没有可选择的共同战斗。'
    for row in rows:
        try:
            if 'next_begin_source' in row: next_binding(host, session, row['selection'])
            else: combat_dispatch.resolve_new(row["selection"], host_state=session.state)
        except combat_dispatch.RuntimeRule as exc:
            if exc.code == "RUNTIME_PROFILE_UNAVAILABLE":
                reason = "这项战斗模式尚未通过当前应用的安装核准。"
                continue
            raise
        profile = row["selection"]["spatial_profile"]
        clock = None
        if row['selection']['runtime_version'] in ('2.1.0', '2.2.0') and (session.state.get('campaign') or {}).get('module_id') == 'stormwreck':
            clock = host.play.begin_clock_options(session)
        choices.append({key: deepcopy(row[key]) for key in
                        ("encounter_id", "title", "selection", "source_sha256")} | {
            "mode_label": "简化空间" if profile in ("abstract_space/2", "abstract_space/3") else "二维地图",
            "summary": row.get('summary') or ("本场保留两名队员和三名僵尸，采用应用声明的平直沿岸与共同支撑面；已接入所选八法，海滩二维地图布阵仍待核定。"
                        if row['selection']['runtime_version'] in ('2.1.0', '2.2.0') else '本场固定使用所选模式；旧版单人基础行动。'),
            **({'clock': clock} if clock is not None else {})})
    if not choices and session.state.get('common_world') is None and reason in (
            None, '当前场景没有可选择的共同战斗。', '当前场景还没有经核定的共同战斗资料。'):
        theater = _theater_choices(session)
        if theater:
            return response(theater, None)
    return response(choices, None if choices else reason)


def resolve(host, session, body):
    from . import combat_router_v3 as combat_dispatch
    if (session.state.get('combat') or {}).get('active'):
        _error('RUNTIME_COMBAT_ACTIVE', '原战斗仍在进行，不能并开另一场战斗。')
    required = {"request_id", "scope", "selection", "encounter_id", "source_sha256"}
    if not required <= set(body) or not set(body) <= required | {'clock_declaration_id', 'encounter_proposal'}:
        from .host import HostError
        raise HostError("VALIDATION", 422, "开战只选择已核定的场景与模式，不接收距离、站位或观察名单。")
    validate_scope(session, body["scope"])
    proposal_event(host, session, body)
    selected = body["selection"]
    if 'clock_declaration_id' in body and (type(selected) is not dict
            or selected.get('runtime_version') not in ('2.1.0', '2.2.0')
            or (session.state.get('campaign') or {}).get('module_id') != 'stormwreck'):
        _error('CLOCK_DECLARATION', '这个时间声明只用于当前模组的共同战斗开场。')
    # Reject malformed/unapproved choices before any random provider is used.
    record = session.state.get('combat_runtime')
    if record is not None and ((record.get('state') or {}).get('combat') or {}).get('phase') != 'ended':
        _error('RUNTIME_COMBAT_ACTIVE', '原战斗仍在进行，不能并开另一场战斗。')
    binding = None if record is not None else combat_dispatch.resolve_new(selected, host_state=session.state)
    rows, reason = _sources(host, session)
    row = next((row for row in rows if row["encounter_id"] == body["encounter_id"]
                and row["selection"] == selected), None)
    if row is None:
        _error("RUNTIME_ENCOUNTER_UNAVAILABLE", reason or "这项遭遇不属于当前场景。")
    if body["source_sha256"] != row["source_sha256"]:
        _error("RUNTIME_ENCOUNTER_CHANGED", "开战资料已改变，请重新查看并确认本场模式。")
    if 'next_begin_source' in row: binding = next_binding(host, session, row['selection'])
    if binding is None: _error('RUNTIME_ENCOUNTER_UNAVAILABLE', '当前旧战仍需对应的下一场来源。')
    return deepcopy(row), binding
