"""Source-owned world survival boundaries; no fabricated combat or actor turn."""
from copy import deepcopy
from .contracts import closed, exact, identity, need
from . import effects, survival

SOURCE = 'survival.world_wait'
VERSION = 'common-world-survival-source/1'


def enabled(pack):
    return pack.source_material.get('world_spells_passives', {}).get('features', {}).get('world_survival') is True


def install(context, place, pack):
    if not enabled(pack): return
    value = deepcopy(place.get('memory', {}).get('survival', {'contract_version': VERSION, 'actors': {}}))
    closed(value, {'contract_version', 'actors'}, 'WORLD_SURVIVAL_SOURCE')
    need(value['contract_version'] == VERSION and type(value['actors']) is dict,
         'WORLD_SURVIVAL_SOURCE', 'Actual retained world survival sources required')
    context['_world_survival'] = value


def _source_id(context, actor_id, kind, started):
    return identity('common.world.survival', [context['scope']['game_id'], context['scope']['branch_id'], actor_id, kind, started])


def _frame(context, actor_id, key):
    from .world_spell_effects import _frame as boundary_frame
    return boundary_frame(context, key, actor_id, 'survival.death_save', 'death_save')


def _receipt(frame, context):
    return {'action_id': frame['root_action_id'], 'event_range': {'first_seq': len(context['events']) + 1, 'last_seq': len(context['events'])},
            'executed_phases': [], 'roll_refs': []}


def _unresolved(context):
    return {aid: context['actors'][aid] for aid in context['world_links']
            if context['actors'][aid]['body']['hp'] == 0 and not context['actors'][aid]['body']['death']['dead']}


def _valid_timer(row, aid):
    fields = {'source_id', 'actor_id', 'kind', 'started_at_seconds', 'next_at_seconds', 'recovery_hours', 'roll_ref'}
    closed(row, fields, 'WORLD_SURVIVAL_SOURCE')
    need(row['actor_id'] == aid and row['kind'] in ('death_save', 'stable_recovery')
         and type(row['started_at_seconds']) is int and row['started_at_seconds'] >= 0
         and (row['next_at_seconds'] is None or type(row['next_at_seconds']) is int and row['next_at_seconds'] >= row['started_at_seconds']),
         'WORLD_SURVIVAL_SOURCE', 'Actual actor and absolute survival deadline required')
    if row['kind'] == 'stable_recovery':
        need(row['next_at_seconds'] is None and row['recovery_hours'] is None and row['roll_ref'] is None
             or type(row['recovery_hours']) is int and 1 <= row['recovery_hours'] <= 4
             and row['next_at_seconds'] == row['started_at_seconds'] + row['recovery_hours'] * 3600
             and type(row['roll_ref']) is str, 'WORLD_SURVIVAL_SOURCE', 'A stable recovery deadline comes from its one actual d4')
    else:
        need(row['next_at_seconds'] is not None and row['recovery_hours'] is None and row['roll_ref'] is None,
             'WORLD_SURVIVAL_SOURCE', 'Unstable survival uses a real six-second boundary')


def synchronize(context, at_seconds, pack, provider=None, *, roll_recovery=False):
    """Reconcile genuine body changes, retaining one live timer per PC."""
    if not enabled(pack): return
    timers = context['_world_survival']['actors']; current = _unresolved(context)
    for aid in list(timers):
        _valid_timer(timers[aid], aid)
        if aid not in current:
            del timers[aid]
            continue
        expected = 'death_save' if survival.unstable(current[aid]['body']) else 'stable_recovery'
        if timers[aid]['kind'] != expected: del timers[aid]
    for aid, actor in sorted(current.items()):
        kind = 'death_save' if survival.unstable(actor['body']) else 'stable_recovery'
        if aid not in timers:
            timers[aid] = {'source_id': _source_id(context, aid, kind, at_seconds), 'actor_id': aid, 'kind': kind,
                'started_at_seconds': at_seconds, 'next_at_seconds': at_seconds + 6 if kind == 'death_save' else None,
                'recovery_hours': None, 'roll_ref': None}
        row = timers[aid]
        if kind != 'stable_recovery' or row['next_at_seconds'] is not None or not roll_recovery: continue
        from .state import emit, roll
        frame = _frame(context, aid, 'stable_recovery.' + row['source_id']); receipt = _receipt(frame, context)
        value, ref = roll(context, receipt, frame, 'stable_recovery_hours', {'method': 'dice', 'notations': ['1d4']},
                          provider, phase='stable_recovery_schedule')
        row.update(recovery_hours=value['total'], roll_ref=ref, next_at_seconds=row['started_at_seconds'] + value['total'] * 3600)
        emit(context, frame['root_action_id'], frame['intent']['request_id'],
             {'type': 'world_stable_recovery_scheduled', 'actor_id': aid, 'source_id': row['source_id'],
              'started_at_seconds': row['started_at_seconds'], 'recovery_at_seconds': row['next_at_seconds'],
              'hours': value['total'], 'roll_ref': ref}, receipt=receipt, phase='stable_recovery_schedule')


