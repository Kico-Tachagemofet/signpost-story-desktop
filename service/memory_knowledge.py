"""Per-character knowledge derived from effective sources and explicit author declarations.

Shared packet slots contain the intersection. Character slots contain individually
projected facts, summaries and historical prose; missing evidence grants no access.
"""
import copy
import hashlib
import json

from . import config, events as ev, memory_ui
from .describe import describe
from .memory_facts import fact_ref

CONTRACT = 'memory-knowledge/1'
POLICY = 'observed-source/1'
DECLARED = 'memory.knowledge_declared'
REVISED = 'memory.fact_revised'
LEVELS = ('known', 'reported', 'suspected', 'unknown')


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def _error(code, detail, status=422):
    from .host import HostError
    raise HostError(code, status, detail)


def fact_identity(fact):
    return fact.get('_base_sha') or _digest({k: v for k, v in fact.items() if not k.startswith('_')})


def apply_revisions(s, pages):
    """Overlay authored corrections without changing stored pages or their source validity."""
    out = copy.deepcopy(pages)
    targets = {fact_ref(p['page_id'], n): f for p in out if p.get('active')
               for n, f in enumerate(p.get('facts') or [], 1)}
    for f in targets.values():
        f['_base_sha'] = fact_identity(f)
    for event in s.effective_view():
        if event.get('type') != REVISED:
            continue
        payload = event.get('payload') or {}
        fact = targets.get(payload.get('fact_ref'))
        if fact is None or payload.get('target_sha') != fact['_base_sha']:
            continue
        fact.update(copy.deepcopy(payload.get('changes') or {}))
        fact['_revision_event_id'] = event['event_id']
    return out


def _observers(event, view):
    """Use the source event's explicit audience, or its frozen narration call packet."""
    if event.get('type') in ('beat.failed', 'beat.cancelled'):
        return set()
    payload = event.get('payload') or {}
    for key in ('observers', 'known_by'):
        if isinstance(payload.get(key), list):
            return {x for x in payload[key] if isinstance(x, str)}
    if event.get('type') == 'player.action':
        return {str(payload.get('actor') or 'Ada')}
    call_id = event.get('call_id')
    record = next((e for e in reversed(view) if e.get('type') == 'model.call_recorded'
                   and e.get('call_id') == call_id and (e.get('payload') or {}).get('purpose') == 'beat'), None) if call_id else None
    if record is None:
        return set()
    packet = (record.get('payload') or {}).get('input_packet') or {}
    if isinstance(packet.get('observers'), list):
        return set(packet['observers'])
    state = packet.get('state_slice') or {}
    return {p['name'] for p in (state.get('party') or []) + (state.get('cast_present') or [])
            if isinstance(p, dict) and isinstance(p.get('name'), str)}


