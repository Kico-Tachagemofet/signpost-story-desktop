# -*- coding: utf-8 -*-
"""FastAPI routes for M2 PDF/text module importing, previewing, and install."""
from __future__ import annotations

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from .module_importer.service import ModuleImporterService


def register_module_import_routes(app, host, json_body):
    def get_service() -> ModuleImporterService:
        svc = getattr(host, "module_importer", None)
        if svc is not None:
            return svc
        with host.lock:
            svc = getattr(host, "module_importer", None)
            if svc is None:
                svc = ModuleImporterService(host)
            return svc

    @app.post("/module-import/inspect")
    async def module_import_inspect(request: Request):
        body = await json_body(request)
        return await run_in_threadpool(get_service().inspect_bundle, body)

    @app.post("/module-import/jobs")
    async def module_import_start(request: Request):
        body = await json_body(request)
        return await run_in_threadpool(get_service().start_job, body)

    @app.get("/module-import/jobs")
    def module_import_list():
        return get_service().list_jobs()

    @app.get("/module-import/jobs/{job_id}")
    def module_import_get(job_id: str):
        return get_service().get_job(job_id)

    @app.post("/module-import/jobs/{job_id}/preview")
    async def module_import_preview(job_id: str, request: Request):
        body = await json_body(request)
        return await run_in_threadpool(get_service().preview_job, job_id, body)

    @app.post("/module-import/jobs/{job_id}/install")
    async def module_import_install(job_id: str, request: Request):
        body = await json_body(request)
        return await run_in_threadpool(get_service().install_job, job_id, body)
