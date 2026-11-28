#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Persistent fail-closed route gate for a dedicated profile."""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from pathlib import Path


class ChannelGate:
    HELD = "HELD"
    SEALED = "SEALED"

    def __init__(self, state_root: Path, profile_id: str) -> None:
        self.state_root = Path(state_root)
        self.state_root.mkdir(parents=True, exist_ok=True)
        self.profile_id = profile_id
        self.path = self.state_root / "channel_state.json"
        self.status = self._load()

    @property
    def is_held(self) -> bool:
        return self.status == self.HELD

    def _load(self) -> str:
        if not self.path.exists():
            return self.HELD
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return self.SEALED
        if data.get("profile_id") != self.profile_id:
            return self.SEALED
        status = data.get("status")
        return status if status in {self.HELD, self.SEALED} else self.SEALED

    def _write(self, status: str, reason: str) -> None:
        temp_path = self.path.with_name(f"{self.path.name}.{uuid.uuid4().hex}.tmp")
        payload = {
            "profile_id": self.profile_id,
            "status": status,
            "reason": reason,
            "updated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        }
        try:
            with temp_path.open("w", encoding="utf-8", newline="\n") as handle:
                json.dump(payload, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_path, self.path)
        finally:
            if temp_path.exists():
                try:
                    temp_path.unlink()
                except OSError:
                    pass
        self.status = status

    def hold(self, reason: str = "manual_restore") -> None:
        self._write(self.HELD, reason)

    def seal(self, reason: str = "manual_seal") -> None:
        self._write(self.SEALED, reason)