def _self_owned_intent(host, s, event, who, view):
    """An accepted intention is its explicit subject's past after valid expiry."""
    if event.get('type') != 'constraint.expired':
        return None
    payload = event.get('payload') or {}
    cid = payload.get('constraint_id')
    chain = host._constraint_index(s).get(cid) or {}
    activation, expiry = chain.get('activated'), chain.get('expired')
    by_id = {e.get('event_id'): e for e in view}
    if (activation is None or expiry is None or expiry.get('event_id') != event.get('event_id')
            or activation.get('event_id') not in by_id or expiry.get('event_id') not in by_id
            or int(activation.get('seq') or 0) >= int(expiry.get('seq') or 0)):
        return None
    adopted = activation.get('payload') or {}
    subject = adopted.get('subject')
    if adopted.get('kind') != 'attitude_intent' or not isinstance(subject, str):
        return None
    source = adopted.get('source')
    if not isinstance(source, dict) or source.get('type') != 'symbol.imported' or 'event_id' not in source:
        return None
    refs = [activation['event_id'], expiry['event_id']]
    source_id = source['event_id']
    symbol = None
    if source_id is not None:
        symbol = by_id.get(source_id)
        symbolic = (symbol or {}).get('payload') or {}
        if (symbol is None or symbol.get('type') != 'symbol.imported'
                or int(symbol.get('seq') or 0) >= int(activation.get('seq') or 0)
                or symbolic.get('into') != 'constraint' or symbolic.get('purpose') != 'attitude_intent'
                or symbolic.get('subject') != subject or symbolic.get('constraint_id') != cid):
            return None
        refs.insert(0, source_id)
    # The explicit legacy {type: symbol.imported, event_id: None} records an
    # already accepted activation. A missing or withdrawn explicit source does not.
    trigger_id = payload.get('trigger_event_id')
    if trigger_id is not None:
        trigger = by_id.get(trigger_id)
        if (trigger is None or trigger.get('type') != 'scene.left'
                or not int(activation.get('seq') or 0) < int(trigger.get('seq') or 0) < int(expiry.get('seq') or 0)):
            return None
        refs.insert(-1, trigger_id)
    content, record = adopted.get('content'), payload.get('record')
    if not isinstance(content, dict) or not isinstance(record, dict) or payload.get('derived_by') != 'host':
        return None
    identity = host.resolve_constraint_subject(s, activation, symbol=symbol)
    if (not isinstance(identity, dict) or identity.get('subject') != subject or identity.get('actor_name') != who
            or not isinstance(identity.get('binding'), dict)):
        return None
    expected = f"{subject}在这一场的态度：{content.get('attitude') or ''}"
    if content.get('wants'):
        expected += f"；想做的：{content['wants']}"
    if record.get('text') != expected:
        return None
    return {'level': 'known', 'basis': 'self_owned_intent', 'subject': subject, 'actor_name': who,
            'subject_binding': copy.deepcopy(identity['binding']), 'constraint_id': cid,
            'activated_event_id': activation['event_id'], 'expired_event_id': expiry['event_id'],
            'source_event_ids': refs}


def source_knowledge(host, s, event, who, *, view=None):
    """One source permission for exact projection and semantic candidate selection."""
    if event.get('type') in ('beat.failed', 'beat.cancelled'):
        return {'level': 'unknown', 'basis': 'runtime_metadata'}
    view = s.effective_view() if view is None else view
    if event.get('event_id') not in {e.get('event_id') for e in view}:
        return {'level': 'unknown', 'basis': 'source_inactive'}
    owned = _self_owned_intent(host, s, event, who, view)
    if owned is not None:
        return owned
    if who in _observers(event, view):
        return {'level': 'known', 'basis': 'observed_source', 'source_event_ids': [event['event_id']]}
    return {'level': 'unknown'}


def knowledge_for(s, page, n, who, *, view=None):
    view = s.effective_view() if view is None else view
    if page.get('active') is False:
        return {'level': 'unknown', 'basis': 'source_inactive'}
    fact = (page.get('facts') or [])[n - 1]
    explicit = (fact.get('knowledge') or {}).get(who)
    if isinstance(explicit, dict) and explicit.get('level') in LEVELS:
        result = copy.deepcopy(explicit)
    elif who in (fact.get('known_by') or []):
        if page.get('origin'):
            result = {'level': 'known', 'basis': 'imported_source', 'origin_refs': copy.deepcopy(fact.get('origin_refs') or [])}
        else:
            seqs = set(fact.get('source_seqs') or [])
            ids = set(page.get('source_event_ids') or [])
            sources = [e for e in view if e.get('seq') in seqs and e.get('event_id') in ids]
            observed = [e['event_id'] for e in sources if who in _observers(e, view)]
            if observed:
                result = {'level': 'known', 'basis': 'observed_source', 'source_event_ids': observed}
            elif ('knowledge_policy' not in page and ids and page.get('active', True)
                  and ids.issubset({e.get('event_id') for e in view})):
                # Previous extractors explicitly named these characters but did not
                # retain source-time audiences. Preserve the old page's report only.
                result = {'level': 'reported', 'basis': 'legacy_page_known_by',
                          'source_event_ids': sorted(ids), 'source_page_id': page['page_id']}
            else:
                result = {'level': 'unknown'}
    else:
        result = {'level': 'unknown'}
    target = fact_ref(page['page_id'], n)
    view_ids = {e.get('event_id') for e in view}
    for e in view:
        p = e.get('payload') or {}
        if (e.get('type') != DECLARED or p.get('fact_ref') != target or p.get('character') != who
                or p.get('target_sha') != fact_identity(fact)):
            continue
        if p.get('level') != 'unknown' and (not p.get('source_event_ids') or not set(p['source_event_ids']).issubset(view_ids)):
            continue
        result = {k: copy.deepcopy(p.get(k)) for k in ('level', 'basis', 'attributed_to', 'source_event_ids')}
        result['declaration_event_id'] = e['event_id']
    return result


