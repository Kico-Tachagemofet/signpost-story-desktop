"""Finite B reader for an actual installed author world, without a fake battle."""
from service.combat_rules.validator import fingerprint

ORIGIN_FIELDS = set('contract_version source_id kind request_id scope content_pin fixture_id location_id room_id author_source party_fingerprint clock_receipt'.split())


def validate_world(state, a, *, content_pin=None):
    from . import service as b, journey
    from .world_gate import MATERIAL_FIELDS, LATEST_FIELDS, host_binding, _events
    from .world_gate_v2 import validate_shape, validate_current_owner
    from .initial_world import FIXTURES
    world = state['common_world']; validate_shape(world, a)
    runtime = state.get('combat_runtime')
    b._need(runtime is None or (runtime.get('state') or {}).get('combat', {}).get('phase')=='ended',
        'WORLD_RUNTIME_TRANSFER_REQUIRED','活战斗仍掌握自己的真实演员，先收束再进行世界动作。')
    rows = a.world_parties
    b._need(type(rows) is tuple and len(rows)==1, 'WORLD_SOURCE_REQUIRED', '需要C实际导出的作者初始世界材料。')
    m=rows[0]; origin=world['origin_source']; latest=world['latest_source']
    b._need(type(m) is dict and set(m)==(MATERIAL_FIELDS-{'transfer_anchor'})|{'origin_source'}
        and m.get('contract_version')=='common-world-party/2' and m.get('scope')=={'game_id':a.game_id,'branch_id':a.branch_id,'scene_id':a.scene_id}
        and m.get('party_fingerprint')==fingerprint(state.get('party')) and m.get('world_fingerprint')==fingerprint(world)
        and m.get('world_revision')==world['revision'] and m.get('content_pin')==world['content_pin']
        and m.get('evidence_fingerprint')==fingerprint({k:v for k,v in m.items() if k!='evidence_fingerprint'})
        and m.get('origin_source')==origin and m.get('latest_source')==latest
        and type(latest) is dict and set(latest)==LATEST_FIELDS
        and latest.get('mechanical_party_fingerprint')==m.get('mechanical_party_fingerprint')
        and (content_pin is None or content_pin==m['content_pin']), 'WORLD_SOURCE_STALE', '当前C世界材料与实际人物、来源或安装身份不一致。')
    b._need(type(origin) is dict and set(origin)==ORIGIN_FIELDS and origin.get('contract_version')=='common-world-initial-source/1'
        and origin.get('kind')=='author_initial' and origin.get('fixture_id') in FIXTURES
        and origin.get('content_pin')==world['content_pin']
        and origin.get('party_fingerprint')==fingerprint(world['transfer_party_source'])
        and (state.get('campaign') or {}).get('author_initial_source')==origin.get('author_source'),
        'WORLD_SOURCE_REQUIRED','初始作者来源、真实初始party与当前保留声明必须完整。')
    events=_events(a); initial=world['receipts'][0]; clock0=origin['clock_receipt']
    starts=[e for e in events if e.get('type')=='world.runtime' and (e.get('payload') or {}).get('receipt')==initial]
    b._need(len(starts)==1 and starts[0]['payload'].get('initial_source')==origin
        and starts[0]['payload'].get('clock_binding')==clock0.get('owned_source')
        and initial['source']=={'initial_source':origin}, 'WORLD_SOURCE_REQUIRED','初始世界须有同次真实C源信封。')
    j,clock=journey._load(state,a)
    b._need(clock is not None and clock['seconds']==world['settled_clock_seconds']
        and clock['declaration']['id']==world['clock_declaration_id']
        and any(row['receipt']==clock0 for row in j['requests'].values()),
        'WORLD_TICK_REQUIRED','作者世界仍须与真实唯一钟及其原零秒声明配对。')
    initial_clocks=[e for e in events if e.get('type')=='engine.journey' and e.get('payload',{}).get('receipt')==clock0]
    b._need(len(initial_clocks)==1 and all(starts[0].get(k)==initial_clocks[0].get(k) for k in
        ('game_id','branch_id','scene_id','request_id','engine_revision')) and starts[0]['request_id']==origin['request_id'],
        'WORLD_SOURCE_REQUIRED','作者首世界和原B零秒钟须同一Host提交。')
    final=world['receipts'][-1]
    current_clock=final['source']['initial_source']['clock_receipt'] if final['operation']=='initial_author' else final['source']['clock_receipt']
    b._need(any(row['receipt']==current_clock for row in j['requests'].values()),
        'WORLD_SOURCE_REQUIRED','当前作者世界结果缺少实际耐久B钟。')
    expected=host_binding(m)
    owners=[e for e in events if e.get('type')==latest['owner_kind'] and (e.get('payload') or {}).get('world_binding')==expected]
    b._need(len(owners)==1 and owners[0].get('request_id')==current_clock['request_id']
        and owners[0].get('scene_id')==current_clock['commit_scene_id'] and owners[0].get('branch_id')==current_clock['branch_id']
        and owners[0].get('engine_revision')==current_clock['source_revision']+1,
        'WORLD_SOURCE_REQUIRED','当前世界绑定须指向同修订真实Host信封。')
    validate_current_owner(final,owners[0])
    return m
