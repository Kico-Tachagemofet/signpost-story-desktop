"""Unified registry assembly for new requests; explicit historical reader only."""
from copy import deepcopy
import json
from pathlib import Path

from . import narrative_style_legacy as legacy
from .style_presets import (StylePresetError, compatibility_policy, freeze_selection,
                           validate_presentation as validate_registry_presentation,
                           actor_parts as registry_actor_parts, director_parts as registry_director_parts)
from .prompt_config import PromptConfigStore, CATALOG_SCHEMA

STYLES = ('unified_scene', 'default', 'sultan', 'modular')
VERSION = 'narrative-style/2'
PRESENTATION_SCHEMA = 'actor-presentation/1'
StyleModule = legacy.StyleModule  # historical contracts with no registry snapshot
_PROMPTS_DIR = Path(__file__).with_name('prompts')


def validate_setting(value):
    if value not in STYLES or not isinstance(value, str):
        raise ValueError('文风使用统一场景化；旧default/sultan/modular设置仅兼容读取。')
    return value


def historical(packet):
    return packet.get('_legacy_prompt_snapshot') is True


def selected(packet):
    return (legacy.selected(packet) if historical(packet)
            and (packet.get('rules') or {}).get('narrative_style') != 'unified_scene' else 'unified_scene')


def mark_historical(packet):
    if isinstance(packet.get('_historical_prompt'), dict):
        if (packet.get('rules') or {}).get('narrative_style') != 'unified_scene':
            packet['_legacy_prompt_snapshot'] = True
        return packet
    if 'style_selection' not in packet:
        if (packet.get('rules') or {}).get('narrative_style') == 'unified_scene':
            raise StylePresetError('SELECTION_INVALID', '统一场景化请求缺少原冻结来源，不能退回旧文风。')
        packet['_legacy_prompt_snapshot'] = True
    return packet


def restore_historical(host, session, record, packet):
    """Read only this session's original attempt; never synthesize exact replay."""
    if packet is None:
        return {'exact': False, 'source': 'no_saved_snapshot', 'mode': 'unified_scene',
                'detail': '旧记录没有可复用输入包；本次按统一场景化重建，不能保证历史提示重放。'}
    if isinstance(packet.get('_historical_prompt'), dict):
        mark_historical(packet)
        return {'exact': True, 'source': 'saved_model_request', 'mode': selected(packet), 'replay_identity_rebound': True}
    attempt_id = record.get('model_attempt_id')
    if attempt_id:
        origin_branch = packet.get('branch_id') or session.branch_id
        if origin_branch != session.branch_id and origin_branch in dict(session.lineage()):
            operations = session.model_attempts.entries({'game_id': session.game_id, 'branch_id': origin_branch}, owner='narrator')
        else:
            operations = host.model_attempt_entries(session, owner='narrator')
        for operation in operations:
            for attempt in operation.get('attempts') or []:
                if attempt.get('attempt_id') != attempt_id:
                    continue
                request = (attempt.get('input_identity') or {}).get('model_request') or {}
                if isinstance(request.get('system'), str) and isinstance(request.get('user'), str):
                    packet['_historical_prompt'] = {'system': request['system'], 'user': request['user'],
                        'call_id': packet.get('call_id'), 'idempotency_key': packet.get('idempotency_key'),
                        'blocks': deepcopy(record.get('prompt_blocks') or {}),
                        'messages': deepcopy((attempt.get('input_identity') or {}).get('prompt_snapshot', {}).get('messages'))}
                    mark_historical(packet)
                    packet['replay_identity_rebound'] = True
                    return {'exact': True, 'source': 'saved_model_request', 'mode': selected(packet),
                            'replay_identity_rebound': True}
    mark_historical(packet)
    return {'exact': False, 'source': 'saved_input_packet', 'mode': selected(packet),
            'detail': '原事实和表达选择沿保存输入包恢复；完整提示未保存，无法保证完全旧版重放。'}