def _item_ref(item):
    source = item.get('source') or {}
    page_id = item.get('page_id') or source.get('page_id')
    n = item.get('fact_n') or source.get('fact_n')
    if page_id and n:
        return page_id, int(n)
    return page_id, None


def _fact_item(item, page, n, who, s, view):
    fact = page['facts'][n - 1]
    knowledge = knowledge_for(s, page, n, who, view=view)
    if knowledge['level'] == 'unknown':
        return None
    out = copy.deepcopy(item)
    text = str(fact.get('text') or '')
    cond, status = str(fact.get('conditions') or ''), fact.get('status')
    out.update(text=text + (f'（条件：{cond}）' if cond else '') + (f'（状态：{status}）' if status and status != 'open' else ''),
               raw_text=text, conditions=cond, status=status, fact_n=n, fact_ref=fact_ref(page['page_id'], n),
               known_by=[who], knowledge=knowledge)
    out['source'] = {**copy.deepcopy(item.get('source') or {}), 'page_id': page['page_id'], 'fact_n': n}
    if page.get('origin'):
        out['origin'] = copy.deepcopy(page['origin'])
    return out


def _project_item(item, who, host, s, pages, view, source_facts):
    page_id, n = _item_ref(item)
    page = pages.get(page_id)
    if page is not None:
        if n is None:
            # Standing legacy items lack fact_n; match a unique exact fact only.
            raw = str(item.get('raw_text') or item.get('text') or '')
            matches = [i for i, f in enumerate(page.get('facts') or [], 1)
                       if str(f.get('text') or '') == raw]
            if len(matches) == 1:
                n = matches[0]
        if n is not None:
            if not 0 < n <= len(page.get('facts') or []):
                return None
            return _fact_item(item, page, n, who, s, view)
        # Summary prose can mix secrets. Reconstruct it from this character's facts.
        facts = [_fact_item({'source': {'page_id': page_id}}, page, i, who, s, view)
                 for i in range(1, len(page.get('facts') or []) + 1)]
        facts = [f for f in facts if f is not None]
        if not facts:
            return None
        return {**copy.deepcopy(item), 'text': '；'.join(f['text'] for f in facts),
                'known_by': [who], 'knowledge': {'level': 'mixed', 'facts': [
                    {'fact_ref': f['fact_ref'], **f['knowledge']} for f in facts]}, 'summary_reconstructed': True}
    source_id = (item.get('source') or {}).get('event_id')
    event = next((e for e in view if e.get('event_id') == source_id), None)
    knowledge = source_knowledge(host, s, event, who, view=view) if event is not None else {'level': 'unknown'}
    if knowledge['level'] == 'unknown':
        return None
    for page, n in source_facts.get(source_id, []):
        fact = page['facts'][n - 1]
        if fact.get('_revision_event_id') or knowledge_for(s, page, n, who, view=view)['level'] == 'unknown':
            return None
    out = {**copy.deepcopy(item), 'known_by': [who], 'knowledge': knowledge}
    if knowledge.get('basis') == 'self_owned_intent':
        record = event['payload']['record']
        # Bind the material to the frozen source, not an arbitrary supplied string.
        out.update(kind='past_constraint', text=record['text'], raw_text=record['text'],
                   constraint_id=knowledge['constraint_id'], subject=knowledge['subject'], actor_name=who,
                   subject_binding=copy.deepcopy(knowledge['subject_binding']), constraint_kind='attitude_intent',
                   reason=event['payload'].get('reason'), status='expired', temporal_status='past',
                   seq=event['seq'], source_id=f"ev:{event['event_id']}", dedupe_key=('ev', event['event_id']),
                   source_branch=event.get('branch_id'), source_event_ids=list(knowledge['source_event_ids']),
                   provenance='constraint.expired.record',
                   date={'at': copy.deepcopy(record.get('at')), 'ts': event.get('ts')},
                   source={**copy.deepcopy(item.get('source') or {}), 'event_id': event['event_id'],
                           'seq': event['seq'], 'scene_id': record.get('scene_id')})
    return out


