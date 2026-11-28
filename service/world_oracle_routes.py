"""FastAPI routes for World Omen and Sandbox Emergence Verdict Packets."""
from fastapi import Request
from starlette.concurrency import run_in_threadpool


def register_world_oracle_routes(app, host, json_body):
    service = getattr(host, "world_oracle", None)
    if service is None:
        from .world_oracle import WorldOracleService
        service = WorldOracleService(host)

    @app.get("/world-oracle/models")
    def world_oracle_models():
        return service.models()

    @app.post("/world-oracle/omen")
    async def world_oracle_omen(request: Request):
        return await run_in_threadpool(service.cast_omen, await json_body(request))

    @app.post("/world-oracle/emergence")
    async def world_oracle_emergence(request: Request):
        return await run_in_threadpool(service.cast_emergence, await json_body(request))
