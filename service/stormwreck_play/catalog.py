"""Pinned fixed facts, with private source originals kept out of runtime material."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from service.combat_rules.validator import strict_loads
from .policies import CURRENT, CURRENT_SHA256

CATALOG_SHA256 = "ac194104b1dfd7ae73274c569c82ea7cca7cbeb928419daa3077f65918fc3b6a"
_RAW = (Path(__file__).with_name("catalog_data.json")).read_bytes()
# Published receipt identity remains stable across JSON formatting changes.
DATA = strict_loads(_RAW.decode('utf-8-sig'))
if type(DATA) is not dict or DATA.get('schema') != 'stormwreck-catalog/1' or DATA.get('module_id') != 'stormwreck':
    raise RuntimeError('STORMWRECK_CATALOG_DATA: installed catalogue schema is unsupported')
for _group in ('locations', 'rooms', 'npcs', 'objects', 'quests', 'entitlements', 'places', 'pending'):
    _rows = DATA.get(_group)
    if (type(_rows) is not list or any(type(row) is not dict or type(row.get('id')) is not str for row in _rows)
            or len({row['id'] for row in _rows}) != len(_rows)):
        raise RuntimeError('STORMWRECK_CATALOG_DATA: invalid or duplicate ' + _group)
_routes = DATA.get('routes')
if (type(_routes) is not list or any(type(row) is not dict or type(row.get('from')) is not str
        or type(row.get('to')) is not str for row in _routes)
        or len({(row['from'], row['to']) for row in _routes}) != len(_routes)):
    raise RuntimeError('STORMWRECK_CATALOG_DATA: invalid or duplicate routes')


def catalog():
    """Server-only directory. Public clients consume the filtered ``view``."""
    value=deepcopy(DATA)
    value["places"].extend(deepcopy(CURRENT["extra_points"]))
    value["objects"].extend(deepcopy(CURRENT["extra_objects"]))
    for location in value["locations"]:
        if location["id"] in CURRENT["site_entries"]:
            location["entry_room_id"]=CURRENT["site_entries"][location["id"]]
    return value | {"catalog_sha256": CATALOG_SHA256,"traversal_policy_sha256":CURRENT_SHA256}


def private_provenance(uid):
    """Author/reviewer source lookup only, never narration or renderer material."""
    return deepcopy(json.loads(Path(__file__).with_name("provenance.json").read_bytes())["entries"][str(uid)])


LOCATIONS = {r["id"]: r for r in DATA["locations"]}
ROOMS = {r["id"]: r for r in DATA["rooms"] + DATA["places"]}
OBJECTS = {r["id"]: r for r in DATA["objects"]}
ROOMS.update({r["id"]:r for r in CURRENT["extra_points"]})
OBJECTS.update({r["id"]:r for r in CURRENT["extra_objects"]})
QUESTS = {r["id"]: r for r in DATA["quests"]}
ENTITLEMENTS = {r["id"]: r for r in DATA["entitlements"]}
ROUTES = {(r["from"], r["to"]): r for r in DATA["routes"]}