def _merge_items(items):
    out, seen = [], set()
    for item in items:
        identity = _digest({k: v for k, v in item.items() if k not in ('known_by', 'knowledge')})
        if identity not in seen:
            seen.add(identity)
            out.append(item)
    return out


def candidate_audiences(host, s, packet, candidates):
    """Choose semantic top-K separately after each character's source permission check."""
    from . import memory as mem
    pages = {p['page_id']: p for p in mem.active_pages(s)}
    state = packet.get('state_slice') or {}
    names = list(dict.fromkeys(p['name'] for p in (state.get('party') or []) + (state.get('cast_present') or [])
                               if isinstance(p, dict) and p.get('name')))
    view = s.effective_view()
    out = {name: set() for name in names}
    for who in names:
        standing = list(packet.get('standing') or []) + list(
            ((packet.get('memory_by_character') or {}).get(who) or {}).get('standing') or [])
        standing_refs = {_item_ref(item) for item in standing}
        standing_pages = {page_id for page_id, _ in standing_refs if page_id}
        for item in candidates:
            page_id, n = _item_ref(item)
            page = pages.get(page_id)
            if page is not None:
                if n:
                    allowed = knowledge_for(s, page, n, who, view=view)['level'] != 'unknown'
                else:
                    # A semantic summary embedding may mix private topics. It is eligible
                    # only for someone who knows every contributing fact.
                    facts = page.get('facts') or []
                    allowed = bool(facts) and all(knowledge_for(s, page, i, who, view=view)['level'] != 'unknown'
                                                  for i in range(1, len(facts) + 1))
                if (page_id, n) in standing_refs or (n is None and page_id in standing_pages):
                    allowed = False
            else:
                source_id = (item.get('source') or {}).get('event_id')
                source = next((e for e in view if e.get('event_id') == source_id), None)
                allowed = source is not None and source_knowledge(host, s, source, who, view=view)['level'] != 'unknown'
            if allowed:
                out[who].add(item['id'])
    return out


