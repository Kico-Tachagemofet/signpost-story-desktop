"""每局的数据目录、`game.json`、局锁、快照文件（契约 5 §5.1、§5.3、§5.4）。

目录布局（相对 <data_dir>/games/<game_id>/）：
  game.json                       元信息：module_id、创建时间、当前 branch_id、分支表、state_schema、last_seq、revision、计数器
  events.jsonl                    事件日志（events.py 写）
  snapshots/<branch_id>@<seq>[~<config_event_id>].json 引擎快照；旧无后缀文件继续可读
  derived/                        派生快照（本棒只建目录）
  blobs/                          外置 blob（本棒只建目录）
  engine_state.json               引擎状态（dnd_hub.save_to 写，旁边 .tmp / .bak）
  drafts/                         简报草稿（本棒只建目录）
  lock                            局锁：{pid, token_fingerprint, opened_at}

数据从哪来到哪去：Host 决定写什么，本模块负责落到哪个文件、怎样原子写。
"""
import ctypes
import json
import os
import re
import shutil
import sys
import threading
import time

from . import config
from atomic_io import read_bytes, write_bytes_atomic, remove_file

_GAME_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_BRANCH_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")


def valid_game_id(game_id):
    return bool(isinstance(game_id, str) and _GAME_ID_RE.match(game_id))


def valid_branch_id(branch_id):
    return bool(isinstance(branch_id, str) and _BRANCH_ID_RE.match(branch_id))


def write_json_atomic(path, obj):
    """冻结一次JSON字节；本地共享读写协调，有界重试同一次文件替换。"""
    write_bytes_atomic(path, json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8"))


def read_json(path):
    return json.loads(read_bytes(path).decode("utf-8"))


def pid_alive(pid):
    """判断 pid 是否还活着。Windows 上 os.kill(pid, 0) 会真的结束进程，所以用 OpenProcess 查询。"""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if sys.platform == "win32":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)):
                return False
            return code.value == STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


class GameLocked(Exception):
    def __init__(self, info):
        super().__init__(f"局被另一个进程持有：{info}")
        self.info = info


