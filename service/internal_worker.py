"""Closed pure worker protocol for source Python and the frozen application.

Only registered method validation/unfolding runs here. Selected directories
are byte-bound material references; executable code always comes from the
bundled executor registry. This module does not start a Host or server.
"""
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

SCHEMA = "spirit-method-worker/1"
WORKERS = ("spirit.method.validate/1", "spirit.method.unfold/1")
MAX_INPUT = 256 * 1024
MAX_OUTPUT = 4 * 1024 * 1024
MAX_STDERR = 8192
TIMEOUT = 20
HEX = re.compile(r"[a-f0-9]{64}\Z")
BUNDLE = Path(__file__).resolve().parent / "spirit_resources"


class WorkerError(ValueError):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def _object(value, keys):
    if not isinstance(value, dict) or set(value) != set(keys):
        raise WorkerError("WORKER_REQUEST_INVALID")


def material_reference(directory):
    """Caller derives the same bounded identity used by package validation."""
    from .spirit_packages import _files, _content_digest
    directory = Path(directory)
    digest, _ = _content_digest(_files(directory))
    return {"directory": str(directory.resolve()), "digest": digest}


def _material(reference, kind):
    from .spirit_packages import _files, _content_digest, _executors_match
    _object(reference, ("directory", "digest"))
    name = reference["directory"]
    if (not isinstance(name, str) or not name or len(name) > 4096 or "\x00" in name
            or not Path(name).is_absolute() or not isinstance(reference["digest"], str)
            or not HEX.fullmatch(reference["digest"])):
        raise WorkerError("WORKER_MATERIAL_INVALID")
    files = _files(Path(name))
    actual, _ = _content_digest(files)
    if actual != reference["digest"]:
        raise WorkerError("WORKER_MATERIAL_CHANGED")
    if not _executors_match(kind, files, BUNDLE):
        raise WorkerError("WORKER_EXECUTOR_UNTRUSTED")
    return files


def _input(value, worker):
    if not isinstance(value, dict) or set(value) - {"spread", "supplements", "preset_snapshot"} or "spread" not in value:
        raise WorkerError("WORKER_INPUT_INVALID")
    spread, supplements = value["spread"], value.get("supplements", [])
    if (not isinstance(spread, list) or not 1 <= len(spread) <= 92
            or not isinstance(supplements, list) or len(supplements) > 32):
        raise WorkerError("WORKER_INPUT_INVALID")
    for cards, position_key in ((spread, "position"), (supplements, "for_position")):
        for card in cards:
            _object(card, (position_key, "card_name", "reversed"))
            if (any(not isinstance(card[k], str) or not card[k] or len(card[k]) > (240 if k == position_key else 200) or "\x00" in card[k]
                    for k in (position_key, "card_name")) or type(card["reversed"]) is not bool):
                raise WorkerError("WORKER_INPUT_INVALID")
    if worker == WORKERS[0]:
        if "preset_snapshot" in value:
            raise WorkerError("WORKER_VALIDATION_INPUT_INVALID")
        from .spirit_tools import lite
        expected = [{"position": f"Pos {i}", "card_name": name, "reversed": bool(i % 2)}
                    for i, name in enumerate(lite.get_full_deck(), 1)]
        if spread != expected or supplements:
            raise WorkerError("WORKER_VALIDATION_INPUT_INVALID")
    elif "preset_snapshot" in value:
        from .spirit_spreads import validate_snapshot, SpreadError
        try:
            preset = validate_snapshot(value["preset_snapshot"])
        except SpreadError as exc:
            raise WorkerError("WORKER_PRESET_INVALID") from exc
        if (len(spread) != len(preset["positions"]) or any(
                card["position"] != f"Pos {i} [{position['label']}]"
                for i, (card, position) in enumerate(zip(spread, preset["positions"]), 1))):
            raise WorkerError("WORKER_PRESET_INVALID")
    elif len(spread) != 6 or len(supplements) > 6:
        raise WorkerError("WORKER_INPUT_INVALID")
    if worker == WORKERS[1]:
        parents = [card["for_position"] for card in supplements]
        required = {card["position"] for card in spread if card["card_name"].endswith("of Miracles")}
        if (len(supplements) > len(spread) or len(set(parents)) != len(parents)
                or set(parents) != required):
            raise WorkerError("WORKER_INPUT_INVALID")
    return {"spread": deepcopy(spread), "supplements": deepcopy(supplements)}


class _BoundedText(io.StringIO):
    def __init__(self, limit):
        super().__init__()
        self.limit, self.bytes_written = limit, 0

    def write(self, value):
        self.bytes_written += len(value.encode("utf8"))
        if self.bytes_written > self.limit:
            raise WorkerError("WORKER_OUTPUT_LIMIT")
        return super().write(value)