def project_packet(host, s, packet, *, retrieved_budget=None, retrieved_mode='merge'):
    """Merge early projection, or replace retrieved with a finalized plan's material."""
    from . import memory as mem
    if retrieved_mode not in ('merge', 'replace'):
        raise ValueError('retrieved_mode must be merge or replace')
    finalized = retrieved_mode == 'replace' or packet.get('memory_retrieval_phase') == 'final'
    if finalized and retrieved_budget is None:
        from .memory_retrieval import _budget
        retrieved_budget = _budget
    with host.lock:
        all_pages = mem.pages(s)
        pages = {p['page_id']: p for p in all_pages if p.get('active')}
        view = s.effective_view()
        source_view = s.view()
        state = packet.get('state_slice') or {}
        people = list(dict.fromkeys(p['name'] for p in (state.get('party') or []) + (state.get('cast_present') or [])
                                   if isinstance(p, dict) and p.get('name')))
        existing = packet.get('memory_by_character') or {}
        pools = {key: _merge_items(list(packet.get(key) or []) + [item for block in existing.values() for item in block.get(key) or []])
                 for key in ('standing', 'retrieved', 'recent_beats')}
        if retrieved_mode == 'replace':
            # The plan has already selected, authorized and budgeted this round.
            # Old personal results are derived output, not an alternative input.
            pools['retrieved'] = list(packet.get('retrieved') or [])
        pools['standing'] = mem.standing(s, unbounded=True)
        pools['recent_beats'] = list({item.get('beat_id'): item for item in pools['recent_beats'] if item.get('beat_id')}.values())
        source_facts = {}
        for page in all_pages:
            for n, fact in enumerate(page.get('facts') or [], 1):
                seqs = set(fact.get('source_seqs') or [])
                for e in source_view:
                    if e.get('seq') in seqs and e.get('event_id') in (page.get('source_event_ids') or []):
                        source_facts.setdefault(e['event_id'], []).append((page, n))
                        # Whole-beat prose can repeat a private line. A fact sourced
                        # to one event also constrains that beat's prose wrapper.
                        if e.get('beat_id'):
                            for narration in view:
                                if narration.get('type') == 'narration.rendered' and narration.get('beat_id') == e['beat_id']:
                                    source_facts.setdefault(narration['event_id'], []).append((page, n))
        blocks = {}
        for who in people:
            block = {'standing': [], 'retrieved': [], 'recent_beats': []}
            for key in ('standing', 'retrieved'):
                for item in pools[key]:
                    if item.get('_retrieval_for') is not None and who not in item['_retrieval_for']:
                        continue
                    projected = _project_item(item, who, host, s, pages, view, source_facts)
                    if projected is not None:
                        projected.pop('_retrieval_for', None)
                        block[key].append(projected)
            if retrieved_budget is not None:
                block['retrieved'] = retrieved_budget(block['retrieved'])
            standing, seen = [], set()
            for item in block['standing']:
                identity = (item.get('kind'), item.get('raw_text'), item.get('conditions'), item.get('status'))
                if identity not in seen and len(item['text']) <= config.STANDING_TEXT_MAX:
                    seen.add(identity)
                    standing.append(item)
                if len(standing) >= config.STANDING_MAX:
                    break
            block['standing'] = standing
            for beat in pools['recent_beats']:
                event = next((e for e in view if e.get('type') == 'narration.rendered' and e.get('beat_id') == beat.get('beat_id')), None)
                if event is None:
                    continue
                projected = _project_item({'text': (event.get('payload') or {}).get('prose') or '',
                                           'source': {'event_id': event['event_id']}}, who, host, s, pages, view, source_facts)
                summaries, event_sources = [], []
                for source_event in view:
                    if (source_event.get('beat_id') != event.get('beat_id')
                            or int(source_event.get('seq') or 0) >= int(event.get('seq') or 0)
                            or source_event.get('type') in ('model.call_recorded', 'narration.rendered', 'await.input',
                                                         'beat.failed', 'beat.cancelled')):
                        continue
                    text = describe(source_event).split('] ', 1)[-1]
                    visible = _project_item({'text': text, 'source': {'event_id': source_event['event_id']}},
                                            who, host, s, pages, view, source_facts)
                    if visible is not None:
                        summaries.append(visible['text'])
                        event_sources.append({'event_id': source_event['event_id'], 'seq': source_event['seq'],
                                              'type': source_event['type'], 'text': visible['text'],
                                              'knowledge': visible['knowledge']})
                if projected is not None or event_sources:
                    block['recent_beats'].append({'beat_id': beat.get('beat_id'), 'prose': projected['text'] if projected else '',
                                                 'prose_available': projected is not None, 'events': summaries, 'event_sources': event_sources,
                                                 'knowledge': projected['knowledge'] if projected else {'level': 'partial', 'basis': 'event_sources_only'}})
            blocks[who] = block
        packet['memory_by_character'] = blocks
        packet['knowledge_contract'] = CONTRACT
        if finalized:
            packet['memory_retrieval_phase'] = 'final'
        # The shared intersection excludes the per-person knowledge wrappers.
        for key in ('standing', 'retrieved', 'recent_beats'):
            if key == 'recent_beats':
                shared = []
                by_person = [{item['beat_id']: item for item in blocks[who][key]} for who in people]
                for beat in blocks.get(people[0], {}).get(key, []) if people else []:
                    rows = [items.get(beat['beat_id']) for items in by_person]
                    if any(row is None for row in rows):
                        continue
                    prose_shared = all(row.get('prose_available') and row['prose'] == beat['prose'] for row in rows)
                    common_events = set.intersection(*[
                        {source['event_id'] for source in row['event_sources']} for row in rows])
                    sources = [copy.deepcopy(source) for source in beat['event_sources'] if source['event_id'] in common_events]
                    if not prose_shared and not sources:
                        continue
                    shared.append({'beat_id': beat['beat_id'], 'prose': beat['prose'] if prose_shared else '', 'prose_available': prose_shared,
                                   'events': [source['text'] for source in sources], 'event_sources': sources,
                                   'known_by': list(people), 'knowledge': {'level': 'known' if prose_shared else 'partial'}})
                packet[key] = shared
                continue
            by_person = []
            values = {}
            for who in people:
                ids = set()
                for item in blocks[who][key]:
                    clean = {k: copy.deepcopy(v) for k, v in item.items() if k not in ('known_by', 'knowledge')}
                    know = item.get('knowledge') or {}
                    level = {'level': know.get('level')}
                    if know.get('level') == 'mixed':
                        level['facts'] = [{'fact_ref': x.get('fact_ref'), 'level': x.get('level')} for x in know.get('facts') or []]
                    identity = _digest({'item': clean, 'knowledge': level})
                    ids.add(identity)
                    values[identity] = {**clean, 'known_by': list(people), 'knowledge': level}
                by_person.append(ids)
            common = set.intersection(*by_person) if by_person else set()
            packet[key] = [values[i] for i in values if i in common]
        return packet


