"""Actual method content sent to director/2 and actor/2 calls.

The module-director skill is the maintained source.  This loader reads the
entry, state division, handoff template and note template into the request body
(the model must receive content, not a path), records a stable version, and
exposes the remaining pages as on-demand ``method:<key>`` references.
"""
from copy import deepcopy
import hashlib
import os
from pathlib import Path
from urllib.parse import quote

from . import config

ROOT = os.path.join(config.REPO_DIR, ".agents", "skills", "module-director")

BASIC = (
    ("skill_entry", "SKILL.md", "导演入口、职责分工与按需调度"),
    ("scene_handoff", "assets/scene-handoff-template.md", "导演调整单：演员指导与说明分层"),
    ("session_notes", "assets/session-notes-template.md", "本局导演笔记与条目状态"),
    ("state_interface", "references/state-interface.md", "状态、调用与材料入口"),
)
INDEX = {
    "scene_focus": ("references/scene-focus.md", "场景重心与推进"),
    "toolbox": ("references/steering-toolbox.md", "调度与场面技法工具箱"),
    "cases": ("references/cases.md", "注意力与邀请案例"),
    "sidequest_flow": ("references/sidequest-flow.md", "支线准入与导演任务书"),
    "sidequest_design": ("references/sidequest-design.md", "支线创作基准"),
    "detail_provenance": ("references/detail-provenance.md", "场景事实对照与可选探测"),
    "methods_source": ("references/methods.md", "方法来源与项目转化"),
}
MAX_METHOD_FILE = 200 * 1024
ROLE_SEAM = "prompts/director/role-scope.md"


def _sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class DirectorMethods:
    def __init__(self, root=None):
        self.root = os.path.abspath(root or ROOT)
        self._cache = None

    def _read(self, relative):
        path = os.path.join(self.root, relative)
        try:
            if not os.path.isfile(path):
                return None
            with open(path, encoding="utf-8", newline="") as stream:
                return stream.read()
        except OSError:
            return None

    def load(self):
        basic, missing = [], []
        for key, relative, purpose in BASIC:
            text = self._read(relative)
            if text is None:
                missing.append({"ref": "method:" + key, "path": relative, "detail": "方法文件暂未读到"})
                continue
            basic.append({"ref": "method:" + key, "key": key, "path": relative,
                          "purpose": purpose, "sha256": _sha(text), "text": text})
        index = []
        for key, (relative, purpose) in INDEX.items():
            text = self._read(relative)
            index.append({"ref": "method:" + key, "key": key, "path": relative, "purpose": purpose,
                          "sha256": _sha(text) if text is not None else None,
                          "available": text is not None})
        version = _sha("\n".join(f"{row['ref']}:{row['sha256']}" for row in basic)
                       + "\n" + "\n".join(f"{row['ref']}:{row['sha256']}" for row in index))
        self._cache = {"version": version, "root": self.root, "basic": basic, "index": index,
                       "missing": missing,
                       "coverage": {"basic_sent": len(basic), "basic_missing": len(missing),
                                    "on_demand": len(index)}}
        return deepcopy(self._cache)

    def aliases(self):
        """Historical keys remain aliases; discovery itself is directory based."""
        rows = [(key, relative) for key, relative, _ in BASIC]
        rows.extend((key, relative) for key, (relative, _) in INDEX.items())
        return {"method:" + key: "file:director_methods/" + quote(relative.replace("\\", "/"), safe="/-._~")
                for key, relative in rows}

    def technical_seams(self):
        """The separately approved role scope precedes unchanged method sources."""
        path = Path(__file__).resolve().parent / ROLE_SEAM
        try:
            text = path.read_bytes().decode("utf-8")
        except OSError:
            return []
        return [{"ref": "method:role_scope", "version": "s0-role-scope/1",
                 "source": "handoffs/2026-11-01-prompt-diy-integration/s0-text-seams.md#2",
                 "path": "service/" + ROLE_SEAM, "sha256": _sha(text), "text": text}]

    def read(self, ref):
        """`method:<key>` → {ref, status, text?, sha256?, path, detail?}"""
        if not isinstance(ref, str) or not ref.startswith("method:"):
            return {"ref": ref, "status": "out_of_scope", "detail": "不是方法来源"}
        key = ref.split(":", 1)[1]
        pack = self.load()
        row = next((item for item in pack["basic"] + pack["index"] if item["ref"] == ref), None)
        if row is None:
            return {"ref": ref, "status": "missing", "detail": "没有这个方法入口", "key": key}
        if not row.get("available", True):
            return {"ref": ref, "status": "missing", "detail": "方法文件暂未读到", "path": row.get("path")}
        text = self._read(row["path"])
        if text is None:
            return {"ref": ref, "status": "missing", "detail": "方法文件暂未读到", "path": row.get("path")}
        return {"ref": ref, "status": "read", "text": text, "sha256": _sha(text),
                "path": row["path"], "purpose": row.get("purpose")}
