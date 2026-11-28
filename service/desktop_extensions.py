"""Cold-start local extension registration. Authoring sources are never a fallback."""
from __future__ import annotations

from copy import deepcopy
import importlib.abc
import importlib.util
import json
from pathlib import Path, PurePosixPath
import re
import sys

from fastapi import Request
from starlette.concurrency import run_in_threadpool

from .host import HostError

SCHEMA = "story-extension-registry/1"
ID = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
_OWNERS = {}


class _InstalledModules(importlib.abc.MetaPathFinder):
    """Keep a package's declared Python namespace in its installed directory."""

    def __init__(self, ident, sources):
        self.ident = ident
        self.prefix = "service." + ident.replace("-", "_")
        self.sources = sources

    def find_spec(self, fullname, path=None, target=None):
        if fullname != self.prefix and not fullname.startswith(self.prefix + "_"):
            return None
        source = self.sources.get(fullname)
        if source is None:
            raise ImportError("拓展依赖未列在安装包模块清单中：" + fullname)
        return importlib.util.spec_from_file_location(fullname, source)


def _relative(value):
    if not isinstance(value, str) or not value or "\\" in value or ":" in value:
        raise ValueError("拓展路径需要为包内相对路径。")
    parts = PurePosixPath(value).parts
    if PurePosixPath(value).is_absolute() or any(p in (".", "..") for p in parts):
        raise ValueError("拓展路径超出安装目录。")
    return parts


def _inside(base, relative):
    root = Path(base).resolve()
    target = root.joinpath(*_relative(relative)).resolve()
    if not target.is_relative_to(root) or target == root:
        raise ValueError("拓展路径超出安装目录。")
    return target


def read_snapshot(data_dir):
    root = Path(data_dir) / "extensions"
    filename = root / "registry.json"
    if not filename.exists():
        return {"schema": "story-extension-snapshot/1", "packages": [], "errors": []}
    try:
        registry = json.loads(filename.read_text(encoding="utf-8"))
        if registry.get("schema") != SCHEMA or not isinstance(registry.get("packages"), dict):
            raise ValueError("拓展登记格式无法识别。")
        packages, errors = [], []
        for ident, row in registry["packages"].items():
            if not isinstance(row, dict) or row.get("installed") is not True or row.get("enabled") is not True:
                continue
            try:
                if not ID.fullmatch(ident):
                    raise ValueError("拓展标识无法识别。")
                directory = _inside(root, row["install_dir"])
                packages.append({"id": ident, "version": row.get("version"),
                                 "install_dir": row["install_dir"], "directory": str(directory),
                                 "manifest": json.loads((directory / "extension.json").read_text(encoding="utf-8"))})
            except Exception as exc:
                errors.append({"id": ident, "code": "EXTENSION_INVALID", "detail": str(exc)})
        return {"schema": "story-extension-snapshot/1", "packages": packages, "errors": errors}
    except Exception as exc:
        return {"schema": "story-extension-snapshot/1", "packages": [],
                "errors": [{"id": None, "code": "EXTENSION_REGISTRY_INVALID", "detail": str(exc)}]}


