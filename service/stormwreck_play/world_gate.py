"""Consume C fresh world authority plus real Host anchors; never rebuild HP."""
from copy import deepcopy
from service.combat_rules.validator import fingerprint

MATERIAL_FIELDS={"contract_version","scope","content_pin","party_fingerprint","mechanical_party_fingerprint","world_revision","world_fingerprint","transfer_anchor","latest_source","evidence_fingerprint"}
TRANSFER_FIELDS={"transfer_id","combat_id","runtime_content_pin","runtime_state_fingerprint","terminal_event_id","owner_request_id","owner_receipt_id","owner_result_fingerprint",
                 "clock_op_id","clock_receipt_id","clock_result_fingerprint","elapsed_catalogue_fingerprint","clock_consumption_fingerprint","clock_declaration_id","clock_before_seconds","clock_after_seconds"}
LATEST_FIELDS={"owner_kind","owner_receipt_id","owner_result_fingerprint","world_receipt_id","world_result_fingerprint","mechanical_party_fingerprint"}


def _b():
    from . import service
    return service


def _events(a):
    return [e for e in a.effective_events if type(e) is dict and e.get("game_id")==a.game_id and e.get("source")=="engine"]


def host_binding(material):
    if material['contract_version'] == 'common-world-party/2':
        origin=material['origin_source']
        return {'contract_version':'common-world-binding/2',**deepcopy(material['latest_source']),
            'world_revision':material['world_revision'],'world_fingerprint':material['world_fingerprint'],
            'origin_source_id':origin['source_id'],'origin_source_fingerprint':fingerprint(origin)}
    latest=material["latest_source"];anchor=material["transfer_anchor"]
    return {"contract_version":"common-world-binding/1",**deepcopy(latest),"world_revision":material["world_revision"],
            "world_fingerprint":material["world_fingerprint"],"transfer_id":anchor["transfer_id"],"runtime_state_fingerprint":anchor["runtime_state_fingerprint"]}


