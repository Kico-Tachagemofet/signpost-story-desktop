"""Job orchestration, persistence, preview, and atomic install for module imports."""
from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import stat
import threading
import uuid

from atomic_io import write_bytes_atomic
from service.host import HostError
from service.model_layer import CancelToken
from .compiler import (
    PackCompileError,
    compile_pack,
    validate_compiled_pack,
    write_pack_atomic,
)
from .extractor import ModuleExtractionError, extract_module, resolve_extraction_target
from .pdf_ingest import ModuleIngestError, ingest_document


_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
_OCR_MODES = frozenset(("auto", "off", "force"))
MAX_IMPORT_FILE_BYTES = 80 * 1024 * 1024
MAX_IMPORT_BUNDLE_BYTES = 300 * 1024 * 1024
MAX_IMPORT_TOTAL_BYTES = 500 * 1024 * 1024
MAX_IMPORT_DIR_FILES = 400
MAX_RETAINED_JOB_ASSETS = 5


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_source_paths(body: dict) -> list[str]:
    if not isinstance(body, dict):
        raise HostError("VALIDATION", 422, "请求体必须是 JSON 对象。")
    raw_list = body.get("file_paths")
    raw_single = body.get("file_path")
    paths: list[str] = []
    if raw_list is not None:
        if not isinstance(raw_list, list) or not raw_list:
            raise HostError("VALIDATION", 422, "file_paths 必须是非空文件路径列表。")
        for idx, item in enumerate(raw_list):
            if not isinstance(item, str) or not item.strip():
                raise HostError("VALIDATION", 422, f"file_paths[{idx}] 必须是非空文件路径。")
            paths.append(item.strip())
    elif raw_single is not None:
        if not isinstance(raw_single, str) or not raw_single.strip():
            raise HostError("VALIDATION", 422, "请提供模组文件路径 file_path。")
        lines = [line.strip() for line in raw_single.splitlines() if line.strip()]
        paths.extend(lines or [raw_single.strip()])
    else:
        raise HostError("VALIDATION", 422, "请提供模组文件路径 file_path 或 file_paths。")
    return paths


def _is_symlink_or_reparse(path: Path) -> bool:
    try:
        if path.is_symlink():
            return True
        st = path.lstat()
        if stat.S_ISLNK(st.st_mode):
            return True
        reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)
        if getattr(st, "st_file_attributes", 0) & reparse_flag:
            return True
        return False
    except OSError:
        return True


def _validate_source_sizes(paths: list[str]) -> None:
    total_files = 0
    total_bytes = 0

    def _account_file(file_path: Path, *, enforce_single_cap: bool) -> None:
        nonlocal total_files, total_bytes
        total_files += 1
        if total_files > MAX_IMPORT_DIR_FILES:
            raise HostError(
                "TOO_MANY_FILES",
                422,
                f"所选文件总数超过 {MAX_IMPORT_DIR_FILES} 个上限，请精简后分批导入。",
            )
        try:
            size = int(file_path.stat().st_size)
        except OSError:
            return
        if enforce_single_cap:
            limit = MAX_IMPORT_BUNDLE_BYTES if file_path.suffix.lower() == ".zip" else MAX_IMPORT_FILE_BYTES
            if size > limit:
                limit_mb = limit // (1024 * 1024)
                raise HostError(
                    "FILE_TOO_LARGE",
                    422,
                    f"模组文件超过 {limit_mb} MiB 上限（当前 {size // (1024 * 1024)} MiB），请拆分或压缩后重试。",
                )
        total_bytes += size
        if total_bytes > MAX_IMPORT_TOTAL_BYTES:
            limit_mb = MAX_IMPORT_TOTAL_BYTES // (1024 * 1024)
            raise HostError(
                "FILE_TOO_LARGE",
                422,
                f"所选模组总大小超过 {limit_mb} MiB 上限（当前 {total_bytes // (1024 * 1024)} MiB），请拆分或精简后重试。",
            )

    for path_str in paths:
        src_path = Path(path_str)
        try:
            is_dir = not _is_symlink_or_reparse(src_path) and src_path.is_dir()
        except OSError:
            is_dir = False

        if is_dir:
            stack = [src_path]
            seen_dirs: set[Path] = set()
            while stack:
                cur_dir = stack.pop()
                try:
                    resolved_dir = cur_dir.resolve()
                except OSError:
                    continue
                if resolved_dir in seen_dirs:
                    continue
                seen_dirs.add(resolved_dir)
                try:
                    children = sorted(cur_dir.iterdir(), key=lambda p: p.name.casefold())
                except OSError:
                    continue
                for child in children:
                    if _is_symlink_or_reparse(child):
                        continue
                    try:
                        child_is_dir = child.is_dir()
                    except OSError:
                        continue
                    if child_is_dir:
                        stack.append(child)
                        continue
                    try:
                        child_is_file = child.is_file()
                    except OSError:
                        continue
                    if child_is_file:
                        _account_file(child, enforce_single_cap=False)
            continue

        try:
            is_file = src_path.is_file()
        except OSError:
            is_file = False
        if is_file:
            _account_file(src_path, enforce_single_cap=True)