class GameDir:
    """一局目录里各文件的路径。"""

    def __init__(self, games_root, game_id):
        self.game_id = game_id
        self.dir = os.path.join(games_root, game_id)
        self.game_json = os.path.join(self.dir, "game.json")
        self.events_path = os.path.join(self.dir, "events.jsonl")
        self.snapshots_dir = os.path.join(self.dir, "snapshots")
        self.derived_dir = os.path.join(self.dir, "derived")
        self.blobs_dir = os.path.join(self.dir, "blobs")
        self.drafts_dir = os.path.join(self.dir, "drafts")
        self.state_path = os.path.join(self.dir, "engine_state.json")
        self.lock_path = os.path.join(self.dir, "lock")
        self.pending_path = os.path.join(self.dir, "commit_pending.json")
        self.notifications_path = os.path.join(self.derived_dir, "notification_pending.json")

    def read_pending(self):
        try:
            return read_json(self.pending_path)
        except FileNotFoundError:
            return None

    def write_pending(self, pending):
        write_json_atomic(self.pending_path, pending)

    def clear_pending(self):
        remove_file(self.pending_path)

    def read_notifications(self):
        try:
            return read_json(self.notifications_path)
        except FileNotFoundError:
            return None

    def write_notifications(self, rows):
        write_json_atomic(self.notifications_path, {"v": 1, "rows": rows})

    def exists(self):
        return os.path.isfile(self.game_json)

    def ensure_layout(self):
        for d in (self.dir, self.snapshots_dir, self.derived_dir, self.blobs_dir, self.drafts_dir):
            os.makedirs(d, exist_ok=True)

    # ── game.json ──
    def read_meta(self):
        return read_json(self.game_json)

    def write_meta(self, meta):
        write_json_atomic(self.game_json, meta)

    # ── 快照 ──
    def snapshot_path(self, branch_id, seq, config_event_id=None):
        identity = f"{branch_id}@{int(seq)}"
        if config_event_id is not None:
            if not isinstance(config_event_id, str) or not re.fullmatch(r'pc-[a-f0-9]{32}', config_event_id):
                raise ValueError('Invalid snapshot prompt configuration identity')
            identity += '~' + config_event_id
        return os.path.join(self.snapshots_dir, identity + '.json')

    def _snapshot_id_path(self, snapshot_id):
        if not isinstance(snapshot_id, str) or '@' not in snapshot_id:
            return None
        branch_id, _, tail = snapshot_id.rpartition('@')
        seq, separator, config_event_id = tail.partition('~')
        if not valid_branch_id(branch_id) or not seq.isdigit():
            return None
        if separator and not re.fullmatch(r'pc-[a-f0-9]{32}', config_event_id):
            return None
        return self.snapshot_path(branch_id, int(seq), config_event_id if separator else None)

    def write_snapshot(self, *, branch_id, seq, engine_revision, label, state):
        snapshot_id = f"{branch_id}@{int(seq)}"
        binding = (state.get('meta') or {}).get('prompt_config_binding')
        config_event_id = binding.get('config_event_id') if isinstance(binding, dict) else None
        if config_event_id is not None:
            snapshot_id += '~' + config_event_id
        rec = {"snapshot_id": snapshot_id, "branch_id": branch_id, "seq": int(seq),
               "engine_revision": int(engine_revision), "label": label,
               "ts": time.strftime("%Y-%m-%dT%H:%M:%S"), "state": state}
        if binding is not None:
            rec['prompt_config_seq'] = binding.get('config_seq')
        write_json_atomic(self.snapshot_path(branch_id, seq, config_event_id), rec)
        return rec

    def list_snapshots(self):
        out = []
        if not os.path.isdir(self.snapshots_dir):
            return out
        for name in os.listdir(self.snapshots_dir):
            if not name.endswith(".json") or "@" not in name:
                continue
            try:
                rec = read_json(os.path.join(self.snapshots_dir, name))
            except Exception:
                continue
            out.append({k: rec.get(k) for k in ("snapshot_id", "branch_id", "seq", "engine_revision", "label", "ts", 'prompt_config_seq')})
        out.sort(key=lambda r: (r.get("branch_id") or "", int(r.get("seq") or 0), int(r.get('prompt_config_seq') or 0)))
        return out

    def read_snapshot(self, snapshot_id):
        path = self._snapshot_id_path(snapshot_id)
        if path is None or not os.path.isfile(path):
            return None
        return read_json(path)

    def prune_snapshots(self, referenced_ids=()):
        """保留策略（契约 5 §5.3）：label=beat 的只留最近 N 个，更早的只留被分支引用的；其余标签全留。"""
        beats = [s for s in self.list_snapshots() if s.get("label") == "beat"]
        beats.sort(key=lambda r: (int(r.get("seq") or 0), int(r.get('prompt_config_seq') or 0)))
        excess = beats[:-config.SNAPSHOT_KEEP_BEAT] if len(beats) > config.SNAPSHOT_KEEP_BEAT else []
        removed = []
        for s in excess:
            if s["snapshot_id"] in referenced_ids:
                continue
            try:
                path = self._snapshot_id_path(s['snapshot_id'])
                if path is None:
                    continue
                os.remove(path)
                removed.append(s["snapshot_id"])
            except OSError:
                pass
        return removed

    def remove_tree(self):
        shutil.rmtree(self.dir, ignore_errors=True)


class GameLock:
    """局锁：`lock` 文件以独占创建方式建立；持有期间每 LOCK_HEARTBEAT_S 更新修改时间；close 删除。
    遇到已存在的锁：pid 活着且修改时间在 LOCK_STALE_S 内 → GameLocked；否则视为残留，接管并记日志。"""

    def __init__(self, path, token_fingerprint, log=None):
        self.path = path
        self.token_fingerprint = token_fingerprint
        self.log = log
        self._stop = threading.Event()
        self._thread = None
        self.took_over = None

    def acquire(self):
        payload = {"pid": os.getpid(), "token_fingerprint": self.token_fingerprint,
                   "opened_at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        for _attempt in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                info = self._read_existing()
                if self._is_live(info):
                    raise GameLocked(info)
                self.took_over = info
                if self.log:
                    self.log.warning("lock takeover: stale lock %s", json.dumps(info, ensure_ascii=False))
                try:
                    os.remove(self.path)
                except OSError:
                    pass
                continue
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(payload, f)
                f.flush()
                os.fsync(f.fileno())
            self._thread = threading.Thread(target=self._heartbeat, name="game-lock-heartbeat", daemon=True)
            self._thread.start()
            return
        raise GameLocked(self._read_existing())

    def _read_existing(self):
        try:
            info = read_json(self.path)
        except Exception:
            info = {}
        try:
            info["mtime_age_s"] = round(time.time() - os.path.getmtime(self.path), 1)
        except OSError:
            info["mtime_age_s"] = None
        return info

    @staticmethod
    def _is_live(info):
        age = info.get("mtime_age_s")
        fresh = age is not None and age < config.LOCK_STALE_S
        return fresh and pid_alive(info.get("pid"))

    def _heartbeat(self):
        while not self._stop.wait(config.LOCK_HEARTBEAT_S):
            try:
                os.utime(self.path, None)
            except OSError:
                pass

    def release(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        try:
            os.remove(self.path)
        except OSError:
            pass
