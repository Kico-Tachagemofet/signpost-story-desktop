"""Host-ready roll-forward protocol and a strictly local fault harness.

The harness is test evidence only. K3-B must adapt the protocol to existing Host
files/locks; these files are never a second production save authority.
"""
from copy import deepcopy
import json
import os
from pathlib import Path

from service.combat_rules.validator import fingerprint, strict_loads

from .common import require, RuntimeRule

HERE = Path(__file__).absolute().parent


class InjectedCrash(RuntimeError): pass


def _write(path, value):
    raw = (json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
    temporary = path.with_suffix(path.suffix + ".new")
    with temporary.open("wb") as f:
        f.write(raw); f.flush(); os.fsync(f.fileno())
    os.replace(temporary, path)


class IsolatedStore:
    """Only runtime/evidence scratch paths are accepted, never a game directory."""
    def __init__(self, directory):
        self.directory = Path(directory).absolute()
        allowed = HERE / "evidence"
        require(self.directory.is_relative_to(allowed) and self.directory != allowed, "ISOLATED_PATH", "Fault harness writes only a named runtime/evidence child")
        for p in (self.directory, *self.directory.parents):
            if p.exists(): require(not p.is_symlink() and not p.is_junction(), "ISOLATED_PATH", "Harness cannot follow links/junctions")
        self.directory.mkdir(parents=True, exist_ok=True)

    def path(self, name): return self.directory / name

    def read(self, name):
        return strict_loads(self.path(name).read_text(encoding="utf-8"))

    def initialize(self, state):
        require(not self.path("engine.json").exists(), "ISOLATED_EXISTS", "New named harness directory required")
        _write(self.path("engine.json"), state)
        _write(self.path("events.json"), state["events"])
        _write(self.path("meta.json"), {"revision": state["revision"], "last_seq": len(state["events"])})

    def begin(self, request):
        require(not self.path("intent.json").exists() or self.read("intent.json").get("status") == "completed", "NEEDS_RECOVERY", "A former request is still in flight")
        _write(self.path("intent.json"), {"status": "in_flight", "request": deepcopy(request), "fingerprint": fingerprint(request)})

    def commit(self, proposal, *, fail_at=None):
        before = self.read("engine.json")
        require(proposal["state"]["revision"] == before["revision"] + 1, "COMMIT_REVISION", "One prepared authoritative revision required")
        require(proposal.get("transaction") is not None, "COMMIT_TRANSACTION", "Action fault harness requires the shared prepared EventTransaction")
        tx = proposal["transaction"]
        require(tx["state"]["before_fingerprint"] == fingerprint(before) and tx["state"]["after_fingerprint"] == fingerprint(proposal["state"]),
                "COMMIT_BINDING", "Prepared transaction does not bind actual engine bytes")
        plan = {"before_fingerprint": fingerprint(before), "after_fingerprint": fingerprint(proposal["state"]),
                "before_event_count": len(before["events"]), "before_state": before, "proposal": deepcopy(proposal), "status": "prepared"}
        _write(self.path("prepared.json"), plan)
        if fail_at == "before_state": raise InjectedCrash(fail_at)
        _write(self.path("engine.json"), proposal["state"])
        if fail_at == "after_state": raise InjectedCrash(fail_at)
        log = self.read("events.json")
        for index, event in enumerate(proposal["events"]):
            log.append(deepcopy(event)); _write(self.path("events.json"), log)
            if fail_at == "event_batch_middle" and index == len(proposal["events"]) // 2: raise InjectedCrash(fail_at)
        if fail_at == "after_events": raise InjectedCrash(fail_at)
        _write(self.path("meta.json"), {"revision": proposal["state"]["revision"], "last_seq": len(log)})
        _write(self.path("intent.json"), {"status": "completed", "request_id": tx["request_id"]})
        plan["status"] = "completed"; _write(self.path("prepared.json"), plan)

    def recover(self, *, validate_state):
        """Exact original facts only. No random provider exists in this method."""
        require(self.path("prepared.json").exists(), "NEEDS_RECOVERY", "In-flight request has no durable complete proposal; do not reroll")
        plan = self.read("prepared.json")
        proposal, engine, log = plan["proposal"], self.read("engine.json"), self.read("events.json")
        target = proposal["state"]
        require(fingerprint(plan["before_state"]) == plan["before_fingerprint"], "NEEDS_RECOVERY", "Original authoritative image changed")
        require(proposal["transaction"]["state"]["before_fingerprint"] == plan["before_fingerprint"]
                and proposal["transaction"]["state"]["after_fingerprint"] == plan["after_fingerprint"], "NEEDS_RECOVERY", "Original transaction images differ")
        require(fingerprint(target) == plan["after_fingerprint"], "NEEDS_RECOVERY", "Prepared target changed")
        require(fingerprint(engine) in (plan["before_fingerprint"], plan["after_fingerprint"]), "NEEDS_RECOVERY", "Authority differs from both exact transaction images")
        require(plan["before_event_count"] <= len(log) <= len(target["events"]) and log == target["events"][:len(log)],
                "NEEDS_RECOVERY", "Events are not an exact committed-prefix match; no guessing/truncation")
        require(not validate_state(target, proposal["receipt"], proposal["transaction"], plan["before_state"]), "NEEDS_RECOVERY", "Prepared continuation fails the current pinned contract")
        _write(self.path("engine.json"), target)
        _write(self.path("events.json"), target["events"])
        _write(self.path("meta.json"), {"revision": target["revision"], "last_seq": len(target["events"])})
        _write(self.path("intent.json"), {"status": "completed", "request_id": proposal["transaction"]["request_id"]})
        plan["status"] = "completed"; _write(self.path("prepared.json"), plan)
        return {"state": deepcopy(target), "recovered_event_ids": [e["event_id"] for e in target["events"][len(log):]],
                "random_draws": 0, "stage": "isolated_protocol_only_not_Host_recovery"}


def validate_prepared(pack):
    """Strict original bundle plus closed runtime facts and real HP images."""
    def check(state, receipt, transaction, before):
        from .state import state_issues
        from .integrity import errors
        from .damage_resolution import validate_all
        return state_issues(state, pack, receipt, transaction) + errors(state, pack) + validate_all(state, pack, before=before)
    return check