class MemoryKnowledge:
    def __init__(self, memory):
        self.memory, self.host = memory, memory.host

    def _target(self, s, ref):
        from . import memory as mem
        for p in mem.active_pages(s):
            for n, f in enumerate(p.get('facts') or [], 1):
                if fact_ref(p['page_id'], n) == ref:
                    return p, n, f
        _error('MEMORY_FACT_MISSING', '该事实在当前有效分支中不可用', 404)

    def _submit(self, body, type_, payload):
        with self.host.lock:
            s = self.host._require_game()
            rid = self.host._require_request_id(body)
            memory_ui.validate_scope(s, body.get('scope'), rid)
            memory_ui.require_writable(s, rid)
            binding = _digest(payload)
            for e in reversed(s.view()):
                if e.get('type') == type_ and e.get('request_id') == rid:
                    if e.get('payload', {}).get('binding') != binding:
                        _error('MEMORY_REQUEST_CONFLICT', '同一请求不能换成另一条修订或知情声明', 409)
                    return copy.deepcopy(e['payload']['receipt'])
            _, _, target = self._target(s, payload['fact_ref'])
            source_ids = payload.get('source_event_ids') or []
            available = {e['event_id'] for e in s.effective_view()}
            if not set(source_ids).issubset(available):
                _error('MEMORY_SOURCE_CHANGED', '所选依据已撤回或不属于本分支', 409)
            event_id = ev.new_ulid()
            response = {'ok': True, 'request_id': rid, 'event_id': event_id, 'fact_ref': payload['fact_ref']}
            draft = ev.draft(type_, {**payload, 'target_sha': fact_identity(target), 'binding': binding, 'receipt': response}, source='author')
            draft['event_id'] = event_id
            self.host._commit(s, [draft], request_id=rid, state_changed=False, snapshot=False)
            self.host._remember(s, rid, response)
            return response

    def declare(self, body):
        who, level = body.get('character'), body.get('level')
        if not isinstance(who, str) or not who.strip() or len(who) > 200 or level not in LEVELS:
            _error('VALIDATION', '请指定人物和确知/转述/怀疑/未知状态')
        sources = body.get('source_event_ids') or []
        if not isinstance(sources, list) or any(not isinstance(x, str) for x in sources):
            _error('VALIDATION', '需要有效事件依据数组')
        if level != 'unknown' and (not sources or not isinstance(body.get('basis'), str) or not body['basis'].strip()):
            _error('VALIDATION', '新增知情需要已发生的观察/告知依据与说明')
        return self._submit(body, DECLARED, {'fact_ref': body.get('fact_ref'), 'character': who.strip(), 'level': level,
            'source_event_ids': sorted(set(sources)), 'basis': str(body.get('basis') or ''),
            'attributed_to': str(body.get('attributed_to') or '')})

    def revise(self, body):
        changes = body.get('changes')
        if not isinstance(changes, dict) or not changes or set(changes) - {'text', 'kind', 'status', 'conditions'}:
            _error('VALIDATION', '可修订事实、条件、类别或兑现状态')
        if ('text' in changes and (not isinstance(changes['text'], str) or not changes['text'].strip())
                or 'kind' in changes and changes['kind'] not in config.MEMORY_FACT_KINDS
                or 'status' in changes and changes['status'] not in config.MEMORY_FACT_STATUSES
                or 'conditions' in changes and not isinstance(changes['conditions'], str)):
            _error('VALIDATION', '事实修订内容格式无效')
        if not isinstance(body.get('reason'), str) or not body['reason'].strip():
            _error('VALIDATION', '请填写更正依据，原页仍可回查')
        return self._submit(body, REVISED, {'fact_ref': body.get('fact_ref'), 'changes': changes,
            'reason': body['reason'].strip(), 'source_event_ids': body.get('source_event_ids') or []})