def boundaries(context, after_seconds):
    return [{'at_seconds': max(row['next_at_seconds'],context['_world_epoch_seconds']), 'kind': row['kind'], 'actor_id': aid, 'effect_id': None}
            for aid, row in sorted(context.get('_world_survival', {}).get('actors', {}).items())
            if row['next_at_seconds'] is not None and row['next_at_seconds'] <= after_seconds]


def _effect_boundaries(context):
    epoch = context['_world_epoch_seconds']; result = []
    for eid, raw in context['effects'].items():
        if raw['status'] != 'active': continue
        expiry = raw.get('expiry', {}).get('kind')
        deadline = None if expiry in ('permanent', 'until_long_rest') else epoch + (raw['expires_elapsed_ms'] + 999) // 1000
        when = context['_world_next_saves'].get(eid)
        if when is not None and (deadline is None or when < deadline):
            result.append({'at_seconds': when, 'kind': 'effect_boundary', 'actor_id': raw['target_id'], 'effect_id': eid})
        if deadline is not None:
            result.append({'at_seconds': deadline, 'kind': 'effect_expiry', 'actor_id': raw['target_id'], 'effect_id': eid})
    return result


def duration_source(context, pack, *, allow_unrolled=True):
    need(enabled(pack), 'WORLD_SURVIVAL_UNAVAILABLE', 'This installed source has no world survival port')
    now = context['_world_epoch_seconds']; synchronize(context, now, pack)
    need(bool(_unresolved(context)), 'SURVIVAL_NOT_PENDING', 'No living zero-HP PC needs a passive survival boundary')
    rows = list(context['_world_survival']['actors'].values())
    unrolled = any(row['kind'] == 'stable_recovery' and row['next_at_seconds'] is None for row in rows)
    if unrolled:
        need(allow_unrolled, 'WORLD_SURVIVAL_SOURCE', 'The actual recovery die must be recorded before choosing its deadline')
        return {'contract_version': 'common-world-survival-duration/1', 'before_seconds': now, 'after_seconds': None, 'boundaries': []}
    candidates = boundaries(context, 10 ** 12) + _effect_boundaries(context)
    candidates = [r for r in candidates if r['at_seconds'] >= now]
    need(bool(candidates), 'WORLD_SURVIVAL_SOURCE', 'An actual next survival or effect boundary is required')
    when = min(row['at_seconds'] for row in candidates)
    return {'contract_version': 'common-world-survival-duration/1', 'before_seconds': now, 'after_seconds': when,
            'boundaries': sorted((r for r in candidates if r['at_seconds'] == when), key=lambda r: (r['kind'], r['actor_id'] or '', r['effect_id'] or ''))}


def preflight(context, common, command, optional, pack):
    closed(command, {'action'} | optional, 'WORLD_COMMAND')
    source = duration_source(context, pack)
    return {**common, 'operation_key': 'survival_wait', 'source_key': SOURCE,
            'duration_seconds': None if source['after_seconds'] is None else source['after_seconds'] - source['before_seconds'],
            'costs': [], 'source': {'duration_source': source, 'adoption_id': 'root.world-spells-passives.20261029'},
            'spatial': None, 'duration_adoption': 'root.world-survival.basic-2014', 'disposition': 'world', 'input_mode': 'none'}


