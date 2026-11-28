"""Versioned expression sources and branch bindings in the existing personal pack.

The Host owns scope validation. A saved configuration is immutable; applying one
publishes only a library binding and never advances the game log or engine clock.
"""
from copy import deepcopy
import json
import re
import time
import uuid

from atomic_io import path_lock
from .style_presets import StylePresetError

SCHEMA = 'prompt-toolbox/1'
APPLIED_SCHEMA = 'prompt-applied-config/1'
CATALOG_SCHEMA = 'prompt-package-catalog/1'
_USER_SOURCE = re.compile(r'^user\.source\.[A-Za-z0-9-]{16,64}$')
_USER_PACKAGE = re.compile(r'^user\.package\.[A-Za-z0-9-]{16,64}$')


class PromptConfigError(StylePresetError):
    def __init__(self, code, detail, *, current_version=None, **extra):
        super().__init__(code, detail, current_version=current_version)
        self.extra = extra


def _fail(code, detail, **extra):
    raise PromptConfigError(code, detail, **extra)


def scope_of(value):
    if hasattr(value, 'game_id') and hasattr(value, 'branch_id'):
        return {'kind': 'current_branch', 'game_id': value.game_id, 'branch_id': value.branch_id}
    if not isinstance(value, dict):
        _fail('INVALID_SCOPE', '请明确工具箱应用范围。')
    if value.get('kind') == 'new_game_defaults' and set(value) == {'kind'}:
        return {'kind': 'new_game_defaults'}
    if (value.get('kind') == 'current_branch' and set(value) == {'kind', 'game_id', 'branch_id'}
            and all(isinstance(value.get(k), str) and value[k] for k in ('game_id', 'branch_id'))):
        return deepcopy(value)
    _fail('INVALID_SCOPE', '工具箱范围需要明确局与分支，或今后新局默认值。')


def _key(scope):
    return json.dumps(scope_of(scope), sort_keys=True, separators=(',', ':'))


def _ordered_ids(value, label):
    if (not isinstance(value, list) or not all(isinstance(x, str) and x for x in value)
            or len(value) != len(set(value))):
        _fail('INVALID_CONFIG', label + '需要有序且不重复的来源身份。')
    return list(value)


def _now():
    return time.strftime('%Y-%m-%dT%H:%M:%S')