def historical_render(packet):
    saved = packet.get('_historical_prompt')
    if not isinstance(saved, dict):
        return None
    user = saved['user']
    prefix, marker, rest = user.partition('```json\n')
    original, closing, suffix = rest.partition('\n```')
    if not marker or not closing:
        raise StylePresetError('HISTORICAL_PROMPT_UNREADABLE', '原提示缺少可恢复的输入包，保留原记录等待核对。')
    try:
        wire = json.loads(original)
        for key in ('call_id', 'idempotency_key', 'runtime_round'):
            if key in packet:
                wire[key] = deepcopy(packet[key])
    except (ValueError, TypeError) as exc:
        raise StylePresetError('HISTORICAL_PROMPT_UNREADABLE', '原提示输入包无法恢复。') from exc
    user = prefix + marker + json.dumps(wire, ensure_ascii=False, indent=1) + closing + suffix
    blocks = deepcopy(saved['blocks'])
    blocks['style_replay'] = {'exact': True, 'source': 'saved_model_request', 'replay_identity_rebound': True}
    return saved['system'], user, blocks


def freeze(packet, value, store=None, applied=None):
    """Only fresh requests enter here; never overwrite a saved request snapshot."""
    value = validate_setting(value)
    if store is None:
        raise ValueError('新请求需要应用注册库提供明确冻结来源。')
    packet.setdefault('rules', {})['narrative_style'] = 'unified_scene'
    packet['style_compatibility'] = compatibility_policy(value)
    if applied is not None:
        packet['applied_prompt_config'] = deepcopy(applied)
        guidance = packet.get('director_guidance') or {}
        package_ids = guidance.get('package_ids')
        if package_ids is None and guidance.get('prompt_config_basis') is not None:
            package_ids = (guidance.get('presentation') or {}).get('blocks', [])
        if package_ids is None:
            package_ids = []
            if guidance.get('presentation') is not None or guidance.get('style_selection') is not None:
                packet['unversioned_style_omitted'] = True
        # Assembly validates stable identities against the current applied
        # configuration. An old guidance's frozen body never wins this lookup.
        PromptConfigStore.assemble_expression(applied, package_ids)
        packet['style_selection'] = {'schema': 'style-preset-selection/1', 'mode': 'toolbox',
            'catalog_revision': applied['config']['revision'], 'package_ids': list(package_ids),
            'presentation': deepcopy(guidance.get('presentation')),
            'selected': [{'id': identity, 'version': applied['config']['package_revisions'][identity]}
                         for identity in package_ids], 'applied_prompt_config': deepcopy(applied)}
        return 'unified_scene'
    guidance_selection = (packet.get('director_guidance') or {}).get('style_selection')
    if isinstance(guidance_selection, dict) and guidance_selection.get('schema') == 'style-preset-selection/1':
        packet['style_selection'] = deepcopy(guidance_selection)
    else:
        packet['style_selection'] = freeze_selection(None, store.freeze_catalog())
    return 'unified_scene'


def bind_guidance(packet):
    if historical(packet):
        return packet
    if packet.get('applied_prompt_config') is not None:
        return packet
    guidance = packet.get('director_guidance') or {}
    frozen = guidance.get('style_selection')
    if isinstance(frozen, dict) and frozen.get('schema') == 'style-preset-selection/1':
        packet['style_selection'] = deepcopy(frozen)
    elif guidance.get('presentation') is not None:
        # Old guidance has no reliable preset version/full text. Preserve its
        # factual focus, but never resolve its choices against current latest.
        packet['unversioned_style_omitted'] = True
    return packet


def actor_parts(packet, model):
    if packet.get('applied_prompt_config') is not None:
        frozen = packet.get('style_selection') or {}
        result = PromptConfigStore.assemble_expression(packet['applied_prompt_config'], frozen.get('package_ids', []),
            model=model or '', purpose='runtime' if packet.get('runtime_round') else 'beat',
            presentation=frozen.get('presentation'))
        audit = result['metadata']
        guidance = packet.get('director_guidance') or {}
        audit.update(guidance_id=guidance.get('guidance_id'), guidance_revision=guidance.get('guidance_revision'),
                     guidance_config_basis=deepcopy((guidance.get('prompt_config_basis') or {}).get('binding')),
                     unversioned_style_omitted=bool(packet.get('unversioned_style_omitted')),
                     sections=deepcopy(result['sections']))
        return [section['text'] for section in result['sections']], audit
    frozen = packet.get('style_selection')
    if not isinstance(frozen, dict):
        raise StylePresetError('SELECTION_INVALID', '新演员请求缺少注册库冻结选择。')
    parts, audit = registry_actor_parts(frozen, model or '', 'runtime' if packet.get('runtime_round') else 'beat')
    guidance = packet.get('director_guidance') or {}
    audit.update(guidance_id=guidance.get('guidance_id'), guidance_revision=guidance.get('guidance_revision'),
                 unversioned_style_omitted=bool(packet.get('unversioned_style_omitted')))
    return parts, audit


