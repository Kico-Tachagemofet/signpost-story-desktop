"""M3d scope validation; all callers hold Host.lock, no event/file writes here."""
def scope_of(session):
    return {"game_id": session.game_id, "branch_id": session.branch_id,
            "session_id": session.session_id}


def validate_scope(session, supplied, request_id=None):
    from .host import HostError
    if not isinstance(supplied, dict) or any(
            not isinstance(supplied.get(k), str) or not supplied[k].strip()
            for k in ("game_id", "branch_id", "session_id")):
        raise HostError("VALIDATION", 422, "缺少完整记忆作用域，请重新打开记忆页", request_id=request_id)
    actual = scope_of(session)
    if any(supplied[k] != actual[k] for k in actual):
        raise HostError("MEMORY_SCOPE_CHANGED", 409, "当前游戏或分支已变化，请重新打开记忆页", request_id=request_id)
    return actual


def validate_view_target(session, game_id=None, branch_id=None):
    from .host import HostError
    if game_id is None and branch_id is None:
        return
    if not all(isinstance(x, str) and x.strip() for x in (game_id, branch_id)):
        raise HostError("VALIDATION", 422, "读取记忆时需要完整的游戏与分支")
    if game_id != session.game_id or branch_id != session.branch_id:
        raise HostError("MEMORY_SCOPE_CHANGED", 409, "当前游戏或分支已变化，请重新打开记忆页")


def read_only(session):
    import dnd_hub
    return int(session.meta.get("state_schema") or 0) > dnd_hub.STATE_SCHEMA


def require_writable(session, request_id=None):
    from .host import HostError
    if read_only(session):
        raise HostError("SCHEMA_AHEAD", 409, "这一局由更新的版本保存，只能回看", request_id=request_id)


def receipt_key(scope, request_id):
    return ("repair-ui", scope["session_id"], scope["game_id"], scope["branch_id"], request_id)


def repair_operation(body, request_id=None):
    """Normalize the operation the caller selected, without consulting mutable plans."""
    from .host import HostError
    intent = body.get("intent", "repair")
    targets = body.get("target_page_ids")
    if intent not in ("repair", "clear_empty"):
        raise HostError("VALIDATION", 422, "记忆操作需要明确的修复或清空意图", request_id=request_id)
    if intent == "repair":
        if targets is not None and targets != []:
            raise HostError("VALIDATION", 422, "修复操作不能指定清空目标", request_id=request_id)
        return {"intent": "repair"}
    if not isinstance(targets, list) or not targets or any(
            not isinstance(page_id, str) or not page_id.strip() for page_id in targets):
        raise HostError("VALIDATION", 422, "清空操作需要完整的空页目标", request_id=request_id)
    return {"intent": "clear_empty", "target_page_ids": sorted(set(targets))}
