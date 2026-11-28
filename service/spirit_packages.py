"""Pinned local method/meaning packages with optional, explicit GitHub updates.

Private readings never enter network requests. Downloaded executors must match
the reviewed bundled source after CRLF/LF normalization; unsupported program changes leave the old version
active. Prose/data updates are validated then activated by one atomic state write.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
import uuid
import zipfile

from .spirit_tools import RESOURCE_ROOT, lite


KINDS = ("method", "meanings")
REPOSITORIES = {"method": "Kico-Tachagemofet/symbol-anchor-check", "meanings": "Kico-Tachagemofet/kico-tarot-meanings"}
DEFAULT_REFS = {"method": "master", "meanings": "main"}
MAX_FILE = 2 * 1024 * 1024
MAX_ARCHIVE = 8 * 1024 * 1024
MAX_EXPANDED = 16 * 1024 * 1024
MAX_FILES = 512
EXECUTORS = {
    "method": ("phase3_unfold.py", "card_meanings.py", "addons/miracle-anchor-addon/miracle_unfold.py"),
    "meanings": ("card_meanings.py",),
}
METHOD_REQUIRED = (
    "SKILL.md", "README.md", "SOURCES.md", "references/input-and-evidence.md", "references/meaning-pack.md",
    "references/voice-paragraph.md", "addons/symbol-field-weighing/SKILL.md",
    "addons/symbol-field-weighing/references/element-combinations.md",
    "addons/symbol-field-weighing/references/element-relations.md",
    "addons/symbol-field-weighing/references/hot-cold-dry-moist.md",
    "addons/symbol-field-weighing/references/three-properties.md",
    "addons/miracle-anchor-addon/SKILL.md", "addons/miracle-anchor-addon/miracle.json",
    "data/tarot/atu.json", "data/tarot/pips.json", "data/tarot/courts.json", "LICENSE-MEANING-READER",
) + EXECUTORS["method"]


class SpiritPackageError(ValueError):
    def __init__(self, code, detail, status=422):
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def _json(data):
    def unique(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise ValueError("duplicate JSON key")
            out[key] = value
        return out
    return json.loads(data, object_pairs_hook=unique)


def _atomic(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        with temporary.open("w", encoding="utf-8", newline="\n") as stream:
            json.dump(value, stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n"); stream.flush(); os.fsync(stream.fileno())
        for attempt, delay in enumerate((0, .02, .05, .1, .2)):
            if delay:
                time.sleep(delay)
            try:
                os.replace(temporary, path)
                break
            except OSError as exc:
                if attempt == 4 or os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32, 33):
                    raise
    finally:
        temporary.unlink(missing_ok=True)


def _replace_directory(staged, destination):
    """Retry only the rename of one already copied and verified directory."""
    staged, destination = os.fspath(staged), os.fspath(destination)
    for attempt, delay in enumerate((0, .02, .05, .1, .2)):
        if delay:
            time.sleep(delay)
        try:
            return os.replace(staged, destination)
        except OSError as exc:
            if attempt == 4 or os.name != "nt" or getattr(exc, "winerror", None) not in (5, 32, 33):
                raise


def _kind(kind):
    if kind not in KINDS:
        raise SpiritPackageError("PACKAGE_KIND", "资料包类型应为方法或牌意。")
    return kind


def _files(root):
    root = Path(root)
    if not root.is_dir() or root.is_symlink():
        raise SpiritPackageError("PACKAGE_PATH", "请选择完整资料包目录。")
    files, total = {}, 0
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part.startswith(".") or part in ("__pycache__", "tests") for part in rel.parts):
            continue
        if path.is_symlink():
            raise SpiritPackageError("PACKAGE_PATH", "资料包中包含不受支持的文件链接。")
        if not path.is_file():
            continue
        if path.name == "meanings.local.json":
            continue
        if path.suffix.lower() not in (".md", ".json", ".py", "") and not path.name.startswith("LICENSE"):
            continue
        size = path.stat().st_size
        total += size
        if size > MAX_FILE or total > MAX_EXPANDED or len(files) >= MAX_FILES:
            raise SpiritPackageError("PACKAGE_SIZE", "资料包超过本地大小限制。")
        files[rel.as_posix()] = path.read_bytes()
    if not files:
        raise SpiritPackageError("PACKAGE_EMPTY", "所选目录没有完整资料。")
    return files


def _content_digest(files):
    inventory = {name: _sha(data) for name, data in sorted(files.items())}
    return _sha(json.dumps(inventory, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")), inventory


def _executors_match(kind, files, bundle):
    supplied = {name for name in files if name.lower().endswith(".py")}
    allowed = set(EXECUTORS[kind])
    if supplied - allowed or (kind == "method" and supplied != allowed):
        return False
    # Optional pack readers use the same baseline as the bundled method.
    # GitHub archives and Windows checkouts can differ only in line endings.
    return all(files[name].replace(b"\r\n", b"\n") ==
               (bundle / "method" / name).read_bytes().replace(b"\r\n", b"\n") for name in supplied)


class _NoExternalRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, request, fp, code, msg, headers, newurl):
        parsed = urllib.parse.urlsplit(newurl)
        if parsed.scheme != "https" or parsed.hostname not in ("api.github.com", "codeload.github.com"):
            raise SpiritPackageError("PACKAGE_NETWORK", "资料更新跳转到了不受支持的来源。")
        return super().redirect_request(request, fp, code, msg, headers, newurl)


def _fetch(url, limit):
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in ("api.github.com", "codeload.github.com"):
        raise SpiritPackageError("PACKAGE_NETWORK", "资料更新来源不受支持。")
    request = urllib.request.Request(url, headers={"User-Agent": "Signpost-Spirit-Packages/1", "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.build_opener(_NoExternalRedirect()).open(request, timeout=30) as response:
            data = response.read(limit + 1)
    except SpiritPackageError:
        raise
    except Exception:
        raise SpiritPackageError("PACKAGE_NETWORK", "暂时无法下载资料更新，当前版本已保留。", 503) from None
    if len(data) > limit:
        raise SpiritPackageError("PACKAGE_SIZE", "资料下载超过大小限制，当前版本已保留。")
    return data


class SpiritPackages:
    def __init__(self, data_dir, *, bundled_root=None, fetcher=None):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.bundle = Path(bundled_root) if bundled_root else RESOURCE_ROOT
        self.state_path = self.root / "packages.json"
        self.fetcher = fetcher or _fetch
        self.lock = threading.RLock()
        self.state = {"schema": 1, "meanings_enabled": False, "packages": {kind: {"active": None, "versions": [],
                     "subscription": {"enabled": False, "repository": REPOSITORIES[kind], "ref": DEFAULT_REFS[kind]}} for kind in KINDS}}
        existing = self.state_path.exists()
        if existing:
            try:
                saved = _json(self.state_path.read_text(encoding="utf-8"))
                if saved.get("schema") != 1 or type(saved.get("meanings_enabled")) is not bool:
                    raise ValueError("invalid state")
                packages = saved["packages"]
                if not isinstance(packages, dict) or "method" not in packages or set(packages) - set(KINDS):
                    raise ValueError("invalid package records")
                missing_meanings = "meanings" not in packages
                packages.setdefault("meanings", self.state["packages"]["meanings"])
                for kind in KINDS:
                    p = saved["packages"][kind]
                    self._subscription(kind, p["subscription"])
                    active = p["active"]
                    if not isinstance(p["versions"], list) or (kind == "method" and active is None):
                        raise ValueError("invalid active package")
                    for digest in (active, p.get("previous")):
                        if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest)):
                            raise ValueError("invalid package digest")
            except Exception:
                raise SpiritPackageError("PACKAGE_STATE", "资料版本记录无法读取；原目录已保留，请恢复记录。", 409) from None
        else:
            self._install("method", self.bundle / "method", {"kind": "bundled"}, save=False)
        reader_path = self.bundle / "method/card_meanings.py"
        if not reader_path.is_file():
            raise SpiritPackageError("PACKAGE_PATH", "内置方法包缺少牌意读取程序。")
        spec = importlib.util.spec_from_file_location("_spirit_meaning_reader", reader_path)
        self.reader = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.reader)
        if existing:
            state = self._with_package_flags(deepcopy(saved))
            if missing_meanings or state != saved:
                _atomic(self.state_path, state)
            self.state = state
        else:
            meanings = self.bundle / "meanings"
            if meanings.exists() or meanings.is_symlink():
                try:
                    self._install("meanings", meanings, {"kind": "bundled"}, save=False)
                except SpiritPackageError as exc:
                    if exc.code != "PACKAGE_EMPTY":
                        raise
            candidate = deepcopy(self.state)
            candidate["meanings_enabled"] = os.environ.get("DND_PUBLIC_EDITION") != "1"
            self._set_state(candidate)

    @staticmethod
    def _with_package_flags(state):
        if state["packages"]["meanings"]["active"] is None:
            state["meanings_enabled"] = False
        for kind, package in state["packages"].items():
            package.setdefault("previous", None)
            package["installed"] = bool(package["active"])
            package["enabled"] = package["installed"] and (kind == "method" or state["meanings_enabled"])
        return state

    def _set_state(self, candidate, *, save=True):
        self._with_package_flags(candidate)
        if save:
            _atomic(self.state_path, candidate)
        self.state = candidate

    @staticmethod
    def _subscription(kind, value):
        if not isinstance(value, dict) or type(value.get("enabled")) is not bool:
            raise SpiritPackageError("SUBSCRIPTION_CONFIG", "请选择是否订阅这个资料包。")
        repository = value.get("repository", REPOSITORIES[kind])
        repository = repository.removeprefix("https://github.com/").removesuffix("/").removesuffix(".git") if isinstance(repository, str) else ""
        if repository != REPOSITORIES[kind]:
            raise SpiritPackageError("SUBSCRIPTION_SOURCE", "此入口只订阅对应的 Kico 官方资料仓库。")
        ref = value.get("ref", DEFAULT_REFS[kind])
        if not isinstance(ref, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", ref) or ".." in ref:
            raise SpiritPackageError("SUBSCRIPTION_REF", "请填写有效的分支、标签或提交版本。")
        return {"enabled": value["enabled"], "repository": repository, "ref": ref}

    def _validate(self, kind, directory):
        files = _files(directory)
        if not _executors_match(kind, files, self.bundle):
            raise SpiritPackageError("PACKAGE_EXECUTOR_UPDATE", "这个资料包需要新的程序适配；当前版本已保留，请先更新应用的兼容支持。", 409)
        try:
            if kind == "method":
                missing = set(METHOD_REQUIRED) - files.keys()
                if missing:
                    raise ValueError("method is incomplete")
                version = re.search(r"# 取象锚点检查 v([0-9][0-9A-Za-z.+-]*)", files["SKILL.md"].decode("utf-8"))
                if not version:
                    raise ValueError("method identity missing")
                version = version.group(1)
                all_ids = []
                for name, count in (("atu", 22), ("pips", 40), ("courts", 16)):
                    data = _json(files[f"data/tarot/{name}.json"])
                    if not isinstance(data, list) or len(data) != count or any(not isinstance(x, dict) or not x.get("id") or not isinstance(x.get("book_t"), dict) for x in data):
                        raise ValueError("tarot identity incomplete")
                    expected = _json((self.bundle / "method" / f"data/tarot/{name}.json").read_bytes())
                    if {x["id"] for x in data} != {x["id"] for x in expected}:
                        raise ValueError("stable Book T identities changed")
                    all_ids.extend(x["id"] for x in data)
                if len(set(all_ids)) != 78:
                    raise ValueError("duplicate card IDs")
                miracle = _json(files["addons/miracle-anchor-addon/miracle.json"])
                if len(miracle.get("cards", {})) != 14:
                    raise ValueError("miracle cards incomplete")
                lite.validate_yijing_data(Path(directory) / "data/yijing")
                for name, data in files.items():
                    if name.endswith(".md") and not data.decode("utf-8").strip():
                        raise ValueError("empty method text")
                # Byte-vetted code exercises every authored card before activation;
                # malformed data must not replace a working installation.
                self._validate_unfold(Path(directory))
            else:
                manifest = _json(files["manifest.json"])
                pack_id = manifest.get("pack_id")
                if not isinstance(pack_id, str) or not pack_id.strip() or not pack_id.isprintable():
                    raise ValueError("invalid meaning pack identity")
                self.reader.MeaningPack(directory)
                version = manifest["version"]
        except SpiritPackageError:
            raise
        except Exception:
            raise SpiritPackageError("PACKAGE_INVALID", "资料包不完整或校验不符，当前版本已保留。") from None
        digest, inventory = _content_digest(files)
        return {"version": version, "digest": digest, "inventory": inventory, "files": files}

    @staticmethod
    def _validate_unfold(directory):
        directory = directory.resolve()
        spread = [{"position": f"Pos {i}", "card_name": name, "reversed": bool(i % 2)}
                  for i, name in enumerate(lite.get_full_deck(), 1)]
        from .internal_worker import invoke
        result = invoke("spirit.method.validate/1", method=directory, inputs={"spread": spread})
        if result.returncode or len(result.stdout) > 4 * 1024 * 1024 or len(_json(result.stdout).get("per_card", [])) != 92:
            raise ValueError("method data does not unfold all supported cards")

    def _install(self, kind, directory, source, *, save=True):
        validated = self._validate(kind, directory)
        digest = validated["digest"]
        destination = self.root / "versions" / kind / digest
        if not destination.exists():
            destination.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.TemporaryDirectory(prefix=".install-", dir=destination.parent) as tmp:
                staged = Path(tmp) / "package"; staged.mkdir()
                for name, data in validated["files"].items():
                    path = staged / name; path.parent.mkdir(parents=True, exist_ok=True); path.write_bytes(data)
                # Revalidate copied bytes before making an immutable version visible.
                if self._validate(kind, staged)["digest"] != digest:
                    raise SpiritPackageError("PACKAGE_COPY", "资料复制校验失败，当前版本已保留。")
                _replace_directory(staged, destination)
        elif self._validate(kind, destination)["digest"] != digest:
            raise SpiritPackageError("PACKAGE_DAMAGED", "已安装资料损坏；当前版本记录未改动。", 409)
        candidate = deepcopy(self.state)
        package = candidate["packages"][kind]
        if not any(x["digest"] == digest for x in package["versions"]):
            package["versions"].append({"version": validated["version"], "digest": digest, "source": deepcopy(source)})
        if package["active"] != digest:
            package["previous"], package["active"] = package["active"], digest
        self._set_state(candidate, save=save)
        return self.status()

    def status(self):
        with self.lock:
            packages = {}
            for kind in KINDS:
                package = self.state["packages"][kind]
                entry = next((x for x in package["versions"] if x["digest"] == package["active"]), {})
                packages[kind] = {"version": None, "digest": None, **deepcopy(entry), **deepcopy(package)}
            return {"meanings_enabled": self.state["meanings_enabled"], "packages": packages}

    def configure(self, body=None, *, kind=None, enabled=None):
        if kind is not None:
            if body is not None:
                raise SpiritPackageError("PACKAGE_CONFIG", "资料设置字段需要检查。")
            body = {"kind": kind, "enabled": enabled}
        if isinstance(body, dict) and set(body) == {"kind", "enabled"} and body["kind"] == "meanings":
            body = {"meanings_enabled": body["enabled"]}
        if not isinstance(body, dict) or set(body) - {"meanings_enabled", "packages"}:
            raise SpiritPackageError("PACKAGE_CONFIG", "资料设置字段需要检查。")
        with self.lock:
            candidate = deepcopy(self.state)
            if "meanings_enabled" in body:
                if type(body["meanings_enabled"]) is not bool:
                    raise SpiritPackageError("PACKAGE_CONFIG", "牌意开关需要明确开启或关闭。")
                if body["meanings_enabled"] and candidate["packages"]["meanings"]["active"] is None:
                    raise SpiritPackageError("PACKAGE_NOT_INSTALLED", "请先从公开仓库拉取，或从本地目录安装牌意包。", 409)
                candidate["meanings_enabled"] = body["meanings_enabled"]
            value = body.get("packages", {})
            if not isinstance(value, dict) or set(value) - set(KINDS):
                raise SpiritPackageError("PACKAGE_CONFIG", "资料包设置需要检查。")
            for kind, partial in value.items():
                if not isinstance(partial, dict) or set(partial) - {"enabled", "repository", "ref"}:
                    raise SpiritPackageError("PACKAGE_CONFIG", "订阅设置需要检查。")
                candidate["packages"][kind]["subscription"] = self._subscription(kind, {**candidate["packages"][kind]["subscription"], **partial})
            self._set_state(candidate)
            return self.status()

    def install_local(self, kind, directory):
        _kind(kind)
        if not isinstance(directory, (str, Path)) or not str(directory).strip():
            raise SpiritPackageError("PACKAGE_PATH", "请选择完整资料包目录。")
        with self.lock:
            return self._install(kind, Path(directory), {"kind": "local"})

    def update(self, kind):
        _kind(kind)
        with self.lock:
            subscription = deepcopy(self.state["packages"][kind]["subscription"])
            active_before = self.state["packages"][kind]["active"]
            if not subscription["enabled"] and kind != "meanings":
                raise SpiritPackageError("SUBSCRIPTION_OFF", "先开启这个资料包的订阅，再检查更新。", 409)
        repository = subscription["repository"]
        commit_url = "https://api.github.com/repos/" + repository + "/commits/" + urllib.parse.quote(subscription["ref"], safe="")
        try:
            commit_bytes = self.fetcher(commit_url, 256 * 1024)
            if len(commit_bytes) > 256 * 1024:
                raise ValueError("oversized commit")
            commit = _json(commit_bytes).get("sha", "")
            if not re.fullmatch(r"[a-f0-9]{40}", commit):
                raise ValueError("invalid commit")
            blob = self.fetcher("https://codeload.github.com/" + repository + "/zip/" + commit, MAX_ARCHIVE)
            if len(blob) > MAX_ARCHIVE:
                raise SpiritPackageError("PACKAGE_SIZE", "资料下载超过大小限制。")
            with tempfile.TemporaryDirectory(prefix="spirit-package-") as temporary:
                base = Path(temporary)
                root_name = self._unzip(blob, base)
                with self.lock:
                    if self.state["packages"][kind]["subscription"] != subscription or self.state["packages"][kind]["active"] != active_before:
                        raise SpiritPackageError("SUBSCRIPTION_CHANGED", "订阅设置已变化，请重新检查更新。", 409)
                    return self._install(kind, base / root_name, {"kind": "github", "repository": repository, "commit": commit})
        except SpiritPackageError:
            raise
        except Exception:
            raise SpiritPackageError("PACKAGE_UPDATE", "资料更新未完成，当前版本已保留。", 503) from None

    @staticmethod
    def _unzip(blob, directory):
        total, names, roots = 0, set(), set()
        with zipfile.ZipFile(io.BytesIO(blob)) as archive:
            entries = archive.infolist()
            if len(entries) > MAX_FILES * 3:
                raise SpiritPackageError("PACKAGE_SIZE", "资料包文件数量超过限制。")
            for entry in entries:
                name = entry.filename
                posix = PurePosixPath(name)
                if not name or "\\" in name or ":" in name or posix.is_absolute() or any(part in ("..", ".") for part in posix.parts):
                    raise SpiritPackageError("PACKAGE_PATH", "资料包包含越界路径。")
                for part in posix.parts:
                    stem = part.split(".", 1)[0].upper()
                    if part.endswith((".", " ")) or any(c in part for c in '<>"|?*') or stem in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}:
                        raise SpiritPackageError("PACKAGE_PATH", "资料包包含当前系统不支持的路径。")
                mode = entry.external_attr >> 16
                if stat.S_ISLNK(mode):
                    raise SpiritPackageError("PACKAGE_PATH", "资料包包含文件链接。")
                key = "/".join(posix.parts).casefold()
                if key in names:
                    raise SpiritPackageError("PACKAGE_PATH", "资料包包含重复路径。")
                names.add(key); roots.add(posix.parts[0])
                total += entry.file_size
                if entry.file_size > MAX_FILE or total > MAX_EXPANDED:
                    raise SpiritPackageError("PACKAGE_SIZE", "资料包展开后超过大小限制。")
                target = Path(directory).joinpath(*posix.parts)
                if not target.resolve().is_relative_to(Path(directory).resolve()):
                    raise SpiritPackageError("PACKAGE_PATH", "资料包包含越界路径。")
                if entry.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                else:
                    data = archive.read(entry)
                    if len(data) != entry.file_size:
                        raise SpiritPackageError("PACKAGE_SIZE", "资料包大小与清单不一致。")
                    target.parent.mkdir(parents=True, exist_ok=True); target.write_bytes(data)
        if len(roots) != 1:
            raise SpiritPackageError("PACKAGE_PATH", "资料归档应只有一个仓库根目录。")
        return next(iter(roots))

    def rollback(self, kind, digest):
        _kind(kind)
        with self.lock:
            if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest) or not any(x["digest"] == digest for x in self.state["packages"][kind]["versions"]):
                raise SpiritPackageError("PACKAGE_VERSION", "找不到这个已安装版本。", 404)
            result = self._validate(kind, self.root / "versions" / kind / digest)
            if result["digest"] != digest:
                raise SpiritPackageError("PACKAGE_DAMAGED", "这个旧版本校验失败，当前版本已保留。", 409)
            candidate = deepcopy(self.state)
            package = candidate["packages"][kind]
            if package["active"] != digest:
                package["previous"], package["active"] = package["active"], digest
            self._set_state(candidate)
            return self.status()

    def snapshot(self):
        with self.lock:
            result = {}
            status = self.status()
            for kind in KINDS:
                entry = status["packages"][kind]
                digest = entry["active"]
                result[kind] = {key: entry[key] for key in ("version", "installed", "active", "previous", "enabled")}
                result[kind].update(digest=digest, path=str((self.root / "versions" / kind / digest).resolve()) if digest else None)
            return result

    def _snapshot_directory(self, snapshot, kind):
        entry = snapshot.get(kind) or {}
        digest = entry.get("digest")
        if not isinstance(digest, str) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise SpiritPackageError("PACKAGE_VERSION", "解读资料版本标识不完整。")
        directory = self.root / "versions" / kind / digest
        checked = self._validate(kind, directory)
        if checked["digest"] != digest or checked["version"] != entry.get("version"):
            raise SpiritPackageError("PACKAGE_DAMAGED", "本轮固定的资料版本校验失败。", 409)
        return directory

    def prepare(self, packet, snapshot=None):
        from .spirit_materials import snapshot as materials_snapshot
        try:
            packet = materials_snapshot(packet)
        except ValueError as exc:
            raise SpiritPackageError('READING_MATERIALS', str(exc), 422) from exc
        snapshot = deepcopy(snapshot or self.snapshot())
        method = self._snapshot_directory(snapshot, "method")
        meaning_snapshot = snapshot["meanings"]
        meanings = None
        if meaning_snapshot.get("installed", True) and meaning_snapshot.get("enabled", True):
            meanings = self._snapshot_directory(snapshot, "meanings")
        raw = packet["raw"]
        tarot_raw = raw.get("tarot") or {}
        preset = None
        if "preset_snapshot" in tarot_raw:
            from .spirit_spreads import validate_snapshot, SpreadError
            try:
                preset = validate_snapshot(tarot_raw["preset_snapshot"])
            except SpreadError as exc:
                raise SpiritPackageError(exc.code, exc.detail, exc.status) from exc
        cards = tarot_raw.get("cards", [])
        if preset is not None:
            positions = preset["positions"]
            if not isinstance(cards, list) or len(cards) != len(positions):
                raise SpiritPackageError("LITE_TAROT", "主牌记录与本轮固定牌阵不一致。")
            for n, (card, position) in enumerate(zip(cards, positions), 1):
                if (not isinstance(card, dict) or type(card.get("position")) is not int or card["position"] != n
                        or card.get("position_label") != position["label"]
                        or ("position_tags" not in card and preset["id"] != "lite_six")
                        or not isinstance(card.get("position_tags", []), list)
                        or card.get("position_tags", []) != position["tags"]):
                    raise SpiritPackageError("LITE_TAROT", "主牌牌位、名称或标签与本轮固定牌阵不一致。")
        spread = []
        labels = {}
        for card in cards:
            position = card.get("position")
            label = f"Pos {position} [{card.get('position_label', '')}]"
            labels[position] = label
            spread.append({"position": label, "card_name": card["card"], "reversed": card.get("orientation") == "Reversed"})
        expected = len(preset["positions"]) if preset is not None else 6
        if "tarot" in raw and (len(spread) != expected or len(labels) != expected):
            raise SpiritPackageError("LITE_TAROT", "六位塔罗的原始记录不完整。")
        supplements = []
        supplement_positions = []
        for card in (raw.get("supplement") or {}).get("supplements", []):
            if card.get("position") not in labels:
                raise SpiritPackageError("LITE_SUPPLEMENT", "补牌没有对应主牌位置。")
            supplements.append({"for_position": labels[card["position"]], "card_name": card["card"], "reversed": card.get("orientation") == "Reversed"})
            supplement_positions.append(card["position"])
        if len(supplement_positions) > expected or len(set(supplement_positions)) != len(supplement_positions):
            raise SpiritPackageError("LITE_SUPPLEMENT", "补牌应与每个对应主牌位置唯一关联。")
        has_miracle = any(card.get("is_miracle") or str(card.get("card", "")).endswith("of Miracles")
                          for card in cards)
        if "tarot" in raw:
            required = {x["position"] for x in cards if x.get("is_miracle") or str(x.get("card", "")).endswith("of Miracles")}
            covered = {x["position"] for x in (raw.get("supplement") or {}).get("supplements", [])}
            if required != covered:
                raise SpiritPackageError("LITE_SUPPLEMENT", "奇迹补牌与当前主牌不一致。")
        command = [sys.executable, "-X", "utf8", "-I", "-B", str(method / "phase3_unfold.py"), "-"]
        command += ["--meanings-pack", str(meanings)] if meanings is not None else ["--no-meanings"]
        env = dict(os.environ)
        env["SYMBOL_ANCHOR_DATA"] = str(method / "data/tarot")
        env["MIRACLE_ADDON_DIR"] = str(method / "addons/miracle-anchor-addon")
        phase3 = None
        try:
            # No tarot means no Phase 3 subprocess and no fabricated tarot output.
            if spread:
                phase3 = self._unfold(command, spread, supplements, env,
                                      method=method, meanings=meanings, preset=preset)
        except Exception:
            raise SpiritPackageError("PHASE3_FAILED", "本地属性展开未完成，原始符号已保留。", 409) from None
        texts, sources = [], []
        for path in sorted(method.rglob("*.md")):
            relative = path.relative_to(method).as_posix()
            if relative in ("README.md", "CHANGELOG.md"):
                continue
            if relative.startswith("addons/miracle-anchor-addon/") and not has_miracle:
                continue
            content = path.read_bytes()
            texts.append(f"\n--- METHOD FILE: {relative} ---\n" + content.decode("utf-8"))
            sources.append({"file": relative, "sha256": _sha(content)})
        public = {kind: {key: value for key, value in snapshot[kind].items() if key != "path"} for kind in KINDS}
        coverage = {**packet['coverage'], 'phase3_applicable': bool(spread)}
        return {"phase3": phase3, "method_text": "\n".join(texts), "method_sources": sources,
                "packages": public, "has_miracle": has_miracle, 'coverage': coverage, 'sources': packet['sources']}

    @staticmethod
    def _unfold(command, spread, supplements, env, *, method=None, meanings=None, preset=None):
        inputs = {"spread": spread, "supplements": supplements}
        if preset is not None:
            inputs["preset_snapshot"] = preset
        if method is not None:
            from .internal_worker import invoke
            process = invoke("spirit.method.unfold/1", method=method, meanings=meanings,
                             inputs=inputs)
        else:
            process = subprocess.run(command, input=json.dumps(inputs, ensure_ascii=False),
                                     capture_output=True, text=True, encoding="utf-8", timeout=20, env=env,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if process.returncode != 0 or len(process.stdout) > 4 * 1024 * 1024:
            raise ValueError("unfold failed")
        phase3 = _json(process.stdout)
        if not isinstance(phase3.get("per_card"), list) or len(phase3["per_card"]) != len(spread) + len(supplements):
            raise ValueError("unfold incomplete")
        return phase3
