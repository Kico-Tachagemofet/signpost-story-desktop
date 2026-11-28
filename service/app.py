"""HTTP 接口面（契约 5 §3.2）。端点只做参数整理，然后调 `host.Host`；形状与错误码在这里定型。

- 令牌：除 `/health` 与预检（OPTIONS）外每个请求带 `X-Host-Token`；缺或不符都回 401 `UNAUTHORIZED`（不区分缺与错）。
  图片类资源路由（config.ASSET_PATH_PREFIXES）另外接受 `?t=<token>`。
- 预检与跨域（棒 5a，宿主自己答）：`OPTIONS *` 免令牌回 204；`Origin` 等于启动包 `renderer_origin` 时附
  `Access-Control-Allow-Origin: <那一个源>`、`Allow-Headers: X-Host-Token, Content-Type`、`Allow-Methods: GET, POST`、
  `Max-Age`（config.CORS_MAX_AGE_S）；来源不匹配时同样 204 但一条 CORS 头也没有。其余响应（含 401）对同一来源附 `Allow-Origin`。
- 访问日志：方法、路径（查询串整段抹掉）、状态码、耗时。
- 错误形状：HTTP 4xx/5xx + {"ok": false, "error": {"code", "detail", "request_id"}}。
"""
import json
import logging
import time

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response, StreamingResponse
from starlette.concurrency import run_in_threadpool

from . import config
from .host import Host, HostError
from .memory import MemoryService
from .director import DirectorService
from .director_v2 import DirectorV2Service
from .voice_service import VoiceService
from .voice_settings import VoiceError

access_log = logging.getLogger("service.access")


def _err(status, code, detail, request_id=None, **extra):
    body = {"ok": False, "error": {"code": code, "detail": detail, "request_id": request_id, **extra}}
    return JSONResponse(status_code=status, content=body)


async def _json_body(request):
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except Exception as exc:
        raise HostError("VALIDATION", 422, f"请求体不是 JSON：{exc}")
    if not isinstance(data, dict):
        raise HostError("VALIDATION", 422, "请求体必须是 JSON 对象")
    return data