def register_desktop_extensions(app, host, json_body):
    # The Electron boot snapshot is transient and stays independent of model settings.
    snapshot = getattr(host, "desktop_extensions_snapshot", None)
    if snapshot is None:
        snapshot = deepcopy((host.host_config or {}).get("desktop_extensions"))
    if not isinstance(snapshot, dict) or snapshot.get("schema") != "story-extension-snapshot/1":
        snapshot = read_snapshot(host.data_dir)
    host.desktop_extensions_snapshot = deepcopy(snapshot)
    host.desktop_extension_shutdown = []
    host.desktop_extension_resume = []
    host.desktop_extension_maintenance = {}
    results = deepcopy(snapshot.get("errors") or [])
    for item in snapshot.get("packages") or []:
        loaded = []
        finder = None
        modules_ready = False
        maintenance = {"available": False, "actions": []}
        routes = list(app.router.routes)
        handlers = dict(app.exception_handlers)
        original_services = {name: getattr(host, name, None) for name in ("spirit", "sillytavern")}
        try:
            ident, manifest = item["id"], item["manifest"]
            if not ID.fullmatch(ident) or manifest.get("id") != ident or manifest.get("schema") != "story-extension/1" or manifest.get("host_api") not in (1, 2):
                raise ValueError("拓展与宿主接口版本不匹配。")
            builtin_sillytavern = ident == "sillytavern" and getattr(host, "sillytavern", None) is not None
            directory = _inside(Path(host.data_dir) / "extensions", item["install_dir"])
            if directory != Path(item["directory"]).resolve():
                raise ValueError("拓展安装目录与启动登记不一致。")
            backend = manifest.get("backend") or {}
            modules = backend.get("modules")
            if not isinstance(modules, list) or not modules:
                raise ValueError("拓展缺少后台模块清单。")
            names = []
            sources = {}
            prefix = "service." + ident.replace("-", "_")
            for filename in modules:
                parts = _relative(filename)
                if len(parts) != 2 or parts[0] != "service" or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*\.py", parts[1]):
                    raise ValueError("后台模块需要明确列在service目录。")
                name = "service." + parts[1][:-3]
                source = _inside(directory, filename)
                if name != prefix and not name.startswith(prefix + "_"):
                    raise ValueError("后台模块名称需要使用拓展自己的前缀：" + prefix)
                if not source.is_file():
                    raise ValueError("安装包缺少后台模块：" + filename)
                owner = _OWNERS.get(name)
                if name in names or (not builtin_sillytavern and name in sys.modules and owner != (ident, str(source))):
                    raise ValueError("后台模块名称已被另一模块占用：" + name)
                names.append(name)
                sources[name] = source
            entry_module, separator, entry_name = backend.get("entry", "").partition(":")
            if not separator or entry_module not in names or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", entry_name):
                raise ValueError("后台入口不在已登记模块中。")
            declared = backend.get("maintenance")
            if declared is not None:
                if not isinstance(declared, dict) or set(declared) != {"entry", "actions"}:
                    raise ValueError("维护入口需要明确列出入口与动作。")
                maintenance_module, separator, maintenance_name = str(declared.get("entry", "")).partition(":")
                actions = declared.get("actions")
                if (not separator or maintenance_module not in names
                        or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", maintenance_name)
                        or not isinstance(actions, list) or not actions
                        or len(set(actions)) != len(actions) or any(action not in ("status", "migrate") for action in actions)):
                    raise ValueError("维护入口或动作不在已登记清单中。")
            if builtin_sillytavern:
                if declared is not None:
                    from . import sillytavern_maintenance
                    maintain = getattr(sillytavern_maintenance, maintenance_name)
                    if not callable(maintain):
                        raise ValueError("维护入口不是可调用函数。")
                    host.desktop_extension_maintenance[ident] = {"call": maintain, "actions": list(actions)}
                    maintenance = {"available": True, "actions": list(actions)}
                results.append({"id": ident, "version": manifest["version"], "available": True,
                                "builtin": True, "maintenance": maintenance})
                continue
            finder = _InstalledModules(ident, sources)
            sys.meta_path.insert(0, finder)
            for name, filename in zip(names, modules):
                if name in sys.modules:
                    source = sources[name]
                    if Path(getattr(sys.modules[name], "__file__", "")).resolve() != source:
                        raise ValueError("后台依赖不来自当前安装包：" + name)
                    _OWNERS[name] = (ident, str(source))
                    loaded.append(name)
                    continue
                source = _inside(directory, filename)
                spec = importlib.util.spec_from_file_location(name, source)
                if spec is None or spec.loader is None:
                    raise ValueError("后台模块无法加载。")
                module = importlib.util.module_from_spec(spec)
                sys.modules[name] = module
                _OWNERS[name] = (ident, str(source))
                loaded.append(name)
                spec.loader.exec_module(module)
            # Relative imports may load another declared module ahead of its row.
            for name, source in sources.items():
                module = sys.modules.get(name)
                if module is None or Path(getattr(module, "__file__", "")).resolve() != source:
                    raise ValueError("后台模块没有完整来自当前安装包：" + name)
                _OWNERS[name] = (ident, str(source))
            modules_ready = True
            if declared is not None:
                maintain = getattr(sys.modules[maintenance_module], maintenance_name)
                if not callable(maintain):
                    raise ValueError("维护入口不是可调用函数。")
                host.desktop_extension_maintenance[ident] = {"call": maintain, "actions": list(actions)}
                maintenance = {"available": True, "actions": list(actions)}
            register = getattr(sys.modules[entry_module], entry_name)
            registered = register(app, host, json_body)
            shutdown = getattr(registered, "shutdown", None)
            if callable(shutdown):
                host.desktop_extension_shutdown.append(shutdown)
                resume = getattr(registered, "resume_after_shutdown", None)
                if callable(resume):
                    host.desktop_extension_resume.append(resume)
            results.append({"id": ident, "version": manifest["version"], "available": True,
                            "maintenance": maintenance})
        except Exception as exc:
            app.router.routes[:] = routes
            app.exception_handlers = handlers
            for name, original in original_services.items():
                service = getattr(host, name, None)
                if service is not original:
                    try:
                        if service is not None and callable(getattr(service, "shutdown", None)):
                            service.shutdown()
                    except Exception:
                        pass
                    setattr(host, name, original)
            if not modules_ready:
                if finder in sys.meta_path:
                    sys.meta_path.remove(finder)
                for name in reversed(loaded):
                    sys.modules.pop(name, None)
                    _OWNERS.pop(name, None)
                for name in getattr(finder, "sources", {}):
                    module = sys.modules.get(name)
                    if module is not None and Path(getattr(module, "__file__", "")).resolve() == finder.sources[name]:
                        sys.modules.pop(name, None)
                        _OWNERS.pop(name, None)
            results.append({"id": item.get("id"), "available": False,
                            "code": getattr(exc, "code", None) or "EXTENSION_LOAD_FAILED", "detail": str(exc),
                            "maintenance": maintenance})
            host.log.error("拓展未接入 id=%s reason=%s", item.get("id"), exc)
    host.desktop_extensions_status = results

    @app.get("/extensions/status")
    def extension_status():
        return {"ok": True, "host_api": 2, "extensions": deepcopy(host.desktop_extensions_status)}

    @app.post("/extensions/{extension_id}/maintenance")
    async def extension_maintenance(extension_id: str, request: Request):
        body = await json_body(request)
        action = body.get("action")
        if (action not in ("status", "migrate")
                or set(body) != ({"action"} if action == "status" else {"action", "confirm"})
                or action == "migrate" and body.get("confirm") is not True):
            raise HostError("EXTENSION_MAINTENANCE_VALIDATION", 422, "请先查看维护状态，再明确确认迁移。")
        declared = host.desktop_extension_maintenance.get(extension_id)
        if declared is None or action not in declared["actions"]:
            raise HostError("EXTENSION_MAINTENANCE_UNAVAILABLE", 409, "这个拓展当前没有可用的维护入口。")
        return await run_in_threadpool(declared["call"], action,
                                       {} if action == "status" else {"confirm": True},
                                       host_data_dir=Path(host.data_dir))
