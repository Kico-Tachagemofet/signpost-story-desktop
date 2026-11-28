"""Successful full-state validations live only in one synchronous C entry."""
from contextlib import contextmanager
from contextvars import ContextVar
from copy import deepcopy
from functools import wraps
from threading import current_thread

from service.combat_rules.validator import fingerprint


class _Frame:
    __slots__ = ('owner_thread', 'closed', 'successes', 'derived')

    def __init__(self):
        self.owner_thread = current_thread()
        self.closed = False
        self.successes = set()
        self.derived = {}


_FRAME = ContextVar('common_c_validation_frame', default=None)


class _SuccessfulState:
    __slots__=('state','pack','key')

    def __init__(self,state,pack,key):
        self.state=state;self.pack=pack;self.key=key


def _capture_success(state,pack,*,domain):
    """Only an actually successful original validation can issue this proof."""
    frame=_current()
    if frame is None:return None
    value=fingerprint(state)
    key=next((item for item in frame.successes if item[0]==domain and item[2] is pack and item[3]==value),None)
    return _SuccessfulState(state,pack,key) if key is not None else None


def _restore_success(proof,state,pack):
    frame=_current()
    if frame is None or type(proof) is not _SuccessfulState or proof.pack is not pack:return False
    try:
        if fingerprint(state)!=proof.key[3]:return False
    except (TypeError,ValueError,RecursionError):return False
    frame.successes.add(proof.key)
    return True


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
        frame.derived.clear()
        _FRAME.reset(token)


def entry(function):
    @wraps(function)
    def run(*args, **kwargs):
        with _operation():
            return function(*args, **kwargs)
    return run


def validate(state, pack, full_validation, *, domain):
    """Called after the original public verified-pack gate, including on hits."""
    frame = _current(); key = None
    if frame is not None:
        try: key = (domain, full_validation, pack, fingerprint(state))
        except (TypeError, ValueError, RecursionError): pass
        if key is not None and key in frame.successes:
            return None
    result = full_validation(state, pack)
    if frame is not None and key is not None and not frame.closed and len(frame.successes) < 64:
        frame.successes.add(key)
    return result


def derive(inputs, pack, compute, *, domain, detach=True):
    """Reuse exact current query inputs only inside this synchronous operation."""
    frame=_current();key=None
    if frame is not None:
        try:key=(domain,pack,fingerprint(inputs))
        except (TypeError,ValueError,RecursionError):pass
        if key is not None and key in frame.derived:
            value=frame.derived[key]
            return deepcopy(value) if detach else value
    result=compute()
    if frame is not None and key is not None and not frame.closed and len(frame.derived)<64:
        frame.derived[key]=deepcopy(result) if detach else result
    return result
