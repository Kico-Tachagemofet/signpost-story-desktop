"""Versioned local tarot layouts. No profile, cards, random source or model I/O."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import re

from atomic_io import _bounded_fs, path_lock, read_bytes, write_bytes_atomic

SCHEMA = 'spirit-spread/1'
LIBRARY = 'spirit-spread-library/1'
MAX_BYTES = 8 * 1024 * 1024
MAX_ROWS = 2048
IDENT = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$')
HEX = re.compile(r'^[a-f0-9]{64}$')
LITE_POSITIONS = ('我的状态（他视角下的我）', '他的状态（他在这件事上的能量状态）', '当前语境（我们之间正在发生什么）', '他的态度（他对这件事的态度）', '态度的原因（为什么）', '他想说的')


class SpreadError(ValueError):
    def __init__(self, code, detail, status=422):
        self.code, self.detail, self.status = code, detail, status
        super().__init__(detail)


def _fail(code='SPREAD_INVALID', detail='牌阵格式需要检查，请保留草稿后重新读取。', status=422):
    raise SpreadError(code, detail, status)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False).encode('utf-8')


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _id(value):
    if not isinstance(value, str) or not IDENT.fullmatch(value) or '..' in value:
        _fail()
    return value


def _text(value, limit):
    if (not isinstance(value, str) or not value.strip() or value != value.strip() or len(value) > limit
            or any(ord(c) < 32 or ord(c) == 127 for c in value)):
        _fail()
    return value


def positions(value):
    if not isinstance(value, list) or not 1 <= len(value) <= 32:
        _fail(detail='请为牌阵设置1至32个牌位。')
    result = []
    for row in value:
        if not isinstance(row, dict) or set(row) != {'label', 'tags'} or not isinstance(row['tags'], list) or len(row['tags']) > 12:
            _fail()
        tags = [_text(tag, 60) for tag in row['tags']]
        if len(set(tags)) != len(tags):
            _fail(detail='同一牌位的标签请保留一份。')
        result.append({'label': _text(row['label'], 200), 'tags': tags})
    return result


def snapshot(spread_id, version, name, rows):
    _id(spread_id)
    if type(version) is not int or not 1 <= version <= MAX_ROWS:
        _fail()
    core = {'schema': SCHEMA, 'id': spread_id, 'version': version,
            'name': _text(name, 120), 'positions': positions(rows)}
    return {**core, 'hash': digest(core)}


BUILTIN = snapshot('lite_six', 1, 'Lite 六位阵', [{'label': label, 'tags': []} for label in LITE_POSITIONS])


def validate_snapshot(value):
    if not isinstance(value, dict) or set(value) != {'schema', 'id', 'version', 'name', 'positions', 'hash'} or value.get('schema') != SCHEMA:
        _fail()
    expected = snapshot(value['id'], value['version'], value['name'], value['positions'])
    if expected != value or value['id'] == 'lite_six' and value != BUILTIN:
        _fail('SPREAD_INTEGRITY', '牌阵内容与保存版本不一致，请重新读取。', 409)
    return deepcopy(expected)


def fs_path(path):
    value = os.path.abspath(os.fspath(path))
    if os.name == 'nt' and not value.startswith('\\\\?\\'):
        return '\\\\?\\UNC\\' + value[2:] if value.startswith('\\\\') else '\\\\?\\' + value
    return value


class SpreadStore:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.path = self.root / 'library.json'

    def _empty(self):
        return {'schema': LIBRARY, 'generation': 0, 'base_sha256': None, 'last_request_id': None,
                'spreads': {}, 'requests': {}}

    def _decode(self, data):
        try:
            if len(data) > MAX_BYTES:
                raise ValueError()
            value = json.loads(data)
            if (not isinstance(value, dict) or set(value) != set(self._empty()) or value['schema'] != LIBRARY
                    or type(value['generation']) is not int or not 0 < value['generation'] <= MAX_ROWS
                    or value['base_sha256'] is not None and not HEX.fullmatch(value['base_sha256'])
                    or not isinstance(value['spreads'], dict) or not isinstance(value['requests'], dict)
                    or len(value['requests']) > MAX_ROWS):
                raise ValueError()
            count = 0
            for key, versions in value['spreads'].items():
                _id(key)
                if key == 'lite_six' or not isinstance(versions, list) or not versions:
                    raise ValueError()
                for n, item in enumerate(versions, 1):
                    validate_snapshot(item)
                    if item['id'] != key or item['version'] != n:
                        raise ValueError()
                count += len(versions)
            if count > MAX_ROWS or count != value['generation'] or count != len(value['requests']):
                raise ValueError()
            for key, rec in value['requests'].items():
                if (not isinstance(rec, dict) or set(rec) != {'request_id', 'input_sha256', 'spread_id', 'version', 'hash'}
                        or hashlib.sha256(_id(rec['request_id']).encode()).hexdigest() != key
                        or not HEX.fullmatch(rec['input_sha256'])):
                    raise ValueError()
                item = value['spreads'][rec['spread_id']][rec['version'] - 1]
                if rec['version'] < 1 or item['hash'] != rec['hash']:
                    raise ValueError()
            if hashlib.sha256(_id(value['last_request_id']).encode()).hexdigest() not in value['requests']:
                raise ValueError()
            return value
        except (ValueError, TypeError, KeyError, IndexError, SpreadError) as exc:
            raise SpreadError('SPREAD_LIBRARY_INVALID', '牌阵库未通过校验；原文件保留，请先检查保存状态。', 409) from exc

    def _read(self):
        try:
            raw = read_bytes(fs_path(self.path))
        except FileNotFoundError:
            raw = None
        try:
            temp = read_bytes(fs_path(str(self.path) + '.tmp'))
        except FileNotFoundError:
            temp = None
        current = self._decode(raw) if raw is not None else self._empty()
        prepared = self._decode(temp) if temp is not None else None
        if prepared is not None:
            expected_base = hashlib.sha256(raw).hexdigest() if raw is not None else None
            if prepared['base_sha256'] != expected_base or prepared['generation'] != current['generation'] + 1:
                _fail('SPREAD_SAVE_CONFLICT', '待保存牌阵与当前原件不一致，请保留两份文件后核对。', 409)
        return current, raw, prepared, temp

    def _pending(self, prepared, temp):
        return None if prepared is None else {'status': 'pending', 'request_id': prepared['last_request_id'],
            'material_sha256': hashlib.sha256(temp).hexdigest(), 'can_recover_locally': True}

    def list(self):
        with path_lock(self.path):
            current, _, prepared, temp = self._read()
            return {'ok': True, 'spreads': [deepcopy(BUILTIN)] + [deepcopy(v[-1]) for _, v in sorted(current['spreads'].items())],
                    'save': self._pending(prepared, temp)}

    def resolve(self, selection):
        if not isinstance(selection, dict) or set(selection) != {'id', 'version', 'hash'}:
            _fail()
        _id(selection['id'])
        if type(selection['version']) is not int or not isinstance(selection['hash'], str) or not HEX.fullmatch(selection['hash']):
            _fail()
        with path_lock(self.path):
            if selection['id'] == 'lite_six':
                item = BUILTIN
            else:
                current, _, _, _ = self._read()
                versions = current['spreads'].get(selection['id']) or []
                item = next((x for x in versions if x['version'] == selection['version']), None)
            if item is None:
                _fail('SPREAD_MISSING', '所选牌阵版本不在本机库中，请重新选择。', 404)
            if any(selection[k] != item[k] for k in selection):
                _fail('SPREAD_CHANGED', '所选牌阵内容已变化，请重新读取后选择。', 409)
            return deepcopy(item)

    def save(self, body):
        required = {'request_id', 'name', 'positions'}
        optional = {'spread_id', 'expected_version', 'expected_hash'}
        if not isinstance(body, dict) or not required.issubset(body) or set(body) - required - optional:
            _fail()
        rid = _id(body['request_id'])
        _text(body['name'], 120); positions(body['positions'])
        editing = bool(set(body) & optional)
        if editing and not optional.issubset(body):
            _fail()
        if editing:
            _id(body['spread_id'])
            if body['spread_id'] == 'lite_six' or type(body['expected_version']) is not int or not isinstance(body['expected_hash'], str) or not HEX.fullmatch(body['expected_hash']):
                _fail()
        identity = digest(body)
        with path_lock(self.path):
            current, raw, prepared, temp = self._read()
            key = hashlib.sha256(rid.encode()).hexdigest()
            prior = current['requests'].get(key)
            if prior:
                if prior['input_sha256'] != identity:
                    _fail('SPREAD_REQUEST_REUSED', '原保存请求已用于其他牌阵内容，请查询原结果。', 409)
                return self.status(rid)
            if prepared is not None:
                _fail('SPREAD_SAVE_PENDING', '上一份牌阵仍待保存，请先查询原操作并恢复本地文件。', 409)
            if current['generation'] >= MAX_ROWS:
                _fail('SPREAD_LIBRARY_FULL', '牌阵版本库已满，请保留原件后整理资料。', 409)
            spread_id = body.get('spread_id') or 'spread-' + key[:24]
            versions = current['spreads'].get(spread_id) or []
            if editing and (not versions or versions[-1]['version'] != body['expected_version'] or versions[-1]['hash'] != body['expected_hash']):
                _fail('SPREAD_CHANGED', '牌阵已由另一处修改，请保留草稿后重新读取。', 409)
            item = snapshot(spread_id, len(versions) + 1, body['name'], body['positions'])
            candidate = deepcopy(current)
            candidate.update(generation=current['generation'] + 1, last_request_id=rid,
                             base_sha256=hashlib.sha256(raw).hexdigest() if raw is not None else None)
            candidate['spreads'].setdefault(spread_id, []).append(item)
            candidate['requests'][key] = {'request_id': rid, 'input_sha256': identity,
                'spread_id': item['id'], 'version': item['version'], 'hash': item['hash']}
            fixed = canonical(candidate)
            if len(fixed) > MAX_BYTES:
                _fail('SPREAD_LIBRARY_FULL', '牌阵库超过本地上限，请保留原件后整理资料。', 409)
            os.makedirs(fs_path(self.root), exist_ok=True)
            try:
                write_bytes_atomic(fs_path(self.path), fixed)
            except OSError as exc:
                raise SpreadError('SPREAD_SAVE_PENDING', '本次牌阵保存尚未完成；请查询原操作，只补本地文件。', 503) from exc
            return self.status(rid)

    def status(self, rid):
        rid = _id(rid)
        with path_lock(self.path):
            current, _, prepared, temp = self._read()
            rec = current['requests'].get(hashlib.sha256(rid.encode()).hexdigest())
            if rec:
                item = current['spreads'][rec['spread_id']][rec['version'] - 1]
                return {'ok': True, 'status': 'committed', 'request_id': rid, 'spread': deepcopy(item)}
            pending = self._pending(prepared, temp)
            if pending and pending['request_id'] == rid:
                return {'ok': True, **pending}
            return {'ok': True, 'status': 'not_recorded', 'request_id': rid, 'retry_automatically': False}

    def recover(self, body):
        if not isinstance(body, dict) or set(body) != {'request_id', 'expected_material_sha256'}:
            _fail()
        rid = _id(body['request_id']); expected = body['expected_material_sha256']
        if not isinstance(expected, str) or not HEX.fullmatch(expected):
            _fail()
        with path_lock(self.path):
            current, _, prepared, temp = self._read()
            if prepared is None:
                return self.status(rid)
            if prepared['last_request_id'] != rid or hashlib.sha256(temp).hexdigest() != expected:
                _fail('SPREAD_SAVE_CONFLICT', '待保存牌阵与原操作不一致，本次未改文件。', 409)
            try:
                _bounded_fs(lambda: os.replace(fs_path(str(self.path) + '.tmp'), fs_path(self.path)))
            except OSError as exc:
                raise SpreadError('SPREAD_SAVE_PENDING', '本地牌阵文件仍被占用，请保留原操作后再恢复。', 503) from exc
            return self.status(rid)


def draw_custom_tarot(preset, *, rng, standard, deck):
    """Production algorithm; every source is explicit so fixed tests need no deck/RNG fallback."""
    preset = validate_snapshot(preset)
    if (not isinstance(standard, list) or not standard or not isinstance(deck, list)
            or deck[:len(standard)] != standard or not all(isinstance(x, str) and x for x in deck)
            or len(set(deck)) != len(deck) or len(preset['positions']) > len(deck)):
        _fail('SPREAD_DECK_INVALID', '牌池不足以执行所选牌阵，本次未抽取。')
    indices = rng.sample(range(len(deck)), len(preset['positions']))
    if len(indices) != len(preset['positions']) or len(set(indices)) != len(indices) or any(type(i) is not int or not 0 <= i < len(deck) for i in indices):
        _fail('SPREAD_RANDOM_INVALID', '牌位随机结果无效；本次保留待核对。', 409)
    cards = []
    for n, index in enumerate(indices):
        orientation = rng.choice(['Upright', 'Reversed'])
        if orientation not in ('Upright', 'Reversed'):
            _fail('SPREAD_RANDOM_INVALID', '方向随机结果无效；本次保留待核对。', 409)
        position = preset['positions'][n]
        cards.append({'position': n + 1, 'position_label': position['label'], 'position_tags': deepcopy(position['tags']),
            'card': deck[index], 'orientation': orientation, 'is_miracle': deck[index].endswith('of Miracles'), 'deck_index': index})
    raw = {'cards': cards, 'miracle_positions': [row['position'] for row in cards if row['is_miracle']],
           'used_standard_indices': [i for i in indices if i < len(standard)], 'preset_snapshot': deepcopy(preset)}
    formatted = '\n'.join([f"=== TAROT ({preset['name']} · {len(cards)}位) ==="] + [
        f"Pos {c['position']} [{c['position_label']}]: {c['card']} ({c['orientation']})" + (' [MIRACLE]' if c['is_miracle'] else '')
        + (' · 标签：' + '、'.join(c['position_tags']) if c['position_tags'] else '') for c in cards])
    return raw, formatted
