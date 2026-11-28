"""Read the saved evidence for one published beat without rebuilding or running it."""
from copy import deepcopy
import json
import re

from .prompt_config import PromptConfigError
from .prompt_snapshots import read_request


def _object(value):
    return value if isinstance(value, dict) else {}


def _seq(event):
    return int(event.get('seq') or 0)


def _call_id(event):
    return event.get('call_id') or _object(event.get('payload')).get('call_id')


def _error(code, detail, status=404):
    from .host import HostError
    return HostError(code, status, detail)


def _saved_request(host, session, branch_id, attempt_id, *, owner='narrator'):
    if not attempt_id:
        return None
    scope = {'kind': 'current_branch', 'game_id': session.game_id, 'branch_id': branch_id}
    try:
        return read_request(host, session, scope, attempt_id, owner=owner)
    except PromptConfigError as exc:
        if exc.code != 'REQUEST_SNAPSHOT_NOT_FOUND':
            raise
        return None


def _audit_identity(event):
    payload = _object(event.get('payload'))
    return {'event_id': event.get('event_id'), 'seq': event.get('seq'),
            'source_branch_id': event.get('branch_id'), 'call_id': _call_id(event),
            'model_attempt_id': payload.get('model_attempt_id'), 'attempt': payload.get('attempt'),
            'purpose': payload.get('purpose'), 'provider': payload.get('provider'), 'model': payload.get('model'),
            'status': payload.get('status'), 'parsed_ok': payload.get('parsed_ok')}


def _beat_audit(beat, view):
    payload = _object(beat.get('payload'))
    explicit = payload.get('model_attempt_id') or _object(payload.get('materials')).get('model_attempt_id')
    candidates = [event for event in view if event.get('type') == 'model.call_recorded'
                  and event.get('branch_id') == beat.get('branch_id')
                  and _seq(event) <= _seq(beat) and _call_id(event) == _call_id(beat)
                  and _object(event.get('payload')).get('purpose') in (None, 'beat')
                  and (not event.get('causation_id') or not beat.get('causation_id')
                       or event.get('causation_id') == beat.get('causation_id'))]
    if explicit:
        matches = [event for event in candidates if _object(event.get('payload')).get('model_attempt_id') == explicit]
    else:
        matches = [event for event in candidates if _object(event.get('payload')).get('status') == 'ok'
                   and _object(event.get('payload')).get('parsed_ok') is not False]
    if len(matches) == 1:
        return matches[0], explicit or _object(matches[0].get('payload')).get('model_attempt_id'), candidates, []
    if len(matches) > 1:
        return None, explicit, candidates, ['同一正文有多个可匹配的成功调用；原记录未唯一标明本拍采用哪次尝试。']
    return None, explicit, candidates, ['原记录未找到能唯一对应本拍的成功调用。']


def _section(raw, messages, sources):
    index, start, end = raw.get('message_index'), raw.get('start'), raw.get('end')
    if (not all(isinstance(value, int) and not isinstance(value, bool) for value in (index, start, end))
            or not 0 <= index < len(messages)):
        return None
    content = messages[index].get('content')
    if not isinstance(content, str) or not 0 <= start <= end <= len(content):
        return None
    source = next((row for row in sources if row.get('source_id') == raw.get('source_id')
                   and row.get('revision') == raw.get('revision')), {})
    result = deepcopy(raw)
    result.update(name=raw.get('name') or source.get('name') or raw.get('title') or '已保存的来源片段',
                  purpose=raw.get('purpose') or '本次实际发送且已记录位置的来源原文',
                  character_count=end - start, text=content[start:end],
                  source_status=raw.get('source_status') or ('recorded' if raw.get('source_id') else 'not_recorded'))
    if source:
        result.setdefault('source_description', {key: deepcopy(source[key]) for key in
            ('name', 'origin', 'derived_from', 'original_revision', 'provenance') if key in source})
    return result


