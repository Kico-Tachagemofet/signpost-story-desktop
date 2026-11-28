"""Read-only adapters over existing Host/event/memory projections.

No director/app caller is changed by this increment. The caller supplies approved
method directories and actual task scope; the adapter never opens configuration,
credentials, other chats or arbitrary save paths.
"""
from copy import deepcopy
from pathlib import Path
import hashlib
import json

from .agent_materials import FileRoot, MaterialError, MaterialWorkspace, RecordMaterial

EXCLUDED_EVENTS = frozenset(("director.read_result",))
REF_PREFIXES = ("event:", "memory_page:", "prep:", "direction:", "note:", "sidequest:", "feedback:", "file:")
FACT_PREFIXES = ("player.", "narration.", "npc.", "env.", "engine.", "world.", "scene.",
                 "combat.", "time.", "jiaobei.", "constraint.", "record.voided", "brief.", "action.")


def discover_skills_root(repo_root):
    """Locate installed skills root (.agents/skills) or packaged fallback (runtime-methods)."""
    if repo_root is None:
        return None
    repo = Path(repo_root).resolve()
    primary = repo / ".agents" / "skills"
    if primary.is_dir():
        return primary
    fallback = repo / "runtime-methods"
    if fallback.is_dir():
        return fallback
    return None


def project_roots(repo_root, module_id, *, method_roots=(), source_roots=()):
    """Directory families, not a method/file index. Extra approved roots are data.

    All game skills installed below .agents/skills (or packaged runtime-methods)
    are discoverable, including new skill directories. Sources stored elsewhere
    use their approved directory as an extra FileRoot, without adding a code key
    for each document.
    """
    repo = Path(repo_root).resolve()
    if not isinstance(module_id, str) or not module_id or Path(module_id).name != module_id or module_id in (".", ".."):
        raise MaterialError("invalid_scope", "模组身份需要当前任务的单个模组名。")
    skills_dir = discover_skills_root(repo) or (repo / ".agents" / "skills")
    return (
        FileRoot("game_skills", skills_dir, "methods", "游戏已安装的下游 skill、参考页和模板"),
        FileRoot("module", repo / "packs" / module_id, "module", "当前模组原文与资料"),
        FileRoot("party", repo / "party", "party", "本项目队伍原始人物材料"),
        *tuple(method_roots),
        *tuple(source_roots),
    )


def related_refs(value):
    refs = []
    def add(ref):
        if ref not in refs:
            refs.append(ref)
    def walk(item, key=None):
        if isinstance(item, dict):
            for name, child in item.items():
                walk(child, name)
        elif isinstance(item, (list, tuple)):
            for child in item:
                walk(child, key)
        elif isinstance(item, str):
            if item.startswith(REF_PREFIXES):
                add(item)
            elif key in ("source_event_id", "source_event_ids") and item:
                add("event:" + item)
    walk(value)
    return tuple(refs)


def event_material(event, text_reader=None):
    """Reuse the existing event text reader when supplied; never clip its output."""
    event = deepcopy(event)
    event_id = event.get("event_id")
    if not isinstance(event_id, str) or not event_id:
        raise MaterialError("invalid_source", "有效事件需要来源身份。")
    payload = event.get("payload") or {}
    if text_reader is not None:
        text = text_reader(event)
    elif event.get("type") == "narration.rendered":
        text = payload.get("prose") or ""
    elif event.get("type") in ("player.action", "npc.line") and isinstance(payload.get("text"), str):
        text = payload["text"]
    else:
        text = json.dumps(payload, ensure_ascii=False, indent=1)
    if not isinstance(text, str):
        raise MaterialError("invalid_source", "事件读取器需要交付原文文本。")
    return RecordMaterial("event:" + event_id, "events", str(payload.get("label") or event.get("type") or event_id),
        "当前分支的有效事件及原文", text, event, related_refs(event))


def memory_material(page):
    """Full existing page record: summary/facts/source/active state all preserved."""
    page = deepcopy(page)
    page_id = page.get("page_id")
    if not isinstance(page_id, str) or not page_id:
        raise MaterialError("invalid_source", "记忆页需要真实 page_id。")
    return RecordMaterial("memory_page:" + page_id, "memory", str(page.get("title") or page_id),
        "当前局分支记忆页原记录，保留来源及 active 状态", json.dumps(page, ensure_ascii=False, indent=1),
        page, related_refs(page))


class HostMaterialAccess:
    """Bind an existing Host task to the portable read-only library.

    memory_reader normally reuses service.memory.pages. Passing a callable allows
    independent fake/local checks without importing or starting the product.
    extra_records carries existing prep/note/guidance/feedback projections.
    """
    def __init__(self, host, repo_root, *, method_roots=(), source_roots=(), memory_reader=None,
                 event_text_reader=None, extra_records=None, aliases=None, task_guard=None):
        self.host, self.repo_root = host, Path(repo_root).resolve()
        self.method_roots = tuple(method_roots)
        self.source_roots = tuple(source_roots)
        self.memory_reader, self.event_text_reader = memory_reader, event_text_reader
        self.extra_records, self.aliases = extra_records, dict(aliases or {})
        self.task_guard = task_guard

    def open_task(self, scope, state=None):
        host = self.host
        with host.lock:
            session = host.session
            if session is None:
                raise MaterialError("task_stale", "当前没有该任务的有效游戏局。")
            module_id = (session.state.get("campaign") or {}).get("module_id") or session.meta.get("module_id")
            if (scope.game_id, scope.branch_id, scope.module_id) != (session.game_id, session.branch_id, module_id):
                raise MaterialError("task_stale", "资料请求不属于当前局、分支或模组。")

        def guard():
            with host.lock:
                if host.session is not session:
                    raise MaterialError("task_stale", "手札已切换，旧任务资料不作用于新局。")
                effective_ids = [row.get("event_id") for row in session.effective_view()
                                 if str(row.get("type") or "").startswith(FACT_PREFIXES)]
                return {"game_id": session.game_id, "branch_id": session.branch_id,
                        "module_id": (session.state.get("campaign") or {}).get("module_id") or session.meta.get("module_id"),
                        "engine_revision": session.revision,
                        "effective_fact_refs": hashlib.sha256(json.dumps(effective_ids, ensure_ascii=False).encode()).hexdigest(),
                        "task_identity": deepcopy(self.task_guard(session, scope)) if self.task_guard else None}

        def records():
            with host.lock:
                if host.session is not session or session.branch_id != scope.branch_id:
                    raise MaterialError("task_stale", "原局／分支已变化。")
                events = deepcopy(session.effective_view())
                if self.memory_reader is None:
                    from . import memory
                    pages = deepcopy(memory.pages(session))
                else:
                    pages = deepcopy(self.memory_reader(session))
                extras = list(self.extra_records(session) if self.extra_records else ())
            result = [event_material(row, self.event_text_reader) for row in events
                      if not str(row.get("type") or "").startswith("model.")
                      and row.get("type") not in EXCLUDED_EVENTS]
            result.extend(memory_material(row) for row in pages)
            result.extend(deepcopy(extras))
            return result

        workspace = MaterialWorkspace(self.repo_root,
            project_roots(self.repo_root, scope.module_id, method_roots=self.method_roots,
                          source_roots=self.source_roots),
            record_loader=records, guard=guard, aliases=self.aliases)
        return workspace.open_task(scope, state)
