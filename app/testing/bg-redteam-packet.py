"""BG independent packet probe: no NarratorService, no HTTP input, no model adapter."""
import json
import os
from pathlib import Path
import sys
import time

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
from service.host import Host
from service.narrator import PacketBuilder

root = REPO / 'app' / '.testdata-bg-redteam' / f'packet-{time.time_ns()}'
root.mkdir(parents=True)
host = Host(str(root), 'bg-packet-local-test-token', packs_builtin_dir=str(REPO / 'packs'))
passed = 0


def check(name, condition):
    global passed
    assert condition, name
    passed += 1
    print('[PASS]', name)


def make_packet():
    return PacketBuilder(host).build(host.session, {'payload': {'text': '仅构造材料包'}, 'event_id': 'bg-uncommitted-trigger'}, 'bg-no-call')


try:
    host.game_create({'game_id': 'bg-packet-a', 'module_id': 'stormwreck', 'request_id': 'bg-packet-a-create'})
    host.game_open({'game_id': 'bg-packet-a'})
    raw = {'tarot': {'cards': [{'card': 'RAW_MUST_STAY_OUT', 'orientation': 'Upright'}]}}
    base = {'sidebar_session_id': 'sb-packet-probe', 'draw_id': 'dr-0001', 'subject': 'Leon',
            'tools': ['tarot'], 'raw': raw, 'question': 'QUESTION_MUST_STAY_OUT',
            'asked_at': None, 'reading': {'reading_id': 'th-probe', 'text': 'READING_MUST_STAY_OUT',
                                        'pipeline': 'probe', 'call_ref': 'probe-t1'}, 'anchored_field': None}
    record = host.imports({**base, 'import_request_id': 'bg-packet-record', 'into': 'record', 'content': None})
    check('record-only adds no active packet material', make_packet()['active_constraints'] == [])
    sentence = {'attitude': '只采用这句态度', 'wants': '先看清现场'}
    receipt = host.imports({**base, 'import_request_id': 'bg-packet-constraint', 'into': 'constraint', 'content': sentence})
    packet = make_packet()
    serialized = json.dumps(packet, ensure_ascii=False)
    check('active packet carries exactly the translated content', len(packet['active_constraints']) == 1 and packet['active_constraints'][0]['content'] == sentence)
    check('raw reading and question are absent from complete packet', all(marker not in serialized for marker in ['RAW_MUST_STAY_OUT', 'READING_MUST_STAY_OUT', 'QUESTION_MUST_STAY_OUT']))
    check('no raw or reading key in active packet material', all(key not in packet['active_constraints'][0] for key in ['raw', 'reading', 'question']))
    host.constraint_expire(receipt['constraint_id'], {'request_id': 'bg-packet-expire'})
    past = make_packet()
    check('expired sentence leaves active material and enters past retrieval', past['active_constraints'] == [] and len([item for item in past['retrieved'] if item['kind'] == 'past_constraint']) == 1 and '只采用这句态度' in past['retrieved'][0]['text'])
    check('past retrieval still excludes symbols and reading', all(marker not in json.dumps(past, ensure_ascii=False) for marker in ['RAW_MUST_STAY_OUT', 'READING_MUST_STAY_OUT', 'QUESTION_MUST_STAY_OUT']))
    host.game_close()
    host.game_create({'game_id': 'bg-packet-b', 'module_id': 'stormwreck', 'request_id': 'bg-packet-b-create'})
    host.game_open({'game_id': 'bg-packet-b'})
    other = make_packet()
    check('another game inherits neither live content nor past retrieval', other['active_constraints'] == [] and other['retrieved'] == [])
    check('zero model call events', not any(event['type'] == 'model.call_recorded' for event in host.events_page()['events']))
    print(json.dumps({'passed': passed, 'model_calls': 0, 'input_requests': 0, 'data_dir': str(root)}, ensure_ascii=False))
finally:
    host.shutdown()
