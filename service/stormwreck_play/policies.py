"""Exactly the two reviewed prior policies and this D policy; no registry."""
import hashlib
import json
from pathlib import Path
from .models import PlayError
from service.combat_rules.validator import strict_loads

LEGACY_SHA256="b134d505b9fc5c01f5e669bb48b6c49e7be46e332732e68eb56a0fa265bb77d0"
SHIP_SHA256="3bbf161dac747a6ec6ca92074516e946c02ea0ccd016a01349a8c4c3f080fadf"
CURRENT_SHA256="93aba5d4902f0ada0ffd0f30b414d68053f0ce184357f69530bbba52f3cd762c"

def _load(name,expected):
    raw=Path(__file__).with_name(name).read_bytes()
    value=strict_loads(raw.decode('utf-8-sig'))
    schema={'traversal_legacy_v1.json':'stormwreck-traversal-policy/1',
            'traversal_ship_v2.json':'stormwreck-traversal-policy/2',
            'traversal_data.json':'stormwreck-traversal-policy/3'}[name]
    if type(value) is not dict or value.get('schema')!=schema or type(value.get('routes')) is not list or type(value.get('encounters')) is not list:
        raise RuntimeError('TRAVERSAL_POLICY_DATA')
    routes=value['routes']
    if (any(type(r) is not dict or type(r.get('id')) is not str or type(r.get('from')) is not str or type(r.get('to')) is not str
            or 'duration_seconds' not in r or (r['duration_seconds'] is not None
            and (type(r['duration_seconds']) is not int or r['duration_seconds']<0)) for r in routes)
            or len({r['id'] for r in routes})!=len(routes)):
        raise RuntimeError('TRAVERSAL_ROUTE_DATA')
    # Explicit null is the existing pending/source-incomplete format. _route
    # still rejects its block_code or absent positive duration before payment.
    for role in value['encounters']:
        if (type(role) is not dict or type(role.get('id')) is not str or type(role.get('roster')) is not list
                or any(type(row) is not dict or type(row.get('template_key')) is not str
                or type(row.get('template_fingerprint')) is not str or type(row.get('count')) is not int or row['count']<=0 for row in role['roster'])):
            raise RuntimeError('TRAVERSAL_ENCOUNTER_DATA')
    # ``expected`` is the existing finite receipt revision, not a byte checksum.
    return value

LEGACY=_load("traversal_legacy_v1.json",LEGACY_SHA256)
SHIP=_load("traversal_ship_v2.json",SHIP_SHA256)
CURRENT=_load("traversal_data.json",CURRENT_SHA256)

def get_policy(sha):
    if sha==CURRENT_SHA256:return CURRENT
    if sha==SHIP_SHA256:return SHIP
    if sha==LEGACY_SHA256:return LEGACY
    raise PlayError("TRAVERSAL_VERSION","这份路线的原政策尚未安装，保留原件并使用匹配版本。")
