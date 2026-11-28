"""Authenticated HTTP surface for the independent T065 sidebar."""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool

from .host import HostError
from .spirit_packages import SpiritPackageError
from .spirit_tools import SpiritToolError
from .spirit_service import SpiritService


def register_spirit_routes(app, host, json_body):
    if getattr(host, "spirit", None) is None:
        SpiritService(host)

    async def source_error(_request, exc):
        return JSONResponse(status_code=exc.status, content={"ok": False, "error": {"code": exc.code, "detail": exc.detail}})

    app.add_exception_handler(SpiritPackageError, source_error)
    app.add_exception_handler(SpiritToolError, source_error)

    @app.get("/spirit/status")
    def status():
        return host.spirit.status()

    @app.post("/spirit/settings")
    async def settings(request: Request):
        return await run_in_threadpool(host.spirit.configure, await json_body(request))

    @app.post('/spirit/subjects/bind')
    async def bind_subject(request: Request):
        return await run_in_threadpool(host.spirit.bind_subject, await json_body(request))

    @app.get('/spirit/wordcards')
    def wordcards(subject_id: str = 'leon'):
        return host.spirit.wordcards(subject_id)

    @app.post('/spirit/wordcards')
    async def save_wordcards(request: Request):
        return await run_in_threadpool(host.spirit.save_wordcards, await json_body(request))

    @app.post("/spirit/channel")
    async def channel(request: Request):
        return await run_in_threadpool(host.spirit.channel, await json_body(request))

    @app.get("/spirit/spreads")
    def spreads_list(request: Request):
        if request.query_params:
            raise HostError("SPREAD_INVALID", 422, "牌阵列表不接受其他参数。")
        return host.spirit.spreads_list()

    @app.post("/spirit/spreads")
    async def spreads_save(request: Request):
        return await run_in_threadpool(host.spirit.spreads_save, await json_body(request))

    @app.get("/spirit/spreads/requests/{request_id}")
    def spreads_status(request_id: str, request: Request):
        if request.query_params:
            raise HostError("SPREAD_INVALID", 422, "请查询原保存请求。")
        return host.spirit.spreads_status(request_id)

    @app.post("/spirit/spreads/requests/{request_id}/recover")
    async def spreads_recover(request_id: str, request: Request):
        body = await json_body(request)
        if set(body) != {"expected_material_sha256"}:
            raise HostError("SPREAD_INVALID", 422, "请使用原牌阵的本地恢复资料。")
        return await run_in_threadpool(host.spirit.spreads_recover, {"request_id": request_id, **body})

    @app.get("/spirit/spreads/{spread_id}")
    def spreads_read(spread_id: str, request: Request):
        pairs = list(request.query_params.multi_items())
        if len(pairs) != 2 or {key for key, _ in pairs} != {"version", "hash"}:
            raise HostError("SPREAD_INVALID", 422, "请从本机列表选择完整牌阵版本。")
        values = dict(pairs)
        try:
            version = int(values["version"])
        except ValueError:
            raise HostError("SPREAD_INVALID", 422, "牌阵版本需要重新读取。")
        return host.spirit.spreads_read({"id": spread_id, "version": version, "hash": values["hash"]})

    @app.get("/spirit/talisman")
    def talisman():
        data, mime = host.spirit.tools.talisman()
        return Response(data, media_type=mime, headers={"Cache-Control": "no-store"})

    @app.post("/spirit/packages/{action}")
    async def packages(action: str, request: Request):
        if action not in ("configure", "install-local", "update", "rollback"):
            raise HostError("VALIDATION", 422, "未知资料包操作。")
        return await run_in_threadpool(host.spirit.package_action, action, await json_body(request))

    @app.post("/spirit/sessions/open")
    async def open_session(request: Request):
        return await run_in_threadpool(host.spirit.open_session, await json_body(request))

    @app.post("/spirit/sessions/close")
    async def close_session(request: Request):
        return await run_in_threadpool(host.spirit.close_session, await json_body(request))

    @app.get("/spirit/history")
    def history(subject_id: str = "leon"):
        return host.spirit.history(subject_id)

    @app.post("/spirit/draw")
    async def draw(request: Request):
        return await run_in_threadpool(host.spirit.draw, await json_body(request))

    @app.post("/spirit/note")
    async def note(request: Request):
        return await run_in_threadpool(host.spirit.note, await json_body(request))

    @app.post("/spirit/packet")
    async def packet(request: Request):
        return await run_in_threadpool(host.spirit.packet, await json_body(request))

    @app.post("/spirit/copy")
    async def copy(request: Request):
        return await run_in_threadpool(host.spirit.copy, await json_body(request))

    @app.post("/spirit/export")
    async def export(request: Request):
        return await run_in_threadpool(host.spirit.export, await json_body(request))

    @app.post("/spirit/readings")
    async def readings(request: Request):
        return await run_in_threadpool(host.spirit.submit_reading, await json_body(request))

    @app.get("/spirit/readings/{job_id}")
    def reading(job_id: str):
        return host.spirit.get_reading(job_id)

    @app.post("/spirit/readings/{job_id}/cancel")
    def cancel(job_id: str):
        return host.spirit.cancel_reading(job_id)

    @app.post("/spirit/readings/{job_id}/revalidate")
    def revalidate(job_id: str):
        return host.spirit.revalidate_reading(job_id)

    @app.post("/spirit/import")
    async def import_result(request: Request):
        return await run_in_threadpool(host.spirit.import_result, await json_body(request))
