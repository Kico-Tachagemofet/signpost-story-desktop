"""Authenticated FastAPI routes for Small Theater Signposts & Single-Blind Sidequests."""
from __future__ import annotations

import sqlite3

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from .host import HostError
from .sillytavern_runtime import SillyTavernService, storage_failure
from .sillytavern_signposts import SillyTavernSignpostService


def _extract_scope_ids(request: Request, body=None):
    payload = body if isinstance(body, dict) else {}
    scope = payload.get("scope") if isinstance(payload.get("scope"), dict) else {}
    q = request.query_params
    theater_id = str(payload.get("theater_id") or scope.get("theater_id") or q.get("theater_id") or "").strip()
    branch_id = str(payload.get("branch_id") or scope.get("branch_id") or q.get("branch_id") or "").strip()
    return theater_id, branch_id


def register_sillytavern_signpost_routes(app, host, json_body):
    if getattr(host, "sillytavern", None) is None:
        SillyTavernService(host)
    service = getattr(host, "sillytavern_signposts", None)
    if service is None:
        service = SillyTavernSignpostService(host)

    def invoke(method, *args, **kwargs):
        try:
            return method(*args, **kwargs)
        except (OSError, sqlite3.Error) as exc:
            raise storage_failure(exc) from exc

    @app.get("/sillytavern/signposts/models")
    def signpost_models(theater_id: str = "", branch_id: str = ""):
        return invoke(service.list_models, theater_id.strip() or None, branch_id.strip() or None)

    @app.get("/sillytavern/signposts/state")
    def signpost_state(theater_id: str = "", branch_id: str = ""):
        return invoke(service.get_state, theater_id, branch_id)

    @app.post("/sillytavern/signposts/omen")
    async def signpost_omen(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.cast_omen, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/emergence")
    async def signpost_emergence(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.cast_emergence, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/companion")
    async def signpost_companion(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.import_companion, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/item/pin")
    async def signpost_item_pin(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        item_id = str(body.get("item_id") or body.get("id") or request.query_params.get("item_id") or "").strip()
        pinned = body.get("pinned") if "pinned" in body else None
        if pinned is not None and not isinstance(pinned, bool):
            raise HostError("VALIDATION", 422, "pinned 需要布尔值。")
        return await run_in_threadpool(invoke, service.toggle_pin, theater_id, branch_id, item_id, pinned)

    @app.post("/sillytavern/signposts/item/remove")
    async def signpost_item_remove(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        item_id = str(body.get("item_id") or body.get("id") or request.query_params.get("item_id") or "").strip()
        return await run_in_threadpool(invoke, service.remove_item, theater_id, branch_id, item_id)

    @app.post("/sillytavern/signposts/sidequest/generate")
    async def signpost_sidequest_generate(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.generate_sidequest, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/sidequest/confirm")
    async def signpost_sidequest_confirm(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.confirm_sidequest, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/sidequest/dismiss")
    async def signpost_sidequest_dismiss(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.dismiss_sidequest, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/sidequest/resolve")
    async def signpost_sidequest_resolve(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.resolve_sidequest, theater_id, branch_id, body)

    @app.post("/sillytavern/signposts/sidequest/reveal")
    async def signpost_sidequest_reveal(request: Request):
        body = await json_body(request)
        theater_id, branch_id = _extract_scope_ids(request, body)
        return await run_in_threadpool(invoke, service.reveal_sidequest, theater_id, branch_id, body)

    return service
