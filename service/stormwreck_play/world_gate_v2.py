"""Closed C3 world/2 source reader. Actual C owns mechanical validation.

This module consumes server-produced material and original B-clock receipts;
it neither replays HP/effects nor grants permission from a self-seal alone.
"""
from service.combat_rules.validator import fingerprint

WORLD_FIELDS=set('contract_version runtime_version execution_profile content_pin scope revision transfer_anchor transfer_party_source baseline_conditions effects receipts latest_source settled_clock_seconds clock_declaration_id scene_source spatial'.split())
RECEIPT_FIELDS=set('contract_version receipt_id operation scope request_id source rolls result'.split())
RESULT_FIELDS=set('mechanical_party_fingerprint effects_fingerprint baseline_fingerprint settled_clock_seconds clock_declaration_id'.split())

def _b():
    from . import service
    return service

def validate_shape(world,a):
    b=_b()
    initial = type(world) is dict and world.get('contract_version') == 'common-world/3'
    b._need(type(world) is dict and set(world)==((WORLD_FIELDS-{'transfer_anchor'})|{'origin_source'} if initial else WORLD_FIELDS)
        and world.get('contract_version') in ('common-world/2','common-world/3') and world.get('runtime_version')=='2.2.0'
        and world.get('execution_profile')=='common.dual_space.v3'
        and world.get('scope')=={'game_id':a.game_id,'branch_id':a.branch_id}
        and type(world.get('revision')) is int and 1<=world['revision']<=4096
        and type(world.get('receipts')) is list and len(world['receipts'])==world['revision'],
        'WORLD_SOURCE_REQUIRED','需要实际C3世界2的完整、同局分支和有界原件。')
    seen=set()
    for index,receipt in enumerate(world['receipts']):
        b._need(type(receipt) is dict and set(receipt)==RECEIPT_FIELDS
            and (receipt.get('contract_version') == 'common-world-receipt/4' if receipt.get('operation') == 'initial_author'
                else receipt.get('contract_version') in ('common-world-receipt/3','common-world-receipt/5') if receipt.get('operation')=='transit'
                else receipt.get('contract_version') in ('common-world-receipt/2','common-world-receipt/5') if receipt.get('operation')=='tick'
                else receipt.get('contract_version')=='common-world-receipt/2')
            and type(receipt.get('request_id')) is str and receipt['request_id'] not in seen
            and type(receipt.get('scope')) is dict and set(receipt['scope'])=={'game_id','branch_id','scene_id'}
            and receipt['scope']['game_id']==a.game_id and receipt['scope']['branch_id']==a.branch_id
            and type(receipt.get('source')) is dict and type(receipt.get('result')) is dict and set(receipt['result'])==RESULT_FIELDS,
            'WORLD_SOURCE_REQUIRED','世界2原回执的闭合字段、顺序或提交身份不完整。')
        seen.add(receipt['request_id'])
        operation=receipt['operation'];source=receipt['source']
        fields={'transfer':{'transaction','clock_receipt','consumed_segments'},
            'tick':{'before_world_fingerprint','clock_receipt'},
            'transit':{'before_world_fingerprint','clock_receipt','position_source'},
            'operation':{'before_world_fingerprint','clock_receipt','mechanical'}, 'initial_author':{'initial_source'}}
        expected = fields.get(operation, set())
        if receipt['contract_version'] == 'common-world-receipt/5':
            expected = expected | {'frame'}
            b._need(type(source.get('frame')) is dict and source['frame'].get('contract_version') == 'common-world-action-frame/1'
                and source['frame'].get('status') == 'completed', 'WORLD_SOURCE_REQUIRED', '新tick保存完整C已完成前缀与原本人回应。')
        b._need(operation in fields and set(source)==expected
            and (index!=0 or operation==('initial_author' if initial else 'transfer'))
            and (operation!='initial_author' or initial and index==0),
            'WORLD_SOURCE_REQUIRED','世界2只读取已实现的首次转移、时钟结算或世界动作来源。')
        clock=source['initial_source']['clock_receipt'] if operation == 'initial_author' else source['clock_receipt']
        b._need(type(clock) is dict and receipt['request_id']==clock.get('request_id')
            and receipt['scope']=={'game_id':clock.get('game_id'),'branch_id':clock.get('branch_id'),'scene_id':clock.get('commit_scene_id')}
            and receipt['result']['settled_clock_seconds']==(clock.get('clock_after') or {}).get('seconds')
            and receipt['result']['clock_declaration_id']==((clock.get('clock_after') or {}).get('declaration') or {}).get('id'),
            'WORLD_SOURCE_REQUIRED','世界2结果须对应同一次B钟原回执和明确采用的时刻。')
        if operation=='transit':
            from .world_transit import validate_source
            validate_source(a,receipt)
        if operation=='operation':
            from . import world_operation_time as wt
            m=wt._mechanical(source['mechanical']);s=wt.owner_binding(clock.get('owned_source'))
            b._need(s['scope']==m['scope']==receipt['scope'] and s['owner_request_id']==m['request_id']
                and s['owner_receipt_id']==m['transaction_id'] and s['owner_result_fingerprint']==fingerprint(m)
                and s['source_evidence_fingerprint']==fingerprint(m['source_evidence'])
                and s['operation_key']==m['operation_key'] and s['source_key']==m['source_key']
                and s['duration_seconds']==m['duration_seconds']==clock.get('duration_seconds')
                and source['before_world_fingerprint']==m['before_world_fingerprint'],
                'WORLD_SOURCE_REQUIRED','世界2动作与完整C机械原件、固定来源及一次耗时不一致。')
    final=world['receipts'][-1];latest=world['latest_source'];operation=final['operation']
    b._need(latest.get('world_receipt_id')==final['receipt_id'] and latest.get('world_result_fingerprint')==fingerprint(final)
        and latest.get('mechanical_party_fingerprint')==final['result']['mechanical_party_fingerprint'],
        'WORLD_SOURCE_REQUIRED','当前世界材料没有指向实际最后一个世界2结果。')
    owner=(final['source']['initial_source'] if operation=='initial_author' else final['source']['transaction']
        if operation=='transfer' else final['source']['mechanical'] if operation=='operation' else final)
    owner_id=owner.get('transaction_id') if operation in ('transfer','operation') else final['receipt_id']
    b._need(latest.get('owner_kind')==('combat.runtime' if operation=='transfer' else 'world.runtime')
        and latest.get('owner_receipt_id')==owner_id and latest.get('owner_result_fingerprint')==fingerprint(owner),
        'WORLD_SOURCE_REQUIRED','世界2所有者与机械原件或世界结算原件不一致。')

def validate_current_owner(result,owner):
    if result['operation']=='transfer':return
    b=_b();payload=owner.get('payload') or {}
    schema = ('common-world-event/4' if result['operation']=='initial_author' else 'common-world-event/5'
        if result['contract_version']=='common-world-receipt/5' else 'common-world-event/3'
        if result['operation']=='transit' else 'common-world-event/2')
    b._need(payload.get('schema')==schema
        and payload.get('receipt')==result
        and payload.get('kind')==('world_operation' if result['operation']=='operation' else result['operation']),
        'WORLD_SOURCE_REQUIRED','当前世界2结果须出现在实际所有者信封中。')
    if result['operation']=='operation':
        b._need(payload.get('mechanical_proposal')==result['source']['mechanical']
            and payload.get('clock_binding')==result['source']['clock_receipt']['owned_source'],
            'WORLD_SOURCE_REQUIRED','实际世界动作信封缺少原机械结果与同次唯一钟绑定。')
    if result['operation']=='initial_author':
        b._need(payload.get('initial_source')==result['source']['initial_source'],
            'WORLD_SOURCE_REQUIRED','初始作者世界须保存原完整C初始来源。')
