"""Read-only public projection of actual actor requests in the durable journal."""
from copy import deepcopy

from .prompt_config import PromptConfigError


def _rows(host, session, scope, owner='narrator'):
    try:
        return session.model_attempts.entries({'game_id': scope['game_id'], 'branch_id': scope['branch_id']}, owner=owner)
    except Exception as exc:
        from .model_attempts import ModelAttemptError
        if isinstance(exc, ModelAttemptError):
            host._model_attempt_error(exc)
        raise


def _event(session, scope, attempt_id):
    if attempt_id.startswith('legacy-event:'):
        event_id = attempt_id.removeprefix('legacy-event:')
        return next((x for x in session.log.events if x.get('branch_id') == scope['branch_id']
                     and x.get('type') == 'model.call_recorded' and x.get('event_id') == event_id), None)
    return next((x for x in session.log.events if x.get('branch_id') == scope['branch_id']
                 and x.get('type') == 'model.call_recorded'
                 and (x.get('payload') or {}).get('model_attempt_id') == attempt_id), None)


def request_index(host, session, scope):
    result = []
    for row in _rows(host, session, scope):
        for attempt in row.get('attempts', []):
            identity = attempt.get('input_identity') or {}
            request = identity.get('model_request') or {}
            event = _event(session, scope, attempt['attempt_id']) or {}
            audit = event.get('payload') or attempt.get('audit_base') or {}
            result.append({'attempt_id': attempt['attempt_id'], 'purpose': request.get('purpose') or audit.get('purpose') or 'beat',
                           'call_id': audit.get('call_id'), 'event_id': event.get('event_id'), 'seq': event.get('seq'),
                           'beat_id': event.get('beat_id'), 'created_at': attempt.get('claimed_at') or event.get('ts'),
                           'available': isinstance(request.get('system'), str) and isinstance(request.get('user'), str),
                           'phase': attempt.get('phase')})
    known = {x['attempt_id'] for x in result}
    for event in session.log.events:
        if event.get('branch_id') != scope['branch_id'] or event.get('type') != 'model.call_recorded':
            continue
        audit = event.get('payload') or {}
        if audit.get('purpose') != 'beat':
            continue
        identity = audit.get('model_attempt_id') or 'legacy-event:' + event['event_id']
        if identity not in known:
            result.append({'attempt_id': identity, 'purpose': 'beat', 'call_id': event.get('call_id') or audit.get('call_id'),
                           'event_id': event['event_id'], 'seq': event.get('seq'), 'beat_id': event.get('beat_id'),
                           'created_at': event.get('ts'), 'available': False, 'phase': 'legacy_unrecorded'})
    result.sort(key=lambda x: (int(x.get('seq') or 0), x.get('created_at') or ''))
    return result


def read_request(host, session, scope, attempt_id, *, owner='narrator'):
    for row in _rows(host, session, scope, owner):
        for attempt in row.get('attempts', []):
            if attempt.get('attempt_id') != attempt_id:
                continue
            identity = attempt.get('input_identity') or {}
            request = identity.get('model_request') or {}
            event = _event(session, scope, attempt_id) or {}
            audit = event.get('payload') or attempt.get('audit_base') or {}
            snapshot = identity.get('prompt_snapshot') or {}
            packet = snapshot.get('input_packet') or audit.get('input_packet') or {}
            applied = packet.get('applied_prompt_config') or {}
            available = isinstance(request.get('system'), str) and isinstance(request.get('user'), str)
            messages = deepcopy(snapshot.get('messages')) if available else None
            if available and not isinstance(messages, list):
                messages = [{'role': 'system', 'content': request['system']}, {'role': 'user', 'content': request['user']}]
            occurrences = deepcopy(snapshot.get('occurrences') or [])
            out = {'ok': True, 'schema': 'prompt-request-snapshot/1', 'scope': deepcopy(scope),
                   'attempt_id': attempt_id, 'available': available, 'exact': available,
                   'messages': messages or [], 'system': request.get('system') if available else None,
                   'user': request.get('user') if available else None,
                   'message_format': 'model_request_system_user',
                   'request_identity': {key: deepcopy(request.get(key)) for key in ('provider', 'model', 'purpose', 'attempt')},
                   'applied_binding': deepcopy(applied.get('binding')),
                   'guidance': deepcopy(packet.get('director_guidance')),
                   'packages': deepcopy(snapshot.get('packages') or []),
                   'sources': deepcopy(snapshot.get('sources') or []),
                   'occurrences': occurrences, 'coordinate_unit': 'unicode_codepoint',
                   'sections': deepcopy(snapshot.get('sections') or []),
                   'input_packet': deepcopy(packet),
                   'prompt_blocks': deepcopy(audit.get('prompt_blocks') or attempt.get('audit_base', {}).get('prompt_blocks') or {}),
                   'usage': deepcopy(audit.get('usage')),
                   'retrieval': deepcopy(audit.get('retrieval')),
                   'capabilities': {'actual_messages': available, 'source_locations': bool(occurrences),
                                    'replay': available},
                   'event_id': event.get('event_id'), 'call_id': audit.get('call_id'),
                   'delivery': deepcopy(audit.get('delivery')),
                   'replay_identity_rebound': bool(packet.get('replay_identity_rebound'))}
            side_svc = getattr(host, 'sidequest', None)
            return side_svc.redact_trace_payload(session, out, branch_id=(scope or {}).get('branch_id')) if side_svc is not None else out
    # Older event-only records remain readable, but do not gain a fabricated
    # full request or position map from today's templates.
    event = _event(session, scope, attempt_id)
    if event is not None:
        out = {'ok': True, 'schema': 'prompt-request-snapshot/1', 'scope': deepcopy(scope),
               'attempt_id': attempt_id, 'available': False, 'exact': False, 'messages': [],
               'system': None, 'user': None, 'applied_binding': None, 'guidance': None,
               'packages': [], 'sources': [], 'occurrences': [], 'coordinate_unit': 'unicode_codepoint',
               'capabilities': {'actual_messages': False, 'source_locations': False, 'replay': False},
               'event_id': event['event_id'],
               'input_packet': deepcopy((event.get('payload') or {}).get('input_packet')),
               'prompt_blocks': deepcopy((event.get('payload') or {}).get('prompt_blocks') or {}),
               'usage': deepcopy((event.get('payload') or {}).get('usage')),
               'retrieval': deepcopy((event.get('payload') or {}).get('retrieval')),
               'sections': [], 'detail': '旧记录未保存完整实际请求。'}
        side_svc = getattr(host, 'sidequest', None)
        return side_svc.redact_trace_payload(session, out, branch_id=(scope or {}).get('branch_id')) if side_svc is not None else out
    raise PromptConfigError('REQUEST_SNAPSHOT_NOT_FOUND', '没有这个范围内的实际请求记录。')