def _prompt(saved, audit, missing=()):
    saved, audit = _object(saved), _object(audit)
    available = saved.get('available') is True
    messages = deepcopy(saved.get('messages') or []) if available else []
    packet = saved.get('input_packet')
    if not isinstance(packet, dict):
        packet = audit.get('input_packet') if isinstance(audit.get('input_packet'), dict) else None
    blocks = deepcopy(saved.get('prompt_blocks') or audit.get('prompt_blocks') or {})
    expression = _object(blocks.get('expression'))
    sources = deepcopy(saved.get('sources') or expression.get('sources') or [])
    occurrences = deepcopy(saved.get('occurrences') or blocks.get('source_occurrences') or [])
    sections, absent = [], list(missing)
    recorded_sections = saved.get('sections') or blocks.get('sections') or []
    for raw in recorded_sections or occurrences:
        section = _section(raw, messages, sources)
        if section is not None:
            sections.append(section)
        else:
            absent.append('一段已存来源坐标无法对应实际消息；保留完整原文供查看。')
    if available and not recorded_sections:
        absent.append('这次旧请求未记录完整逐段来源；只展示已存来源位置和完整实际消息。')
        for index, message in enumerate(messages):
            content = message.get('content') or ''
            sections.append({'name': '完整系统规则（未细分）' if message.get('role') == 'system' else '完整本次输入（未细分）',
                'purpose': '原样保存的完整实际消息；其余细分来源当时未记录',
                'message_index': index, 'start': 0, 'end': len(content), 'character_count': len(content),
                'text': content, 'source_status': 'not_recorded', 'kind': 'whole_message'})
    if not available:
        absent.append('旧记录未保存完整实际请求。')
    if packet is None:
        absent.append('当时未保存完整输入包。')
    counts = [{'message_index': index, 'role': message.get('role'), 'characters': len(message.get('content') or '')}
              for index, message in enumerate(messages)]
    return {'available': available, 'exact': available and saved.get('exact') is True,
            'messages': messages, 'sources': sources, 'occurrences': occurrences, 'sections': sections,
            'input_packet': deepcopy(packet), 'prompt_blocks': blocks,
            'usage': deepcopy(saved.get('usage') if saved.get('usage') is not None else audit.get('usage')),
            'character_count': {'total': sum(row['characters'] for row in counts) if available else None, 'messages': counts,
                                'unit': 'unicode_codepoint', 'basis': 'actual_messages' if available else 'unavailable'},
            'coordinate_unit': 'unicode_codepoint',
            'source_locations': available and bool(occurrences or any(row.get('source_status') == 'recorded' for row in sections)),
            'missing': list(dict.fromkeys(absent))}


def _memory(packet, audit):
    packet = _object(packet)
    raw = deepcopy(audit.get('retrieval')) if isinstance(audit.get('retrieval'), dict) else {}
    state = raw.get('query_state')
    recorded = isinstance(state, str) and state != 'not_recorded'
    missing = [] if recorded else ['当时未记录查询是否运行、缓存命中或降级；保留原有检索诊断。']
    if not packet:
        missing.append('当时未保存完整输入包，无法确定实际带入的记忆。')
    return {**{key: deepcopy(packet.get(key)) if key in packet else None for key in
               ('recent_beats', 'standing', 'retrieved', 'memory_by_character')},
            'retrieval': {'recorded': recorded, 'query_state': state if recorded else 'not_recorded',
                          'diagnostics': raw, 'missing': missing}}


def _historical_material(packet, materials, view, beat_seq, key, id_key, revision_key, event_type, value_key):
    if key in packet:
        return deepcopy(packet[key]), None
    identity, revision = materials.get(id_key), materials.get(revision_key)
    if identity:
        matches = []
        for event in view:
            value = _object(_object(event.get('payload')).get(value_key))
            if (event.get('type') == event_type and _seq(event) <= beat_seq
                    and value.get(id_key) == identity and value.get(revision_key) == revision):
                matches.append(value)
        if len(matches) == 1:
            return deepcopy(matches[0]), None
        return None, f'本拍只记录了 {identity} 的身份，未找到唯一对应的原版本内容。'
    return None, None if packet else f'当时未保存 {key} 的采用记录。'


def _public_reply(audit):
    """Only final published text, never an additional model explanation."""
    if not isinstance(audit.get('raw_output'), str):
        return None, False
    if audit.get('provider_status') not in (None, 'ok') or audit.get('status') not in ('ok', 'invalid_output'):
        return None, False
    if _object(audit.get('delivery')).get('state') not in (None, 'completed'):
        return None, False
    raw = audit['raw_output']
    body = raw.strip()
    if body.startswith('```'):
        body = re.sub(r'^```(?:json)?\s*|\s*```$', '', body, flags=re.IGNORECASE)
    try:
        parsed = json.loads(body)
    except (TypeError, ValueError):
        return {'text': raw, 'origin': 'model.final_text'}, False
    if isinstance(parsed, dict):
        if parsed.get('kind') == 'read_request':
            return None, False
        reply = _object(parsed.get('reply'))
        proposed = bool(parsed.get('notes_ops') or parsed.get('followup_conditions')
                        or parsed.get('guidance_action') in ('replace', 'withdraw'))
        return (deepcopy(reply) | {'origin': 'model.reply_text'} if isinstance(reply.get('text'), str) else None), proposed
    return ({'text': raw, 'origin': 'model.final_text'} if isinstance(parsed, str) else None), False