def _parse_optional_id_list(body: dict, key: str) -> list[str] | None:
    if key not in body or body[key] is None:
        return None
    val = body[key]
    if not isinstance(val, list) or any(not isinstance(item, str) or not item.strip() for item in val):
        raise HostError("VALIDATION", 422, f"{key} 必须是字符串列表。")
    return [item.strip() for item in val]


def _parse_bool(val, *, default: bool = False, field: str = "overwrite") -> bool:
    if val is None:
        return default
    if isinstance(val, bool):
        return val
    if isinstance(val, int):
        if val in (0, 1):
            return bool(val)
        raise HostError("VALIDATION", 422, f"{field} 必须是布尔值。")
    if isinstance(val, str):
        low = val.strip().lower()
        if low in ("true", "1", "yes"):
            return True
        if low in ("false", "0", "no"):
            return False
        raise HostError("VALIDATION", 422, f"{field} 必须是布尔值（收到 {val!r}）。")
    raise HostError("VALIDATION", 422, f"{field} 必须是布尔值。")


class ModuleImporterService:
    """Manages module import jobs, 3-pass extraction, preview, and pack install."""

    def __init__(
        self,
        host,
        *,
        adapter=None,
        sync_wait_s: float = 1.0,
        vision_ocr_fn=None,
    ):
        self.host = host
        self.adapter = adapter
        self.sync_wait_s = float(sync_wait_s)
        self.vision_ocr_fn = vision_ocr_fn
        self.jobs_dir = Path(host.data_dir) / "module_imports"
        self._lock = threading.RLock()
        self._install_lock = threading.Lock()
        self._jobs: dict[str, dict] = {}
        self._ingest_warnings: dict[str, list[str]] = {}
        self._cancel_tokens: dict[str, CancelToken] = {}
        self._installing_job_ids: set[str] = set()
        self._job_order: dict[str, int] = {}
        self._seq_counter = 0
        self._load_persisted_jobs()
        host.module_importer = self

    def _touch_job_order_locked(self, job_id: str) -> None:
        self._seq_counter += 1
        self._job_order[job_id] = self._seq_counter

    def _prune_job_assets_locked(self, *, protect_job_id: str | None = None) -> None:
        if not self.jobs_dir.is_dir():
            return
        jobs_root = self.jobs_dir.resolve()
        asset_dirs: dict[str, Path] = {}
        try:
            entries = list(self.jobs_dir.iterdir())
        except OSError:
            return
        for entry in entries:
            name = entry.name
            if not name.endswith("_assets"):
                continue
            jid = name[:-7]
            if not _JOB_ID_RE.fullmatch(jid):
                continue
            try:
                if _is_symlink_or_reparse(entry) or not entry.is_dir():
                    continue
                if entry.resolve().parent != jobs_root:
                    continue
            except OSError:
                continue
            asset_dirs[jid] = entry
        if not asset_dirs:
            return

        active_ids: set[str] = set(self._installing_job_ids)
        for jid, job in self._jobs.items():
            if job.get("status") == "running":
                active_ids.add(jid)

        ranked_non_running: list[tuple[tuple[int, str, str, int, int, str], str]] = []
        for jid, dir_path in asset_dirs.items():
            if jid in active_ids:
                continue
            job = self._jobs.get(jid)
            if not isinstance(job, dict):
                # Orphan staging dir without job JSON -> prune
                continue
            is_protected = 1 if (protect_job_id and jid == protect_job_id) else 0
            updated_ts = str(job.get("updated_at") or job.get("created_at") or "")
            created_ts = str(job.get("created_at") or "")
            order = self._job_order.get(jid, 0)
            try:
                mtime_ns = int(dir_path.stat().st_mtime_ns)
            except OSError:
                mtime_ns = 0
            ranked_non_running.append(((is_protected, updated_ts, created_ts, order, mtime_ns, jid), jid))

        ranked_non_running.sort(key=lambda item: item[0], reverse=True)
        keep_ids = active_ids | {
            jid for _, jid in ranked_non_running[:MAX_RETAINED_JOB_ASSETS]
        }

        for jid, dir_path in asset_dirs.items():
            if jid in keep_ids:
                continue
            shutil.rmtree(dir_path, ignore_errors=True)
            job = self._jobs.get(jid)
            if isinstance(job, dict) and job.get("staged_assets"):
                job["staged_assets"] = {}
                try:
                    self._persist_job(job)
                except OSError:
                    pass

    def _job_path(self, job_id: str) -> Path:
        if not isinstance(job_id, str) or not _JOB_ID_RE.fullmatch(job_id):
            raise HostError("JOB_NOT_FOUND", 404, f"找不到模组导入任务：{job_id}")
        return self.jobs_dir / f"{job_id}.json"

    def _load_persisted_jobs(self) -> None:
        if not self.jobs_dir.is_dir():
            return
        with self._lock:
            for path in sorted(self.jobs_dir.glob("*.json")):
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                if not isinstance(data, dict) or not isinstance(data.get("job_id"), str):
                    continue
                jid = data["job_id"]
                if not _JOB_ID_RE.fullmatch(jid):
                    continue
                if data.get("status") == "running":
                    data["status"] = "failed"
                    data["stage"] = "failed"
                    data["error"] = "宿主进程已重启，上次模组解析已中断，请重新发起解析。"
                    data["updated_at"] = _now_iso()
                    try:
                        self._persist_job(data)
                    except OSError:
                        pass
                self._jobs[jid] = data
                if isinstance(data.get("ingest_warnings"), list):
                    self._ingest_warnings[jid] = [str(w) for w in data["ingest_warnings"]]
            self._prune_job_assets_locked()

    def _persist_job(self, job: dict) -> None:
        self.jobs_dir.mkdir(parents=True, exist_ok=True)
        path = self._job_path(job["job_id"])
        encoded = json.dumps(job, ensure_ascii=False, indent=2).encode("utf-8")
        write_bytes_atomic(path, encoded)

    def _get_job_locked(self, job_id: str) -> dict:
        path = self._job_path(job_id)
        job = self._jobs.get(job_id)
        if job is None and path.is_file():
            try:
                loaded = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict) and loaded.get("job_id") == job_id:
                    job = loaded
                    self._jobs[job_id] = job
            except Exception:
                job = None
        if job is None:
            raise HostError("JOB_NOT_FOUND", 404, f"找不到模组导入任务：{job_id}")
        return job

    def list_jobs(self) -> dict:
        with self._lock:
            rows = sorted(
                self._jobs.values(),
                key=lambda row: str(row.get("created_at") or ""),
                reverse=True,
            )
            return {"ok": True, "jobs": [deepcopy(row) for row in rows]}

    def get_job(self, job_id: str) -> dict:
        with self._lock:
            job = self._get_job_locked(job_id)
            return {"ok": True, "job": deepcopy(job)}

    def inspect_bundle(self, body: dict) -> dict:
        self.host._require_ready()
        paths = _normalize_source_paths(body)
        _validate_source_sizes(paths)
        from .bundle import inspect_sources

        try:
            inspection = inspect_sources(paths)
        except ModuleIngestError as exc:
            raise HostError(exc.code, 422, exc.detail) from exc
        return {"ok": True, "inspection": inspection}

    def start_job(self, body: dict) -> dict:
        self.host._require_ready()
        if not isinstance(body, dict):
            raise HostError("VALIDATION", 422, "请求体必须是 JSON 对象。")
        file_paths = _normalize_source_paths(body)
        _validate_source_sizes(file_paths)
        file_path = file_paths[0]
        extract_entry_ids = _parse_optional_id_list(body, "extract_entry_ids")
        asset_entry_ids = _parse_optional_id_list(body, "asset_entry_ids")

        ocr_mode = body.get("ocr_mode") if body.get("ocr_mode") is not None else "auto"
        if not isinstance(ocr_mode, str) or ocr_mode not in _OCR_MODES:
            raise HostError("VALIDATION", 422, f"ocr_mode 必须是 {sorted(_OCR_MODES)} 之一。")

        provider_id = body.get("provider_id")
        if provider_id is not None and not isinstance(provider_id, str):
            raise HostError("VALIDATION", 422, "provider_id 必须是字符串。")
        model = body.get("model")
        if model is not None and not isinstance(model, str):
            raise HostError("VALIDATION", 422, "model 必须是字符串。")
        module_id_hint = body.get("module_id_hint")
        if module_id_hint is not None and not isinstance(module_id_hint, str):
            raise HostError("VALIDATION", 422, "module_id_hint 必须是字符串。")
        module_id_hint = (module_id_hint or "").strip() or None

        try:
            target = resolve_extraction_target(
                self.host,
                provider_id=provider_id,
                model=model,
                adapter=self.adapter,
            )
        except ModuleExtractionError as exc:
            raise HostError(exc.code, exc.status, exc.detail) from exc

        job_id = f"imp-{uuid.uuid4().hex[:12]}"
        now = _now_iso()
        job = {
            "job_id": job_id,
            "status": "running",
            "stage": "ingest",
            "progress": {"done": 0, "total": 5},
            "source_name": os.path.basename(file_path),
            "file_path": file_path,
            "file_paths": list(file_paths),
            "extract_entry_ids": extract_entry_ids,
            "asset_entry_ids": asset_entry_ids,
            "staged_assets": {},
            "provider_id": target["provider_id"],
            "model": target["model"],
            "ocr_mode": ocr_mode,
            "page_count": 0,
            "ocr_pages": [],
            "ingest_warnings": [],
            "warnings": [],
            "error": None,
            "draft": None,
            "validation": {"ok": False, "errors": [], "warnings": []},
            "installed_module_id": None,
            "created_at": now,
            "updated_at": now,
        }
        token = CancelToken()
        with self._lock:
            self._jobs[job_id] = job
            self._cancel_tokens[job_id] = token
            self._touch_job_order_locked(job_id)
            self._persist_job(job)
            self._prune_job_assets_locked(protect_job_id=job_id)

        done_event = threading.Event()
        worker = threading.Thread(
            target=self._run_job,
            args=(
                job_id,
                file_paths,
                extract_entry_ids,
                asset_entry_ids,
                provider_id,
                model,
                module_id_hint,
                ocr_mode,
                token,
                done_event,
            ),
            name=f"module-import-{job_id}",
            daemon=True,
        )
        worker.start()
        if self.sync_wait_s > 0:
            done_event.wait(timeout=self.sync_wait_s)

        with self._lock:
            return {"ok": True, "job": deepcopy(self._get_job_locked(job_id))}

    def _update_job(self, job_id: str, **fields) -> None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return
            job.update(fields)
            job["updated_at"] = _now_iso()
            self._touch_job_order_locked(job_id)
            try:
                self._persist_job(job)
            except OSError as exc:
                if fields.get("status") == "failed":
                    log = getattr(self.host, "log", None)
                    if log is not None:
                        log.warning("failed to persist failed job %s: %s", job_id, exc)
                else:
                    raise
            if fields.get("status") in ("ready_for_review", "failed", "installed"):
                self._prune_job_assets_locked(protect_job_id=job_id)

    def _run_job(
        self,
        job_id: str,
        file_paths: list[str],
        extract_entry_ids: list[str] | None,
        asset_entry_ids: list[str] | None,
        provider_id: str | None,
        model: str | None,
        module_id_hint: str | None,
        ocr_mode: str,
        token: CancelToken,
        done_event: threading.Event,
    ) -> None:
        job_assets_dir = (self.jobs_dir / f"{job_id}_assets").resolve()
        try:
            from .bundle import ingest_bundle

            job_assets_dir.mkdir(parents=True, exist_ok=True)
            ingest_result = ingest_bundle(
                file_paths,
                extract_entry_ids=extract_entry_ids,
                asset_entry_ids=asset_entry_ids,
                ocr_mode=ocr_mode,
                vision_ocr_fn=self.vision_ocr_fn,
                asset_staging_dir=job_assets_dir,
            )
            staged_assets = list(ingest_result.get("staged_assets") or [])
            staged_map = {
                str(row["rel_path"]): str(row["staged_path"])
                for row in staged_assets
                if isinstance(row, dict) and row.get("rel_path") and row.get("staged_path")
            }
            if not staged_assets:
                shutil.rmtree(job_assets_dir, ignore_errors=True)
            ingest_warnings = list(ingest_result.get("warnings") or [])
            with self._lock:
                self._ingest_warnings[job_id] = ingest_warnings
            total_scenes = max(
                1,
                len([c for c in (ingest_result.get("chunks") or []) if c.get("kind_hint") in ("scene", "mixed")])
                or len(ingest_result.get("chunks") or []),
            )
            total_steps = 4 + total_scenes  # ingest(1) + pass1(1) + pass2(N) + pass3(1) + compile(1)
            self._update_job(
                job_id,
                source_name=ingest_result.get("source_name") or os.path.basename(file_paths[0]),
                page_count=int(ingest_result.get("page_count") or 0),
                ocr_pages=list(ingest_result.get("ocr_pages") or []),
                staged_assets=staged_map,
                ingest_warnings=list(ingest_warnings),
                warnings=list(ingest_warnings),
                stage="pass1_map",
                progress={"done": 1, "total": total_steps},
            )

            def on_progress(stage: str, done: int, total: int) -> None:
                if stage == "pass1_map":
                    step_done = 2
                    next_stage = "pass2_scenes"
                elif stage == "pass2_scenes":
                    step_done = 2 + min(done, total_scenes)
                    next_stage = "pass3_statblocks" if done >= total else "pass2_scenes"
                elif stage == "pass3_statblocks":
                    step_done = 3 + total_scenes
                    next_stage = "compile"
                else:
                    step_done = 1
                    next_stage = stage
                self._update_job(
                    job_id,
                    stage=next_stage,
                    progress={"done": step_done, "total": total_steps},
                )

            raw_draft = extract_module(
                ingest_result,
                host=self.host,
                provider_id=provider_id,
                model=model,
                module_id_hint=module_id_hint,
                adapter=self.adapter,
                cancel_token=token,
                progress_callback=on_progress,
            )
            if staged_assets:
                raw_draft["assets"] = [
                    {
                        "name": row["name"],
                        "rel_path": row["rel_path"],
                        "role": row["role"],
                        "role_label": row["role_label"],
                        "size_bytes": row["size_bytes"],
                        "included": True,
                    }
                    for row in staged_assets
                ]

            self._update_job(job_id, stage="compile")
            packs_dir = getattr(self.host, "packs_builtin_dir", None)
            compiled = compile_pack(
                raw_draft,
                sibling_packs_dir=packs_dir,
                module_id_hint=module_id_hint,
                overwrite=False,
            )
            validation = validate_compiled_pack(
                compiled,
                sibling_packs_dir=packs_dir,
                overwrite=False,
            )
            merged_warnings = list(dict.fromkeys(ingest_warnings + compiled["warnings"]))
            self._update_job(
                job_id,
                status="ready_for_review",
                stage="ready",
                progress={"done": total_steps, "total": total_steps},
                warnings=merged_warnings,
                draft=compiled["draft"],
                validation=validation,
                error=None,
            )
        except (ModuleIngestError, ModuleExtractionError, PackCompileError) as exc:
            shutil.rmtree(job_assets_dir, ignore_errors=True)
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                staged_assets={},
                error=str(getattr(exc, "detail", None) or exc),
            )
        except Exception as exc:
            shutil.rmtree(job_assets_dir, ignore_errors=True)
            self._update_job(
                job_id,
                status="failed",
                stage="failed",
                staged_assets={},
                error=f"模组解析发生意外错误：{type(exc).__name__}: {exc}",
            )
        finally:
            done_event.set()

    def preview_job(self, job_id: str, body: dict) -> dict:
        self.host._require_ready()
        if not isinstance(body, dict) or not isinstance(body.get("draft"), dict):
            raise HostError("VALIDATION", 422, "请提供有效的草稿对象 draft。")
        overwrite = _parse_bool(body.get("overwrite"), default=False, field="overwrite")
        with self._lock:
            job = self._get_job_locked(job_id)
            if job.get("status") == "running":
                raise HostError("JOB_RUNNING", 409, "模组仍在解析中，请稍候完成后再试。")
            if job.get("status") == "failed":
                raise HostError("JOB_FAILED", 409, "失败的解析任务无法预览，请重新发起解析。")
            base_warnings = list(job.get("ingest_warnings") or self._ingest_warnings.get(job_id) or [])
        packs_dir = getattr(self.host, "packs_builtin_dir", None)
        try:
            compiled = compile_pack(
                body["draft"],
                sibling_packs_dir=packs_dir,
                overwrite=overwrite,
            )
            validation = validate_compiled_pack(
                compiled,
                sibling_packs_dir=packs_dir,
                overwrite=overwrite,
            )
        except PackCompileError as exc:
            raise HostError(exc.code, exc.status, exc.detail) from exc

        merged_warnings = list(dict.fromkeys(base_warnings + compiled["warnings"]))
        with self._lock:
            job = self._get_job_locked(job_id)
            job["draft"] = compiled["draft"]
            job["validation"] = validation
            job["warnings"] = merged_warnings
            job["updated_at"] = _now_iso()
            self._touch_job_order_locked(job_id)
            self._persist_job(job)
            return {"ok": True, "job": deepcopy(job)}

    def install_job(self, job_id: str, body: dict) -> dict:
        self.host._require_ready()
        if body is not None and not isinstance(body, dict):
            raise HostError("VALIDATION", 422, "请求体必须是 JSON 对象。")
        body = body if isinstance(body, dict) else {}
        overwrite = _parse_bool(body.get("overwrite"), default=False, field="overwrite")
        with self._lock:
            job = self._get_job_locked(job_id)
            if job.get("status") == "running":
                raise HostError("JOB_RUNNING", 409, "模组仍在解析中，请稍候完成后再安装。")
            if job.get("status") == "failed":
                raise HostError("JOB_FAILED", 409, "失败的解析任务无法安装，请重新发起解析。")
            draft = body.get("draft") if body.get("draft") is not None else job.get("draft")
            if not isinstance(draft, dict):
                raise HostError("INVALID_DRAFT", 422, "没有可安装的模组草稿。")
            base_warnings = list(job.get("ingest_warnings") or self._ingest_warnings.get(job_id) or [])
            staged_map = deepcopy(job.get("staged_assets") if isinstance(job.get("staged_assets"), dict) else {})
            self._installing_job_ids.add(job_id)

        try:
            packs_dir = getattr(self.host, "packs_builtin_dir", None)
            if not packs_dir:
                raise HostError("PACKS_DIR_MISSING", 500, "模组安装目录未配置。")

            job_assets_dir = (self.jobs_dir / f"{job_id}_assets").resolve()
            registered: dict[str, dict | None] = {"mod": None}
            with self._install_lock:
                try:
                    compiled = compile_pack(
                        draft,
                        sibling_packs_dir=packs_dir,
                        overwrite=overwrite,
                    )
                    module_id = compiled["module_id"]

                    asset_files: list[tuple[str, str]] = []
                    for row in compiled["draft"].get("assets") or []:
                        if not row.get("included"):
                            continue
                        rel_path = row["rel_path"]
                        staged_raw = staged_map.get(rel_path)
                        if not isinstance(staged_raw, str) or not staged_raw.strip():
                            raise HostError("INVALID_ASSET", 422, f"找不到待归档附件的暂存路径：{rel_path}")
                        staged_resolved = Path(staged_raw).resolve()
                        if job_assets_dir not in staged_resolved.parents or not staged_resolved.is_file():
                            raise HostError("INVALID_ASSET", 422, f"非法的附件暂存路径：{rel_path}")
                        asset_files.append((rel_path, str(staged_resolved)))

                    def _verify_registered(_target_dir: Path, _validation: dict) -> None:
                        modules = self.host._installed_modules()
                        found = next((m for m in modules if m.get("id") == module_id), None)
                        if found is None or not found.get("valid", True):
                            raise HostError(
                                "MODULE_INVALID",
                                422,
                                f"安装后未能在模组库找到有效模组：{module_id}",
                            )
                        registered["mod"] = found

                    _, validation = write_pack_atomic(
                        compiled,
                        packs_dir,
                        overwrite=overwrite,
                        post_install_check=_verify_registered,
                        asset_files=asset_files or None,
                    )
                except PackCompileError as exc:
                    raise HostError(exc.code, exc.status, exc.detail) from exc

            mod = registered["mod"]
            merged_warnings = list(dict.fromkeys(base_warnings + compiled["warnings"]))
            with self._lock:
                self._installing_job_ids.discard(job_id)
                job = self._get_job_locked(job_id)
                job["status"] = "installed"
                job["stage"] = "installed"
                job["installed_module_id"] = module_id
                job["draft"] = compiled["draft"]
                job["validation"] = validation
                job["warnings"] = merged_warnings
                job["updated_at"] = _now_iso()
                self._touch_job_order_locked(job_id)
                self._persist_job(job)
                self._prune_job_assets_locked(protect_job_id=job_id)
                return {
                    "ok": True,
                    "module_id": module_id,
                    "module": mod,
                    "job": deepcopy(job),
                }
        finally:
            with self._lock:
                self._installing_job_ids.discard(job_id)
