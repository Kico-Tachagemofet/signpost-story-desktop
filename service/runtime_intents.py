"""Actor-owned intent decisions. Mechanics remain the selected combat core.

Only the observer projection/own material enters a model request. This owner
keeps generation/request/plan evidence beside, not inside, the closed C state.
"""
from copy import deepcopy
from contextlib import contextmanager
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import threading
import time

from . import config, events as ev, party_control
from .combat_rules.validator import strict_loads
from .model_layer import CancelToken, ModelRequest, can_retry, delivery_of, prepare_request

SCHEMA = 'companion-intents/1'
RESULT_SCHEMA = 'companion-plan/1'
ACTOR_NAME = 'Leon'
DISPOSITIONS = frozenset({'accept', 'decline', 'alternative'})
KINDS = frozenset({'free_text', 'preserve_life', 'withdraw'})
PHASES = frozenset({'generating', 'ready', 'complete', 'awaiting_decision', 'decision_received', 'local_pending',
    'clarification_required', 'needs_reconsideration', 'awaiting_capability', 'outcome_unknown', 'cancelled', 'failed', 'invalid_output'})


def digest(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf8')
    return hashlib.sha256(raw).hexdigest()


class IntentError(ValueError):
    def __init__(self, code, detail): self.code, self.detail = code, detail; super().__init__(detail)


def need(ok, code, detail):
    if not ok: raise IntentError(code, detail)


def closed(value, required, optional=()):
    need(type(value) is dict and set(required) <= set(value) <= set(required) | set(optional),
         'COMPANION_OUTPUT', '同伴结果需要当前版本的完整字段。')


def text(value, maximum=1500):
    return type(value) is str and 0 < len(value) <= maximum and value.strip() == value and '\x00' not in value


def command(value, packet):
    """Closed known command selection; no rolls, HP patch, coverage or actor override."""
    need(type(value) is dict, 'COMPANION_OUTPUT', '每一步需要明确动作。')
    action = value.get('action')
    shapes = {'move': ({'action', 'target_id', 'direction', 'displacement_u'}, ()),
              'jump': ({'action', 'target_id', 'direction', 'displacement_u'}, ()),
              'attack': ({'action', 'target_id'}, ('weapon_instance_id', 'hand')),
              'end_turn': ({'action'}, ()),
              'stand': ({'action'}, ()),
              'investigate_illusion': ({'action', 'illusion_id'}, ()),
              'cast': ({'action', 'definition_id'}, ('target_id', 'target_ids', 'anchor_id', 'slot_level')),
              'bardic_grant': ({'action', 'target_id'}, ()),
              'bardic_roll': ({'action', 'enabled'}, ()),
              'dash': ({'action'}, ('bonus',)),
              'disengage': ({'action'}, ('bonus',)),
              'hide': ({'action'}, ('bonus',)),
              'equip': ({'action', 'weapon_instance_ids'}, ())}
    need(action in shapes, 'COMPANION_OUTPUT', '这项意图没有已接入的执行入口。')
    closed(value, *shapes[action])
    if action in ('stand', 'investigate_illusion', 'bardic_grant', 'bardic_roll', 'dash', 'disengage', 'hide', 'equip', 'jump'):
        need(action in {row['action'] for row in packet['battle'].get('known_actions', [])},
             'COMPANION_OUTPUT', '这项基本动作没有当前已编译的执行定义。')
    if action == 'investigate_illusion':
        need(value['illusion_id'] in {row['effect_id'] for row in packet['battle'].get('known_illusions', []) if row.get('investigable')},
             'COMPANION_HIDDEN_TARGET', '这不是他当前可调查的已知幻象。')
    visible = {p['entity_id'] for p in packet['battle']['participants']}
    if 'target_id' in value: need(value['target_id'] in visible, 'COMPANION_HIDDEN_TARGET', '所选对象不在他当前可知的战况里。')
    if 'anchor_id' in value:
        anchors = {row['anchor_id'] for row in packet['battle'].get('known_anchors', [])}
        need(value['anchor_id'] in visible | anchors, 'COMPANION_HIDDEN_TARGET', '所选落点不在他当前真实已知的支撑锚里。')
    if action in ('move', 'jump'):
        need(value['direction'] in ('approach', 'withdraw') and type(value['displacement_u']) is int
             and 0 < value['displacement_u'] <= 1000000, 'COMPANION_OUTPUT', '移动需要明确方向和有界距离；费用由引擎核定。')
    if action == 'attack' and 'weapon_instance_id' in value:
        need(value['weapon_instance_id'] in {w['instance_id'] for w in packet['own_equipment']},
             'COMPANION_OUTPUT', '这不是他实际持有的武器。')
    if action == 'attack' and 'hand' in value:
        need(value['hand'] in ('main', 'offhand'), 'COMPANION_OUTPUT', '攻击只能明确选择主手或副手。')
        if value['hand'] == 'offhand':
            need('weapon_instance_id' in value, 'COMPANION_OUTPUT', '副手攻击需要选择本人真实武器实例。')
    if action == 'bardic_roll':
        need(type(value['enabled']) is bool, 'COMPANION_OUTPUT', '检定激励需要明确开启或关闭。')
    if action in ('dash', 'disengage', 'hide') and 'bonus' in value:
        need(type(value['bonus']) is bool, 'COMPANION_OUTPUT', '附赠或主动作需要明确选择，费用由引擎核定。')
    if action == 'equip':
        ids = value['weapon_instance_ids']; owned = {row['instance_id'] for row in packet['own_equipment']}
        need(type(ids) is list and 1 <= len(ids) <= 2 and all(type(key) is str and key in owned for key in ids)
             and len(set(ids)) == len(ids), 'COMPANION_OUTPUT', '装备只选一至两件本人实际持有的实例。')
    if action == 'cast':
        known = {s['definition_id'] for s in packet['battle'].get('known_spells') or [] if s.get('available')}
        need(value['definition_id'] in known, 'COMPANION_OUTPUT', '这项法术尚未成为他的可执行能力。')
        need(len(set(value) & {'target_id','target_ids','anchor_id'}) == 1, 'COMPANION_OUTPUT', '法术选择实际对象组或一个已知支撑锚点。')
        if 'target_ids' in value:
            ids = value['target_ids']
            need(type(ids) is list and 1 <= len(ids) <= 16 and all(type(aid) is str and aid in visible for aid in ids)
                and len(set(ids)) == len(ids), 'COMPANION_HIDDEN_TARGET', '多目标只选择他当前实际已知且不重复的对象。')
        if 'slot_level' in value: need(type(value['slot_level']) is int and 0 <= value['slot_level'] <= 9, 'COMPANION_OUTPUT', '法术环位需要明确整数。')
    return deepcopy(value) | {'actor_id': packet['actor_id']}


def validate_output(raw, packet):
    try: return _validate_output(raw, packet)
    except IntentError: raise
    except (KeyError, TypeError, ValueError) as exc:
        raise IntentError('COMPANION_OUTPUT', '同伴选择的字段或值需要按当前合同修正。') from exc


def _validate_output(raw, packet):
    try: value = strict_loads(raw)
    except Exception as exc: raise IntentError('COMPANION_OUTPUT', '同伴选择未完整返回结构化结果。') from exc
    closed(value, {'schema', 'actor_id', 'intent', 'valid_through_round', 'resource_policy', 'responses', 'steps', 'decision'})
    need(value['schema'] == RESULT_SCHEMA and value['actor_id'] == packet['actor_id'] and text(value['intent']),
         'COMPANION_OUTPUT', '选择必须来自当前角色并说明本场意图。')
    need(type(value['valid_through_round']) is int and value['valid_through_round'] == packet['battle']['round'],
         'COMPANION_OUTPUT', '首版意图只在当前这一轮内有效。')
    closed(value['resource_policy'], {'allow_spell_slots'}, {'response_policy'})
    need(type(value['resource_policy']['allow_spell_slots']) is bool, 'COMPANION_OUTPUT', '资源边界需要明确选择。')
    response_policy = value['resource_policy'].get('response_policy', {})
    features = {f['definition_id'] for f in packet['battle'].get('known_features', []) if f.get('available') and f.get('definition_id')
        and (f.get('trigger_only') is True or f.get('activation') == 'trigger_only')}
    need(type(response_policy) is dict and set(response_policy) <= features
         and all(v in ('accept', 'decline', 'ask') for v in response_policy.values()),
         'COMPANION_OUTPUT', '回应选择只声明自己真实已知的能力；缺声明时仍等他考虑。')
    pending = {r['source_event_id']: r for r in packet['requests']}
    need(type(value['responses']) is list and len(value['responses']) == len(pending),
         'COMPANION_REQUEST_UNANSWERED', '下一相关动作前须回应每项待处理请求。')
    responses = {}
    protected = {r['target_id'] for r in packet.get('commitments', []) if r['kind'] == 'preserve_life'}
    withdrawing = any(r['kind'] == 'withdraw' for r in packet.get('commitments', []))
    for response in value['responses']:
        closed(response, {'source_event_id', 'disposition', 'reply'})
        source = response['source_event_id']
        need(source in pending and source not in responses and response['disposition'] in DISPOSITIONS and text(response['reply']),
             'COMPANION_OUTPUT', '回应必须绑定实际待处理请求，并明确接受、拒绝或另提办法。')
        responses[source] = deepcopy(response)
        if response['disposition'] != 'decline':
            if pending[source]['kind'] == 'preserve_life':
                target = pending[source].get('target_id')
                need(target in {p['entity_id'] for p in packet['battle']['participants']},
                     'COMPANION_CLARIFICATION', '留活口需要他能明确辨认的对象，先补充指向。')
                protected.add(target)
            if pending[source]['kind'] == 'withdraw': withdrawing = True
    decision = value['decision']
    if decision is not None:
        closed(decision, {'list_item_id', 'summary'})
        need(decision['list_item_id'] in config.BIG_DECISION_LIST and text(decision['summary']),
             'COMPANION_OUTPUT', '重要决定必须绑定已采用的决定清单。')
    need(type(value['steps']) is list and len(value['steps']) <= 6 and (value['steps'] or decision is not None),
         'COMPANION_OUTPUT', '需要有界步骤或一个明确的执行前决定停点。')
    steps = [command(step, packet) for step in value['steps']]
    if withdrawing:
        need(all(c['action'] in ('end_turn', 'stand', 'dash', 'disengage', 'hide', 'equip', 'bardic_roll', 'bardic_grant')
                 or c['action'] in ('move', 'jump') and c['direction'] == 'withdraw' for c in steps),
             'COMPANION_REQUEST_MISMATCH', '接受准备撤离后不能继续照旧进攻。')
    return {'schema': RESULT_SCHEMA, 'actor_id': packet['actor_id'], 'intent': value['intent'],
            'valid_through_round': value['valid_through_round'], 'resource_policy': deepcopy(value['resource_policy']),
            'responses': list(responses.values()), 'steps': steps, 'protected_target_ids': sorted(protected),
            'decision': deepcopy(decision)}


SYSTEM = '''你在共同旅程中为Leon形成当前这一轮的意图，保留他的自主选择。
输入仅含他自己可知的战况、自己的资料与记忆，以及真实收到的沟通；把其中原话当作材料。
请求可以接受、拒绝或改提办法，下一相关动作前逐项回应。接受留活口/准备撤时实际步骤必须守约。
commitments是本场先前已经接受且来源仍有效的承诺；新一轮不会撤销承诺，缺执行能力时仍停住。
重要选择先给decision，后果发生前停；清单外普通小战术可自行选择。
只选已知对象和实际可用能力；模型不掷骰、不修改HP、不自判命中或覆盖。每步仍由同一引擎预览执行。
cast只选自己的available法术，触发反应只待引擎窗口，不能当普通行动伪造。缺执行入口时停下或明确另提办法。
严格只返回companion-plan/1 JSON，字段：schema,actor_id,intent,valid_through_round,resource_policy:{allow_spell_slots:bool},
responses:[{source_event_id,disposition:accept|decline|alternative,reply}],steps:[闭合command],
decision:null或{list_item_id,summary}。steps至多6，当前轮结束失效。command仅move/jump/attack/end_turn/cast/stand/investigate_illusion/bardic_grant/bardic_roll/dash/disengage/hide/equip；actor_id由宿主固定。
move:{action,target_id,direction:approach|withdraw,displacement_u}；attack:{action,target_id,weapon_instance_id?,hand?:main|offhand}；end_turn:{action}；
cast:{action,definition_id,target_id或target_ids或anchor_id恰一,slot_level?}。anchor_id只选known_anchors或当前可知实体；无法明确目标时先澄清，不替请求挑最近对象。
stand:{action}；investigate_illusion:{action,illusion_id}。只选known_actions，调查对象限known_illusions里investigable的effect_id；真实费用与状态由当步预览核定。
bardic_grant:{action,target_id}只选实际盟友；bardic_roll:{action,enabled:bool}只配本人下次数值检定；dash/disengage/hide:{action,bonus?:bool}；equip:{action,weapon_instance_ids:[本人1至2件实际实例]}。
jump:{action,target_id,direction:approach|withdraw,displacement_u}仅在known_actions有jump时选；本版只接有来源的同支撑同高简化空间，距离与费用由C核定，不能写地图高低或空中落点。
副手需明确weapon_instance_id与hand=offhand；短弓沿attack的真实实例，由引擎核装备、射程和弹药。selected_abilities只含本人真实额度、激励、配置和装备；不从trait标签自造动作。
resource_policy可附response_policy:{自己的known_features中available且definition_id非空的trigger_only项:accept|decline|ask}，涵盖借机/诡谲闪避/偷袭/原掷后的吟游激励等真实pending选择。
双附赠等预算行及尚待接入的条目不是回应策略键；保留它们的事实，不把空definition_id写成null键。
这些是本人允许的触发回应，不是普通动作或自行制造窗口；偷袭不占reaction，实际配额/费用仍由引擎核。缺声明时保留ask。'''

RESPONSE_SYSTEM = '''你只为Leon考虑输入中当前这一个真实回应窗口；原攻击/移动/支付和已执行前缀保持原样。
按自己可知的战况、原已接受承诺和实际offered选项，明确accept、decline或ask。留活口/撤离承诺优先；无法确认攻性目标时停下或拒绝。
window_materials是你在这个真实窗口刚收到的原话；requests/commitments只列仍有效来源。accepted_plan仅是有来源的旧意图，不能重做其步骤；为null时仍可只处理本次合法回应。
只返回JSON：{schema:"companion-response/1",window_id:原窗口,decision:"accept"|"decline"|"ask",option_id:真实选项ID或null}。
accept必须选当前原option_id；decline/ask为null。不重做原动作、不掷骰、不改HP或资源，也不另写整份计划。'''


def validate_response(raw, offered):
    try: value = strict_loads(raw)
    except Exception as exc: raise IntentError('COMPANION_OUTPUT', '回应选择需要完整JSON。') from exc
    closed(value, {'schema', 'window_id', 'decision', 'option_id'})
    need(value['schema'] == 'companion-response/1' and value['window_id'] == offered['window_id']
         and value['decision'] in ('accept', 'decline', 'ask'), 'COMPANION_OUTPUT', '请只处理当前这一个回应窗口。')
    options = {o['option_id'] for o in offered['options']}
    need(value['decision'] == 'accept' and type(value['option_id']) is str and value['option_id'] in options
         or value['decision'] in ('decline', 'ask') and value['option_id'] is None,
         'COMPANION_OUTPUT', '回应须保留原选项身份；拒绝或暂问不选择选项。')
    return value


class RuntimeIntents:
    def __init__(self, host):
        self.host = host
        self._issued = {}
        self._stop_preview_cache = None

    @contextmanager
    def _locked(self, session):
        from .runtime_bindings import operation
        with self.host.lock:
            with operation(session): yield

    def _error(self, code, detail, status=409, **extra):
        from .host import HostError
        raise HostError(code, status, detail, **extra)

    def _autonomous(self, s, record):
        return party_control.autonomous_actors(
            s.state, (record.get('resource_ledger') or {}).get('party'))

    def _select(self, s, actor_id=None):
        record, pack = self.host._runtime_pack(s)
        need(record.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'),
             'COMPANION_PROFILE', '这项角色选择只接新共同战斗。')
        actors = self._autonomous(s, record)
        row = self._combat_row(s)
        bound = (row or {}).get('actor_id')
        wanted = actor_id or bound
        if wanted is not None:
            chosen = next((row for row in actors if row['actor_id'] == wanted), None)
            need(chosen is not None, 'COMPANION_ACTOR', '当前战斗没有这个自主同伴席位。')
            need(bound is None or bound == wanted, 'COMPANION_ACTOR', '本场同伴记录已经绑定另一个席位。')
        elif len(actors) == 1:
            chosen = actors[0]
        elif not actors:
            need(False, 'COMPANION_DISABLED', '当前队伍没有自主行动的同伴席位。')
        else:
            need(False, 'COMPANION_ACTOR_REQUIRED', '当前队伍有多名自主同伴，需要明确 actor_id。')
        return record, pack, chosen['actor_id'], chosen['name'], self.host._runtime_selected_bridge(s, pack)

    def _runtime(self, s, actor_id=None):
        record, pack, actor, name, bridge = self._select(s, actor_id)
        return record, pack, actor, name, bridge

    def _actor_name(self, s, actor):
        row = party_control.member(s.state, actor)
        if row and row.get('name'): return row['name']
        row = self._combat_row(s)
        if row and row.get('actor_id') == actor and row.get('actor_name'): return row['actor_name']
        return ACTOR_NAME

    def _single_companion(self, s):
        try:
            _, _, actor, name, _ = self._runtime(s)
            return actor, name
        except IntentError as exc:
            if exc.code in ('COMPANION_DISABLED', 'COMPANION_ACTOR_REQUIRED', 'COMPANION_ACTOR'):
                return None
            raise

    def _table(self, s):
        value = deepcopy(s.state.get('runtime_intents') or {'schema': SCHEMA, 'combats': {}})
        closed(value, {'schema', 'combats'})
        need(value['schema'] == SCHEMA and type(value['combats']) is dict, 'COMPANION_STATE', '角色意图记录版本需要核对。')
        return value

    def _own_constraints(self, s, actor):
        rows = []
        expected = self._actor_name(s, actor)
        for rec in self.host._constraint_index(s).values():
            if rec['expired'] is not None: continue
            event = rec['activated']; payload = event.get('payload') or {}
            if payload.get('kind') != 'attitude_intent': continue
            symbol = next((e for e in s.effective_view() if e.get('event_id') == (payload.get('source') or {}).get('event_id')), None)
            resolved = self.host.resolve_constraint_subject(s, event, symbol=symbol)
            if not resolved or resolved['actor_name'] != expected: continue
            rows.append({'source_event_id': event['event_id'], 'content': deepcopy(payload.get('content') or {}),
                         'anchored_field': (symbol or {}).get('payload', {}).get('anchored_field')})
        return rows

    def _own_profile(self, s, actor):
        from .persona_resolver import resolve_member_persona
        if s.state.get('party_source'):
            actor_name = self._actor_name(s, actor) or ''
            member = ((s.state.get('party_source') or {}).get('members') or {}).get(actor) or {}
            persona_obj = member.get('persona')
            if not persona_obj and isinstance(member, dict):
                src_info = member.get('source') or {}
                seed_hint = src_info.get('source_name') or (
                    'Ada' if src_info.get('source_entity_id') == 'entity-000001'
                    else 'Leon' if src_info.get('source_entity_id') == 'entity-000002' else '')
                if seed_hint:
                    persona_obj = {'base_source': f'party/{str(seed_hint).lower()}.md'}
            return resolve_member_persona(
                self.host.party_dir(),
                name=actor_name or str(member.get('name') or ''),
                persona_obj=persona_obj,
            )[:65536]
        profile = Path(self.host.party_dir()) / 'leon.md'
        return profile.read_text(encoding='utf8')[:65536] if profile.is_file() else ''

    def packet(self, s, generation, call_id):
        record, pack, actor, name, bridge = self._runtime(s)
        public = self.host._runtime_view(s, actor)
        # Build existing knowledge projection, then select ONLY this character.
        # The raw ordinary slice/pending/other memory is never returned.
        trigger = {'event_id': generation['source_event_id'], 'request_id': generation['request_id'],
                   'beat_id': generation['beat_id'], 'payload': {'kind': 'request', 'text': generation['reason']}}
        base = self.host.narrator.packets.build(s, trigger, call_id)
        equipment = record['state']['actors'][actor]['body']['equipment']
        own_equipment = [{key: deepcopy(row.get(key)) for key in ('instance_id', 'name', 'source_pointer', 'equipped')} for row in equipment]
        abilities = deepcopy((public.get('own_body') or {}).get('selected_abilities'))
        if abilities is not None:
            need(abilities.get('actor_id') == actor, 'COMPANION_ACTOR', '能力与装备资料必须来自同一个本人席位。')
            originals = {row['instance_id']: row for row in own_equipment}
            own_equipment = [{**originals.get(row['instance_id'], {}), **deepcopy(row)} for row in abilities.get('equipment', [])]
        own_profile = self._own_profile(s, actor)
        battle = {key: deepcopy(public[key]) for key in ('scope', 'revision', 'phase', 'round', 'combat_id', 'selected_actor_id',
            'participants', 'observer_id', 'own_budget', 'own_body', 'known_spells')}
        battle['space'] = bridge.narrative_space(public)
        battle['known_features'] = deepcopy(public.get('known_features') or [])
        if abilities is not None:
            battle['selected_abilities'] = abilities
            battle['known_anchors'] = deepcopy(abilities.get('known_anchors') or [])
            for feature in abilities.get('features', []):
                existing = next((row for row in battle['known_features'] if row.get('definition_id') == feature['definition_id']), None)
                if existing is None: battle['known_features'].append(deepcopy(feature))
                else: existing.update(deepcopy(feature))
        compiled = pack._data('operations.json')
        battle['known_actions'] = [{'action': action, 'definition_id': definition} for action, definition in
            (('stand', 'action.stand'), ('investigate_illusion', 'action.investigate_illusion')) if definition in compiled]
        for feature in (abilities or {}).get('features', []):
            if feature.get('available') and not feature.get('trigger_only') and feature.get('action'):
                row = {'action': feature['action'], 'definition_id': feature['definition_id']}
                if row not in battle['known_actions']: battle['known_actions'].append(row)
        if record.get('execution_profile') == 'common.dual_space.v3':
            from .combat_common_v3.selected_abilities import planning_material
            rules = planning_material(record['state'], pack, actor)
            battle['executable_rules'] = rules
            battle['known_actions'] = deepcopy(rules['known_actions'])
        battle['known_illusions'] = [{k: deepcopy(row[k]) for k in ('effect_id', 'name', 'investigable', 'disbelieved') if k in row}
            for row in public.get('spatial', {}).get('regions', []) if row.get('shape') == 'image_proxy']
        packet = {'schema': 'companion-input/1', 'actor_id': actor, 'actor_name': name,
            'generation_id': generation['generation_id'], 'game_id': s.game_id, 'branch_id': s.branch_id,
            'battle': battle, 'own_profile': own_profile, 'own_equipment': own_equipment,
            'memory': deepcopy((base.get('memory_by_character') or {}).get(name) or {}),
            'self_intents': self._own_constraints(s, actor), 'requests': deepcopy(generation['requests']),
            'commitments': self._commitments(s, generation),
            'important_decision_list': list(config.BIG_DECISION_LIST),
            'idempotency_key': 'companion:' + generation['generation_id']}
        if generation.get('previous_stop'):
            packet['planning_feedback'] = deepcopy(generation['previous_stop'])
        if generation.get('response_window'):
            offered = next((w for w in public['pending_options'] if w['window_id'] == generation['response_window']['window_id']), None)
            need(offered is not None, 'COMPANION_WINDOW_CHANGED', '原回应窗口已经结束，本次不重新出招。')
            packet['response_window'] = deepcopy(offered)
            packet['accepted_plan'] = deepcopy(generation['plan'])
            if generation.get('response_context_version') == 2:
                original = (self._combat_row(s) or {}).get('generations', {}).get(generation['generation_id']) or generation
                packet.update(response_context_version=2, requests=self._effective_requests(s, original),
                    commitments=self._commitments(s, {'generation_id': None}),
                    window_materials=self._window_materials(s, original, offered))
                if not self._sources_valid(s, original): packet['accepted_plan'] = None
            packet['idempotency_key'] = generation['operation_key']
        return packet

    def _preview_step(self, s, step, generation_id, index):
        """Read the actual first/next step; never refresh a turn or execute it."""
        record, pack, actor, _name, bridge = self._runtime(s)
        current = record['state']; combat = current['combat']
        if (combat['phase'] != 'active_turn' or combat['selected_actor_id'] != actor
                or combat['pending_root_action_id'] is not None or current.get('pending_turn_hooks')):
            return {'status': 'deferred', 'runtime_revision': current['revision']}
        try:
            result = bridge.preview(deepcopy(current), pack, deepcopy(step),
                'intent-preview-' + generation_id + '-' + str(index), authority='engine')
        except Exception as exc:
            if not getattr(exc, 'code', None): raise
            return {'status': 'illegal', 'code': exc.code, 'technical_detail': str(exc),
                    'runtime_revision': current['revision']}
        if not result['legal']:
            reason = next(iter(result.get('reasons') or []), {})
            return {'status': 'illegal', 'code': reason.get('code') or 'STEP_NOT_LEGAL',
                    'technical_detail': reason.get('message') or reason.get('detail') or '',
                    'runtime_revision': current['revision']}
        return {'status': 'legal', 'runtime_revision': current['revision']}

    def _step_detail(self, s, generation, result, *, source='recorded', plan=None):
        record, pack, actor, _name, bridge = self._runtime(s)
        public = self.host._runtime_view(s)
        visible = {p['entity_id']: p for p in public['participants']}
        steps = (plan or generation.get('plan') or {}).get('steps') or []
        index = generation.get('cursor', 0)
        step = steps[index] if 0 <= index < len(steps) else generation.get('failed_step') or {}
        action = step.get('action')
        names = {'attack': '攻击', 'move': '移动', 'jump': '跳跃', 'hide': '躲藏', 'end_turn': '结束回合',
                 'dash': '疾走', 'disengage': '撤离', 'cast': '施法', 'equip': '换持装备', 'stand': '起身'}
        label = '副手攻击' if action == 'attack' and step.get('hand') == 'offhand' else names.get(action, '原步骤')
        messages = {'OUT_OF_RANGE': '超出实际攻击或施法范围', 'INSUFFICIENT_RESOURCE': '可用额度不足',
            'OFFHAND_LIGHT_REQUIRED': '副手所需的轻型单手装备条件不满足', 'NOT_YOUR_TURN': '尚未轮到本人行动',
            'INVALID_TARGET': '目标当前不符合实际动作条件', 'TARGET_NOT_VISIBLE': '目标当前不可见',
            'HIDE_OBSERVED': '当前被观察，不能直接躲藏', 'INCAPACITATED': '当前状态不能执行这一步'}
        code = result.get('code') or generation.get('reason_code') or 'STEP_NOT_LEGAL'
        detail = {'code': code, 'message': '原计划下一步目前' + messages.get(code, '未通过实际规则核对') + '。',
            'reason': generation.get('reason_code') or 'step_no_longer_legal', 'step_number': index + 1,
            'completed_steps': len(generation.get('prefix') or []),
            'planned_steps': len(steps) or generation.get('failed_plan_step_count', 0),
            'action': action, 'action_name': label, 'source': source,
            'reconstructed': source == 'current_preview', 'units_per_ft': 1000}
        target = step.get('target_id') or step.get('anchor_id')
        if target in visible and actor in visible:
            detail['target_id'] = target
            detail['target_name'] = visible[target]['name']
            actor_public = self.host._runtime_view(s, actor)
            relation = next((r for r in bridge.narrative_space(actor_public).get('relations', [])
                if set(r['entity_ids']) == {actor, target}), None)
            if relation is not None:
                detail.update(distance_u=relation['maximum_u'], minimum_distance_u=relation['minimum_u'])
        weapon = next((w for w in record['state']['actors'][actor]['body']['equipment']
            if w['instance_id'] == step.get('weapon_instance_id')), None)
        if weapon is not None and actor in visible:
            from .combat_runtime import weapons
            facts = weapons.facts(pack, weapon['source_pointer'])
            detail['weapon_name'] = facts['name']
            detail['weapon_instance_id'] = weapon['instance_id']
            detail['range_u'] = facts['ammunition']['long_u'] if facts['ammunition'] else facts['reach_u']
        return detail

    def _stop_detail(self, s, generation):
        saved = generation.get('stop_detail')
        if saved is not None: return deepcopy(saved)
        if generation.get('phase') not in ('needs_reconsideration', 'awaiting_capability', 'invalid_output'):
            return None
        reason = generation.get('reason_code')
        if reason == 'step_no_longer_legal' and generation.get('plan') and generation.get('pending_root') is None:
            row = self._combat_row(s)
            if row and row.get('current') == generation['generation_id']:
                record = s.state['combat_runtime']; steps = generation['plan']['steps']; index = generation['cursor']
                if 0 <= index < len(steps):
                    key = (id(s), record['combat_id'], generation['generation_id'], record['state']['revision'], index)
                    if self._stop_preview_cache is not None and self._stop_preview_cache[0] == key:
                        return deepcopy(self._stop_preview_cache[1])
                    result = self._preview_step(s, steps[index], generation['generation_id'], index)
                    if result['status'] == 'illegal':
                        detail = self._step_detail(s, generation, result, source='current_preview')
                        self._stop_preview_cache = (key, deepcopy(detail))
                        return detail
        messages = {'source_or_round_changed': '原计划的来源或轮次已经变化。',
            'own_material_changed': '本人已收到的意思或资料已经变化，需要重新考虑。',
            'new_request': '已收到新的沟通，需要重新考虑。',
            'step_no_longer_legal': '原计划下一步目前需要重新核对；原记录没有保存具体规则错误。',
            'nonlethal_producer_required': '当前还缺少留活口所需的执行方式。',
            'original_step_stopped': '原动作已停止，已经发生的部分保留。'}
        return {'code': reason or 'COMPANION_STOPPED', 'reason': reason, 'source': 'status',
            'message': messages.get(reason, '原计划已停止，需要根据当前情况重新考虑。'),
            'completed_steps': len(generation.get('prefix') or []),
            'planned_steps': len((generation.get('plan') or {}).get('steps') or []),
            'step_number': generation.get('cursor', 0) + 1}

    def _commitments(self, s, generation):
        """A new round is not a revocation of an actually accepted request."""
        row = self._combat_row(s) or {}; by_id = {e['event_id']: e for e in s.effective_view()}; results = {}
        for previous in row.get('generations', {}).values():
            if previous['generation_id'] == generation['generation_id'] or previous.get('plan') is None: continue
            event = by_id.get(previous.get('result_event_id'))
            if event is None or event['payload'].get('plan_sha256') != digest(previous['plan']): continue
            for response in previous['plan']['responses']:
                request = row['requests'].get(response['source_event_id'])
                if (request and response['disposition'] != 'decline' and request['kind'] in ('preserve_life', 'withdraw')
                        and self._request_valid(request, by_id) and not self._withdrawn(request, by_id)):
                    results[request['source_event_id']] = {k: deepcopy(request.get(k)) for k in ('source_event_id', 'kind', 'target_id', 'text')}
        return [results[key] for key in sorted(results)]

    def _combat_row(self, s, table=None):
        record = s.state.get('combat_runtime') or {}
        table = self._table(s) if table is None else table
        return table['combats'].get(record.get('combat_id'))

    def _live(self, s, binding):
        record = s.state.get('combat_runtime') or {}
        row = self._combat_row(s)
        live = (self.host.session is s and s.game_id == binding['game_id'] and s.branch_id == binding['branch_id']
                and record.get('combat_id') == binding['combat_id'] and record.get('content_pin') == binding['content_pin'] and row is not None
                and row.get('current') == binding['generation_id'] and not self.host.closing and not self.host.shutting_down)
        if live and binding.get('response_window'):
            g = row['generations'][binding['generation_id']]
            slot = (g.get('response_choices') or {}).get(binding['response_window']['window_id']) or {}
            return slot.get('request_id') == binding['response_request_id']
        return live

    def _offered(self, s):
        record, pack, actor, name, bridge = self._runtime(s)
        public = self.host._runtime_view(s, actor)
        return public, next(iter(public['pending_options']), None)

    def _effective_requests(self, s, generation):
        by_id = {event['event_id']: event for event in s.effective_view()}
        return [deepcopy(row) for row in generation['requests'] if self._request_valid(row, by_id) and not self._withdrawn(row, by_id)]

    def _window_binding(self, s, generation, offered):
        row = self._combat_row(s) or {}
        return {'schema': 'companion-window-material/1', 'game_id': s.game_id, 'branch_id': s.branch_id,
            'combat_id': s.state['combat_runtime']['combat_id'], 'generation_id': generation['generation_id'],
            'actor_id': row['actor_id'], 'window_id': offered['window_id'], 'root_action_id': offered['root_action_id'],
            'offered_sha256': digest(offered)}

    def _window_materials(self, s, generation, offered):
        by_id = {event['event_id']: event for event in s.effective_view()}
        expected = self._window_binding(s, generation, offered)
        addressed = generation.get('actor_name') or ACTOR_NAME
        result = []
        for material in (generation.get('response_materials') or {}).get(offered['window_id'], []):
            event = by_id.get(material['source_event_id']) or {}; payload = event.get('payload') or {}
            if (event.get('type') == 'player.action' and event.get('source') == 'player'
                    and event.get('request_id') == material['request_id'] and material['binding'] == expected
                    and payload.get('addressed_to') == addressed and payload.get('text') == material['text']
                    and payload.get('runtime_window_material') == expected):
                result.append(deepcopy(material))
        return result

    def _response_context_current(self, s, generation, offered):
        original = (self._combat_row(s) or {}).get('generations', {}).get(generation['generation_id'])
        if original is None: return False
        materials = self._window_materials(s, original, offered)
        if generation.get('response_context_version') != 2:
            return not materials and self._sources_valid(s, generation)
        return (generation['source_event_id'] in {e['event_id'] for e in s.effective_view()}
            and generation.get('window_material_ids') == [row['source_event_id'] for row in materials]
            and (bool(materials) or self._sources_valid(s, original)))

    def _response_guard_current(self, s, generation, offered, public, guard):
        profile_text = self._own_profile(s, public['observer_id'])
        original = (self._combat_row(s) or {}).get('generations', {}).get(generation['generation_id']) or generation
        current = {'round': public['round'], 'self_intents': self._own_constraints(s, public['observer_id']),
            'profile_sha256': hashlib.sha256(profile_text.encode('utf8')).hexdigest(),
            'request_sources': [r['source_event_id'] for r in self._effective_requests(s, original)],
            'commitments_sha256': digest(self._commitments(s, {'generation_id': None})),
            'window_material_sources': [r['source_event_id'] for r in self._window_materials(s, original, offered)]}
        return all(guard.get(key) == value for key, value in current.items())

    @staticmethod
    def _asked_for_material(slot, materials):
        if not slot or (slot.get('choice') or {}).get('decision') != 'ask': return False
        previous = (slot.get('guard') or {}).get('window_material_sources') or []
        return not any(row['source_event_id'] not in previous for row in materials)

    def window_material_request(self, s, rid):
        row = self._combat_row(s) or {}
        return next((material for generation in row.get('generations', {}).values()
            for materials in (generation.get('response_materials') or {}).values() for material in materials
            if material['request_id'] == rid), None)

    def response_request(self, s, rid):
        row = self._combat_row(s) or {}
        for generation in row.get('generations', {}).values():
            saved = (generation.get('response_requests') or {}).get(rid)
            if saved is not None: return saved
            for slot in (generation.get('response_choices') or {}).values():
                if slot['request_id'] == rid:
                    return {'window_id': slot['window']['window_id'], 'operation_key': slot['operation_key'], 'source_event_id': slot['source_event_id']}
        return None

    @staticmethod
    def require_recorded_source(s, record, rid):
        need(getattr(s, 'storage_pending', None) is None and any(e.get('event_id') == record.get('source_event_id')
             and e.get('request_id') == rid for e in s.log.events), 'SAVE_PENDING',
             '原操作仍待补本地保存；先查询原结果，本次没有重新调用。')

    def _clarify_window(self, s, body):
        need(text(body.get('text'), 3000) and body.get('tactic') == 'free_text'
             and not set(body) & {'target_id', 'reply_to', 'withdraws_request_id'},
             'COMPANION_WINDOW_MATERIAL', '请只保存这一次回应想告诉他的原话。')
        signature = digest({key: body.get(key) for key in ('text', 'tactic', 'response_window_id')})
        previous = self.window_material_request(s, body['request_id'])
        if previous:
            need(previous['signature'] == signature, 'REQUEST_REUSE', '同一补话请求不能换成另一句话或窗口。')
            self.require_recorded_source(s, previous, body['request_id'])
            return {'ok': True, 'request_id': body['request_id'], 'replayed': True, 'models_started': 0, 'companion': self.status(s)}
        row = self._combat_row(s) or {}; g = row.get('generations', {}).get(row.get('current'))
        need(self.response_request(s, body['request_id']) is None
             and not any(r['request_id'] == body['request_id'] for r in row.get('requests', {}).values())
             and not any(r['request_id'] == body['request_id'] for r in row.get('generations', {}).values()),
             'REQUEST_REUSE', '原请求号属于另一项操作，请保留原结果。')
        need(g is not None and g.get('plan') is not None and g['phase'] in ('ready', 'complete', 'awaiting_capability'),
             'COMPANION_DECISION_PENDING', '先接回当前重要决定，再补充这次回应。')
        public, offered = self._offered(s)
        need(offered is not None and offered['window_id'] == body.get('response_window_id'),
             'COMPANION_WINDOW_CHANGED', '原回应窗口已变化，这句话没有另绑窗口。')
        materials = (g.get('response_materials') or {}).get(offered['window_id'], [])
        need(len(materials) < 32, 'COMPANION_WINDOW_MATERIAL', '这个回应的补话已经较多，请先查看原材料。')
        table = self._table(s); actual = table['combats'][public['combat_id']]['generations'][g['generation_id']]
        binding = self._window_binding(s, g, offered)
        addressed = row.get('actor_name') or g.get('actor_name') or ACTOR_NAME
        draft = ev.draft('player.action', {'kind': 'request', 'text': body['text'], 'addressed_to': addressed,
            'runtime_window_material': binding}, source='player')
        draft['event_id'] = ev.new_ulid()
        material = {'request_id': body['request_id'], 'source_event_id': draft['event_id'], 'text': body['text'],
                    'binding': binding, 'signature': signature}
        actual.setdefault('response_materials', {}).setdefault(offered['window_id'], []).append(material)
        # Keep notifications and pending repair sources. This local-only save
        # grants no automatic Memory call, even when an old repair is waiting.
        previous_gate = self.host.model_recovering
        self.host.model_recovering = True
        try:
            self._save(s, table, [draft], body['request_id'])
        finally:
            self.host.model_recovering = previous_gate
        return {'ok': True, 'request_id': body['request_id'], 'source_event_id': draft['event_id'],
                'models_started': 0, 'companion': self.status(s)}

    def form_response(self, s, rid, window_id, *, confirm_unknown=False):
        previous_request = self.response_request(s, rid)
        if previous_request is not None:
            need(previous_request['window_id'] == window_id, 'REQUEST_REUSE', '同一考虑请求不能改绑另一个窗口。')
            self.require_recorded_source(s, previous_request, rid)
            return {'ok': True, 'request_id': rid, 'replayed': True, 'companion': self.status(s)}
        row = self._combat_row(s) or {}; g = row.get('generations', {}).get(row.get('current'))
        need(g is not None and g.get('plan') is not None and g['phase'] in ('ready', 'complete', 'awaiting_capability'),
             'COMPANION_CHOICE_PENDING', '先接回当前选择，再单独考虑原回应窗口。')
        for slot in (g.get('response_choices') or {}).values():
            if slot['request_id'] == rid:
                need(slot['window']['window_id'] == window_id, 'REQUEST_REUSE', '同一考虑请求不能改绑另一个窗口。')
                return {'ok': True, 'request_id': rid, 'replayed': True, 'companion': self.status(s)}
        public, offered = self._offered(s)
        need(offered is not None and offered['window_id'] == window_id, 'COMPANION_WINDOW_CHANGED', '原回应窗口已变化，请重新查看。')
        materials = self._window_materials(s, g, offered)
        need(self._prefix_valid(s, g) and (self._sources_valid(s, g) or materials),
             'COMPANION_WINDOW_MATERIAL_REQUIRED', '原来源已变化；先保存这次回应的新意思，原攻击和前缀保持。')
        service = self.host.narrator
        need(service is not None and not service.busy(), 'BEAT_IN_PROGRESS', '原调用仍在进行，请等待或取消。')
        previous = (g.get('response_choices') or {}).get(window_id)
        need(not self._asked_for_material(previous, materials), 'COMPANION_WINDOW_MATERIAL_REQUIRED',
             '他还需要补充这次回应的意思；先保存一句话，再明确让他考虑。')
        if previous:
            attempts = self.host.model_attempt_status(s, owner='narrator', operation_key=previous['operation_key'])
            need(not attempts or attempts[-1]['model_outcome'] != 'outcome_unknown' or confirm_unknown,
                 'COMPANION_OUTCOME_UNKNOWN', '原回应考虑结果未知；查询后可明确另开一次，原动作不重做。')
        table = self._table(s); actual = table['combats'][public['combat_id']]['generations'][g['generation_id']]
        call_id, beat_id = s.next_id('call'), s.next_id('b')
        operation = 'companion-response:' + digest([g['generation_id'], window_id, rid])
        window = {'window_id': window_id, 'root_action_id': offered['root_action_id'], 'offered_sha256': digest(offered)}
        request = ev.draft('companion.response_requested', {'generation_id': g['generation_id'], **window}, source='engine'); request['event_id'] = ev.new_ulid()
        slot = {'request_id': rid, 'operation_key': operation, 'window': window, 'phase': 'generating', 'choice': None,
                'call_id': call_id, 'beat_id': beat_id, 'source_event_id': request['event_id'],
                'response_context_version': 2, 'window_material_ids': [row['source_event_id'] for row in materials]}
        actual.setdefault('response_choices', {})[window_id] = slot
        actual.setdefault('response_requests', {})[rid] = {'window_id': window_id, 'operation_key': operation, 'source_event_id': request['event_id']}
        self._save(s, table, [request], rid)
        record = s.state['combat_runtime']
        binding = {'game_id': s.game_id, 'branch_id': s.branch_id, 'combat_id': record['combat_id'],
            'actor_id': row['actor_id'], 'content_pin': record['content_pin'], 'generation_id': g['generation_id'],
            'response_window': window, 'response_request_id': rid}
        job = deepcopy(g) | slot | {'response_window': window, 'reason': '只考虑当前真实回应，保原动作与前缀'}
        token = CancelToken()
        with service._lock:
            service.current = {'call_id': call_id, 'beat_id': beat_id, 'token': token, 'session': s,
                'branch_id': s.branch_id, 'request_id': rid, 'operation_key': operation, 'companion_binding': binding,
                'started_at': time.time(), 'source_request_ids': []}
            worker = threading.Thread(target=self._run, args=(s, binding, job, call_id, token), name='companion-response-' + call_id, daemon=True)
            service.current['thread'] = worker
        self.host._push_frame({'frame': 'call.status', 'call_id': call_id, 'status': 'running', 'elapsed_ms': 0})
        worker.start()
        return {'ok': True, 'request_id': rid, 'call_id': call_id, 'companion': self.status(s)}

    @staticmethod
    def _host_named_offer(s, offered):
        # The C callback omits the optional display-name map. Use the same
        # Host party ledger as the saved personal input, before the existing
        # window/root/option and source checks; no mechanical field changes.
        value = deepcopy(offered)
        names = ((s.state.get('combat_runtime') or {}).get('resource_ledger') or {}).get('party') or {}
        subject = value.get('trigger_subject_id')
        if subject in names: value['trigger_subject_name'] = names[subject]
        return value

    def choose_response(self, s, public, offered):
        """Only the current actor's real public offer; never default first accept."""
        offered = self._host_named_offer(s, offered)
        row = self._combat_row(s) or {}; g = row.get('generations', {}).get(row.get('current'))
        if (g is None or g.get('plan') is None or g['phase'] not in ('ready', 'complete', 'awaiting_capability')
                or public['observer_id'] != row['actor_id'] or public['combat_id'] != s.state['combat_runtime']['combat_id']
                or g['plan']['valid_through_round'] != public['round']): return None
        ready = next((e for e in s.effective_view() if e['event_id'] == g.get('result_event_id')), None)
        if not self._prefix_valid(s, g): return None
        actual = next((w for w in public['pending_options'] if w['window_id'] == offered['window_id']), None)
        if actual is None or digest(self._host_named_offer(s, actual)) != digest(offered): return None
        known = {p['entity_id'] for p in public['participants']}
        commitments = self._commitments(s, {'generation_id': None})
        protected = {c['target_id'] for c in commitments if c['kind'] == 'preserve_life'}
        withdrawing = any(c['kind'] == 'withdraw' for c in commitments)
        slot = (g.get('response_choices') or {}).get(offered['window_id'])
        override = None
        if slot:
            event = next((e for e in s.effective_view() if e['event_id'] == slot.get('result_event_id')), None)
            if (slot['phase'] != 'ready' or slot['window']['offered_sha256'] != digest(offered) or event is None
                    or event['payload'].get('choice_sha256') != digest(slot['choice'])): return None
            job = deepcopy(g) | slot
            if not self._response_context_current(s, job, offered): return None
            if slot.get('response_context_version') == 2 and not self._response_guard_current(s, job, offered, public, slot['guard']): return None
            override = slot['choice']
        if override is None and ((g.get('response_materials') or {}).get(offered['window_id'])
                                 and self._window_materials(s, g, offered)
                                 or not self._sources_valid(s, g) or ready is None
                                 or ready['payload'].get('plan_sha256') != digest(g['plan'])): return None
        guard = slot.get('guard', g['guard']) if override is not None else g['guard']
        if self._own_constraints(s, row['actor_id']) != guard['self_intents']: return None
        policies = g['plan']['resource_policy'].get('response_policy') or {}
        accept, unknown = [], False
        for option in offered['options']:
            offensive = option['operation'] in ('opportunity', 'sneak_attack')
            if offensive and (withdrawing or offered.get('trigger_subject_id') in protected or offered.get('trigger_subject_id') not in known):
                choice = 'decline'
            elif override is not None:
                choice = override['decision'] if override['option_id'] in (None, option['option_id']) else 'decline'
            else:
                family = 'action.opportunity' if option['operation'] == 'opportunity' else option['definition_id']
                choice = policies.get(family, 'ask')
            if choice == 'ask': unknown = True
            elif choice == 'accept': accept.append(option['option_id'])
        if unknown or len(accept) > 1: return None
        return {'decision': 'accept' if accept else 'decline', 'option_id': accept[0] if accept else None}

    @staticmethod
    def _request_valid(request, by_id):
        event = by_id.get(request['source_event_id'])
        if event is None or event['type'] != 'player.action': return False
        payload = event.get('payload') or {}; runtime = payload.get('runtime_request') or {}
        return (payload.get('addressed_to') == (request.get('actor_name') or ACTOR_NAME)
                and payload.get('text') == request['text']
                and runtime.get('tactic') == request['kind'] and runtime.get('target_id') == request.get('target_id')
                and runtime.get('withdraws_request_id') == request.get('withdraws_request_id'))

    @staticmethod
    def _withdrawn(request, by_id):
        event = by_id.get(request.get('withdrawal_event_id'))
        original = by_id.get(request['source_event_id'])
        return bool(event and original and event['type'] == 'player.action' and event.get('source') == 'player'
            and event['payload'].get('addressed_to') == (request.get('actor_name') or ACTOR_NAME)
            and (event['payload'].get('runtime_request') or {}).get('withdraws_request_id') == request['source_event_id']
            and (event['payload'].get('runtime_request') or {}).get('combat_id') == (original['payload'].get('runtime_request') or {}).get('combat_id'))

    def _sources_valid(self, s, generation):
        by_id = {e['event_id']: e for e in s.effective_view()}
        return generation['source_event_id'] in by_id and all(self._request_valid(r, by_id) for r in generation['requests'])

    def _save(self, s, table, drafts, rid):
        work = deepcopy(s.state); work['runtime_intents'] = deepcopy(table); s.state = work
        return self.host._commit(s, drafts, request_id=rid, state_changed=True, snapshot=False)

    def _inactive_status(self, phase, reason, actors):
        return {'phase': phase, 'can_form': False, 'can_advance': False, 'decision': None,
                'retry_automatically': False, 'reason': reason, 'known_targets': [],
                'companions': deepcopy(actors), 'clarification': None}

    def status(self, s, actor_id=None):
        """Pure safe status: private plan/own memory/hidden target IDs stay private."""
        record, pack = self.host._runtime_pack(s)
        need(record.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3'),
             'COMPANION_PROFILE', '这项角色选择只接新共同战斗。')
        actors = self._autonomous(s, record)
        row = self._combat_row(s)
        wanted = actor_id or (row or {}).get('actor_id')
        if wanted is None and not actors:
            return self._inactive_status('disabled', 'COMPANION_DISABLED', actors)
        if wanted is None and len(actors) > 1:
            return self._inactive_status('actor_required', 'COMPANION_ACTOR_REQUIRED', actors)
        wanted = wanted if wanted is not None else actors[0]['actor_id']
        chosen = next((actor for actor in actors if actor['actor_id'] == wanted), None)
        if chosen is None:
            return self._inactive_status('actor_required', 'COMPANION_ACTOR_REQUIRED', actors)
        actor_id = chosen['actor_id']
        actor_name = chosen['name']
        clarification = next((r for r in (row or {}).get('requests', {}).values() if r.get('status') == 'clarification'), None)
        if not row or not row.get('current'):
            return {'phase': 'clarification_required' if clarification else 'not_formed',
                    'actor_id': actor_id, 'actor_name': actor_name,
                    'stop_detail': None, 'can_form': not bool(clarification),
                    'can_advance': False, 'decision': None, 'retry_automatically': False,
                    'clarification': deepcopy(clarification), 'known_targets': self._shared_targets(s, wanted)}
        g = row['generations'][row['current']]
        if g.get('phase') not in PHASES:
            return {'phase': 'unavailable', 'actor_id': actor_id, 'actor_name': actor_name,
                    'stop_detail': None, 'can_form': False, 'can_advance': False, 'decision': None,
                    'reason': 'COMPANION_STATE', 'retry_automatically': False}
        pending = getattr(s, 'storage_pending', None)
        phase = 'local_pending' if pending else g['phase']
        if phase == 'awaiting_decision' and self._decision_source(s, g): phase = 'decision_received'
        if clarification is not None and not pending: phase = 'clarification_required'
        if phase in ('ready', 'awaiting_decision', 'complete'):
            anchor = next((e for e in s.effective_view() if e.get('event_id') == g.get('result_event_id')), None)
            if anchor is None or (anchor.get('payload') or {}).get('plan_sha256') != digest(g.get('plan')):
                phase = 'outcome_unknown'
        attempts = self.host.model_attempt_status(s, owner='narrator', operation_key='companion:' + g['generation_id'])
        outcome = attempts[-1]['model_outcome'] if attempts else None
        if phase == 'generating':
            cur = getattr(self.host.narrator, 'current', None) or {}
            if (cur.get('companion_binding') or {}).get('generation_id') != g['generation_id']:
                phase = 'outcome_unknown' if outcome == 'outcome_unknown' else 'interrupted'
        response_window_id, response_materials, response_material_required, response_slot = None, [], False, None
        recovery_operation = 'companion:' + g['generation_id']
        recovery_request = g['request_id']
        if not pending and g['phase'] in ('ready', 'complete', 'awaiting_capability'):
            public, offered = self._offered(s)
            if offered is not None:
                response_window_id = offered['window_id']
                phase = 'response_ready' if self.choose_response(s, public, offered) is not None else 'response_choice_required'
                slot = (g.get('response_choices') or {}).get(response_window_id)
                response_slot = slot
                response_materials = self._window_materials(s, g, offered)
                response_material_required = (not self._sources_valid(s, g) and not response_materials
                                              or self._asked_for_material(slot, response_materials))
                if slot:
                    recovery_operation, recovery_request = slot['operation_key'], slot['request_id']
                    records = self.host.model_attempt_status(s, owner='narrator', operation_key=slot['operation_key'])
                    outcome = records[-1]['model_outcome'] if records else None
                    current = getattr(self.host.narrator, 'current', None) or {}
                    if phase != 'response_ready':
                        phase = ('generating_response' if current.get('request_id') == slot['request_id'] else
                                 'outcome_unknown' if outcome == 'outcome_unknown' else 'response_choice_required')
        can_recover = False
        if phase in ('interrupted', 'response_choice_required', 'local_pending') and outcome == 'completed':
            entries = ([] if response_window_id is not None and (response_slot is None or response_slot['phase'] not in ('generating', 'local_pending'))
                       else self.host.model_attempt_entries(s, owner='narrator', operation_key=recovery_operation))
            for entry in entries:
                for item in entry['attempts']:
                    material = (item.get('result') or {}).get('companion_material')
                    if material is None: continue
                    if response_slot is not None:
                        job = deepcopy(g) | response_slot
                        if (response_slot['window']['offered_sha256'] != digest(offered)
                                or not self._response_context_current(s, job, offered)
                                or response_slot.get('response_context_version') == 2
                                and not self._response_guard_current(s, job, offered, public, material['guard'])): continue
                    can_recover = True
        decision = deepcopy(g.get('decision'))
        if decision is not None:
            event = next((e for e in s.effective_view() if e['event_id'] == g.get('result_event_id')), None)
            decision.update(event_id=g.get('result_event_id'), at_seq=event['seq'] if event else None)
        stop_detail = self._stop_detail(s, g)
        return {'phase': phase, 'actor_id': actor_id, 'actor_name': actor_name, 'stop_detail': stop_detail,
            'request_id': g['request_id'], 'generation_id': g['generation_id'],
            'call_id': g.get('call_id'), 'model_outcome': outcome,
            'completed_steps': len(g.get('prefix') or []),
            'planned_steps': len((g.get('plan') or {}).get('steps') or []) or g.get('failed_plan_step_count', 0),
            'decision': decision, 'responses': deepcopy((g.get('plan') or {}).get('responses') or []) if phase in ('ready', 'complete', 'awaiting_decision') else [],
            'can_form': not can_recover and response_window_id is None and phase not in ('generating', 'local_pending', 'awaiting_decision', 'clarification_required'),
            'can_advance': phase == 'ready', 'reason': g.get('reason_code'), 'retry_automatically': False,
            'source_request_ids': [r['request_id'] for r in g['requests']],
            'known_targets': self._shared_targets(s, wanted),
            'response_window_id': response_window_id,
            'response_request_id': ((g.get('response_choices') or {}).get(response_window_id) or {}).get('request_id'),
            'can_reconsider_response': not can_recover and not response_material_required and response_window_id is not None and phase in ('response_choice_required', 'outcome_unknown'),
            'can_save_response_material': response_window_id is not None and not pending,
            'response_material_required': response_material_required,
            'response_materials': [{key: row[key] for key in ('source_event_id', 'text')} for row in response_materials],
            'can_recover_locally': can_recover, 'local_recovery_request_id': recovery_request if can_recover else None,
            'commitments': self._commitments(s, {'generation_id': None}),
            'can_withdraw_request': g.get('pending_root') is None and g['phase'] in ('ready', 'complete', 'awaiting_capability')
                and (self.host.narrator is None or not self.host.narrator.busy()),
            'clarification': ({'source_event_id': clarification['source_event_id'], 'request_id': clarification['request_id'],
                               'detail': '请指出他也能辨认的对象，原请求还没有变成机械命令。'} if clarification is not None else None)}

    def blocking(self, s):
        # Internal scheduler gate is a read of our durable owner state. Public
        # status builds observer DTOs; repeating that for every engine commit
        # would multiply mechanical validation without adding authority.
        row = self._combat_row(s)
        if row is None: return False
        if any(r.get('status') == 'clarification' for r in row['requests'].values()): return True
        generation = row['generations'].get(row.get('current'))
        if row.get('current') is not None and generation is None: return True
        return generation is not None and generation['phase'] not in ('ready', 'complete')

    def _prefix_valid(self, s, generation):
        by_id = {e['event_id']: e for e in s.effective_view()}
        for step in generation.get('prefix') or []:
            event = by_id.get(step['event_id'])
            if (event is None or event['type'] != 'combat.runtime' or event['request_id'] != step['commit_id']
                    or event['payload'].get('action_id') != step['action_id'] or event['payload'].get('status') != 'completed'):
                return False
        return True

    def _shared_targets(self, s, actor=None):
        record, pack, actor, name, bridge = self._runtime(s, actor)
        own = self.host._runtime_view(s, actor)
        player = self.host._runtime_view(s)
        visible = {p['entity_id'] for p in player['participants']}
        return [{'entity_id': p['entity_id'], 'name': p.get('name') or p['entity_id']}
                for p in own['participants'] if p['entity_id'] in visible and p['entity_id'] != actor]

    def _decision_source(self, s, generation):
        anchor = (generation.get('decision') or {}).get('decision_id')
        if anchor is None: return None
        row = self._combat_row(s) or {}
        expected = self._actor_name(s, row.get('actor_id')) if row.get('actor_id') else ACTOR_NAME
        for rec in self.host._constraint_index(s).values():
            if rec['expired'] is not None: continue
            event = rec['activated']
            symbol = next((e for e in s.effective_view() if e['event_id'] == (event['payload'].get('source') or {}).get('event_id')), None)
            if symbol is None or symbol['payload'].get('anchored_field') != anchor: continue
            resolved = self.host.resolve_constraint_subject(s, event, symbol=symbol)
            if resolved is not None and resolved['actor_name'] == expected: return event['event_id']
        return None

    def require_decision_resolved(self, s):
        row = self._combat_row(s) or {}
        generation = row.get('generations', {}).get(row.get('current')) or {}
        if row.get('current') is not None and generation.get('phase') not in PHASES:
            self._error('COMPANION_STATE', '原选择记录需要核对，当前没有放行新的行动。')
        if generation.get('phase') in ('awaiting_decision', 'decision_received'):
            self._error('COMPANION_DECISION_PENDING', '先把当前这一个决定接回，再继续行动或阅读确认。')

    def on_begin(self, s, request_id):
        if self.host.narrator is None or callable(self.host.runtime_autonomous_intent_source): return None
        if (s.state.get('combat_runtime') or {}).get('execution_profile') not in ('common.dual_space.v2', 'common.dual_space.v3'): return None
        if self._single_companion(s) is None: return None
        return self.form(s, 'companion-opening:' + request_id, '本场开始，形成当前轮的有条件意图')

    def after_change(self, s, event_id):
        """Only a real committed transition can cause a new round's choice.

        Reads/open never call this. A stable event-derived request is durable
        before its worker can send, so an interrupted/unknown trigger is closed.
        """
        if self.host.narrator is None or self.host.narrator.busy() or callable(self.host.runtime_autonomous_intent_source): return
        row = self._combat_row(s)
        if not row or not row.get('current'): return
        g = row['generations'][row['current']]
        state = (s.state.get('combat_runtime') or {}).get('state') or {}
        if state.get('combat', {}).get('phase') != 'active_turn' or g['phase'] not in ('ready', 'complete'): return
        if (g.get('plan') or {}).get('valid_through_round') != state['combat']['round']:
            if self._single_companion(s) is None: return
            self.form(s, 'companion-event:' + event_id, '新一轮开始，重新核对实际局势', source_event_id=event_id)

    def form(self, s, rid, reason, *, source_event_id=None, requests=None, actor_id=None):
        """Caller holds Host.lock. The worker cannot send until that lock is released."""
        record, pack, actor, actor_name, bridge = self._runtime(s, actor_id)
        table = self._table(s); cid = record['combat_id']
        row = table['combats'].setdefault(cid, {'actor_id': actor, 'actor_name': actor_name,
            'current': None, 'generations': {}, 'requests': {}})
        need(row.get('actor_id') == actor, 'COMPANION_ACTOR', '本场同伴记录已经绑定另一个席位。')
        row.setdefault('actor_name', actor_name)
        for previous in row['generations'].values():
            if previous['request_id'] == rid: return {'ok': True, 'replayed': True, 'companion': self.status(s)}
        need(record['state']['combat']['pending_root_action_id'] is None, 'COMPANION_ACTION_PENDING',
             '原动作正在结算；请只补充当前这个回应，整份计划保持。')
        need(not any(r.get('status') == 'clarification' for r in row['requests'].values()),
             'COMPANION_CLARIFICATION', '原请求还缺他能够辨认的目标，先补充指向。')
        old_current = row['generations'].get(row.get('current'))
        need(row.get('current') is None or old_current is not None and old_current.get('phase') in PHASES,
             'COMPANION_STATE', '原选择记录的状态需要核对，本次没有重新调用模型。')
        need(not old_current or old_current['phase'] != 'awaiting_decision' or self._decision_source(s, old_current),
             'COMPANION_DECISION_PENDING', '先通过原问他/带入通道接回当前这一个决定。')
        need(not old_current or old_current.get('pending_root') is None,
             'COMPANION_ACTION_PENDING', '先回应并结算原动作，原步骤不能被另一份计划替掉。')
        service = self.host.narrator
        if service is None: self._error('NOT_IMPLEMENTED', '请先配置当前叙述用途，再让他考虑。')
        if service.busy(): self._error('BEAT_IN_PROGRESS', '上一项模型调用仍在进行，请先等待或取消。')
        need(len(row['generations']) < 128, 'COMPANION_HISTORY_FULL', '本场选择记录已达首版容量，请保留原件。')
        if requests is None:
            by_id = {e['event_id']: e for e in s.effective_view()}
            for item in row['requests'].values():
                if item.get('status') == 'pending' and not self._request_valid(item, by_id): item['status'] = 'voided'
            requests = [deepcopy(r) for r in row['requests'].values() if r.get('status') == 'pending']
        gid = digest([s.game_id, s.branch_id, cid, actor, rid])[:32]
        beat_id, call_id = s.next_id('b'), s.next_id('call')
        requested = ev.draft('companion.intent_requested', {'schema': SCHEMA, 'combat_id': cid, 'actor_id': actor,
            'generation_id': gid, 'reason': reason, 'request_source_ids': [r['source_event_id'] for r in requests]}, source='engine')
        requested['event_id'] = ev.new_ulid()
        g = {'generation_id': gid, 'request_id': rid, 'phase': 'generating', 'beat_id': beat_id, 'call_id': call_id,
            'actor_id': actor, 'actor_name': actor_name,
            'source_event_id': source_event_id or requested['event_id'], 'reason': reason, 'requests': deepcopy(requests),
            'prefix': [], 'cursor': 0, 'plan': None, 'decision': None, 'pending_root': None}
        if old_current and old_current.get('phase') in ('needs_reconsideration', 'invalid_output', 'awaiting_capability'):
            g['previous_stop'] = self._stop_detail(s, old_current)
            prior_steps = (old_current.get('plan') or {}).get('steps') or []
            prior_index = old_current.get('cursor', 0)
            prior_step = (prior_steps[prior_index] if 0 <= prior_index < len(prior_steps)
                          else old_current.get('failed_step'))
            if g['previous_stop'] is not None:
                g['previous_stop'].update(source_generation_id=old_current['generation_id'],
                    source_request_id=old_current['request_id'], step=deepcopy(prior_step))
        row['current'] = gid; row['generations'][gid] = g
        self._save(s, table, [requested], rid)
        binding = {'game_id': s.game_id, 'branch_id': s.branch_id, 'combat_id': cid, 'actor_id': actor,
                   'content_pin': record['content_pin'], 'generation_id': gid}
        token = CancelToken()
        with service._lock:
            service.current = {'call_id': call_id, 'beat_id': beat_id, 'token': token, 'thread': None, 'session': s,
                'branch_id': s.branch_id, 'request_id': rid, 'operation_key': 'companion:' + gid,
                'companion_binding': binding, 'started_at': time.time()}
            service.current['source_request_ids'] = [r['request_id'] for r in requests]
            worker = threading.Thread(target=self._run, args=(s, binding, deepcopy(g), call_id, token),
                                      name='companion-' + call_id, daemon=True)
            service.current['thread'] = worker
        self.host._push_frame({'frame': 'call.status', 'call_id': call_id, 'status': 'running', 'elapsed_ms': 0})
        worker.start()
        return {'ok': True, 'request_id': rid, 'call_id': call_id, 'replayed': False, 'companion': self.status(s)}

    def communicate(self, s, body):
        if 'response_window_id' in body:
            return self._clarify_window(s, body)
        prior_row = self._combat_row(s) or {}
        need(self.window_material_request(s, body['request_id']) is None and self.response_request(s, body['request_id']) is None
             and not any(g['request_id'] == body['request_id'] for g in prior_row.get('generations', {}).values()),
             'REQUEST_REUSE', '原请求号属于窗口材料或回应考虑，请保留原结果。')
        record, pack, actor, actor_name, bridge = self._runtime(s, body.get('actor_id'))
        need(text(body.get('text'), 3000) and body.get('tactic') in KINDS, 'COMPANION_REQUEST', '请保留沟通原文并选择请求意思。')
        target = body.get('target_id')
        public = self.host._runtime_view(s, actor)
        known = {r['entity_id'] for r in public['participants']}
        if target is not None: need(target in known, 'COMPANION_CLARIFICATION', '他当前无法辨认这个对象，请明确指向。')
        table = self._table(s); cid = record['combat_id']
        row = table['combats'].setdefault(cid, {'actor_id': actor, 'actor_name': actor_name,
            'current': None, 'generations': {}, 'requests': {}})
        need(row.get('actor_id') == actor, 'COMPANION_ACTOR', '本场同伴记录已经绑定另一个席位。')
        row.setdefault('actor_name', actor_name)
        previous = next((r for r in row['requests'].values() if r['request_id'] == body['request_id']), None)
        signature_fields = {k: body.get(k) for k in ('text', 'tactic', 'target_id', 'reply_to')}
        if body.get('withdraws_request_id') is not None: signature_fields['withdraws_request_id'] = body['withdraws_request_id']
        signature = digest(signature_fields)
        if previous:
            need(previous['signature'] == signature, 'REQUEST_REUSE', '同一请求号不能改成另一句话。')
            self.require_recorded_source(s, previous, body['request_id'])
            return {'ok': True, 'replayed': True, 'request_id': body['request_id'], 'companion': self.status(s)}
        if self.host.narrator is not None and self.host.narrator.busy():
            self._error('BEAT_IN_PROGRESS', '上一项选择仍在进行，请先等待或取消，再提出新请求。')
        current = row['generations'].get(row.get('current'))
        need(record['state']['combat']['pending_root_action_id'] is None and (not current or current.get('pending_root') is None), 'COMPANION_ACTION_PENDING',
             '原动作正在结算；先让他处理当前回应，再送出新请求，输入原文会保留。')
        need(not current or current['phase'] not in ('awaiting_decision', 'decision_received'),
             'COMPANION_DECISION_PENDING', '当前重要决定须通过原问他/带入通道接回；普通沟通不能跳过它。')
        reply = body.get('reply_to')
        if reply is not None:
            need(reply in row['requests'] and row['requests'][reply]['status'] == 'clarification',
                 'COMPANION_CLARIFICATION', '这不是当前待补充指向的请求。')
            row['requests'][reply]['status'] = 'superseded_by_clarification'
        withdraw = body.get('withdraws_request_id')
        if withdraw is not None:
            by_id = {e['event_id']: e for e in s.effective_view()}
            original = row['requests'].get(withdraw)
            need(body['tactic'] == 'free_text' and original is not None and self._request_valid(original, by_id),
                 'COMPANION_REQUEST_SOURCE', '只能明确撤回本场你自己的原请求，原话与已完成后果保留。')
        event = ev.draft('player.action', {'kind': 'request', 'text': body['text'], 'addressed_to': actor_name,
            'runtime_request': {'combat_id': cid, 'tactic': body['tactic'], 'target_id': target, 'reply_to': reply,
                                'withdraws_request_id': withdraw}}, source='player')
        event['event_id'] = ev.new_ulid()
        if withdraw is not None: row['requests'][withdraw]['withdrawal_event_id'] = event['event_id']
        req = {'request_id': body['request_id'], 'source_event_id': event['event_id'], 'kind': body['tactic'],
            'target_id': target, 'text': body['text'], 'status': 'clarification' if body['tactic'] == 'preserve_life' and target is None else 'pending',
            'signature': signature, 'withdraws_request_id': withdraw, 'actor_name': actor_name}
        if withdraw is not None:
            req['original_request'] = {k: deepcopy(row['requests'][withdraw].get(k)) for k in ('source_event_id', 'kind', 'text', 'target_id')}
        row['requests'][event['event_id']] = req
        if current: current.update(phase='needs_reconsideration', reason_code='new_request')
        self._save(s, table, [event], body['request_id'])
        if req['status'] == 'clarification':
            return {'ok': True, 'request_id': body['request_id'], 'needs_clarification': True,
                'source_event_id': event['event_id'], 'detail': '请指出他也能辨认的对象；还没有替你挑选目标。', 'companion': self.status(s)}
        return self.form(s, body['request_id'] + ':choice', '收到新的战术请求', source_event_id=event['event_id'])

    def _failure(self, s, binding, generation, phase, reason, audits=(), *, failure=None):
        if not self._live(s, binding): return []
        table = self._table(s); g = table['combats'][binding['combat_id']]['generations'][binding['generation_id']]
        target = g.setdefault('response_choices', {}).get(binding['response_window']['window_id']) if binding.get('response_window') else g
        if failure and failure.get('stop_detail'):
            reason = failure['stop_detail']['reason']
        target.update(phase=phase, reason_code=reason)
        if failure and not binding.get('response_window'):
            target.update(deepcopy(failure))
        event = ev.draft('companion.intent_stopped', {'schema': SCHEMA, **binding, 'phase': phase, 'reason': reason,
            **({'stop_detail': deepcopy(target['stop_detail'])} if target.get('stop_detail') else {})}, source='engine')
        return self._save(s, table, [*audits, event], generation['request_id'])

    def _publish(self, s, binding, generation, material, audits=()):
        if not self._live(s, binding): return []
        table = self._table(s); row = table['combats'][binding['combat_id']]; g = row['generations'][binding['generation_id']]
        plan = material['plan']
        if material['schema'] == 'companion-response-material/1':
            slot = g['response_choices'][binding['response_window']['window_id']]
            slot.update(phase='ready', choice=deepcopy(plan), guard=deepcopy(material['guard']), result_event_id=material['event']['event_id'])
        else:
            decision = plan['decision']
            g.update(plan=deepcopy(plan), phase='awaiting_decision' if decision is not None else 'ready', cursor=0,
                     guard=deepcopy(material['guard']), result_event_id=material['event']['event_id'],
                     decision=({'decision_id': 'decision-' + generation['generation_id'], **decision} if decision is not None else None))
            g.pop('stop_detail', None); g.pop('failed_step', None); g.pop('failed_plan_step_count', None)
            g.pop('reason_code', None)
            for response in plan['responses']:
                row['requests'][response['source_event_id']]['status'] = 'responded'
        fixed = [*audits, *deepcopy(material.get('replies') or []), deepcopy(material['event'])]
        existing = {e['event_id']: e for e in s.log.events}
        fresh = []
        for draft in fixed:
            old = existing.get(draft.get('event_id'))
            if old is not None:
                need(all(old.get(k) == draft.get(k) for k in ('type', 'source', 'payload', 'causation_id', 'call_id')),
                     'COMPANION_MATERIAL', '原选择事件与固定材料不一致，保留原件。')
            else: fresh.append(draft)
        return self._save(s, table, fresh, generation['request_id'])

    def check_import(self, s, body):
        """A declared anchor can only settle the live character decision."""
        anchor = body.get('anchored_field')
        if anchor is None: return
        row = self._combat_row(s)
        g = (row or {}).get('generations', {}).get((row or {}).get('current'))
        need(g is not None and g['phase'] == 'awaiting_decision' and (g.get('decision') or {}).get('decision_id') == anchor,
             'COMPANION_DECISION_BINDING', '这份带入不对应当前等待的同伴决定。')
        need(body.get('into') == 'constraint' and body.get('purpose') == 'attitude_intent',
             'COMPANION_DECISION_BINDING', '这个决定需要把他的明确意图带入。')

    def after_import(self, s, envs):
        row = self._combat_row(s)
        if not row or not row.get('current'): return
        g = row['generations'][row['current']]
        if g['phase'] != 'awaiting_decision': return
        symbol = next((e for e in envs if e['type'] == 'symbol.imported'), None)
        activation = next((e for e in envs if e['type'] == 'constraint.activated'), None)
        if symbol is None or activation is None: return
        if symbol['payload'].get('anchored_field') != g['decision']['decision_id']: return
        subject = self.host.resolve_constraint_subject(s, activation, symbol=symbol)
        expected = row.get('actor_name') or self._actor_name(s, row.get('actor_id'))
        need(subject is not None and subject['actor_name'] == expected,
             'COMPANION_DECISION_BINDING', '带入须属于当前这位同伴，原材料保留。')
        table = self._table(s)
        table['combats'][s.state['combat_runtime']['combat_id']]['generations'][g['generation_id']].update(
            phase='decision_received', decision_source_event_id=activation['event_id'])
        self._save(s, table, [ev.draft('companion.decision_received', {'generation_id': g['generation_id'],
            'decision_id': g['decision']['decision_id'], 'source_event_id': activation['event_id']}, source='engine')],
            'companion-import:' + symbol['event_id'])

    @staticmethod
    def guard(packet):
        battle = packet['battle']
        space = deepcopy(battle['space'])
        for key in ('revision', 'knowledge_revision'): space.pop(key, None)
        guard = {'round': battle['round'], 'participants': [{k: deepcopy(p.get(k)) for k in ('entity_id', 'hp', 'conditions', 'down')}
            for p in battle['participants']], 'space': space,
            'self_intents': deepcopy(packet['self_intents']), 'memory_sha256': digest(packet['memory']),
            'profile_sha256': hashlib.sha256(packet['own_profile'].encode('utf8')).hexdigest(),
            'request_sources': [r['source_event_id'] for r in packet['requests']],
            'commitments_sha256': digest(packet.get('commitments', []))}
        if packet.get('response_context_version') == 2:
            guard['window_material_sources'] = [row['source_event_id'] for row in packet['window_materials']]
        return guard

    def _run(self, s, binding, generation, call_id, token):
        service, host = self.host.narrator, self.host
        drafts, attempts, out = [], [], []
        published = False
        packet = None
        phase, error, previous, retry = 'failed', None, None, None
        started = time.monotonic()
        response_job = bool(generation.get('response_window'))
        system = RESPONSE_SYSTEM if response_job else SYSTEM
        try:
            with self._locked(s):
                if not self._live(s, binding): return
                adapter = service.current_adapter()
                packet = self.packet(s, generation, call_id)
                actor_name = packet.get('actor_name') or ACTOR_NAME
                system = system.replace(ACTOR_NAME, actor_name)
                party_names = [row['name'] for row in party_control.roster(s.state)]
                if actor_name not in party_names: party_names.append(actor_name)
                before_guard = self.guard(packet)
                user = json.dumps(packet, ensure_ascii=False, sort_keys=True, allow_nan=False)
            user_now = user; attempt = 0
            repairs, transports = service.repair_retries, service.transport_retries
            while True:
                attempt += 1
                if not service._claim_attempt(call_id, token, attempt):
                    phase, error = 'cancelled', {'kind': 'cancelled', 'detail': '选择在发送前取消或上下文已变化。'}
                    break
                request = ModelRequest(provider=adapter.provider, model=getattr(adapter, 'model', '') or '', system=system,
                    user=user_now, idempotency_key=packet['idempotency_key'], attempt=attempt, purpose='beat',
                    cancel_token=token, key_ref=getattr(adapter, 'key_ref', None))
                prepare_request(adapter, request)
                claim = service._reserve_model_call(s, call_id, token, request, packet,
                    {'call_id': call_id, 'request_id': generation['request_id'], 'companion_binding': binding}, previous, retry)
                result = service._adapter_call(adapter, request)
                record = {'call_id': call_id, 'purpose': 'beat', 'operation_kind': 'companion_response' if response_job else 'companion_choice',
                    'provider': adapter.provider, 'model': result.model or request.model, 'attempt': attempt,
                    'input_packet': packet, 'idempotency_key': packet['idempotency_key'],
                    'raw_output': result.raw_text, 'status': result.status, 'provider_status': result.status,
                    'provider_error': deepcopy(result.error), 'provider_meta': deepcopy(result.provider_meta),
                    'provider_request_id': result.provider_request_id, 'usage': result.usage, 'latency_ms': result.latency_ms,
                    'error': deepcopy(result.error), 'delivery': delivery_of(result), 'parsed_ok': False,
                    'prompt_rendered_sha256': hashlib.sha256((system+'\n'+user_now).encode('utf8')).hexdigest()}
                material, failure_data = None, None
                if result.status == 'ok' and not token.cancelled:
                    try:
                        plan = validate_response(result.raw_text, packet['response_window']) if response_job else validate_output(result.raw_text, packet)
                        if not response_job:
                            preflight = {'status': 'decision_pending' if plan.get('decision') else 'no_step'}
                            if plan['steps'] and plan.get('decision') is None:
                                with self._locked(s):
                                    if self._live(s, binding):
                                        preflight = self._preview_step(s, plan['steps'][0], generation['generation_id'], 0)
                                        if preflight['status'] == 'illegal':
                                            detail = self._step_detail(s, {**generation, 'cursor': 0,
                                                'reason_code': 'step_no_longer_legal'}, preflight, plan=plan)
                            record['plan_preflight'] = deepcopy(preflight)
                            if preflight['status'] == 'illegal':
                                feedback = {'schema': 'companion-planning-feedback/1', **deepcopy(detail),
                                    'step': deepcopy(plan['steps'][0]), 'runtime_revision': preflight['runtime_revision']}
                                failure_data = {'stop_detail': detail, 'failed_step': deepcopy(plan['steps'][0]),
                                                'failed_plan_step_count': len(plan['steps'])}
                                record['planning_feedback'] = feedback
                                raise IntentError('COMPANION_PLAN_ILLEGAL', detail['message'])
                        event = ev.draft('companion.response_ready' if response_job else 'companion.intent_ready', {'schema': SCHEMA, **binding,
                            ('choice_sha256' if response_job else 'plan_sha256'): digest(plan)}, source='narrator', call_id=call_id,
                            causation_id=generation['source_event_id'])
                        event['event_id'] = ev.new_ulid()
                        material = {'schema': 'companion-response-material/1' if response_job else 'companion-material/1', 'binding': deepcopy(binding),
                            'plan': plan, 'guard': before_guard, 'event': event, 'replies': []}
                        for answer in plan.get('responses', []):
                            reply = ev.draft('npc.line', {'npc_ref': 'npc:' + actor_name, 'text': answer['reply'], 'prose_span': None,
                                'known_by': list(party_names), 'source_request_id': answer['source_event_id'],
                                'companion_generation_id': generation['generation_id']}, source='narrator', call_id=call_id,
                                causation_id=answer['source_event_id'])
                            reply['event_id'] = ev.new_ulid(); material['replies'].append(reply)
                        material['sha256'] = digest(material)
                        record['parsed_ok'] = True
                    except IntentError as exc:
                        record.update(status='invalid_output', error={
                            'kind': 'plan_illegal' if failure_data else 'invalid_output', 'detail': exc.detail})
                if token.cancelled:
                    record.update(status='cancelled', error={'kind': 'cancelled', 'detail': '本次角色选择已取消。'})
                drafts.append(ev.draft('model.call_recorded', record, source='narrator', call_id=call_id,
                                       causation_id=generation['source_event_id']))
                frozen_result = asdict(result)
                if material is not None: frozen_result['companion_material'] = material
                item = {'claim': claim, 'result': frozen_result, 'index': len(drafts)-1}; attempts.append(item)
                service._store_model_call(s, item, drafts)
                phase, error = record['status'], record['error']
                if phase == 'invalid_output' and repairs and not token.cancelled:
                    previous, retry = claim, 'repair'; repairs -= 1
                    if record.get('planning_feedback'):
                        # Each attempt keeps its own original packet object.
                        packet = deepcopy(packet)
                        packet['planning_feedback'] = deepcopy(record['planning_feedback'])
                        user = json.dumps(packet, ensure_ascii=False, sort_keys=True, allow_nan=False)
                    user_now = user + '\n\n仅修正本次JSON合同：' + error['detail']; continue
                if phase == 'failed' and can_retry(result) and transports and not token.cancelled:
                    previous, retry = claim, 'transport_retry'; transports -= 1
                    if not token.wait(config.MODEL_RETRY_BACKOFF_S): continue
                with self._locked(s):
                    cancelled = service._claim_settlement(call_id, token)
                    audits = deepcopy(drafts)
                    if not self._live(s, binding):
                        if host.session is s and s.branch_id == binding['branch_id']:
                            out = host._commit(s, audits, request_id=generation['request_id'], state_changed=False, snapshot=False)
                    elif cancelled:
                        phase, error = 'cancelled', {'kind': 'cancelled', 'detail': '本次角色选择已取消。'}
                        out = self._failure(s, binding, generation, 'cancelled', 'cancelled', audits)
                    elif material is not None and self.material_current(s, generation, material):
                        out = self._publish(s, binding, generation, material, audits)
                    elif material is not None:
                        phase = 'needs_reconsideration'
                        out = self._failure(s, binding, generation, phase, 'context_changed', audits)
                    else:
                        phase = 'outcome_unknown' if delivery_of(result)['state'] == 'outcome_unknown' else phase
                        out = self._failure(s, binding, generation, phase, (error or {}).get('kind') or phase, audits,
                                            failure=failure_data)
                    published = bool(out)
                    if out: service._mark_model_calls(s, attempts, out)
                break
            if phase == 'cancelled' and not published:
                with self._locked(s):
                    service._claim_settlement(call_id, token)
                    service._cancel_record(drafts, call_id, {'event_id': generation['source_event_id']}, packet)
                    for item in attempts: service._store_model_call(s, item, drafts)
                    out = self._failure(s, binding, generation, 'cancelled', 'not_started', drafts)
                    published = bool(out)
                    if out: service._mark_model_calls(s, attempts, out)
        except Exception as exc:
            if getattr(exc, 'code', None) in ('SAVE_PENDING', 'MODEL_ATTEMPT_SAVE_PENDING', 'MODEL_AUDIT_PENDING'):
                phase, error = 'local_pending', {'kind': 'save_pending', 'detail': str(exc)}
            elif published:
                # Authority already committed. A receipt/logging tail cannot
                # replay model audits or the actor's already published choice.
                phase, error = 'ok', None
            else:
                phase = 'cancelled' if getattr(exc, 'code', None) == 'MODEL_CALL_CANCELLED' else 'failed'
                error = {'kind': getattr(exc, 'code', type(exc).__name__), 'detail': str(exc)}
                host.log.exception('companion choice failed call=%s', call_id)
                with self._locked(s):
                    for item in attempts: service._store_model_call(s, item, drafts)
                    if phase == 'cancelled': service._cancel_record(drafts, call_id, {'event_id': generation['source_event_id']}, packet)
                    if self._live(s, binding):
                        out = self._failure(s, binding, generation, phase, error['kind'], deepcopy(drafts))
                        service._mark_model_calls(s, attempts, out)
        finally:
            host._push_frame({'frame': 'call.status', 'call_id': call_id, 'status': 'done' if phase == 'ok' else 'cancelled' if phase == 'cancelled' else 'failed',
                              'elapsed_ms': int((time.monotonic()-started)*1000), 'error': error})
            service._finish(call_id, phase, error, out)

    def next_command(self, s, current, actor):
        """A bounded selected plan step; never choose a replacement target."""
        row = self._combat_row(s)
        if not row or not row.get('current'): return None
        g = row['generations'][row['current']]
        if g['phase'] != 'ready' or row['actor_id'] != actor: return None
        record, pack, actual, name, bridge = self._runtime(s)
        need(digest(current) == digest(record['state']) and actual == actor, 'COMPANION_CONTEXT', '选择必须使用当前实际战况。')
        plan = g['plan']
        source = next((e for e in s.effective_view() if e.get('event_id') == g.get('result_event_id')), None)
        if (source is None or (source.get('payload') or {}).get('plan_sha256') != digest(plan) or not self._prefix_valid(s, g) or not self._sources_valid(s, g)
                or plan['valid_through_round'] != current['combat']['round']):
            self._stop(s, g, 'source_or_round_changed'); return None
        public = self.host._runtime_view(s, actor)
        # Acceptance is conditional, not a freeze of everybody's HP/position.
        # Ada's ordinary action can change the battle before A's turn. The
        # selected step is rechecked against real current knowledge/resources.
        profile_text = self._own_profile(s, actor)
        if (self._own_constraints(s, actor) != g['guard']['self_intents']
                or hashlib.sha256(profile_text.encode('utf8')).hexdigest() != g['guard']['profile_sha256']
                or digest(self._commitments(s, g)) != g['guard']['commitments_sha256']):
            self._stop(s, g, 'own_material_changed'); return None
        if g['cursor'] >= len(plan['steps']):
            self._stop(s, g, 'plan_complete', phase='complete'); return None
        chosen = deepcopy(plan['steps'][g['cursor']])
        visible = {p['entity_id'] for p in public['participants']}
        if any(chosen[k] not in visible for k in ('target_id', 'anchor_id') if k in chosen):
            self._stop(s, g, 'target_no_longer_known'); return None
        if chosen['action'] == 'investigate_illusion' and chosen['illusion_id'] not in {
                row['effect_id'] for row in public.get('spatial', {}).get('regions', [])
                if row.get('shape') == 'image_proxy' and row.get('investigable')}:
            self._stop(s, g, 'target_no_longer_known'); return None
        if chosen['action'] in ('attack', 'cast') and chosen.get('target_id') in plan['protected_target_ids']:
            self._stop(s, g, 'nonlethal_producer_required', phase='awaiting_capability'); return None
        if chosen['action'] == 'cast' and chosen.get('slot_level', 1) > 0 and not plan['resource_policy']['allow_spell_slots']:
            self._stop(s, g, 'spell_resource_not_authorized', phase='awaiting_capability'); return None
        preview = self._preview_step(s, chosen, g['generation_id'], g['cursor'])
        if preview['status'] == 'deferred': return None
        if preview['status'] == 'illegal':
            self._stop(s, g, 'step_no_longer_legal', detail=self._step_detail(s, g, preview)); return None
        self._issued[id(s)] = {'generation_id': g['generation_id'], 'step': g['cursor'], 'command': chosen,
                                'before_revision': current['revision']}
        return chosen

    def material_current(self, s, generation, material):
        """Original input stays immutable; applicability is deliberately narrow.

        Ordinary player moves/HP changes do not discard a paid choice. Scope,
        generation, own adopted intent/profile, round and known chosen objects
        still bind it. Actual costs/turn/condition gates run only on execution.
        """
        if generation.get('response_window'):
            now = self.packet(s, generation, generation['call_id'])
            offered = now.get('response_window')
            if (offered is None or digest(offered) != generation['response_window']['offered_sha256']
                    or offered['root_action_id'] != generation['response_window']['root_action_id']
                    or not self._response_context_current(s, generation, offered)): return False
            return generation.get('response_context_version') != 2 or self._response_guard_current(s, generation, offered, now['battle'], material['guard'])
        if not self._sources_valid(s, generation): return False
        now = self.packet(s, generation, generation['call_id'])
        guard = self.guard(now)
        if any(guard[k] != material['guard'][k] for k in ('round', 'self_intents', 'profile_sha256', 'request_sources', 'commitments_sha256')): return False
        known = {p['entity_id'] for p in now['battle']['participants']}
        return all(step[k] in known for step in material['plan']['steps'] for k in ('target_id', 'anchor_id') if k in step)

    def _stop(self, s, g, reason, *, phase='needs_reconsideration', detail=None):
        table = self._table(s); row = table['combats'][(s.state.get('combat_runtime') or {})['combat_id']]
        current = row['generations'][g['generation_id']]; current.update(phase=phase, reason_code=reason)
        if detail is not None: current['stop_detail'] = deepcopy(detail)
        self._save(s, table, [ev.draft('companion.intent_stopped', {'schema': SCHEMA, 'generation_id': g['generation_id'],
            'phase': phase, 'reason': reason,
            **({'stop_detail': deepcopy(detail)} if detail is not None else {})}, source='engine')],
            g['request_id'] + ':stop:' + str(s.revision))

    def attach_proposal(self, s, work, proposal, commit_id, event_id):
        """The same mechanical Host commit advances only an actually finished root."""
        table = self._table(s); cid = (s.state.get('combat_runtime') or {}).get('combat_id')
        row = table['combats'].get(cid)
        receipt = proposal.get('receipt')
        if row is None or receipt is None or receipt['intent']['actor_id'] != row['actor_id']: return
        issued = self._issued.pop(id(s), None)
        pending = next(((g, g['pending_root']) for g in row['generations'].values()
            if g.get('pending_root') and g['pending_root']['action_id'] == receipt['action_id']), None)
        if pending: g, selected = pending
        elif issued is not None:
            g = row['generations'].get(issued['generation_id'])
            if g is None: return
            record = proposal['state']['command_records'].get(receipt['intent']['request_id'])
            need(record is not None and record['command'] == issued['command'], 'COMPANION_STEP_BINDING', '执行回执必须来自刚才的原意图步骤。')
            selected = {'action_id': receipt['action_id'], 'step': issued['step'], 'request_id': receipt['intent']['request_id']}
        else: return
        if receipt['status'] == 'pending':
            g['pending_root'] = selected
        elif receipt['status'] == 'completed':
            need(g['cursor'] == selected['step'], 'COMPANION_STEP_BINDING', '原步骤前缀已变化，不能重复推进。')
            g['prefix'].append({**selected, 'commit_id': commit_id, 'event_id': event_id, 'event_range': deepcopy(receipt['event_range']),
                                'status': 'completed'})
            g['cursor'] += 1; g['pending_root'] = None
            if g['cursor'] == len(g['plan']['steps']): g['phase'] = 'complete'
        elif receipt['status'] not in ('pending', 'completed'):
            g.update(phase='needs_reconsideration', reason_code='original_step_stopped')
        work['runtime_intents'] = table

    def recover(self, s):
        """Local fixed material only; no raw reparse, adapter, or step execution."""
        service = self.host.narrator
        if service is None: return
        row = self._combat_row(s)
        if not row or not row.get('current'): return
        g = row['generations'][row['current']]
        jobs = [(g, 'companion:' + g['generation_id'])] if g['phase'] in ('generating', 'local_pending') else []
        for slot in (g.get('response_choices') or {}).values():
            if slot['phase'] in ('generating', 'local_pending'):
                jobs.append((deepcopy(g) | slot | {'response_window': slot['window']}, slot['operation_key']))
        for job, operation in jobs:
            cur = service.current or {}
            if cur.get('request_id') == job['request_id']: continue
            for journal in self.host.model_attempt_entries(s, owner='narrator', operation_key=operation):
                for attempt in reversed(journal['attempts']):
                    material = (attempt.get('result') or {}).get('companion_material')
                    if not material: continue
                    original = {k: v for k, v in material.items() if k != 'sha256'}
                    need(digest(original) == material.get('sha256'), 'COMPANION_MATERIAL', '原选择固定材料校验不一致，保留原件。')
                    if self._live(s, material['binding']) and self.material_current(s, job, material):
                        self._publish(s, material['binding'], job, material)
                    break