def create_app(host: Host) -> FastAPI:
    app = FastAPI(title="独立文游 · 宿主进程", docs_url=None, redoc_url=None, openapi_url=None)
    if getattr(host, "memory", None) is None:
        # 棒 BS：接口面起来时挂记忆服务（main.py 的拉起路径与演示 / 测试的 start_server 都经这里）；
        # 适配器按 host_config 的 roles.memory → roles.beat 每次任务解析，配置里两者都没有时只开手动端点、不自动提取。
        MemoryService(host)
    if getattr(host, "director", None) is None:
        DirectorService(host)                   # 缺省 off；挂载与 GET 均不调用模型
    if getattr(host, "director_v2", None) is None:
        DirectorV2Service(host)                 # T-059：演员请求 / 探针的 director/2 生命周期
    if getattr(host, "director_agent", None) is None:
        from .director_dnd_agent import DndDirectorAgentService
        host.director_agent = DndDirectorAgentService(host)
    if getattr(host, "voice", None) is None:
        VoiceService(host)

    from .spirit_routes import register_spirit_routes
    register_spirit_routes(app, host, _json_body)
    from .sillytavern_routes import register_sillytavern_routes
    register_sillytavern_routes(app, host, _json_body)
    from .sillytavern_signpost_routes import register_sillytavern_signpost_routes
    register_sillytavern_signpost_routes(app, host, _json_body)
    from .character_routes import register_character_routes
    register_character_routes(app, host, _json_body)
    from .module_import_routes import register_module_import_routes
    register_module_import_routes(app, host, _json_body)
    from .world_oracle_routes import register_world_oracle_routes
    register_world_oracle_routes(app, host, _json_body)
    from .sidequest_routes import register_sidequest_routes
    register_sidequest_routes(app, host, _json_body)

    @app.exception_handler(VoiceError)
    async def voice_error(_request, exc):
        return JSONResponse(status_code=exc.status, content=exc.body())

    @app.get("/speech/voices")
    def speech_voices(cursor: str = ""):
        return host.voice.voices(cursor or None)

    @app.post("/speech/jobs")
    async def speech_job(request: Request):
        return await run_in_threadpool(host.voice.submit, await _json_body(request))

    @app.post("/speech/preview")
    async def speech_preview(request: Request):
        return await run_in_threadpool(host.voice.preview, await _json_body(request))

    @app.get("/speech/jobs/{job_id}")
    def speech_job_status(job_id: str):
        return host.voice.get(job_id)

    @app.post("/speech/jobs/{job_id}/cancel")
    def speech_job_cancel(job_id: str):
        return host.voice.cancel(job_id)

    @app.post("/speech/jobs/{job_id}/retry")
    async def speech_job_retry(job_id: str, request: Request):
        return await run_in_threadpool(host.voice.retry, job_id, await _json_body(request))

    @app.get("/speech/audio/{audio_id}")
    def speech_audio(audio_id: str):
        data, media_type = host.voice.audio(audio_id)
        return Response(data, media_type=media_type, headers={"Cache-Control": "no-store"})

    def _origin_allowed(request):
        origin = request.headers.get("origin")
        return origin if (origin and host.renderer_origin and origin == host.renderer_origin) else None

    @app.middleware("http")
    async def preflight_token_and_access_log(request: Request, call_next):
        t0 = time.time()
        path = request.url.path
        origin = _origin_allowed(request)
        if request.method == "OPTIONS":
            # 预检：免令牌；只有启动包里那一个来源拿到 CORS 头，其余来源 204 空回
            resp = Response(status_code=204)
            if origin:
                resp.headers["Access-Control-Allow-Origin"] = origin
                resp.headers["Access-Control-Allow-Headers"] = "X-Host-Token, Content-Type"
                resp.headers["Access-Control-Allow-Methods"] = "GET, POST"
                resp.headers["Access-Control-Max-Age"] = str(config.CORS_MAX_AGE_S)
                resp.headers["Vary"] = "Origin"
            access_log.info("OPTIONS %s -> 204 %.0fms", path, (time.time() - t0) * 1000)
            return resp
        if path != "/health":
            supplied = request.headers.get("x-host-token")
            if supplied is None and path.startswith(config.ASSET_PATH_PREFIXES):
                supplied = request.query_params.get("t")
            if not host.token or supplied != host.token:
                resp = _err(401, "UNAUTHORIZED", "缺令牌或令牌不符")
                if origin:
                    resp.headers["Access-Control-Allow-Origin"] = origin
                    resp.headers["Vary"] = "Origin"
                access_log.info("%s %s -> 401 %.0fms", request.method, path, (time.time() - t0) * 1000)
                return resp
        resp = await call_next(request)
        if origin:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
        access_log.info("%s %s -> %s %.0fms", request.method, path, resp.status_code, (time.time() - t0) * 1000)
        return resp

    @app.exception_handler(HostError)
    async def host_error(request, exc: HostError):
        return JSONResponse(status_code=exc.status, content=exc.body())

    @app.exception_handler(RequestValidationError)
    async def validation_error(request, exc):
        return _err(422, "VALIDATION", str(exc))

    @app.exception_handler(Exception)
    async def unknown_error(request, exc):
        logging.getLogger("service.app").exception("unhandled %s %s", request.method, request.url.path)
        resp = _err(500, "INTERNAL", f"{type(exc).__name__}: {exc}")
        origin = _origin_allowed(request)
        if origin:
            resp.headers["Access-Control-Allow-Origin"] = origin
            resp.headers["Vary"] = "Origin"
        return resp

    # ── 握手 ──
    @app.get("/health")
    def health():
        return host.health()

    # ── 局 ──
    @app.get("/game/list")
    def game_list():
        return host.game_list()

    @app.get("/requests/{request_id}")
    def request_result(request_id: str):
        return host.request_result(request_id)

    @app.post("/game/create")
    async def game_create(request: Request):
        return await run_in_threadpool(host.game_create, await _json_body(request))

    @app.get('/game/create/options')
    def game_create_options(request: Request):
        query = request.query_params
        if set(query) != {'module_id'} or len(query.getlist('module_id')) != 1:
            raise HostError('VALIDATION', 422, '新局选项需要一个已声明的模组身份。')
        return host.game_create_options(query['module_id'])

    @app.post("/game/open")
    async def game_open(request: Request):
        return await run_in_threadpool(host.game_open, await _json_body(request))

    @app.post("/game/close")
    async def game_close(request: Request):
        return await run_in_threadpool(host.game_close, await _json_body(request))

    @app.post("/game/snapshot")
    async def game_snapshot(request: Request):
        return await run_in_threadpool(host.game_snapshot, await _json_body(request))

    @app.post("/game/restore")
    async def game_restore(request: Request):
        return await run_in_threadpool(host.game_restore, await _json_body(request))

    # ── 引擎只读 ──
    @app.get("/dnd/module/list")
    def module_list():
        return host.module_list()

    @app.get("/dnd/state/slice")
    def state_slice(scope: str = ""):
        scopes = [s.strip() for s in scope.split(",") if s.strip()]
        return host.state_slice(scopes)

    # ── 引擎写操作：契约 1 §2 沿用 / 改造的路径原样（/dnd/check、/dnd/combat/begin …）──
    @app.post("/dnd/{op:path}")
    async def dnd_op(op: str, request: Request):
        return await run_in_threadpool(host.dnd_op, op, await _json_body(request))

    # ── 输入与事件 ──
    @app.post("/input")
    async def input_event(request: Request):
        return await run_in_threadpool(host.input_event, await _json_body(request))

    # ── T-059：拍前导演。GET 只读投影与原 ModelAttempt；只有显式写操作可调度 ──
    @app.get("/director/state")
    def director_state():
        return host.director.state()

    @app.post("/director/review-requests")
    async def director_review_request(request: Request):
        return await run_in_threadpool(host.director.request_review, await _json_body(request))

    @app.get("/director/reviews/{review_request_id}")
    def director_review(review_request_id: str):
        v2 = getattr(host, "director_v2", None)
        if v2 is not None:
            try:
                return v2.task(review_request_id)
            except HostError as exc:
                if exc.code != "DIRECTOR_TASK_NOT_FOUND":
                    raise
        return host.director.review(review_request_id)

    @app.post("/director/reviews/{review_request_id}/retry")
    async def director_review_retry(review_request_id: str, request: Request):
        body = await _json_body(request)
        v2 = getattr(host, "director_v2", None)
        if v2 is not None:
            try:
                v2.task(review_request_id)
            except HostError as exc:
                if exc.code != "DIRECTOR_TASK_NOT_FOUND":
                    raise
            else:
                return await run_in_threadpool(v2.retry_task, review_request_id, body)
        return await run_in_threadpool(host.director.retry, review_request_id, body)

    @app.post("/director/reviews/{review_request_id}/continue")
    async def director_review_continue(review_request_id: str, request: Request):
        body = await _json_body(request)
        v2 = getattr(host, "director_v2", None)
        if v2 is not None:
            try:
                v2.task(review_request_id)
            except HostError as exc:
                if exc.code != "DIRECTOR_TASK_NOT_FOUND":
                    raise
            else:
                return await run_in_threadpool(v2.continue_task, review_request_id, body)
        return await run_in_threadpool(host.director.continue_without, review_request_id, body)

    @app.post("/director/mode")
    async def director_mode(request: Request):
        return await run_in_threadpool(host.director.set_mode, await _json_body(request))

    @app.post("/director/disable")
    async def director_disable(request: Request):
        return await run_in_threadpool(host.director.disable, await _json_body(request))

    # ── T-059 v2：配置、场外反馈、任务与探针查询/明确重试/继续 ──
    @app.post("/director/config")
    async def director_config(request: Request):
        return await run_in_threadpool(host.director_v2.set_config, await _json_body(request))

    @app.post("/director/user-requests")
    async def director_user_request(request: Request):
        return await run_in_threadpool(host.director_v2.user_request, await _json_body(request))

    @app.post("/director/feedback")
    async def director_feedback(request: Request):
        return await run_in_threadpool(host.director_v2.feedback, await _json_body(request))

    @app.get("/director/tasks/{task_id}")
    def director_task(task_id: str):
        return host.director_v2.task(task_id)

    @app.post("/director/tasks/{task_id}/retry")
    async def director_task_retry(task_id: str, request: Request):
        return await run_in_threadpool(host.director_v2.retry_task, task_id, await _json_body(request))

    @app.post("/director/tasks/{task_id}/continue")
    async def director_task_continue(task_id: str, request: Request):
        return await run_in_threadpool(host.director_v2.continue_task, task_id, await _json_body(request))

    @app.get("/director/probes/{probe_id}")
    def director_probe(probe_id: str):
        return host.director_v2.probe(probe_id)

    @app.post("/director/probes/{probe_id}/retry")
    async def director_probe_retry(probe_id: str, request: Request):
        return await run_in_threadpool(host.director_v2.retry_probe, probe_id, await _json_body(request))

    @app.post("/director/probes/{probe_id}/skip")
    async def director_probe_skip(probe_id: str, request: Request):
        return await run_in_threadpool(host.director_v2.skip_probe, probe_id, await _json_body(request))

    # ── Claudian 式 DND 独立导演聊天 Agent ──
    @app.get("/director/agent/state")
    def director_agent_state():
        return host.director_agent.state()

    @app.post("/director/agent/send")
    async def director_agent_send(request: Request):
        return await run_in_threadpool(host.director_agent.send, await _json_body(request))

    @app.get("/director/agent/requests/{request_id}")
    def director_agent_request_status(request_id: str):
        return host.director_agent.request_status(request_id)

    @app.post("/director/agent/cancel")
    async def director_agent_cancel(request: Request):
        return await run_in_threadpool(host.director_agent.cancel, await _json_body(request))

    @app.post("/director/agent/apply")
    async def director_agent_apply(request: Request):
        return await run_in_threadpool(host.director_agent.apply_proposal, await _json_body(request))

    @app.post("/director/agent/clear")
    async def director_agent_clear(request: Request):
        return await run_in_threadpool(host.director_agent.clear, await _json_body(request))

    # ── 棒 2：取消进行中的叙述调用 / 重新生成最后一拍 ──
    @app.post("/call/{call_id}/cancel")
    def call_cancel(call_id: str):
        return host.call_cancel(call_id)

    @app.post("/regenerate")
    async def regenerate(request: Request):
        return await run_in_threadpool(host.regenerate, await _json_body(request))

    @app.get('/scene/opening')
    def scene_opening_get(request_id: str = ''):
        return host.scene_opening_get(request_id or None)

    @app.post('/scene/opening')
    async def scene_opening_act(request: Request):
        return await run_in_threadpool(host.scene_opening_act, await _json_body(request))

    @app.get("/events")
    def events_page(branch: str = "", after_seq: int = 0, limit: int = 200):
        return host.events_page(branch or None, after_seq, limit)

    @app.get("/events/stream")
    def events_stream(after_seq: int = 0):
        def gen():
            for frame in host.stream(after_seq=after_seq):
                yield (json.dumps(frame, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        return StreamingResponse(gen(), media_type="application/x-ndjson",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.get("/view/constraints")
    def view_constraints(include: str = ""):
        # include=expired：另附过期后的往事（kind=past_constraint）
        return host.view_constraints(include.strip() or None)

    @app.get('/view/beat-trace')
    async def view_beat_trace(game_id: str = '', branch_id: str = '', event_id: str = ''):
        return await run_in_threadpool(host.view_beat_trace, game_id, branch_id, event_id)

    # ── 棒 4：侧栏带入（主进程调）与手动清约束 ──
    @app.post("/imports")
    async def imports(request: Request):
        return await run_in_threadpool(host.imports, await _json_body(request))

    @app.post("/constraints/{constraint_id}/expire")
    async def constraint_expire(constraint_id: str, request: Request):
        return await run_in_threadpool(host.constraint_expire, constraint_id, await _json_body(request))

    @app.get("/view/combat")
    def view_combat():
        return host.view_combat()

    # ── T-057 K3-B：完整战斗运行态（新局显式钉版本；旧局仍用 /input kind=combat_action）──
    @app.get("/combat/runtime/options")
    def runtime_options(request: Request):
        params = request.query_params
        required = {"game_id", "branch_id"}
        if set(params) != required or any(len(params.getlist(key)) != 1 for key in required):
            raise HostError("VALIDATION", 422, "开战选择需要当前手札与打开会话。")
        return host.runtime_options(dict(params))

    @app.post("/combat/runtime/begin")
    async def runtime_begin(request: Request):
        return await host.runtime_requests.wait("runtime_begin", await _json_body(request))

    @app.get("/combat/runtime/view")
    def runtime_view():
        # 公共读取固定玩家（Ada）观察者；不向 HTTP 客户端开放 observer 参数。
        return host.runtime_view()

    @app.get('/combat/runtime/intent')
    def runtime_intent_status(request: Request):
        params = request.query_params
        required = {'game_id', 'branch_id', 'session_id'}
        if set(params) != required or any(len(params.getlist(key)) != 1 for key in required):
            raise HostError('VALIDATION', 422, '请从当前战斗查询他的原选择。')
        return host.runtime_intent_status(dict(params))

    @app.post('/combat/runtime/intent')
    async def runtime_intent_form(request: Request):
        return await run_in_threadpool(host.runtime_intent_form, await _json_body(request))

    @app.post('/combat/runtime/communicate')
    async def runtime_intent_communicate(request: Request):
        return await run_in_threadpool(host.runtime_intent_communicate, await _json_body(request))

    @app.post("/combat/runtime/preview")
    async def runtime_preview(request: Request):
        return await run_in_threadpool(host.runtime_preview, await _json_body(request))

    @app.post("/combat/runtime/commit")
    async def runtime_commit(request: Request):
        return await host.runtime_requests.wait("runtime_commit", await _json_body(request))

    @app.post("/combat/runtime/end-turn")
    async def runtime_end_turn(request: Request):
        return await host.runtime_requests.wait("runtime_end_turn", await _json_body(request))

    @app.post("/combat/runtime/advance")
    async def runtime_advance(request: Request):
        return await host.runtime_requests.wait("runtime_advance", await _json_body(request))

    @app.post("/combat/runtime/response")
    async def runtime_response(request: Request):
        return await host.runtime_requests.wait("runtime_response", await _json_body(request))

    @app.post("/combat/runtime/control")
    async def runtime_control(request: Request):
        return await host.runtime_requests.wait("runtime_control", await _json_body(request))

    @app.get("/combat/runtime/request-status")
    async def runtime_request_status(game_id: str, branch_id: str, request_id: str):
        return host.runtime_request_status(game_id, branch_id, request_id)

    @app.get("/view/quest")
    def view_quest():
        return host.view_quest()

    @app.get("/play/view")
    def play_view(request: Request):
        q = request.query_params
        if set(q) != {"game_id", "branch_id"} or any(len(q.getlist(k)) != 1 for k in q):
            raise HostError("VALIDATION", 422, "玩法查看需要当前手札与分支。")
        return host.play_view(dict(q))

    def journey_query(request):
        q = request.query_params
        if set(q) != {'game_id', 'branch_id'} or any(len(q.getlist(k)) != 1 for k in q):
            raise HostError('VALIDATION', 422, '旅行查看需要当前手札与分支。')
        return dict(q)

    @app.get('/play/journey')
    def journey_view(request: Request):
        return host.journey_view(journey_query(request))

    @app.get('/play/journey/requests/{request_id}')
    def journey_status(request_id: str, request: Request):
        return host.journey_status(journey_query(request), request_id)

    @app.post('/play/journey/preview')
    async def journey_preview(request: Request):
        return await run_in_threadpool(host.journey_preview, await _json_body(request))

    @app.post('/play/journey/act')
    async def journey_act(request: Request):
        return await run_in_threadpool(host.journey_act, await _json_body(request))

    @app.get("/play/requests/{request_id}")
    def play_request_status(request_id: str, request: Request):
        q = request.query_params
        if set(q) != {"game_id", "branch_id"} or any(len(q.getlist(k)) != 1 for k in q):
            raise HostError("VALIDATION", 422, "原操作查询需要当前手札与分支。")
        return host.play_request_status(dict(q), request_id)

    @app.post("/play/preview")
    async def play_preview(request: Request):
        return await run_in_threadpool(host.play_preview, await _json_body(request))

    @app.post("/play/act")
    async def play_act(request: Request):
        return await run_in_threadpool(host.play_act, await _json_body(request))

    # ── 棒 BS：记忆 M1（手动提一页 / 页列表 / 在场要点）──
    @app.post("/memory/extract")
    async def memory_extract(request: Request):
        return await run_in_threadpool(host.memory_extract, await _json_body(request))

    @app.get("/view/memory")
    def view_memory(scene_id: str = "", game_id: str | None = None, branch_id: str | None = None):
        return host.view_memory(scene_id.strip() or None, game_id=game_id, branch_id=branch_id)

    @app.post("/memory/repair")
    async def memory_repair(request: Request):
        return await run_in_threadpool(host.memory_repair, await _json_body(request))

    @app.get("/memory/repair/status")
    def memory_repair_status(request_id: str = "", game_id: str = "", branch_id: str = "", session_id: str = ""):
        return host.memory_repair_status({"request_id": request_id,
            "scope": {"game_id": game_id, "branch_id": branch_id, "session_id": session_id}})

    @app.post("/memory/recover")
    async def memory_recover_material(request: Request):
        return await run_in_threadpool(host.memory_recover_material, await _json_body(request))

    @app.get("/view/standing")
    def view_standing():
        return host.view_standing()

    # ── T-058：记忆 M2a（边界 pass / 索引 / 来源回查）──
    @app.post("/memory/pass")
    async def memory_pass(request: Request):
        # 锁外等最终报告（提取 + 补索引 + verify），放线程池里跑
        return await run_in_threadpool(host.memory_pass, await _json_body(request))

    @app.post("/memory/pass-new")
    async def memory_pass_new(request: Request):
        return await run_in_threadpool(host.memory_pass_new, await _json_body(request))

    @app.post("/memory/reindex")
    async def memory_reindex(request: Request):
        return await run_in_threadpool(host.memory_reindex, await _json_body(request))

    @app.post("/memory/reindex-new")
    async def memory_reindex_new(request: Request):
        return await run_in_threadpool(host.memory_reindex_new, await _json_body(request))

    @app.get("/view/memory/page")
    def view_memory_page(page_id: str = ""):
        return host.view_memory_page(page_id.strip() or None)

    @app.get("/view/memory/verify")
    def view_memory_verify(page_id: str = ""):
        return host.view_memory_verify(page_id.strip() or None)

    @app.get("/view/memory/index")
    def view_memory_index():
        return host.view_memory_index()

    @app.get("/memory/index/save-status")
    def memory_index_save_status(game_id: str = "", branch_id: str = "", session_id: str = "",
                                 index_version: str | None = None, operation_id: str | None = None):
        return host.memory_index_save_status({"scope": {"game_id": game_id, "branch_id": branch_id, "session_id": session_id},
                                              "index_version": index_version, "operation_id": operation_id})

    @app.post("/memory/index/save-recover")
    async def memory_index_save_recover(request: Request):
        return await run_in_threadpool(host.memory_index_save_recover, await _json_body(request))

    @app.get("/view/memory/manage")
    def memory_manage_view(request: Request):
        # A flat, closed query is decoded once; duplicate fields cannot silently
        # pick a different scope from the one shown by the renderer.
        pairs = list(request.query_params.multi_items())
        allowed = {"operation", "game_id", "branch_id", "session_id", "page_id",
                   "group_id", "job_id", "original_request_id"}
        if len({k for k, _ in pairs}) != len(pairs) or any(k not in allowed for k, _ in pairs):
            raise HostError("VALIDATION", 422, "管理查看参数需要重新读取。")
        values = dict(pairs)
        body = {"scope": {key: values.pop(key, None)
                          for key in ("game_id", "branch_id", "session_id")}, **values}
        return host.memory_manage(body, read_only=True)

    @app.post("/memory/manage")
    async def memory_manage_write(request: Request):
        return await run_in_threadpool(host.memory_manage, await _json_body(request), read_only=False)

    # M4/M5: explicit history actions and author knowledge. GET/preview remain
    # read-only; background/model work starts only through its explicit POST.
    @app.post("/memory/history/preview")
    async def memory_history_preview(request: Request):
        return await run_in_threadpool(host.memory_history_preview, await _json_body(request))

    @app.post("/memory/history/import")
    async def memory_history_import(request: Request):
        return await run_in_threadpool(host.memory_history_import, await _json_body(request))

    @app.get("/view/memory/history")
    def memory_history_groups():
        return host.memory_history_groups()

    @app.post("/memory/history/inherit")
    async def memory_history_inherit(request: Request):
        return await run_in_threadpool(host.memory_history_inherit, await _json_body(request))

    @app.get("/view/memory/history/source")
    def memory_history_source(page_id: str = ""):
        return host.memory_history_source(page_id)

    @app.post("/memory/history/process")
    async def memory_history_process(request: Request):
        return await run_in_threadpool(host.memory_history_process, await _json_body(request))

    @app.get("/memory/history/process")
    def memory_history_process_status(job_id: str = ""):
        return host.memory_history_process_status(job_id)

    @app.post("/memory/history/recover")
    async def memory_history_recover(request: Request):
        return await run_in_threadpool(host.memory_history_recover, await _json_body(request))

    @app.post("/memory/knowledge")
    async def memory_knowledge_declare(request: Request):
        return await run_in_threadpool(host.memory_knowledge_declare, await _json_body(request))

    @app.post("/memory/fact/revise")
    async def memory_fact_revise(request: Request):
        return await run_in_threadpool(host.memory_fact_revise, await _json_body(request))

    # ── 主进程调 ──
    @app.post("/host/config")
    async def host_config(request: Request):
        return await run_in_threadpool(host.set_config, await _json_body(request))

    @app.post("/host/secrets")
    async def host_secrets(request: Request):
        return await run_in_threadpool(host.set_secrets, await _json_body(request))

    @app.post("/model/probe")
    async def model_probe(request: Request):
        # 棒 BR：一次最小 HTTP 请求可能要几秒，放线程池里跑，别卡住事件流
        body = await _json_body(request)
        return await run_in_threadpool(host.model_probe, body)

    @app.get('/style/toolbox')
    async def style_toolbox_get(game_id: str | None = None, branch_id: str | None = None,
                                config_revision: str | None = None, scope_kind: str | None = None):
        return await run_in_threadpool(host.style_toolbox_get, game_id, branch_id, config_revision, scope_kind)

    @app.post('/style/toolbox/save')
    async def style_toolbox_save(request: Request):
        return await run_in_threadpool(host.style_toolbox_save, await _json_body(request))

    @app.post('/style/toolbox/apply')
    async def style_toolbox_apply(request: Request):
        return await run_in_threadpool(host.style_toolbox_apply, await _json_body(request))

    @app.post('/style/toolbox/preview')
    async def style_toolbox_preview(request: Request):
        return await run_in_threadpool(host.style_toolbox_preview, await _json_body(request))

    @app.get('/style/toolbox/history')
    async def style_toolbox_history(game_id: str | None = None, branch_id: str | None = None,
                                    scope_kind: str | None = None, source_id: str | None = None,
                                    package_id: str | None = None):
        return await run_in_threadpool(host.style_toolbox_history, game_id, branch_id, scope_kind, source_id, package_id)

    @app.get('/style/toolbox/requests/{attempt_id}')
    async def style_toolbox_request(attempt_id: str, game_id: str | None = None, branch_id: str | None = None):
        return await run_in_threadpool(host.style_toolbox_request, attempt_id, game_id, branch_id)

    @app.get('/style/presets')
    async def style_presets_list():
        return await run_in_threadpool(host.style_presets_list)

    @app.post('/style/presets/save')
    async def style_presets_save(request: Request):
        return await run_in_threadpool(host.style_presets_save, await _json_body(request))

    @app.post('/style/presets/activation')
    async def style_presets_activate(request: Request):
        return await run_in_threadpool(host.style_presets_activate, await _json_body(request))

    @app.post('/style/presets/preview')
    async def style_presets_preview(request: Request):
        return await run_in_threadpool(host.style_presets_preview, await _json_body(request))

    @app.get('/style/presets/{preset_id}')
    async def style_presets_get(preset_id: str, version: str | None = None):
        return await run_in_threadpool(host.style_presets_get, preset_id, version)

    @app.post('/model/catalog')
    async def model_catalog(request: Request):
        return await run_in_threadpool(host.models_catalog, await _json_body(request))

    @app.get('/model/catalog/{request_id}')
    async def model_catalog_status(request_id: str):
        return await run_in_threadpool(host.models_catalog_status, request_id)

    @app.post('/model/catalog/{request_id}/cancel')
    async def model_catalog_cancel(request_id: str):
        return await run_in_threadpool(host.models_catalog_cancel, request_id)

    @app.get("/model/purposes")
    async def model_purposes():
        return await run_in_threadpool(host.model_purposes)

    @app.post("/model/probes")
    async def model_probe_start(request: Request):
        return await run_in_threadpool(host.model_probe_start, await _json_body(request))

    @app.get("/model/probes/{request_id}")
    async def model_probe_status(request_id: str):
        return await run_in_threadpool(host.model_probe_status, request_id)

    @app.post('/model/probes/{request_id}/cancel')
    async def model_probe_cancel(request_id: str):
        return await run_in_threadpool(host.model_probe_cancel, request_id)

    @app.post("/model/probes/{request_id}/recover")
    async def model_probe_recover(request_id: str, request: Request):
        return await run_in_threadpool(host.model_probe_recover, request_id, await _json_body(request))

    @app.post("/host/shutdown")
    async def host_shutdown(request: Request):
        out = await run_in_threadpool(host.shutdown)
        stopper = getattr(app.state, "stop_server", None)
        if stopper is not None:
            stopper()
        return out

    from .world_host import install_world_routes
    install_world_routes(app, host)
    from .desktop_extensions import register_desktop_extensions
    register_desktop_extensions(app, host, _json_body)
    return app
