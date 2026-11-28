"""Actor-owned choices among server-frozen, actually legal world options.

This protocol chooses one option or a reply. It never resolves mechanics, time,
source permission, payment, profile selection or the outcome of a check.
"""
from copy import deepcopy
import hashlib
import json

from service.combat_rules.validator import strict_loads

SCHEMA = 'companion-world-choice/1'


class ChoiceError(ValueError):
    def __init__(self, code, detail):
        super().__init__(detail)
        self.code, self.detail = code, detail


def need(ok, detail):
    if not ok: raise ChoiceError('COMPANION_WORLD_OUTPUT', detail)


def digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        separators=(',', ':'), allow_nan=False).encode('utf8')).hexdigest()


def validate_choice(raw, packet):
    try:
        result = strict_loads(raw)
        fields = {'schema', 'actor_id', 'source_event_id', 'disposition', 'reply', 'option_id'}
        need(type(result) is dict and fields <= set(result) <= fields | {'inputs'},
            '本人选择需要当前版本的完整字段。')
        need(result['schema'] == SCHEMA and type(result['actor_id']) is str
             and result['actor_id'] == packet['actor_id'], '选择须属于当前这位同伴。')
        need(type(result['source_event_id']) is str
             and result['source_event_id'] == packet['request']['source_event_id'],
             '回应须绑定这一次真实请求，不能换成旧话。')
        need(type(result['reply']) is str and 0 < len(result['reply']) <= 1500
             and result['reply'].strip() == result['reply'] and '\x00' not in result['reply'],
             '请保留本人明确而完整的回应。')
        options = {row['option_id'] for row in packet['options']}
        requested = packet['request']['requested_option_id']
        need(requested in options, '原请求缺少真正可选的已知动作。')
        disposition = result['disposition']
        need(disposition in ('accept', 'decline', 'alternative', 'clarify'), '须明确接受、拒绝、另提办法或补充问题。')
        if disposition == 'accept':
            need(result['option_id'] == requested, '接受只选择原请求的那一个合法办法。')
        elif disposition == 'alternative':
            need(type(result['option_id']) is str and result['option_id'] in options
                 and result['option_id'] != requested, '替代办法须是他本人当前另一项合法选择。')
        else:
            need(result['option_id'] is None, '拒绝或补充问题不包含假已执行动作。')
        if 'inputs' in result:
            selected = next((row for row in packet['options'] if row['option_id'] == result['option_id']), {})
            schema = selected.get('input_schema')
            values = result['inputs']
            need(disposition in ('accept', 'alternative') and schema == {
                'label': {'type': 'string', 'min_length': 1, 'max_length': 80}}
                and (selected.get('command') or {}).get('action') == 'create_identity'
                and type(values) is dict and set(values) == {'label'} and type(values['label']) is str
                and 0 < len(values['label']) <= 80 and values['label'].strip() == values['label']
                and '\x00' not in values['label'], '只有本人已选的假身份动作可以附自己的简短名称。')
        return deepcopy(result)
    except ChoiceError:
        raise
    except (ValueError, TypeError, KeyError) as exc:
        raise ChoiceError('COMPANION_WORLD_OUTPUT', '本人选择的结构或来源身份不完整。') from exc
