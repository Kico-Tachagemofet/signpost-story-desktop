# -*- coding: utf-8 -*-
"""D1 character library/contract routes.

All paths use the /character prefix, so they are not captured by the legacy
POST /dnd/{op:path} catch-all. Register this module before that catch-all.
"""
from fastapi import Request
from starlette.concurrency import run_in_threadpool


def register_character_routes(app, host, json_body):
    @app.get("/character/options")
    def character_options():
        return host.character_options()

    @app.get("/character/list")
    def character_list():
        return host.character_list()

    @app.post("/character/preview")
    async def character_preview(request: Request):
        return await run_in_threadpool(host.character_preview, await json_body(request))

    @app.post("/character/create")
    async def character_create(request: Request):
        return await run_in_threadpool(host.character_create, await json_body(request))

    @app.post("/character/levelup/preview")
    async def character_levelup_preview(request: Request):
        return await run_in_threadpool(host.character_levelup_preview, await json_body(request))

    @app.post("/character/levelup")
    async def character_levelup(request: Request):
        return await run_in_threadpool(host.character_levelup, await json_body(request))

    # Static paths must precede /character/{character_id}.
    @app.get("/character/existing")
    def character_existing(game_id: str = ""):
        return host.character_existing(game_id or None)

    @app.post("/character/import")
    async def character_import(request: Request):
        return await run_in_threadpool(host.character_import, await json_body(request))

    @app.post("/character/export")
    async def character_export(request: Request):
        return await run_in_threadpool(host.character_export, await json_body(request))

    @app.post("/character/update")
    async def character_update(request: Request):
        return await run_in_threadpool(host.character_update, await json_body(request))

    @app.post("/character/copy")
    async def character_copy(request: Request):
        return await run_in_threadpool(host.character_copy, await json_body(request))

    @app.post("/character/delete")
    async def character_delete(request: Request):
        return await run_in_threadpool(host.character_delete, await json_body(request))

    @app.post("/party/preview")
    async def party_preview(request: Request):
        return await run_in_threadpool(host.party_preview, await json_body(request))

    @app.get("/character/assistant/models")
    def character_assistant_models():
        return host.character_assistant_models()

    @app.post("/character/assistant/chat")
    async def character_assistant_chat(request: Request):
        return await run_in_threadpool(host.character_assistant_chat, await json_body(request))

    @app.get("/character/{character_id}")
    def character_get(character_id: str, revision: str = ""):
        return host.character_get(character_id, revision or None)
