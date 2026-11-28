"""Memory owners of the shared, game-local upstream journal.

Operation keys describe stable work. Rendered requests and model configuration
are frozen separately, so audit sequence growth cannot turn an unknown upstream
result into permission for another automatic call.
"""
from copy import deepcopy
from dataclasses import asdict, is_dataclass
import hashlib
import json
import re

from .model_layer import delivery_of

EXTRACT = 'memory.extract'
HISTORY = 'memory.history'
QUERY = 'memory.embedding.query'
INDEX = 'memory.embedding.index'


def sync_counters(host, s):
    """Only named producer fields in this game's registered branch journals."""
    from .model_attempts import ModelAttemptError, ModelAttempts
    from .host import HostError
    with host.lock:
        if host.session is not s:
            return
        counters = s.meta.setdefault('counters', {})
        try:
            for branch in s.meta.get('branches') or {s.branch_id: {}}:
                for row in s.model_attempts.entries({'game_id': s.game_id, 'branch_id': branch}):
                    if row['binding']['owner'] not in (EXTRACT, HISTORY, QUERY, INDEX):
                        continue
                    for item in row['attempts']:
                        ids = [(item.get('audit_base') or {}).get('call_id')]
                        ids += [audit.get('call_id') for audit in item.get('audits') or []]
                        material = (item.get('result') or {}).get('producer_material') or {}
                        if material.get('schema') == 'memory-page-material/1':
                            body = deepcopy(material)
                            material_sha = body.pop('sha256', None)
                            if (material.get('type') != 'memory_page' or material.get('version') != 1
                                    or digest(body) != material_sha
                                    or material.get('claim') != ModelAttempts._claim(row['binding'], item)):
                                raise HostError('MEMORY_MATERIAL_INVALID', 409, '原记忆页材料身份待核对，本次没有重新调用模型。')
                            ids.append(((material.get('page_draft') or {}).get('payload') or {}).get('page_id'))
                        for value in ids:
                            match = re.fullmatch(r'(mc|ec|mp)-(\d{1,16})', value) if isinstance(value, str) else None
                            if match:
                                prefix, number = match.groups()
                                counters[prefix] = max(int(counters.get(prefix) or 0), int(number))
        except ModelAttemptError as exc:
            raise HostError(exc.code, exc.status, exc.detail, **exc.extra) from exc


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf-8')).hexdigest()


def explicit(trig):
    return bool(trig.get('request_id') and
                (trig.get('kind') in ('manual', 'pass', 'reindex', 'history') or trig.get('manual')))


def extraction_key(trig, source_ids, *, scene_id=None, repair_key=None):
    if explicit(trig):
        return 'request:' + trig['request_id']
    return 'sources:' + digest({'source_event_ids': sorted(set(source_ids)),
        'scene_id': scene_id, 'repair_key': repair_key,
        'scene_left': trig.get('event_id') if trig.get('kind') == 'scene_left' else None})


def index_key(trig, entries, *, version=None):
    if explicit(trig):
        return 'request:' + trig['request_id']
    return 'sources:' + digest({'version': version, 'entries': [
        {'id': row['id'], 'source_event_ids': sorted(set(row.get('source_event_ids') or []))}
        for row in sorted(entries, key=lambda row: row['id'])]})


def model_identity(adapter, info=None):
    desc = adapter.describe() if callable(getattr(adapter, 'describe', None)) else {}
    return {'provider': getattr(adapter, 'provider', None), 'model': getattr(adapter, 'model', None),
            'kind': getattr(adapter, 'kind', None), 'description': deepcopy(desc), 'index': deepcopy(info or {})}


def unknown_rows(host, s, owner):
    rows = host.model_attempt_entries(s, owner=owner)
    return [row for row in rows if row['attempts'][-1]['phase'] == 'claimed'
            or delivery_of(row['attempts'][-1].get('result') or {'status': 'failed'})['state'] == 'outcome_unknown']


def require_automatic_clear(host, s, owner, source_ids=None, *, causation=None, entire_lane=False, acknowledged=()):
    """Read-only source gate, including an older index version/configuration."""
    from .host import HostError
    from .model_attempts import ModelAttempts
    wanted = set(source_ids or [])
    materialized = {e.get('payload', {}).get('model_call_id') for e in s.view()
                    if e.get('type') == 'memory.page_written'} if owner == EXTRACT else set()
    for row in host.model_attempt_entries(s, owner=owner):
        item = row['attempts'][-1]
        if ModelAttempts._claim(row['binding'], item)['operation_id'] in acknowledged:
            continue
        state = delivery_of(item.get('result') or {'status': 'failed'})['state']
        unknown = item['phase'] == 'claimed' or state == 'outcome_unknown'
        local_pending = owner == EXTRACT and state == 'completed' and (
            item.get('audit_base') or {}).get('call_id') not in materialized
        if not unknown and not local_pending:
            continue
        identity = item['input_identity']
        old_sources = set(identity.get('source_event_ids') or [])
        same_cause = causation is not None and identity.get('causation') == causation
        source_match = causation is None and (not old_sources or not wanted or old_sources & wanted)
        if entire_lane or same_cause or source_match:
            states = host.model_attempt_status(s, owner=owner, operation_key=row['binding']['operation_key'])
            raise HostError('MODEL_OUTCOME_UNKNOWN' if unknown else 'MODEL_RESULT_PENDING', 409,
                            '原记忆调用的结果仍未知；请查询原结果，或明确另开一次操作。' if unknown else
                            '原调用已返回，记忆页仍待本地核对；请查询原结果，或明确另开一次操作。',
                            query_original=True, model_attempts=states, retry_automatically=False)


def reserve(host, s, owner, operation_key, identity, *, automatic=False,
            source_ids=None, causation=None, entire_lane=False, previous=None, retry_reason=None, audit_base=None,
            acknowledged=()):
    with host.lock:
        if previous is None and automatic:
            require_automatic_clear(host, s, owner, source_ids, causation=causation,
                                    entire_lane=entire_lane, acknowledged=acknowledged)
        return host.model_attempt_reserve(s, owner=owner, operation_key=operation_key,
            input_identity=identity, audit_base=audit_base, previous_claim=previous, retry_reason=retry_reason)


def store(host, s, claim, result, audits, *, material=None):
    if material is not None:
        result = asdict(result) if is_dataclass(result) else deepcopy(result)
        result['producer_material'] = deepcopy(material)
    return host.model_attempt_store_result(s, claim, result, audits)['audits']


def mark(host, s, claims, events):
    return [host.model_attempt_mark_committed(s, claim, events) for claim in claims]


def failure(exc):
    return {'kind': 'model_outcome_unknown' if getattr(exc, 'code', '') in
                ('MODEL_OUTCOME_UNKNOWN', 'MODEL_REQUEST_RECORDED') else 'model_local_save',
            'code': getattr(exc, 'code', type(exc).__name__),
            'detail': getattr(exc, 'detail', '原记忆调用记录待核对；不会自动重新调用模型。'),
            'retry_automatically': False, **deepcopy(getattr(exc, 'extra', {}) or {})}