class PromptConfigStore:
    def __init__(self, personal_store):
        self.store = personal_store
        self.path = personal_store.path
        self._seed_value = None

    def _seed(self):
        if self._seed_value is None:
            root = self.store.prompts_dir / 'toolbox'
            try:
                manifest = json.loads((root / 'manifest.json').read_bytes().decode('utf-8'))
                sources = {}
                for item in manifest['sources']:
                    record = {k: deepcopy(v) for k, v in item.items() if k != 'file'}
                    record.update(text=(root / item['file']).read_bytes().decode('utf-8'),
                                  origin='builtin', derived_from=None, original_revision=item['revision'])
                    sources[item['source_id']] = {'versions': [record]}
                packages = {x['package_id']: {'versions': [{**deepcopy(x), 'origin': 'builtin',
                                                          'derived_from': None}]}
                            for x in manifest['packages']}
                config = {'revision': '1', 'created_at': _now(),
                          'resident_sources': list(manifest['resident_sources']),
                          'technical_sources': list(manifest.get('technical_sources', [])),
                          'available_packages': list(packages),
                          'source_revisions': {x: v['versions'][-1]['revision'] for x, v in sources.items()},
                          'package_revisions': {x: v['versions'][-1]['revision'] for x, v in packages.items()}}
                self._seed_value = {'schema': SCHEMA, 'sources': sources, 'packages': packages,
                                    'configs': [config], 'bindings': {}, 'applications': [], 'config_seq': 0}
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise PromptConfigError('TOOLBOX_SOURCE_INVALID', '工具箱原文资源未完整发布。') from exc
        return deepcopy(self._seed_value)

    def _state(self, pack, attach=False):
        state = pack.get('toolbox')
        if state is None:
            state = self._seed()
            if attach:
                pack['toolbox'] = state
        if (not isinstance(state, dict) or state.get('schema') != SCHEMA
                or not all(isinstance(state.get(k), dict) for k in ('sources', 'packages', 'bindings'))
                or not isinstance(state.get('configs'), list) or not state['configs']):
            _fail('TOOLBOX_PACK_INVALID', '工具箱版本记录无法解释；原文件保留。')
        return state

    @staticmethod
    def _config(state, revision=None):
        if revision is None:
            return deepcopy(state['configs'][-1])
        found = next((x for x in state['configs'] if x['revision'] == str(revision)), None)
        if found is None:
            _fail('CONFIG_NOT_FOUND', '没有这个已保存工具箱配置。')
        return deepcopy(found)

    @staticmethod
    def _version(state, group, identity, revision=None):
        saved = state[group].get(identity)
        if saved is None:
            _fail('SOURCE_NOT_FOUND' if group == 'sources' else 'PACKAGE_NOT_FOUND', '没有这个内容身份。')
        versions = saved['versions']
        found = versions[-1] if revision is None else next((x for x in versions if x['revision'] == str(revision)), None)
        if found is None:
            _fail('VERSION_NOT_FOUND', '没有这个内容版本。')
        result = deepcopy(found)
        result['latest_revision'] = versions[-1]['revision']
        return result

    def _resolved(self, state, config, binding=None):
        sources = [self._version(state, 'sources', identity, revision)
                   for identity, revision in config['source_revisions'].items()]
        packages = [self._version(state, 'packages', identity, revision)
                    for identity, revision in config['package_revisions'].items()]
        for source in sources:
            source['occurrences'] = []
            for index, identity in enumerate(config['resident_sources']):
                if identity == source['source_id']:
                    source['occurrences'].append({'kind': 'resident', 'index': index})
            for package in packages:
                for index, identity in enumerate(package['source_ids']):
                    if identity == source['source_id']:
                        source['occurrences'].append({'kind': 'package', 'package_id': package['package_id'], 'index': index})
        return {'schema': APPLIED_SCHEMA, 'binding': deepcopy(binding), 'config': deepcopy(config),
                'sources': sources, 'packages': packages}

    def _view(self, pack, scope, revision=None):
        state = self._state(pack)
        config = self._config(state, revision)
        resolved = self._resolved(state, config)
        binding = deepcopy(state['bindings'].get(_key(scope)))
        return {'ok': True, 'schema': SCHEMA, 'library_revision': pack['revision'], 'scope': scope_of(scope),
                'saved_config': config, 'applied_binding': binding,
                'sources': resolved['sources'], 'packages': resolved['packages'],
                'capabilities': {'save': True, 'apply': True, 'history': True, 'preview': True,
                                 'request_snapshots': True, 'legacy_scope': binding is None}}

    def view(self, scope, config_revision=None):
        with path_lock(self.path):
            return self._view(self.store._pack(), scope, config_revision)

    def prior_result(self, operation, payload):
        rid = payload.get('request_id') if isinstance(payload, dict) else None
        if not isinstance(rid, str) or not rid.strip():
            _fail('REQUEST_ID_REQUIRED', '保存与应用需要原操作编号。')
        with path_lock(self.path):
            previous = self.store._pack()['requests'].get(rid)
            if previous is None:
                return None
            if previous['operation'] != operation or previous['payload'] != payload:
                _fail('REQUEST_ID_CONFLICT', '这个操作编号已经用于另一份内容，请保留并完成原操作。')
            result = deepcopy(previous['result'])
            result.setdefault('library_revision', result.get('revision'))
            return result

    def _write(self, operation, payload, edit):
        def mutate(pack):
            state = self._state(pack, attach=True)
            result = edit(pack, state)
            result['library_revision'] = pack['revision'] + 1
            result.setdefault('schema', SCHEMA)
            return result
        result = self.store._write(operation, payload, mutate)
        result.setdefault('library_revision', result.get('revision'))
        return result

    def _edit(self, state, payload):
        source_changes = payload.get('source_changes', [])
        package_changes = payload.get('package_changes', [])
        if not isinstance(source_changes, list) or not isinstance(package_changes, list):
            _fail('INVALID_DRAFT', '来源与包修改需要列表。')
        seen_sources, seen_packages = set(), set()
        for change in source_changes:
            if not isinstance(change, dict):
                _fail('INVALID_DRAFT', '来源修改需要对象。')
            identity = change.get('source_id')
            if not isinstance(identity, str) or identity in seen_sources:
                _fail('INVALID_DRAFT', '一次保存中的来源身份必须明确且唯一。')
            seen_sources.add(identity)
            saved = state['sources'].get(identity)
            if saved is None:
                if not _USER_SOURCE.fullmatch(identity) or change.get('expected_revision') is not None:
                    _fail('INVALID_SOURCE_ID', '新增来源使用 user.source.UUID 身份及空预期版本。')
                base = {'source_id': identity, 'name': change.get('name', '个人表达来源'), 'editable': True,
                        'origin': 'personal', 'derived_from': deepcopy(change.get('derived_from')),
                        'original_revision': None, 'provenance': deepcopy(change.get('provenance') or {'kind': 'personal'})}
                saved = {'versions': []}
                state['sources'][identity] = saved
            else:
                base = deepcopy(saved['versions'][-1])
                if str(change.get('expected_revision')) != base['revision']:
                    _fail('VERSION_CONFLICT', '来源已有新版本，草稿仍可保留。', current_version=base['revision'], source_id=identity)
                if not base.get('editable'):
                    _fail('SOURCE_READ_ONLY', '这份技术协议由程序管理。')
                base['origin'] = 'personal'
                if base.get('derived_from') is None and base.get('original_revision') is not None:
                    base['derived_from'] = {'source_id': identity, 'revision': base['original_revision']}
                if 'name' in change:
                    base['name'] = change['name']
            if not isinstance(change.get('text'), str):
                _fail('INVALID_DRAFT', '来源正文必须是文本。')
            base.update(revision=str(len(saved['versions']) + 1), text=change['text'], created_at=_now())
            saved['versions'].append(base)
        for change in package_changes:
            if not isinstance(change, dict):
                _fail('INVALID_DRAFT', '包修改需要对象。')
            identity = change.get('package_id')
            if not isinstance(identity, str) or identity in seen_packages:
                _fail('INVALID_DRAFT', '一次保存中的包身份必须明确且唯一。')
            seen_packages.add(identity)
            saved = state['packages'].get(identity)
            if saved is None:
                if not _USER_PACKAGE.fullmatch(identity) or change.get('expected_revision') is not None:
                    _fail('INVALID_PACKAGE_ID', '新增包使用 user.package.UUID 身份及空预期版本。')
                base = {'package_id': identity, 'name': '', 'purpose': '', 'prerequisites': '',
                        'readers': ['director', 'actor'], 'source_ids': [], 'origin': 'personal',
                        'derived_from': deepcopy(change.get('derived_from'))}
                saved = {'versions': []}
                state['packages'][identity] = saved
            else:
                base = deepcopy(saved['versions'][-1])
                if str(change.get('expected_revision')) != base['revision']:
                    _fail('VERSION_CONFLICT', '完整包已有新版本。', current_version=base['revision'], package_id=identity)
                base['origin'] = 'personal'
            for field in ('name', 'purpose', 'prerequisites', 'readers', 'source_ids'):
                if field in change:
                    base[field] = deepcopy(change[field])
            if not all(isinstance(base.get(k), str) for k in ('name', 'purpose', 'prerequisites')):
                _fail('INVALID_DRAFT', '包名称、用途和前提必须是文本。')
            if not base['name'].strip():
                _fail('INVALID_DRAFT', '请给完整包命名。')
            base['source_ids'] = _ordered_ids(base['source_ids'], '完整包成员')
            if not base['source_ids'] or not all(x in state['sources'] for x in base['source_ids']):
                _fail('SOURCE_NOT_FOUND', '完整包需要实际存在的有序来源。')
            if not isinstance(base['readers'], list) or not all(isinstance(x, str) for x in base['readers']):
                _fail('INVALID_DRAFT', '包读者需要文本列表。')
            base.update(revision=str(len(saved['versions']) + 1), created_at=_now())
            saved['versions'].append(base)
        previous = state['configs'][-1]
        edit = payload.get('config', {})
        if not isinstance(edit, dict):
            _fail('INVALID_CONFIG', '配置修改需要对象。')
        if 'expected_revision' not in edit or str(edit['expected_revision']) != previous['revision']:
            _fail('VERSION_CONFLICT', '已保存配置已有新版本。', current_version=previous['revision'])
        config = {**deepcopy(previous), 'revision': str(len(state['configs']) + 1), 'created_at': _now()}
        for field in ('resident_sources', 'available_packages'):
            if field in edit:
                config[field] = _ordered_ids(edit[field], field)
        # Every immutable configuration binds its entire library view; activation
        # remains an explicit ordered subset, never a latest-version reader.
        config['source_revisions'] = {x: v['versions'][-1]['revision'] for x, v in state['sources'].items()}
        config['package_revisions'] = {x: v['versions'][-1]['revision'] for x, v in state['packages'].items()}
        for field, group in (('source_revisions', 'sources'), ('package_revisions', 'packages')):
            if field in edit:
                if not isinstance(edit[field], dict):
                    _fail('INVALID_CONFIG', field + '必须是明确版本映射。')
                for identity, revision in edit[field].items():
                    self._version(state, group, identity, revision)
                    config[field][identity] = str(revision)
        for identity in seen_sources:
            config['source_revisions'][identity] = state['sources'][identity]['versions'][-1]['revision']
        for identity in seen_packages:
            config['package_revisions'][identity] = state['packages'][identity]['versions'][-1]['revision']
        if not all(x in config['source_revisions'] for x in config['resident_sources']):
            _fail('SOURCE_NOT_FOUND', '常驻引用的来源尚未保存。')
        if not all(x in config['package_revisions'] for x in config['available_packages']):
            _fail('PACKAGE_NOT_FOUND', '可用目录引用的完整包尚未保存。')
        for identity, revision in config['package_revisions'].items():
            entry = self._version(state, 'packages', identity, revision)
            if not all(x in config['source_revisions'] for x in entry['source_ids']):
                _fail('SOURCE_NOT_FOUND', '完整包成员不在配置版本映射中。')
        state['configs'].append(config)
        return config

    def save(self, payload, scope):
        def edit(pack, state):
            if payload.get('expected_library_revision') != pack['revision']:
                _fail('LIBRARY_VERSION_CONFLICT', '内容库已有另一份保存，请保留草稿并重新读取。', current_version=pack['revision'])
            self._edit(state, payload)
            result = self._view(pack, scope)
            result['library_revision'] = pack['revision'] + 1
            return result
        return self._write('toolbox.save', payload, edit)

    def _bind(self, state, scope, config, anchor, *, inherited_from=None):
        key = _key(scope)
        previous = state['bindings'].get(key)
        state['config_seq'] += 1
        binding = {'scope': scope_of(scope), 'applied_revision': str(int(previous['applied_revision']) + 1 if previous else 1),
                   'config_revision': config['revision'], 'config_event_id': 'pc-' + uuid.uuid4().hex,
                   'config_seq': state['config_seq'], 'game_anchor': deepcopy(anchor), 'created_at': _now()}
        if inherited_from is not None:
            binding['inherited_from'] = deepcopy(inherited_from)
        state['bindings'][key] = binding
        state['applications'].append(deepcopy(binding))
        return binding

    def apply(self, payload, anchor):
        scope = scope_of(payload.get('scope'))
        if 'saved_config_revision' not in payload or payload['saved_config_revision'] is None:
            _fail('INVALID_CONFIG', '应用必须引用明确已保存配置。')
        if 'expected_applied_revision' not in payload:
            _fail('INVALID_CONFIG', '应用需要明确当前应用版本，首次使用填空值。')
        def edit(pack, state):
            previous = state['bindings'].get(_key(scope))
            current = previous['applied_revision'] if previous else None
            if payload.get('expected_applied_revision') != current:
                _fail('APPLIED_VERSION_CONFLICT', '这个范围已经应用了另一版。', current_version=current)
            config = self._config(state, payload.get('saved_config_revision'))
            old = self._resolved(state, self._config(state, previous['config_revision']), previous) if previous else None
            binding = self._bind(state, scope, config, anchor)
            new = self._resolved(state, config, binding)
            change = self.compare_applied_configs(old, new)
            return {'ok': True, 'schema': SCHEMA, 'applied_binding': binding, 'saved_config': config,
                    'library_revision': pack['revision'] + 1, 'change_kind': change['kind'],
                    'guidance_needs_review': change['guidance_needs_review'],
                    'affected_package_ids': change['affected_package_ids'], 'effective_from': 'subsequent_new_requests'}
        return self._write('toolbox.apply', payload, edit)

    def initialize_game(self, session, request_id):
        scope = scope_of(session)
        payload = {'request_id': 'toolbox-initialize:' + str(request_id), 'scope': scope}
        def edit(pack, state):
            existing = state['bindings'].get(_key(scope))
            if existing:
                return {'ok': True, 'applied_binding': deepcopy(existing)}
            default = state['bindings'].get(_key({'kind': 'new_game_defaults'}))
            config = self._config(state, default['config_revision'] if default else '1')
            binding = self._bind(state, scope, config, {'event_id': None, 'seq': 0}, inherited_from=default)
            return {'ok': True, 'applied_binding': binding}
        return self._write('toolbox.initialize', payload, edit)

    def inherit_branch(self, session, binding, request_id):
        scope = scope_of(session)
        payload = {'request_id': 'toolbox-branch:' + str(request_id), 'scope': scope, 'binding': deepcopy(binding)}
        def edit(pack, state):
            if binding is None:
                # Explicit legacy inheritance: never borrow the parent's latest.
                state['bindings'].pop(_key(scope), None)
                return {'ok': True, 'applied_binding': None, 'legacy': True}
            config = self._config(state, binding.get('config_revision'))
            view = session.view()
            anchor = {'event_id': view[-1]['event_id'] if view else None, 'seq': session.last_seq()}
            target = self._bind(state, scope, config, anchor, inherited_from=binding)
            return {'ok': True, 'applied_binding': target}
        return self._write('toolbox.inherit', payload, edit)

    def get_applied_config(self, session_or_scope):
        scope = scope_of(session_or_scope)
        with path_lock(self.path):
            pack = self.store._pack()
            state = self._state(pack)
            binding = state['bindings'].get(_key(scope))
            if binding is None:
                return None
            return self._resolved(state, self._config(state, binding['config_revision']), binding)

    def resolve_binding(self, binding):
        if binding is None:
            return None
        with path_lock(self.path):
            state = self._state(self.store._pack())
            return self._resolved(state, self._config(state, binding['config_revision']), binding)

    @staticmethod
    def read_applied_material(applied, source_id_or_ref):
        identity = str(source_id_or_ref).removeprefix('prompt_source:')
        source = next((x for x in applied['sources'] if x['source_id'] == identity), None)
        if source is None:
            _fail('SOURCE_NOT_FOUND', '这份来源不在任务绑定配置中。')
        return deepcopy(source)

    @classmethod
    def read_applied_package(cls, applied, package_id_or_ref):
        identity = str(package_id_or_ref).removeprefix('prompt_package:')
        package = next((x for x in applied['packages'] if x['package_id'] == identity), None)
        if package is None:
            _fail('PACKAGE_NOT_FOUND', '这个完整包不在任务绑定配置中。')
        sections = [cls.read_applied_material(applied, identity) for identity in package['source_ids']]
        return {'package': deepcopy(package), 'sections': sections, 'text': ''.join(x['text'] for x in sections),
                'revision': package['revision'], 'package_id': identity}

    def director_catalog(self, applied):
        if applied is None:
            return self.store.freeze_catalog()
        root = self.store.prompts_dir / 'style-fidelity' / 'routing_manifest.json'
        manifest = json.loads(root.read_bytes().decode('utf-8'))
        available = set(applied['config']['available_packages'])
        entries = []
        for package in applied['packages']:
            if package['package_id'] not in available:
                continue
            entry = deepcopy(package)
            entry.update(id=entry['package_id'], version=entry['revision'], kind='package',
                         ref='prompt_package:' + entry['package_id'],
                         source_refs=[{'source_id': x, 'revision': applied['config']['source_revisions'][x],
                                       'ref': 'prompt_source:' + x} for x in entry['source_ids']])
            entries.append(entry)
        binding = applied.get('binding') or {}
        return {'schema': CATALOG_SCHEMA, 'revision': applied['config']['revision'],
                'config_revision': applied['config']['revision'], 'applied_revision': binding.get('applied_revision'),
                'config_event_id': binding.get('config_event_id'), 'entries': entries,
                'scales': deepcopy(manifest['scales']), 'length_bands': deepcopy(manifest['length_bands']),
                'selection': {'unit': 'complete_package', 'empty_is_valid': True},
                'applied_prompt_config': deepcopy(applied)}

    @classmethod
    def assemble_expression(cls, applied, package_ids, model='', purpose='beat', presentation=None):
        package_ids = _ordered_ids(package_ids, '表达包')
        if any(x not in applied['config']['available_packages'] for x in package_ids):
            _fail('PRESENTATION_INVALID', '本拍选择了应用目录之外的完整包。')
        sections = []
        def add(identity, kind, package_id=None):
            source = cls.read_applied_material(applied, identity)
            sections.append({'source_id': identity, 'id': identity, 'revision': source['revision'],
                             'version': source['revision'], 'text': source['text'], 'kind': kind,
                             'title': source.get('name', identity), 'package_id': package_id,
                             'provenance': deepcopy(source.get('provenance')),
                             'occurrence_id': str(len(sections)) + ':' + identity})
        for identity in applied['config'].get('technical_sources', []):
            add(identity, 'technical')
        for identity in applied['config']['resident_sources']:
            add(identity, 'resident')
        for package_id in package_ids:
            package = cls.read_applied_package(applied, package_id)['package']
            for identity in package['source_ids']:
                add(identity, 'package', package_id)
        return {'sections': sections, 'metadata': {'mode': 'toolbox', 'schema': 'prompt-expression/1',
                'binding': deepcopy(applied.get('binding')), 'config_revision': applied['config']['revision'],
                'presentation': deepcopy(presentation), 'model': model, 'purpose': purpose,
                'selected': [{'id': x, 'version': applied['config']['package_revisions'][x]} for x in package_ids],
                'sources': [{'source_id': x['source_id'], 'revision': x['revision'],
                             'occurrence_id': x['occurrence_id'], 'package_id': x['package_id']} for x in sections]}}

    @staticmethod
    def compare_applied_configs(old, new):
        if old is None or new is None:
            return {'kind': 'structural', 'affected_package_ids': list((new or old or {}).get('config', {}).get('available_packages', [])),
                    'guidance_needs_review': True}
        before, after = old['config'], new['config']
        left = {x['package_id']: x for x in old['packages']}
        right = {x['package_id']: x for x in new['packages']}
        affected = set(before['available_packages']) ^ set(after['available_packages'])
        structural = (before['resident_sources'] != after['resident_sources']
                      or before['available_packages'] != after['available_packages'])
        display, body = False, False
        for identity in set(left) | set(right):
            a, b = left.get(identity), right.get(identity)
            if a is None or b is None:
                # A saved but unavailable package is outside the runtime directory.
                if identity in set(before['available_packages']) | set(after['available_packages']):
                    affected.add(identity)
                    structural = True
                continue
            if identity in set(before['available_packages']) | set(after['available_packages']):
                if any(a.get(k) != b.get(k) for k in ('purpose', 'prerequisites', 'readers', 'source_ids')):
                    affected.add(identity)
                    structural = True
                display = display or a.get('name') != b.get('name')
        old_sources = {x['source_id']: x for x in old['sources']}
        new_sources = {x['source_id']: x for x in new['sources']}
        runtime_sources = set(before['resident_sources']) | set(after['resident_sources'])
        for identity in set(before['available_packages']) | set(after['available_packages']):
            runtime_sources.update((left.get(identity) or {}).get('source_ids', []))
            runtime_sources.update((right.get(identity) or {}).get('source_ids', []))
        for identity in runtime_sources:
            a, b = old_sources.get(identity), new_sources.get(identity)
            if a is None or b is None:
                structural = True
            elif a.get('text') != b.get('text'):
                body = True
        kind = 'structural' if structural else 'body_only' if body else 'display_only' if display else 'unchanged'
        return {'kind': kind, 'affected_package_ids': sorted(affected), 'guidance_needs_review': structural}

    def history(self, scope, source_id=None, package_id=None):
        with path_lock(self.path):
            pack = self.store._pack()
            state = self._state(pack)
            result = {'ok': True, 'schema': SCHEMA, 'scope': scope_of(scope), 'library_revision': pack['revision'],
                      'configs': deepcopy(state['configs']), 'applications': [deepcopy(x) for x in state['applications']
                                  if x['scope'] == scope_of(scope)], 'requests': []}
            if source_id:
                if source_id not in state['sources']:
                    _fail('SOURCE_NOT_FOUND', '没有这个来源。')
                result['versions'] = deepcopy(state['sources'][source_id]['versions'])
            if package_id:
                if package_id not in state['packages']:
                    _fail('PACKAGE_NOT_FOUND', '没有这个完整包。')
                result['versions'] = deepcopy(state['packages'][package_id]['versions'])
            return result

    def preview(self, payload, scope):
        with path_lock(self.path):
            pack = self.store._pack()
            state = deepcopy(self._state(pack))
            if payload.get('draft') is not None:
                config = self._edit(state, payload['draft'])
            else:
                config = self._config(state, payload.get('config_revision'))
            applied = self._resolved(state, config)
            assembly = self.assemble_expression(applied, payload.get('package_ids', []),
                                                purpose='beat', presentation=payload.get('presentation'))
            text, occurrences = '', []
            for index, section in enumerate(assembly['sections']):
                if index:
                    previous = assembly['sections'][index - 1]
                    if section.get('package_id') is None or section['package_id'] != previous.get('package_id'):
                        text += '\n\n'
                start = len(text)
                text += section['text']
                occurrences.append({k: deepcopy(section.get(k)) for k in ('source_id', 'revision', 'package_id', 'occurrence_id')}
                                   | {'message_index': 0, 'start': start, 'end': len(text)})
            return {'ok': True, 'schema': SCHEMA, 'scope': scope_of(scope), 'illustrative': True,
                    'sections': assembly['sections'], 'messages': [{'role': 'system', 'content': text}],
                    'occurrences': occurrences, 'coordinate_unit': 'unicode_codepoint', 'metadata': assembly['metadata']}