def _stage(root, files):
    # Only snapshotted data goes in the ephemeral material directory. The
    # selected .py files were authenticated above and are never executed.
    for name, data in files.items():
        if name.endswith(".py"):
            continue
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def execute(worker, request):
    if worker not in WORKERS:
        raise WorkerError("WORKER_UNKNOWN")
    _object(request, ("schema", "method", "meanings", "input"))
    if request["schema"] != SCHEMA or (worker == WORKERS[0] and request["meanings"] is not None):
        raise WorkerError("WORKER_REQUEST_INVALID")
    inputs = _input(request["input"], worker)
    method = _material(request["method"], "method")
    meanings = _material(request["meanings"], "meanings") if request["meanings"] is not None else None
    output, errors = _BoundedText(MAX_OUTPUT), _BoundedText(MAX_STDERR)
    with tempfile.TemporaryDirectory(prefix="spirit-worker-") as directory:
        staging = Path(directory).resolve()
        assert staging != Path(tempfile.gettempdir()).resolve() and staging.is_relative_to(Path(tempfile.gettempdir()).resolve())
        _stage(staging / "method", method)
        if meanings is not None:
            _stage(staging / "meanings", meanings)
        # The original program imports its vetted sibling reader and addon.
        # Preload only the bundled addon, and bind its data path to our fixed
        # material. No program from the selected directory enters sys.path.
        addon = BUNDLE / "method/addons/miracle-anchor-addon"
        spec = importlib.util.spec_from_file_location("miracle_unfold", addon / "miracle_unfold.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        module.MIRACLE_DATA_PATH = staging / "method/addons/miracle-anchor-addon/miracle.json"
        old_module = sys.modules.get("miracle_unfold")
        old_argv, old_stdin, old_path = sys.argv, sys.stdin, list(sys.path)
        old_data, old_addon = os.environ.get("SYMBOL_ANCHOR_DATA"), os.environ.get("MIRACLE_ADDON_DIR")
        old_bytecode = sys.dont_write_bytecode
        try:
            sys.modules["miracle_unfold"] = module
            sys.dont_write_bytecode = True
            os.environ["SYMBOL_ANCHOR_DATA"] = str(staging / "method/data/tarot")
            os.environ["MIRACLE_ADDON_DIR"] = str(addon)
            sys.argv = [str(BUNDLE / "method/phase3_unfold.py"), "-"]
            sys.argv += ["--meanings-pack", str(staging / "meanings")] if meanings is not None else ["--no-meanings"]
            sys.stdin = io.StringIO(json.dumps(inputs, ensure_ascii=False))
            with redirect_stdout(output), redirect_stderr(errors):
                try:
                    runpy.run_path(str(BUNDLE / "method/phase3_unfold.py"), run_name="__main__")
                except SystemExit as exc:
                    if exc.code not in (None, 0):
                        raise WorkerError("WORKER_UNFOLD_FAILED") from None
        finally:
            sys.argv, sys.stdin, sys.path = old_argv, old_stdin, old_path
            sys.dont_write_bytecode = old_bytecode
            for name, value in (("SYMBOL_ANCHOR_DATA", old_data), ("MIRACLE_ADDON_DIR", old_addon)):
                if value is None:
                    os.environ.pop(name, None)
                else:
                    os.environ[name] = value
            if old_module is None:
                sys.modules.pop("miracle_unfold", None)
            else:
                sys.modules["miracle_unfold"] = old_module
    return output.getvalue(), errors.getvalue()


def command(worker):
    if worker not in WORKERS:
        raise WorkerError("WORKER_UNKNOWN")
    if getattr(sys, "frozen", False):
        return [sys.executable, "--internal-worker", worker]
    return [sys.executable, "-X", "utf8", "-I", "-B", str(Path(__file__).with_name("main.py")), "--internal-worker", worker]


def invoke(worker, *, method, meanings=None, inputs):
    request = {"schema": SCHEMA, "method": material_reference(method),
        "meanings": material_reference(meanings) if meanings is not None else None, "input": inputs}
    raw = json.dumps(request, ensure_ascii=False).encode("utf8")
    if len(raw) > MAX_INPUT:
        raise WorkerError("WORKER_INPUT_LIMIT")
    # Credentials, Python search paths and user symbol configuration are not
    # inputs to this pure worker. Only OS/runtime essentials cross the boundary.
    env = {key: os.environ[key] for key in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE", "COMSPEC",
        "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "TEMP", "TMP") if key in os.environ}
    env.update(PATH=str(Path(os.environ.get("SYSTEMROOT", r"C:\Windows")) / "System32"),
        PYTHONUTF8="1", PYTHONIOENCODING="utf-8", PYTHONDONTWRITEBYTECODE="1")
    return subprocess.run(command(worker), input=raw.decode("utf8"), capture_output=True, text=True,
        encoding="utf8", timeout=TIMEOUT, env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    # Worker imports vetted resource files. Frozen mode must also keep the
    # installed bundle read-only, independently of Python CLI -B support.
    sys.dont_write_bytecode = True
    try:
        if len(argv) != 1 or argv[0] not in WORKERS:
            raise WorkerError("WORKER_UNKNOWN")
        source = sys.stdin.buffer.read(MAX_INPUT + 1)
        if len(source) > MAX_INPUT:
            raise WorkerError("WORKER_INPUT_LIMIT")
        from .spirit_packages import _json
        request = _json(source.decode("utf8"))
        output, errors = execute(argv[0], request)
        sys.stdout.write(output)
        sys.stdout.flush()
        sys.stderr.write(errors)
        sys.stderr.flush()
        return 0
    except Exception as exc:
        code = exc.code if isinstance(exc, WorkerError) else "WORKER_FAILED"
        # Material paths, input text and environment values stay private.
        sys.stderr.write(json.dumps({"schema": SCHEMA, "ok": False, "error": code}) + "\n")
        return 2