def director_parts(mode, purpose, model, *, routing=True, catalog=None):
    if catalog is not None:
        if catalog.get('schema') == CATALOG_SCHEMA:
            summaries = [{k: deepcopy(entry.get(k)) for k in ('id', 'package_id', 'revision', 'name', 'purpose',
                          'prerequisites', 'readers', 'source_ids', 'source_refs', 'ref')} for entry in catalog['entries']]
            parts = ['本次应用配置的完整表达包目录：\n' + json.dumps(summaries, ensure_ascii=False, indent=2)]
            return parts, {'mode': 'toolbox', 'catalog_revision': catalog['revision'],
                           'config_event_id': catalog.get('config_event_id'), 'purpose': purpose,
                           'model': model, 'selection_unit': 'complete_package', 'empty_is_valid': True}
        parts, audit = registry_director_parts(catalog, model or '', purpose)
        return (parts if routing else parts[2:]), audit
    # Only pre-existing tasks lack a catalog. Do not retrofit latest into them.
    return legacy.director_parts(mode if mode in legacy.STYLES else 'default', purpose, model, routing=routing)


def validate_presentation(value, catalog=None):
    if value is None:
        return None
    if catalog is not None and catalog.get('schema') == CATALOG_SCHEMA:
        fields = {'schema', 'blocks', 'scale', 'length', 'narrative_stop'}
        if not isinstance(value, dict) or set(value) != fields or value.get('schema') != PRESENTATION_SCHEMA:
            raise StylePresetError('PRESENTATION_INVALID', 'presentation需要现有actor-presentation/1字段。')
        blocks = value.get('blocks')
        available = {x['id'] for x in catalog['entries']}
        if (not isinstance(blocks, list) or not all(isinstance(x, str) for x in blocks)
                or len(set(blocks)) != len(blocks) or any(x not in available for x in blocks)):
            raise StylePresetError('PRESENTATION_INVALID', '请从本任务应用目录选择完整包；空选择合法。')
        if (not isinstance(value['scale'], str) or not isinstance(value['length'], str)
                or value['scale'] not in catalog['scales'] or value['length'] not in catalog['length_bands']):
            raise StylePresetError('PRESENTATION_INVALID', '规模或篇幅不在本任务目录中。')
        if not isinstance(value['narrative_stop'], str) or not value['narrative_stop'].strip():
            raise StylePresetError('PRESENTATION_INVALID', '请给出本场实际停点。')
        return deepcopy(value)
    return (validate_registry_presentation(value, catalog) if catalog is not None
            else legacy.validate_presentation(value))


def guidance_summary(guidance):
    if not isinstance(guidance, dict):
        return guidance
    result = deepcopy(guidance)
    basis = result.get('prompt_config_basis')
    if isinstance(basis, dict):
        result['prompt_config_basis'] = {'binding': deepcopy(basis.get('binding')),
                                         'config': deepcopy(basis.get('config'))}
    frozen = result.pop('style_selection', None)
    if frozen:
        result['style_versions'] = [{'id': entry['id'], 'version': entry['version']} for entry in frozen['selected']]
    return result


def use_current_config(host, session, packet):
    """Explicit new interpretation of the same settled facts, never an exact retry."""
    for key in ('_historical_prompt', '_legacy_prompt_snapshot', 'replay_identity_rebound', 'style_replay',
                'style_selection', 'applied_prompt_config', 'unversioned_style_omitted'):
        packet.pop(key, None)
    applied = host.prompt_toolbox.get_applied_config(session)
    freeze(packet, host.rule('narrative_style'), host.style_presets, applied=applied)
    bind_guidance(packet)
    packet['style_replay'] = {'exact': False, 'source': 'current_applied_config', 'new_attempt': True}
    return packet['style_replay']


