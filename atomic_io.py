"""Local file coordination and bounded retries of one frozen byte payload.

Business operations and network calls belong to the caller. Retrying here only
repeats the same atomic replacement, without rebuilding or reserializing data.
"""
from contextlib import contextmanager
import errno
import os
import shutil
import threading
import time
import weakref

_registry_lock = threading.Lock()
_path_locks = weakref.WeakValueDictionary()
REPLACE_DELAYS = (0.05, 0.1, 0.2, 0.4, 0.8, 1.5, 2.5)


@contextmanager
def path_lock(path):
    key = os.path.normcase(os.path.abspath(os.fspath(path)))
    with _registry_lock:
        lock = _path_locks.get(key)
        if lock is None:
            lock = threading.RLock()
            _path_locks[key] = lock
    with lock:
        yield


def _sharing_error(exc):
    return (getattr(exc, "winerror", None) in (5, 32, 33)
            or exc.errno in (errno.EACCES, errno.EBUSY))


def _bounded_fs(operation):
    for attempt in range(len(REPLACE_DELAYS) + 1):
        try:
            return operation()
        except OSError as exc:
            if not _sharing_error(exc) or attempt == len(REPLACE_DELAYS):
                raise
            time.sleep(REPLACE_DELAYS[attempt])


def read_bytes(path):
    with path_lock(path):
        with open(path, "rb") as stream:
            return stream.read()


def write_bytes_atomic(path, payload, *, backup=False):
    path = os.fspath(path)
    if not isinstance(payload, bytes):
        raise TypeError("atomic payload must already be frozen bytes")
    with path_lock(path):
        tmp = path + ".tmp"
        with open(tmp, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        if backup and os.path.exists(path):
            try:
                shutil.copy2(path, path + ".bak")
            except OSError:
                pass
        _bounded_fs(lambda: os.replace(tmp, path))


def remove_file(path):
    with path_lock(path):
        try:
            _bounded_fs(lambda: os.remove(path))
        except FileNotFoundError:
            pass