def freeze_request(request, packet, audit_base):
    """Only fields actually assembled for this attempt, before it is sent."""
    blocks = audit_base.get('prompt_blocks') or {}
    expression = blocks.get('expression') or {}
    source_ids = {x.get('source_id') for x in expression.get('sources') or []}
    actual_sources = [deepcopy(x) for x in (packet.get('applied_prompt_config') or {}).get('sources') or []
                      if x.get('source_id') in source_ids]
    return {'messages': [{'role': 'system', 'content': request.system}, {'role': 'user', 'content': request.user}],
            'input_packet': deepcopy(packet), 'occurrences': deepcopy(blocks.get('source_occurrences') or []),
            'sections': _freeze_sections(blocks.get('sections') or [], request),
            'coordinate_unit': 'unicode_codepoint', 'packages': deepcopy(expression.get('selected') or []),
            'sources': actual_sources or deepcopy(expression.get('sources') or [])}


def _freeze_sections(sections, request):
    """Keep assembly coordinates beside the request; metadata never enters its text."""
    out = deepcopy(sections)
    messages = [request.system, request.user]
    for section in out:
        if section.get('kind') == 'input_packet':
            # An exact historical retry can rebind the saved input identity.
            section['end'] = len(request.user)
            section['character_count'] = len(request.user)
    for index, content in enumerate(messages):
        end = max((int(x.get('end') or 0) for x in out if x.get('message_index') == index), default=0)
        if out and end < len(content):
            out.append({'name': '本次请求补充', 'purpose': '原装配段之后实际发送的补充文字',
                        'message_index': index, 'start': end, 'end': len(content),
                        'character_count': len(content) - end, 'source_status': 'not_recorded'})
    return out


def section_metadata(name, purpose, *, origin=None, source_status=None, **extra):
    result = {'name': name, 'purpose': purpose,
              'source_status': source_status or ('recorded' if origin is not None else 'not_recorded')}
    if origin is not None:
        result['origin'] = deepcopy(origin)
    return result | deepcopy(extra)


def expression_metadata(packet, expression, parts):
    """Describe only source identities already supplied by this actual assembly."""
    sections = (expression or {}).get('sections') or []
    sources = {(x.get('source_id'), x.get('revision')): x
               for x in (packet.get('applied_prompt_config') or {}).get('sources') or []}
    result = []
    for index, _ in enumerate(parts):
        section = sections[index] if index < len(sections) else {}
        source = sources.get((section.get('source_id'), section.get('revision'))) or {}
        title = source.get('name') or section.get('title') or f'表达材料 {index + 1}'
        metadata = section_metadata(title, '本次实际装配的文学表达材料',
            origin=source.get('provenance') or section.get('provenance'),
            source_status='recorded' if section.get('source_id') else 'not_recorded')
        for key in ('source_id', 'revision', 'package_id', 'occurrence_id'):
            if key in section:
                metadata[key] = deepcopy(section[key])
        if source:
            metadata['source_description'] = {key: deepcopy(source[key]) for key in
                ('name', 'origin', 'derived_from', 'original_revision', 'provenance') if key in source}
        result.append(metadata)
    return result


def assembly_sections(parts, separators, metadata, user):
    result, cursor = [], 0
    for index, part in enumerate(parts):
        cursor += len(separators[index])
        section = deepcopy(metadata[index])
        section.update(message_index=0, start=cursor, end=cursor + len(part), character_count=len(part))
        result.append(section)
        cursor += len(part)
    result.append(section_metadata('本次输入与相关材料', '本次实际发送的输入包、场景事实、记忆和导演材料',
        origin={'kind': 'assembled_input_packet'}, kind='input_packet', message_index=1,
        start=0, end=len(user), character_count=len(user)))
    return result