def _director_call(host, session, event):
    audit = _object(event.get('payload'))
    attempt_id = audit.get('model_attempt_id') or 'legacy-event:' + event['event_id']
    saved = _saved_request(host, session, event['branch_id'], attempt_id, owner='director')
    return {**_audit_identity(event), 'generation': audit.get('generation') or 1,
            'request': _prompt(saved, audit), 'usage': deepcopy(audit.get('usage')),
            'delivery': deepcopy(audit.get('delivery'))}


def _director(host, session, beat, packet, view):
    packet, materials = _object(packet), _object(_object(beat.get('payload')).get('materials'))
    missing = []
    guidance, gap = _historical_material(packet,
        {'guidance_id': materials.get('director_guidance_id'), 'guidance_revision': materials.get('director_guidance_revision')},
        view, _seq(beat), 'director_guidance',
        'guidance_id', 'guidance_revision', 'director.guidance_changed', 'guidance')
    if gap:
        missing.append(gap)
    direction, gap = _historical_material(packet, materials, view, _seq(beat), 'direction',
        'direction_id', 'direction_revision', 'director.direction_changed', 'direction')
    if gap:
        missing.append(gap)
    reply = deepcopy(packet.get('director_reply')) if 'director_reply' in packet else None
    if 'director_reply' not in packet and materials.get('director_reply_task_id'):
        replies = [_object(event.get('payload')).get('reply') for event in view
                   if event.get('type') == 'director.task_recorded' and _seq(event) <= _seq(beat)
                   and _object(event.get('payload')).get('task_id') == materials['director_reply_task_id']
                   and isinstance(_object(event.get('payload')).get('reply'), dict)]
        if len(replies) == 1:
            reply = {'task_id': materials['director_reply_task_id'], 'reply': deepcopy(replies[0])}
        else:
            missing.append('本拍导演答复任务身份已保存，答复版本未能唯一对应。')
    elif 'director_reply' not in packet and not packet:
        missing.append('当时未保存导演答复的采用记录。')

    groups, current_generation = {}, {}
    for event in view:
        payload = _object(event.get('payload'))
        tid = payload.get('task_id')
        if not tid or not (event.get('type', '').startswith('director.') or event.get('type') == 'model.call_recorded'):
            continue
        branch = event.get('branch_id')
        generation = payload.get('generation') or current_generation.get((branch, tid), 1)
        if event.get('type') == 'director.task_opened':
            current_generation[(branch, tid)] = generation
        key = (branch, tid, generation)
        group = groups.setdefault(key, {'events': [], 'opened': {}, 'receipts': []})
        group['events'].append(event)
        if event.get('type') == 'director.task_opened':
            group['opened'] = payload
        elif event.get('type') == 'director.task_recorded':
            group['receipts'].append(event)

    used_keys = set()
    wanted = []
    guidance_records = [_object(_object(event.get('payload')).get('guidance')) for event in view
        if event.get('type') == 'director.guidance_changed' and _seq(event) <= _seq(beat)
        and _object(_object(event.get('payload')).get('guidance')).get('guidance_id') == _object(guidance).get('guidance_id')
        and _object(_object(event.get('payload')).get('guidance')).get('guidance_revision') == _object(guidance).get('guidance_revision')]
    full_guidance = guidance_records[0] if guidance and len(guidance_records) == 1 else _object(guidance)
    provenance = _object(full_guidance.get('provenance'))
    if guidance and not provenance.get('task_id'):
        missing.append('本拍实际指导原文已保存，原指导的来源任务未能唯一回查。')
    if provenance.get('task_id'):
        wanted.append((provenance['task_id'], provenance.get('generation'), provenance.get('model_attempt_id'), None))
    if _object(reply).get('task_id'):
        wanted.append((reply['task_id'], reply.get('generation'), None, _object(reply).get('reply')))
    for tid, generation, attempt_id, expected_reply in wanted:
        matches = []
        for key, group in groups.items():
            if key[1] != tid or generation is not None and key[2] != generation:
                continue
            receipts = [event for event in group['receipts'] if _seq(event) <= _seq(beat)]
            if attempt_id:
                receipts = [event for event in receipts if _object(event.get('payload')).get('model_attempt_id') == attempt_id]
            if isinstance(expected_reply, dict):
                receipts = [event for event in receipts if _object(event.get('payload')).get('reply') == expected_reply]
            if receipts:
                matches.append(key)
        if len(matches) == 1:
            used_keys.add(matches[0])
        else:
            missing.append(f'本拍采用的导演任务 {tid} 未能唯一对应到原任务版本。')

    selected = {}
    for key, group in groups.items():
        opened = group['opened']
        before = (opened.get('timing') == 'before_current' and beat.get('causation_id')
                  and opened.get('trigger_event_id') == beat.get('causation_id')
                  and any(event.get('type') == 'director.task_opened' and _seq(event) <= _seq(beat) for event in group['events']))
        after = _object(opened.get('user_target')).get('event_id') == beat.get('event_id')
        if key in used_keys or before or after:
            selected[key] = 'used_in_beat' if key in used_keys else 'after_beat_discussion' if after else 'before_beat_consultation'

    tasks, log = [], []
    for key, relation in selected.items():
        group = groups[key]
        opened = group['opened']
        used = key in used_keys
        task_events = [event for event in group['events'] if not used or _seq(event) <= _seq(beat)]
        receipts = [event for event in task_events if event.get('type') == 'director.task_recorded']
        receipt_event = receipts[-1] if receipts else {}
        receipt = _object(receipt_event.get('payload'))
        calls = [event for event in task_events if event.get('type') == 'model.call_recorded']
        final_call = next((event for event in calls if event.get('event_id') == receipt.get('model_call_event_id')), None)
        public_reply, proposed = _public_reply(_object((final_call or {}).get('payload')))
        changes = [event for event in task_events if event.get('type') in ('director.notes_changed', 'director.guidance_changed')
                   and receipt_event.get('request_id') and event.get('request_id') == receipt_event.get('request_id')]
        adoption = ('applied' if changes else 'not_applied'
                    if proposed or receipt.get('status') in ('invalid_output', 'stale') and public_reply else 'none')
        error = _object(receipt.get('error'))
        reason = error.get('detail') or error.get('code') or error.get('kind')
        if adoption == 'not_applied' and not reason:
            reason = '原记录未提供未采用原因。'
        request_ids = set(opened.get('request_ids') or [])
        requests = [deepcopy(_object(event.get('payload'))) | {'event_id': event.get('event_id'), 'seq': event.get('seq')}
                    for event in view if event.get('type') == 'director.request_saved'
                    and _object(event.get('payload')).get('request_id') in request_ids]
        reads = [{**{field: deepcopy(_object(event.get('payload')).get(field)) for field in
                    ('task_id', 'generation', 'round', 'model_attempt_id', 'model_call_event_id', 'request', 'coverage', 'new_material')},
                  'event_id': event.get('event_id'), 'seq': event.get('seq')}
                 for event in task_events if event.get('type') == 'director.read_result']
        task_missing = []
        if not receipt:
            task_missing.append('这次任务尚无已保存的最终回执。')
        if not opened.get('reasons') and not opened.get('questions') and not opened.get('user_text'):
            task_missing.append('原记录未提供问题或触发理由。')
        tasks.append({'task_id': key[1], 'generation': key[2], 'source_branch_id': key[0],
            'status': receipt.get('status') or opened.get('status') or 'not_recorded',
            'formal_status': receipt.get('status'),
            'relation': relation, 'used_in_beat': used,
            'question': opened.get('user_text') or '\n'.join(str(value) for value in opened.get('questions') or [] if value),
            'reasons': deepcopy(opened.get('reasons') or []), 'reply': deepcopy(receipt.get('reply') or public_reply),
            'reply_origin': 'director/2.reply' if receipt.get('reply') else _object(public_reply).get('origin'),
            'adoption': {'status': adoption, 'notes_applied': deepcopy(receipt.get('notes_applied') or []),
                         'guidance_action': receipt.get('guidance_action'), 'reason': reason},
            'guidance': deepcopy(receipt.get('guidance')), 'source_refs': deepcopy(receipt.get('material_refs') or []),
            'actor_continuation': receipt.get('actor_continuation') or opened.get('actor_continuation'),
            'requests': requests, 'read_results': reads,
            'calls': [_director_call(host, session, event) for event in calls], 'missing': task_missing})
        for event in task_events:
            item = _work_log(event, relation, used)
            if item:
                item['generation'] = key[2]
                log.append(item)
        for request in requests:
            log.append({'event_id': request['event_id'], 'seq': request['seq'],
                'ts': next((event.get('ts') for event in view if event.get('event_id') == request['event_id']), None),
                'type': 'director.request_saved', 'task_id': key[1], 'generation': key[2],
                'name': '判断请求已保存', 'status': request.get('status'), 'detail': request.get('question') or '',
                'relation': relation, 'used_in_beat': used})
    log = list({item['event_id']: item for item in log}.values())
    log.sort(key=_seq)
    tasks.sort(key=lambda row: min((_seq(event) for event in groups[(row['source_branch_id'], row['task_id'], row['generation'])]['events']), default=0))
    return {'actual_guidance': guidance, 'actual_reply': reply, 'actual_direction': direction,
            'tasks': tasks, 'work_log': log, 'missing': list(dict.fromkeys(missing))}