def prompt_packet(packet):
    result = deepcopy(packet)
    result.pop('_legacy_prompt_snapshot', None)
    result.pop('applied_prompt_config', None)
    result.pop('_historical_prompt', None)
    if historical(packet) and (packet.get('rules') or {}).get('narrative_style') != 'unified_scene':
        return legacy.prompt_packet(result)
    for key in ('style_selection', 'style_compatibility', 'unversioned_style_omitted', '_historical_prompt'):
        result.pop(key, None)
    result.setdefault('style', {}).pop('beat_sentences', None)
    if isinstance(result.get('director_guidance'), dict):
        guide = result['director_guidance']
        guide.pop('presentation', None)
        guide.pop('style_selection', None)
        if isinstance(guide.get('prompt_config_basis'), dict):
            basis = guide['prompt_config_basis']
            guide['prompt_config_basis'] = {'binding': deepcopy(basis.get('binding')),
                                           'config': deepcopy(basis.get('config'))}
        if packet.get('unversioned_style_omitted'):
            guide['style'] = ''
    return result


def actor_firewall_path(prompts_dir=None):
    if prompts_dir is not None:
        path = Path(prompts_dir) / 'actor_firewall.md'
        if path.is_file():
            return path
    return _PROMPTS_DIR / 'actor_firewall.md'


def protocol_base(base, firewall=None):
    """Keep authority/JSON sections; old prose/length sections are not expression."""
    lines, skipping = [], False
    for line in base.splitlines():
        heading = line.strip()
        if heading == '## 文风':
            break
        if heading == '## 长短':
            skipping = True
            continue
        if skipping and heading.startswith('## '):
            skipping = False
        if not skipping:
            lines.append(line)
    text = '\n'.join(lines)
    text = text.replace('这份底层提示词占主导；它后面接一小块"本拍场合"、一个句数带和一句氛围提示，三者只做补充。',
                        '本层保留事实、决定权、规则结算和JSON业务合同；表达与篇幅由本次冻结注册库选择装配。')
    text = text.replace('，句数不超过本拍句数带。', '。')
    text = text.replace('每句台词（英文加中文）自成一段', '同一人物同一话头的连续台词可合成一段')
    if firewall is None:
        firewall = actor_firewall_path().read_text(encoding='utf-8').strip()
    return (text.rstrip() + '\n\n## 人物与事实协议\n'
            '人物台词先英文后中文，npc_lines逐字摘录正文中的完整双语段落。'
            '角色卡说明演法，不授予新决定或机械行动；承接玩家已给的方向和明确授权。'
            'input.kind=scene_opening是系统载入现有场景，没有玩家行动需要补演。'
            '检定失败只取消该次本应取得的信息或优势，不抹去已经存在的现场。'
            + '\n\n' + firewall)


def occasion_protocol(name, combat_text=None, *, runtime_round=False):
    if name == 'combat':
        lead = '行动经济、命中、伤害、资源与轮次只承接引擎已经结算的事实。'
        if runtime_round:
            return (lead + '\n沿 runtime_round 的记录顺序写完本轮已结算的敌我行动与后果。'
                    '本轮正文结束后停在阅读，`stop.reason` 用 `none`，`awaiting` 用 `ada`。')
        if combat_text is None:
            combat_text = (_PROMPTS_DIR / 'occasion_combat.md').read_text(encoding='utf-8').strip()
        return (lead + '\n' + combat_text + '\n'
                '`pending_engine_results` 包含从玩家出手、敌我回合到当前停点的完整时序。'
                '逐次写齐敌我的命中、落空、已生效的伤害和倒地，按 `combat_step` 一招一段（每段 1–2 句短句，`\\n\\n` 空行隔开），'
                '不把连续几步动作或多个回合揉进同一大段，已经结算的动作直接写到结果。'
                '若有尚待掷的 `check.required`，保留该检定停点。引擎停在 `state_slice.combat.current` 的玩家回合时，'
                '另起短段交还下一次出手。战斗已结束则写收尾。')
    return {'dialogue': '人物依各自知情材料与授权回应，台词记录与正文段落保持一致。',
            'exploration': '当前位置、已知线索和实际抵达以权威材料为准，停在真实的下一决定点。'}[name]


def runtime_supplement(text, packet):
    if historical(packet):
        return legacy.runtime_supplement(text, packet)
    return text.replace('用短句组织这一轮的动作与人物反应', '叙述这一轮已结算的动作与人物反应')


# Explicit historical rendering helpers. Fresh requests always select unified_scene.
common_base = legacy.common_base
occasion_text = legacy.occasion_text
modular_occasion_text = legacy.modular_occasion_text
length_hint = legacy.length_hint
latest_expression = legacy.latest_expression

