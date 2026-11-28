"""Actual owned tools/consumables. Initial author items are creation-only data."""
from copy import deepcopy
from .contracts import need, identity, exact


def author_fixture_spec(pack,*,fixture_id):
    adopted=pack.source_material.get('world_spells_passives')
    need(adopted is not None and fixture_id in adopted['author_fixtures'],'AUTHOR_FIXTURE','One installed finite author initial source required')
    return {'contract_version':'common-author-fixture-source/1','fixture_id':fixture_id,
        'adoption_id':adopted['adoption_id'],'definition':deepcopy(adopted['author_fixtures'][fixture_id])}


def initial_inventory(party,pack,*,fixture_id):
    spec=author_fixture_spec(pack,fixture_id=fixture_id)
    need(spec['definition']['kind']=='initial_inventory','AUTHOR_FIXTURE','This declaration supplies initial items')
    result=deepcopy(party)
    need(all('owned_items' not in u for u in result.values()),'INITIAL_ITEMS_ALREADY_BOUND','Initial inventory is applied once during new-game creation')
    from service import party_control
    owners=[]
    for row in spec['definition']['items']:
        if row['owner_name'] not in owners:owners.append(row['owner_name'])
    canonical=party_control.canonical_names(owners)
    need(len(result)==len(canonical),'AUTHOR_FIXTURE','This initial inventory supplies the actual selected party')
    seat=party_control.canonical_map(list(result),canonical)
    actual={canonical_name: actual_name for actual_name, canonical_name in seat.items()}
    for row in spec['definition']['items']:
        unit=result[actual[row['owner_name']]];aid=unit['entity_id']
        item={**deepcopy(row),'item_instance_id':identity('common.initial.item',[fixture_id,aid,row['key']]),
            'owner_id':aid,'initial_source':{'fixture_id':fixture_id,'adoption_id':spec['adoption_id']}}
        unit.setdefault('owned_items',[]).append(item)
    return result


def _selected_card(unit,pack):
    card=unit.get('combat_card')
    if type(card) is dict and card.get('custom') is True:return None
    party=(pack.source_material.get('selected_party') or {}).get('party') or {}
    selected=party.get(unit['entity_id'])
    return selected if type(selected) is dict else None


def owned(unit,pack):
    result=deepcopy(unit.get('owned_items') or []);selected=_selected_card(unit,pack)
    card=unit.get('combat_card') if type(unit.get('combat_card')) is dict else {}
    gear=list(selected.get('gear') or []) if selected is not None else list(card.get('gear') or [])
    source_ref=('selected-party.json#/party/'+unit['entity_id']+'/gear' if selected is not None
        else 'character-instance:'+str(card.get('character_id'))+'@'+str(card.get('revision')))
    for label,key in (('盗贼工具','thieves_tools'),('易容工具','disguise_kit')):
        if label not in gear:continue
        iid=unit['entity_id']+'.tool.'+key
        if any(r['item_instance_id']==iid for r in result):continue
        result.append({'item_instance_id':iid,'owner_id':unit['entity_id'],'kind':'tool','key':key,'label':label,'quantity':1,
            'source_ref':source_ref,'source_pointer':'equipment5e.json#/tools/'+label})
    need(len({r['item_instance_id'] for r in result})==len(result) and all(r['owner_id']==unit['entity_id']
         and type(r['quantity']) is int and r['quantity']>=0 and r.get('source_ref') for r in result),
        'OWNED_ITEM_SOURCE','Actual unique owned item instances and quantities required')
    return result


def require_item(unit,pack,iid,kind=None,key=None):
    item=next((r for r in owned(unit,pack) if r['item_instance_id']==iid),None)
    need(item is not None and item['quantity']>0 and (kind is None or item['kind']==kind) and (key is None or item['key']==key),
        'OWNED_ITEM_REQUIRED','The actual held source item or remaining material is missing')
    return item


def consume(unit,pack,iid,amount=1):
    actual=require_item(unit,pack,iid);need(actual['quantity']>=amount,'OWNED_ITEM_REQUIRED','Actual remaining item quantity is insufficient')
    found=next((r for r in unit.get('owned_items',[]) if r['item_instance_id']==iid),None)
    need(found is not None,'ITEM_NOT_CONSUMABLE','This actual item source has no consumable inventory')
    before=found['quantity'];found['quantity']-=amount
    return {'item_instance_id':iid,'before_quantity':before,'after_quantity':found['quantity'],'amount':amount}
