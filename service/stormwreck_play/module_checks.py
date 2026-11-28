"""Closed reader of the proposed C check contract, pending actual producer run.

This validates source/result correspondence. C owns dice, tools, HP and spatial
resolution. A still must run C's actual mechanical validator before calling B.
"""
from copy import deepcopy
from service.combat_rules.validator import fingerprint
from . import world_operation_time as wt,module_operations as mo

RESULT_FIELDS=set('kind source_key actor_id target_id attempt_completed checks tool_uses hp_changes spatial_resolution'.split())
CHECK_FIELDS=set('check_id actor_id ability skill dc method tool_instance_id success total roll_refs'.split())
RULE_FIELDS=CHECK_FIELDS-{'success','total','roll_refs'}
TOOL_FIELDS=set('instance_id owner_actor_id kind name source_id source_pointer source_value_fingerprint owned'.split())
HP_FIELDS=set('actor_id source_key damage_type amount hp_before hp_after temp_before temp_after roll_refs'.split())
SPATIAL_FIELDS=set('kind object_id map_door_id before_state after_state before_spatial_fingerprint after_spatial_fingerprint'.split())
EVIDENCE_FIELDS=set('source_key target_id source_method checks tool_instances module_context source_row_fingerprint'.split())

def _b():
    from . import service
    return service

def read_result(state,a,mechanical,permission):
    b=_b();b._need(type(permission) is dict,'MODULE_CHECK_PERMISSION','需要本次实际人物的模组检查权限。')
    revision=permission.get('source_policy_sha256');m=wt._mechanical(mechanical,revision)
    b._need(m['operation_key']=='check','MODULE_CHECK_SOURCE','需要这次实际C固定检查原件。')
    preflight=mo.world_operation_preflight(state,a,option_id=mo._option_id(a,m['source_key']),policy_revision=revision)
    p=preflight['permission'];evidence=m['source_evidence'];result=m['result'];row=wt.allowed_for_policy(revision)[('check',m['source_key'])]
    b._need(permission==p==evidence.get('module_permission') and evidence.get('module_permission_fingerprint')==fingerprint(p)
        and evidence.get('actor_id')==p['actor_id'],'MODULE_CHECK_PERMISSION','实际C检查没有绑定同次重新核验的模组位置与个人线索。')
    original=evidence.get('check')
    b._need(type(original) is dict and set(original)==EVIDENCE_FIELDS and original['source_key']==m['source_key']
        and original['target_id']==p['target_id'] and original['source_method']==row['method']
        and original['source_row_fingerprint']==fingerprint(row) and original['module_context']==p['requirements']['facts'],
        'MODULE_CHECK_SOURCE','C检查原规则、实际对象或已固定对象状态与B来源不同。')
    b._need(type(result) is dict and set(result)==RESULT_FIELDS and result.get('kind')=='module_check'
        and result['source_key']==m['source_key'] and result['actor_id']==a.actor_id and result['target_id']==p['target_id']
        and result['attempt_completed'] is True,'MODULE_CHECK_RESULT','需要本次完整的真实检查结果，不能以source键或成功字样代替。')
    rows=result['checks'];rules=original['checks'];actors={p.actor_id for p in a.party}
    b._need(type(rows) is list and 0<len(rows)<=16 and type(rules) is list and len(rows)==len(rules)
        and all(type(r) is dict and set(r)==CHECK_FIELDS and type(r['check_id']) is str and bool(r['check_id'])
            and type(r['actor_id']) is str and r['actor_id'] in actors and type(r['success']) is bool
            and r['method'] in ('d20','jiaobei','manual') and type(r['roll_refs']) is list and all(type(v) is str and v for v in r['roll_refs'])
            and (type(r['total']) is int if r['method']=='d20' else r['total'] is None)
            and (type(r['dc']) is int if r['method']!='manual' else r['dc'] is None) for r in rows)
        and len({r['check_id'] for r in rows})==len(rows)
        and [{k:r[k] for k in RULE_FIELDS} for r in rows]==rules,
        'MODULE_CHECK_RESULT','检查的实际人物、方法、源DC、原骰引用或命名子结果不完整。')
    tools=original['tool_instances'];uses=result['tool_uses']
    b._need(type(tools) is list and all(type(t) is dict and set(t)==TOOL_FIELDS and type(t['owner_actor_id']) is str and t['owner_actor_id'] in actors and t['owned'] is True
        and all(type(t[k]) is str and t[k] for k in TOOL_FIELDS-{'owned'}) for t in tools)
        and len({t['instance_id'] for t in tools})==len(tools) and type(uses) is list
        and all(type(i) is str and i in {t['instance_id'] for t in tools} for i in uses) and len(set(uses))==len(uses),
        'MODULE_CHECK_TOOL_SOURCE','工具使用须逐项指向实际归属人物的完整器具来源。')
    if any(req in row.get('requires',[]) for req in ('actual_sharp_implement','actual_thieves_tools')):
        b._need(bool(uses),'MODULE_CHECK_TOOL_SOURCE','本条来源要求真实工具，声明能行动或布尔成功不提供器具。')
    hp=result['hp_changes']
    b._need(type(hp) is list and all(type(x) is dict and set(x)==HP_FIELDS and type(x['actor_id']) is str and x['actor_id'] in actors
        and all(type(x[k]) is int and x[k]>=0 for k in ('amount','hp_before','hp_after','temp_before','temp_after'))
        and type(x['roll_refs']) is list and all(type(v) is str and v for v in x['roll_refs']) for x in hp),
        'MODULE_CHECK_HP_SOURCE','实际陷阱伤害须保留C的数值与原骰来源，B不计算HP。')
    sr=result['spatial_resolution']
    b._need(type(sr) is dict and set(sr)==SPATIAL_FIELDS and sr['object_id']==p['target_id'],
        'MODULE_CHECK_SPATIAL_SOURCE','固定对象与实际空间结果不一致。')
    return {'mechanical':m,'permission':p,'row':deepcopy(row),'result':deepcopy(result),
        'checks':{r['check_id']:deepcopy(r) for r in rows}}