def validate_world(state,a,*,content_pin=None):
    """No record/world means legacy. A prior world binding cannot be erased."""
    b=_b();runtime_record=state.get("combat_runtime");world=state.get("common_world")
    if type(world) is dict and world.get('contract_version')=='common-world/3':
        from .world_gate_initial import validate_world as initial_world
        return initial_world(state,a,content_pin=content_pin)
    world2=type(world) is dict and world.get("contract_version")=="common-world/2"
    if world2:
        from .world_gate_v2 import validate_shape
        validate_shape(world,a)
    if runtime_record is None and world is None:
        def actual_runtime_marker(e):
            p=e.get("payload") or {}
            return p.get("world_binding") or p.get("clock_binding") or p.get("clock_operation_id") or (e.get("type")=="combat.runtime" and p.get("kind")=="combat_start" and type(p.get("runtime_revision")) is int)
        b._need(not any(actual_runtime_marker(e) for e in _events(a)),"WORLD_SOURCE_REQUIRED","原战斗或世界权威记录缺失；不能退回旧人物许可。")
        return None
    if runtime_record is not None:
        b._need(type(runtime_record) is dict and ((runtime_record.get("state") or {}).get("combat") or {}).get("phase")=="ended",
                "WORLD_RUNTIME_TRANSFER_REQUIRED","活战斗仍由其实际机械状态掌权，不能进入普通世界操作。")
    rows=a.world_parties
    b._need(type(rows) is tuple and len(rows)==1 and type(rows[0]) is dict and type(world) is dict,
            "WORLD_RUNTIME_TRANSFER_REQUIRED","需要实际C世界转移和当前人物来源，不能删除旧record或只给成功布尔。")
    material=rows[0]
    b._need(set(material)==MATERIAL_FIELDS and material.get("contract_version")=="common-world-party/1"
            and material.get("scope")=={"game_id":a.game_id,"branch_id":a.branch_id,"scene_id":a.scene_id}
            and material.get("party_fingerprint")==fingerprint(state.get("party"))
            and material.get("world_fingerprint")==fingerprint(world) and material.get("world_revision")==world.get("revision")
            and type(material.get("world_revision")) is int and material["world_revision"]>0
            and material.get("content_pin")==world.get("content_pin")
            and material.get("evidence_fingerprint")==fingerprint({k:v for k,v in material.items() if k!="evidence_fingerprint"})
            and world.get("contract_version")==("common-world/2" if world2 else "common-world/1") and world.get("scope")=={"game_id":a.game_id,"branch_id":a.branch_id},
            "WORLD_SOURCE_STALE","世界材料、当前party或规则原件已变化，请重新取真实C材料。")
    b._need(content_pin is None or content_pin==material["content_pin"],"WORLD_SOURCE_STALE","人物能力和世界来源来自不同规则版本。")
    anchor=material["transfer_anchor"];latest=material["latest_source"]
    b._need(type(anchor) is dict and set(anchor)==TRANSFER_FIELDS and anchor==world.get("transfer_anchor")
            and type(latest) is dict and set(latest)==LATEST_FIELDS and latest==world.get("latest_source")
            and latest.get("mechanical_party_fingerprint")==material.get("mechanical_party_fingerprint")
            and latest.get("owner_kind") in ("combat.runtime","world.runtime"),"WORLD_SOURCE_REQUIRED","世界转移或当前操作的固定来源不完整。")
    archived=(state.get("combat_runtime_archive") or {}).get(anchor["combat_id"])
    original=runtime_record if runtime_record is not None and runtime_record.get("combat_id")==anchor["combat_id"] else archived
    # C's transfer anchor names the terminal mechanical source. Current read
    # receipts may have advanced presentation while that source stays archived.
    for retained in (runtime_record,archived):
        if (type(retained) is dict and retained.get("combat_id")==anchor["combat_id"] and type(retained.get("state")) is dict
                and fingerprint(retained["state"])==anchor["runtime_state_fingerprint"]):
            original=retained
            break
    b._need(type(original) is dict and (runtime_record is None or runtime_record.get("combat_id")==anchor["combat_id"])
            and original.get("content_pin")==anchor["runtime_content_pin"] and type(original.get("state")) is dict,
            "WORLD_RUNTIME_TRANSFER_REQUIRED","原已终结战斗必须完整保留或合法归档，当前新战斗也必须先实际转移。")
    raw=original["state"];combat=raw.get("combat") or {}
    b._need(combat.get("combat_id")==anchor["combat_id"] and combat.get("phase")=="ended" and combat.get("pending_root_action_id") is None
            and not raw.get("pending_turn_hooks") and fingerprint(raw)==anchor["runtime_state_fingerprint"]
            and any(e.get("event_id")==anchor["terminal_event_id"] and (e.get("payload") or {}).get("type")=="combat_ended" for e in raw.get("events",[])),
            "WORLD_SOURCE_STALE","原终结战斗或未结流程与转移锚不一致。")
    from . import journey
    j,clock=journey._load(state,a)
    b._need(clock is not None and clock["declaration"]["id"]==world.get("clock_declaration_id") and clock["seconds"]==world.get("settled_clock_seconds"),
            "WORLD_TICK_REQUIRED","世界效果尚未与唯一时钟同步；不能手改结算秒数后继续。")
    clocks=[r["receipt"] for r in j["requests"].values() if r["receipt"]["receipt_id"]==anchor["clock_receipt_id"]]
    b._need(len(clocks)==1,"WORLD_SOURCE_REQUIRED","原转移缺少真实C时间回执。")
    receipt=clocks[0];source=receipt.get("owned_source") or {}
    b._need(source.get("kind")=="stormwreck.combat_elapsed/1" and source.get("combat_id")==anchor["combat_id"]
            and source.get("op_id")==anchor["clock_op_id"] and source.get("owner_request_id")==anchor["owner_request_id"]
            and source.get("owner_receipt_id")==anchor["owner_receipt_id"] and source.get("owner_result_fingerprint")==anchor["owner_result_fingerprint"]
            and source.get("runtime_state_fingerprint")==anchor["runtime_state_fingerprint"] and fingerprint(receipt)==anchor["clock_result_fingerprint"]
            and receipt["clock_before"]["seconds"]==anchor["clock_before_seconds"] and receipt["clock_after"]["seconds"]==anchor["clock_after_seconds"]
            and receipt["clock_after"]["declaration"]["id"]==anchor["clock_declaration_id"],
            "WORLD_SOURCE_REQUIRED","转移不是同一真实机械终结与时钟结果。")
    from .combat_time import consumed_combat_segments,SEGMENT_FIELDS
    consumed=consumed_combat_segments(state,a,anchor["combat_id"])
    catalogue=[{k:r[k] for k in SEGMENT_FIELDS} for r in consumed]
    b._need(fingerprint(consumed)==anchor["clock_consumption_fingerprint"] and fingerprint(catalogue)==anchor["elapsed_catalogue_fingerprint"],
            "WORLD_SOURCE_REQUIRED","原战斗的完整应计时间段与真实B消费原件不一致。")
    stored=world.get("receipts")
    b._need(type(stored) is list,"WORLD_SOURCE_REQUIRED","当前人物的世界结果原件缺失。")
    results=[r for r in stored if type(r) is dict and r.get("receipt_id")==latest["world_receipt_id"] and fingerprint(r)==latest["world_result_fingerprint"]]
    b._need(len(results)==1,"WORLD_SOURCE_REQUIRED","当前人物的世界结果原件缺失或不唯一。")
    result=results[0];current_clock=(result.get("source") or {}).get("clock_receipt")
    b._need(type(current_clock) is dict and any(row["receipt"]==current_clock for row in j["requests"].values())
            and result.get("contract_version") in (("common-world-receipt/3","common-world-receipt/5") if world2 and result.get('operation')=='transit'
                else ("common-world-receipt/2","common-world-receipt/5") if world2 and result.get('operation')=='tick'
                else ("common-world-receipt/2",) if world2 else ("common-world-receipt/1",)) and result.get("request_id")==current_clock.get("request_id")
            and result.get("scope")=={"game_id":a.game_id,"branch_id":current_clock.get("branch_id"),"scene_id":current_clock.get("commit_scene_id")},
            "WORLD_SOURCE_REQUIRED","当前世界结果须绑定原已耐久时钟回执与实际提交身份。")
    expected=host_binding(material)
    matches=[e for e in _events(a) if e.get("type")==latest["owner_kind"] and (e.get("payload") or {}).get("world_binding")==expected]
    b._need(len(matches)==1 and type(matches[0].get("seq")) is int and matches[0]["seq"]>0,
            "WORLD_SOURCE_REQUIRED","自seal不提供人物许可；还需要当前有效链的实际Host世界来源信封。")
    owner=matches[0]
    b._need(owner.get("branch_id")==current_clock["branch_id"] and owner.get("scene_id")==current_clock["commit_scene_id"]
            and owner.get("request_id")==current_clock["request_id"] and owner.get("engine_revision")==current_clock["source_revision"]+1,
            "WORLD_SOURCE_REQUIRED","当前世界所有者与原时钟不是同一次真实Host提交。")
    if world2:
        from .world_gate_v2 import validate_current_owner
        validate_current_owner(result,owner)
    return material