def _work_log(event, relation, used):
    names = {'director.task_opened': '导演任务已提出', 'model.call_recorded': '导演调用已记录',
             'director.read_result': '资料读取已记录', 'director.task_recorded': '导演答复与状态已记录',
             'director.notes_changed': '导演笔记已采用', 'director.guidance_changed': '导演指导更新已记录',
             'director.handoff_recorded': '已请求主导演判断'}
    if event.get('type') not in names:
        return None
    payload = _object(event.get('payload'))
    error = _object(payload.get('error'))
    detail = (payload.get('user_text') or _object(payload.get('reply')).get('text')
              or error.get('detail') or payload.get('reason') or '')
    if not detail and payload.get('questions'):
        detail = '\n'.join(str(value) for value in payload['questions'] if value)
    return {'event_id': event.get('event_id'), 'seq': event.get('seq'), 'ts': event.get('ts'),
            'type': event.get('type'), 'task_id': payload.get('task_id'), 'generation': payload.get('generation') or 1,
            'name': names[event['type']], 'status': payload.get('status') or payload.get('action'),
            'detail': detail, 'relation': relation, 'used_in_beat': used}


def view_beat_trace(host, session, scope, event_id):
    """Caller holds the Host lock and has checked the current scope."""
    view = session.effective_view(scope['branch_id'])
    beat = next((event for event in view if event.get('event_id') == event_id
                 and event.get('type') == 'narration.rendered'), None)
    if beat is None:
        raise _error('BEAT_TRACE_NOT_FOUND', '这个分支的有效正文里没有所选的一拍。')
    audit_event, attempt_id, candidates, missing = _beat_audit(beat, view)
    audit = _object((audit_event or {}).get('payload'))
    lookup_id = attempt_id or ('legacy-event:' + audit_event['event_id'] if audit_event else None)
    saved = _saved_request(host, session, beat['branch_id'], lookup_id)
    prompt = _prompt(saved, audit, missing)
    identity = {'event_id': beat['event_id'], 'beat_id': beat.get('beat_id'), 'seq': beat.get('seq'),
                'scene_id': beat.get('scene_id'), 'source_branch_id': beat.get('branch_id'),
                'call_id': _call_id(beat), 'model_attempt_id': attempt_id,
                'model_call_event_id': (audit_event or {}).get('event_id'),
                **{field: audit.get(field) or _object(_object(saved).get('request_identity')).get(field)
                   for field in ('purpose', 'provider', 'model', 'attempt')}}
    if not audit_event:
        identity['candidate_calls'] = [_audit_identity(event) for event in candidates]
    retrieval_audit = {**audit, 'retrieval': audit.get('retrieval') or _object(saved).get('retrieval')}
    out = {'ok': True, 'schema': 'beat-trace/1', 'scope': deepcopy(scope), 'beat': identity,
           'prompt': prompt, 'memory': _memory(prompt['input_packet'], retrieval_audit),
           'director': _director(host, session, beat, prompt['input_packet'], view)}
    side_svc = getattr(host, 'sidequest', None)
    return side_svc.redact_trace_payload(session, out, branch_id=(scope or {}).get('branch_id')) if side_svc is not None else out
