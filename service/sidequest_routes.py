"""FastAPI routes for single-blind Sidequest lifecycle."""
from fastapi import Request
from starlette.concurrency import run_in_threadpool


def register_sidequest_routes(app, host, json_body):
    service = getattr(host, "sidequest", None)
    if service is None:
        from .sidequest_service import SidequestService
        service = SidequestService(host)

    @app.get("/sidequest/state")
    def sidequest_state():
        return service.state()

    @app.post("/sidequest/generate")
    async def sidequest_generate(request: Request):
        return await run_in_threadpool(service.generate, await json_body(request))

    @app.post("/sidequest/confirm")
    async def sidequest_confirm(request: Request):
        return await run_in_threadpool(service.confirm, await json_body(request))

    @app.post("/sidequest/dismiss")
    async def sidequest_dismiss(request: Request):
        return await run_in_threadpool(service.dismiss, await json_body(request))

    @app.post("/sidequest/resolve")
    async def sidequest_resolve(request: Request):
        return await run_in_threadpool(service.resolve, await json_body(request))

    @app.get("/sidequest/{line_id}/reveal")
    def sidequest_reveal(line_id: str):
        return service.reveal(line_id)
