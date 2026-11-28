"""Two fixed authenticated routes, registered only by the installed package."""
import logging
import sqlite3

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from .host import HostError
from .sillytavern_runtime import SillyTavernService, storage_failure

_LOG = logging.getLogger(__name__)


def register_sillytavern_routes(app, host, json_body):
    # The generic extension loader owns whether this module is loaded. This
    # entry creates only its own isolated service, never the DND director.
    if getattr(host, "sillytavern", None) is None:
        SillyTavernService(host)

    def invoke(method, *args):
        try:
            return method(*args)
        except (OSError, sqlite3.Error) as exc:
            raise storage_failure(exc) from exc

    @app.get("/sillytavern/catalog")
    def catalog():
        return invoke(host.sillytavern.catalog)

    @app.post("/sillytavern/manage")
    async def manage(request: Request):
        return await run_in_threadpool(invoke, host.sillytavern.operate, await json_body(request))

    return host.sillytavern
