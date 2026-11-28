"""Exactly two installed journey policies; historical8400 and adopted4500."""
import hashlib
import json
from pathlib import Path
from .models import PlayError
from service.combat_rules.validator import strict_loads

LEGACY_SHA256='83f0567377576d5e4972e1e06ed1691114a63b60d714b55c3120d3a6e4336897'
CURRENT_SHA256='1528a5017126e53d303f8bf4b6eb3ef7825f2ec62bf0a8fe92036e1753071dae'

def _read(name,sha):
    blob=Path(__file__).with_name(name).read_bytes()
    value=strict_loads(blob.decode('utf-8-sig'))
    schema='stormwreck-journey-policy/1' if name=='journey_legacy_v1.json' else 'stormwreck-journey-policy/2'
    if type(value) is not dict or value.get('schema')!=schema or type(value.get('routes')) is not list:
        raise RuntimeError('JOURNEY_POLICY_DATA')
    routes=value['routes']
    if (any(type(r) is not dict or type(r.get('id')) is not str or 'duration_seconds' not in r
            or (r['duration_seconds'] is not None and (type(r['duration_seconds']) is not int
            or r['duration_seconds']<=0)) for r in routes) or len({r['id'] for r in routes})!=len(routes)):
        raise RuntimeError('JOURNEY_ROUTE_DATA')
    # Pending-source routes keep null; _plan requires actual integer time when
    # that route is selected and never substitutes a ready route's duration.
    return value  # sha stays the published finite reader identity.

LEGACY=_read('journey_legacy_v1.json',LEGACY_SHA256)
CURRENT=_read('journey_data.json',CURRENT_SHA256)
if LEGACY['clock_declarations']!=CURRENT['clock_declarations']:raise RuntimeError('JOURNEY_CLOCK_DECLARATION_CHANGED')

def get_policy(sha):
    if sha==LEGACY_SHA256:return LEGACY
    if sha==CURRENT_SHA256:return CURRENT
    raise PlayError('JOURNEY_VERSION','原旅程政策未安装；保留原件并用匹配版本读取。')

def validate_duration(receipt):
    p=get_policy(receipt.get('policy_sha256'));intent=receipt.get('intent') or {};action=intent.get('action_id')
    if action=='journey.travel':
        routes={r['id']:r for r in p['routes']};route=routes.get(intent.get('route_id'))
        if route is None or type(route['duration_seconds']) is not int or receipt.get('duration_seconds')!=route['duration_seconds']:
            raise PlayError('JOURNEY_SOURCE_INVALID','原旅程时间不匹配它实际采用的固定政策。')
    elif action=='journey.wait':
        seconds=intent.get('seconds')
        if type(seconds) is not int or not p['wait']['minimum_seconds']<=seconds<=p['wait']['maximum_seconds'] or receipt.get('duration_seconds')!=seconds:
            raise PlayError('JOURNEY_SOURCE_INVALID','原等待时间不是它明确选择的范围。')