def resolve_boundary(context, row, pack, provider):
    from .state import emit, roll
    aid = row['actor_id']; actor = context['actors'][aid]; body = actor['body']
    timer = context['_world_survival']['actors'][aid]; when = row['at_seconds']
    need(timer['kind'] == row['kind'] and timer['next_at_seconds'] <= when,
         'WORLD_SURVIVAL_SOURCE', 'This actual survival source owns the due boundary')
    frame = _frame(context, aid, row['kind'] + '.' + timer['source_id'] + '.' + str(when)); receipt = _receipt(frame, context)
    if row['kind'] == 'death_save':
        if not survival.needs_death_save(actor): return
        value, ref = roll(context, receipt, frame, 'death_save', {'method': 'd20', 'modifier': 0}, provider, phase='death_save')
        face = value['faces'][value['kept_index']]
        from .selected_saves import total
        adjusted = total(context, receipt, frame, aid, ref, 'death', 10, pack)
        death, hp = survival.death_save_effect(body['death'], face, adjusted - value['total'])
        before = body['hp']; body.update(hp=hp, death=death)
        emit(context, frame['root_action_id'], frame['intent']['request_id'],
             {'type': 'death_save_resolved', 'actor_id': aid, 'turn_token': timer['source_id'] + '.' + str(when),
              'face': face, 'success': face != 1 and adjusted >= 10, 'crit': face == 20, 'fumble': face == 1,
              'successes': death['successes'], 'failures': death['failures'], 'stable': death['stable'], 'dead': death['dead'],
              'roll_ref': ref, 'hp_before': before, 'hp_after': hp}, receipt=receipt, phase='death_save')
        if hp > 0:
            from .rule_effects import add
            add(context, receipt, frame, aid, 'survival.prone', condition='prone', parameters={},
                expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
        timer['next_at_seconds'] = when + 6
    else:
        need(body['hp'] == 0 and body['death']['stable'] and not body['death']['dead'],
             'WORLD_SURVIVAL_SOURCE', 'Only the same still-stable living PC can naturally recover')
        body['hp'] = 1; body['death'].update(successes=0, failures=0, stable=False)
        emit(context, frame['root_action_id'], frame['intent']['request_id'],
             {'type': 'world_stable_recovered', 'actor_id': aid, 'source_id': timer['source_id'],
              'recovered_at_seconds': when, 'hp_before': 0, 'hp_after': 1}, receipt=receipt, phase='stable_recovery')
        from .rule_effects import add
        add(context, receipt, frame, aid, 'survival.prone', condition='prone', parameters={},
            expiry={'kind': 'permanent', 'actor_id': None, 'boundary': None, 'remaining_count': 0})
    effects._refresh_conditions(context, aid)
    context.setdefault('_world_survival_resolved', []).append(deepcopy(row))
    synchronize(context, when, pack, provider, roll_recovery=True)


def cancel_on_damage(context, actor_id, amount):
    """Even temp-HP absorption counts as new damage to a stable zero-HP PC."""
    if '_world_survival' not in context or not context.get('_world_owner') or amount <= 0: return
    body = context['actors'][actor_id]['body']
    if body['hp'] == 0 and body['death']['stable']:
        body['death'].update(successes=0, failures=0, stable=False)
        context.get('_world_survival', {}).get('actors', {}).pop(actor_id, None)


def result(context, source):
    return {'kind': 'survival_wait', 'before_seconds': source['before_seconds'], 'after_seconds': source['after_seconds'],
            'boundaries': deepcopy(source['boundaries']), 'events': deepcopy(context['events'])}


def terminal_sources(place,runtime,seconds,pack):
    if not enabled(pack):return
    memory=place.setdefault('memory',{});survivors=memory.setdefault('survival',{'contract_version':VERSION,'actors':{}})
    links=runtime['initial_resource_import']['links'];timers=survivors['actors']
    for aid in list(timers):
        body=runtime['actors'].get(aid,{}).get('body')
        if aid not in links or body['hp']>0 or body['death']['dead']:del timers[aid]
    for aid in links:
        body=runtime['actors'][aid]['body']
        if body['hp']>0 or body['death']['dead']:continue
        if survival.unstable(body):
            timers[aid]={'source_id':identity('common.world.survival',[runtime['combat']['combat_id'],aid,'terminal_unstable']),
                'actor_id':aid,'kind':'death_save','started_at_seconds':seconds,'next_at_seconds':seconds+6,'recovery_hours':None,'roll_ref':None}
        elif aid not in timers or timers[aid]['kind']!='stable_recovery':
            events=[e for e in runtime['events'] if e['payload']['type']=='death_save_resolved' and e['payload']['actor_id']==aid and e['payload']['stable']]
            elapsed=runtime['clock']['elapsed_ms']//1000
            stable_at=seconds-elapsed+sum(row['delta_ms']//1000 for row in runtime['clock']['slices'] if events and next(e['seq'] for e in runtime['events'] if e['event_id']==row['event_id'])<events[-1]['seq'])
            timers[aid]={'source_id':identity('common.world.survival',[runtime['combat']['combat_id'],aid,'terminal_stable']),
                'actor_id':aid,'kind':'stable_recovery','started_at_seconds':stable_at if events else seconds,'next_at_seconds':None,'recovery_hours':None,'roll_ref':None}
