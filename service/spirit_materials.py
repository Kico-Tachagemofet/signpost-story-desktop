"""Available, source-bound symbols. Completeness describes coverage, not permission."""
from copy import deepcopy

TOOLS = ('tarot', 'supplement', 'astro', 'wordcards', 'yijing', 'jiaobei', 'lenormand')
CORE = ('tarot', 'astro', 'wordcards', 'yijing')


def _need(ok, detail):
    if not ok:
        raise ValueError(detail)


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def validate_raw(tool, raw):
    _need(tool in TOOLS and isinstance(raw, dict) and bool(raw), '材料需要已登记的工具和非空原始记录。')
    if tool in ('tarot', 'supplement'):
        cards = raw.get('cards' if tool == 'tarot' else 'supplements')
        _need(isinstance(cards, list) and bool(cards), '牌记录中没有实际牌。')
        seen = set()
        for card in cards:
            _need(isinstance(card, dict) and type(card.get('position')) in (int, str) and str(card['position']).strip() and _text(card.get('card'))
                  and card.get('orientation') in ('Upright', 'Reversed'), '牌名、实际位置和已确认方向需要完整记录。')
            key = (str(card['position']), card['card'])
            _need(key not in seen, '同一来源中的牌记录重复。')
            seen.add(key)
        if tool == 'tarot':
            _need(len({str(card['position']) for card in cards}) == len(cards), '主牌位置不能重复。')
    elif tool == 'astro':
        _need(all(_text(raw.get(key)) for key in ('planet', 'sign', 'house')), '星骰需保留实际行星、星座与宫位。')
    elif tool == 'wordcards':
        cards = raw.get('cards') or raw.get('words')
        _need(isinstance(cards, list) and cards and all(_text(card if isinstance(card, str) else card.get('text')
              if isinstance(card, dict) else None) for card in cards), '字卡需保留实际原文。')
    elif tool == 'yijing':
        _need(isinstance(raw.get('hexagram'), dict) and _text(raw['hexagram'].get('name')), '易经需保留实际本卦。')
        if raw.get('changed_hexagram') is not None:
            _need(isinstance(raw['changed_hexagram'], dict) and _text(raw['changed_hexagram'].get('name')), '已有之卦需保留实际卦名。')
        if raw.get('changing_line') is not None:
            _need(isinstance(raw['changing_line'], dict), '已有动爻需保留原始结构。')
    elif tool == 'jiaobei':
        _need(raw.get('result') in ('HOLY_CUP', 'LAUGHING_CUP', 'YIN_CUP'), '筊杯结果不在已登记的原始结果内。')
        if 'cup1' in raw or 'cup2' in raw:
            cups = (raw.get('cup1'), raw.get('cup2'))
            _need(all(cup in ('Yin', 'Yang') for cup in cups), '筊杯需保留实际两面结果。')
            expected = 'HOLY_CUP' if cups[0] != cups[1] else 'LAUGHING_CUP' if cups[0] == 'Yang' else 'YIN_CUP'
            _need(raw['result'] == expected, '筊杯原始两面与结果不对应，不能替换为另一种结果。')
    elif tool == 'lenormand':
        _need(isinstance(raw.get('cards'), list) and raw['cards'] and all(_text(card) for card in raw['cards']),
              '雷诺曼需保留实际牌名。')
    return deepcopy(raw)


def snapshot(group):
    """Freeze only completed sources already owned by the service event log."""
    _need(isinstance(group, dict) and _text(group.get('draw_id')) and _text(group.get('sidebar_session_id')),
          '解读材料需要实际会话与来源记录。')
    original_items = group.get('items') or []
    _need(isinstance(original_items, list) and all(isinstance(item, dict) for item in original_items), '材料条目需要为结构化原始记录。')
    components = group.get('component_draw_ids') or {}
    _need(isinstance(components, dict), '聚合来源需要保留各工具的实际抽取标识。')
    items = [deepcopy(item) for item in original_items if item.get('status') == 'completed']
    _need(bool(items), '这一组没有可靠完成的材料；不会自动补抽。')
    raw, sources = {}, {}
    for item in items:
        tool = item.get('tool')
        _need(_text(tool), '材料工具键需要为已登记的字符串。')
        _need(tool not in raw, '同一材料快照不能包含两份同工具来源。')
        raw[tool] = validate_raw(tool, item.get('raw'))
        draw_id = components.get(tool) or group['draw_id']
        _need(_text(draw_id) and isinstance(item.get('formatted') or '', str), '实际来源标识与符号正文需要为字符串。')
        sources[tool] = {'source_ref': f"symbol:{group['sidebar_session_id']}:{draw_id}:{tool}",
                         'draw_id': draw_id, 'raw': deepcopy(raw[tool]), 'formatted': item.get('formatted') or ''}
    if 'supplement' in raw:
        parent = next(item for item in items if item['tool'] == 'supplement').get('parent_tarot_id')
        _need('tarot' in raw and parent == sources['tarot']['draw_id'], '补牌需对应这份快照中的真实主牌来源。')
        positions = {str(card['position']) for card in raw['tarot']['cards']}
        _need(all(str(card['position']) in positions for card in raw['supplement']['supplements']), '补牌父位不属于当前主牌。')
    missing = [tool for tool in CORE if tool not in raw]
    required = {str(card['position']) for card in (raw.get('tarot') or {}).get('cards') or []
                if card.get('is_miracle') or str(card.get('card', '')).endswith('of Miracles')}
    covered = {str(card['position']) for card in (raw.get('supplement') or {}).get('supplements') or []}
    if required - covered:
        missing.append('supplement')
    present = [tool for tool in TOOLS if tool in raw]
    return {**deepcopy(group), 'items': items, 'raw': raw, 'present': present, 'missing': missing,
            'complete': not missing, 'sources': sources,
            'coverage': {'present': present, 'missing': missing, 'partial': bool(missing), 'complete': not missing,
                         'missing_supplement_positions': sorted(required - covered)}}
