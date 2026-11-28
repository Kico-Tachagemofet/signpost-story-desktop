"""Read frozen author inputs and preserve source / approved-author provenance."""
import hashlib
import json

from . import ROOT,AUTHOR,MAP_IDS,APPROVED_RULES,APPROVED_SPACE


def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))


def write(path,value):
    path=path.resolve()
    if not path.is_relative_to(ROOT):raise ValueError('Output is outside K4C scope')
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def verify_inputs():
    from service.combat_space.scene import verify_contract
    from service.combat_space.probes.implementation_manifest import snapshot
    verify_contract(APPROVED_RULES)
    actual=snapshot()
    if actual['snapshot_sha256']!=APPROVED_SPACE:raise ValueError('Approved BQ source snapshot changed')
    records=[]
    for group,rows,root in [('source',read(AUTHOR/'source/input-fingerprints.json')['inputs'],None),
                            ('author_core',read(AUTHOR/'evidence/deliverable-fingerprints.json'),AUTHOR)]:
        for row in rows:
            from pathlib import Path
            p=(root/row['path']) if root else Path(row['path'])
            raw=p.read_bytes();digest=hashlib.sha256(raw).hexdigest()
            if digest!=row['sha256'] or len(raw)!=row['bytes']:raise ValueError('Frozen input changed: '+str(p))
            records.append({'group':group,'path':str(p),'bytes':len(raw),'sha256':digest})
    return {'ok':True,'approved_rules':APPROVED_RULES,'approved_space':APPROVED_SPACE,
            'source_count':sum(r['group']=='source' for r in records),
            'author_core_count':sum(r['group']=='author_core' for r in records),'files':records}


def author_data(map_id):
    if map_id not in MAP_IDS:raise ValueError('Unknown map')
    return read(AUTHOR/'geometry'/f'{map_id}.author.json'),read(AUTHOR/'author-proposed'/f'{map_id}.json')


if __name__=='__main__':
    result=verify_inputs();write(ROOT/'evidence/input-verification.json',result)
    print(json.dumps({k:v for k,v in result.items() if k!='files'},ensure_ascii=True))
