"""Successful full-state validations live only in one synchronous C entry."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
from threading import current_thread

from service.combat_rules.validator import fingerprint


class _Frame:
    __slots__ = ('owner_thread', 'closed', 'successes')

    def __init__(self):
        self.owner_thread = current_thread()
        self.closed = False
        self.successes = set()


_FRAME = ContextVar('common_c_validation_frame', default=None)


def _current():
    frame = _FRAME.get()
    return frame if type(frame) is _Frame and not frame.closed and frame.owner_thread is current_thread() else None


@contextmanager
def _operation():
    parent = _current()
    if parent is not None:
        yield parent
        return
    frame = _Frame(); token = _FRAME.set(frame)
    try:
        yield frame
    finally:
        frame.closed = True
        frame.successes.clear()
        _FRAME.reset(token)


def entry(function):
    @wraps(function)
    def run(*args, **kwargs):
        with _operation():
            return function(*args, **kwargs)
    return run


def validate(state, pack, full_validation):
    """Called after the original public verified-pack gate, including on hits."""
    frame = _current(); key = None
    if frame is not None:
        try: key = (pack, fingerprint(state))
        except (TypeError, ValueError, RecursionError): pass
        if key is not None and key in frame.successes:
            return None
    result = full_validation(state, pack)
    if frame is not None and key is not None and not frame.closed and len(frame.successes) < 64:
        frame.successes.add(key)
    return result
