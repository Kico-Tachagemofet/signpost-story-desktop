"""Installed-package maintenance, available before the theater can initialize."""
from __future__ import annotations

import json
from pathlib import Path
import sqlite3

from .host import HostError
from .sillytavern_sqlite import DATABASE_NAME, DATABASE_SCHEMA, migrate, _storage_failure


def _input(action, payload):
    if action not in ("status", "migrate") or not isinstance(payload, dict):
        raise HostError("ST_STORAGE_MAINTENANCE_INPUT", 422, "请选择存储状态或确认迁移。")
    expected = set() if action == "status" else {"confirm"}
    if set(payload) != expected or action == "migrate" and payload.get("confirm") is not True:
        raise HostError("ST_STORAGE_MAINTENANCE_INPUT", 422, "存储迁移需要明确确认；操作只使用当前应用的数据目录。")


def _status(root):
    database, legacy = root / DATABASE_NAME, root / "state.json"
    if not database.exists():
        required = legacy.exists()
        return {"ok": True, "storage_mode": "legacy_json" if required else "empty",
                "migration_required": required, "restart_required": False,
                "detail": ("旧存档仍保留为 JSON；确认后会备份原件并核对完整对象，再切换 SQLite。"
                           if required else "内容库为空；正常打开小剧场时创建本地数据库。")}
    conn = sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True, timeout=1.5)
    try:
        meta = {key: json.loads(value) for key, value in conn.execute("SELECT key,value FROM db_meta")}
        if meta.get("schema") != DATABASE_SCHEMA or meta.get("migration_complete") is not True:
            raise HostError("ST_STORAGE_INVALID", 409, "小剧场数据库版本或完成标记无法解释；已有文件保留。")
        integrity = [row[0] for row in conn.execute("PRAGMA integrity_check")]
        foreign_errors = len(conn.execute("PRAGMA foreign_key_check").fetchall())
    finally:
        conn.close()
    verified = integrity == ["ok"] and foreign_errors == 0
    if not verified:
        raise HostError("ST_STORAGE_INVALID", 409, "小剧场数据库完整性核对未通过；已有文件保留。",
                        integrity=integrity, foreign_key_errors=foreign_errors)
    result = {"ok": True, "storage_mode": "sqlite", "migration_required": False,
              "restart_required": False, "verification": {"ok": True, "integrity": integrity,
                  "foreign_key_errors": foreign_errors, "migration_complete": True},
              "detail": "SQLite 已就绪；保留的旧 JSON 不再作为运行存档。"}
    source = meta.get("migration_source")
    if isinstance(source, dict) and isinstance(source.get("backup"), str):
        # Only derive display/read paths inside this package's fixed backup root.
        name = Path(source["backup"]).name
        backup_root = root / "backups" / "migration"
        backup = backup_root / name
        if name.startswith("state-") and name.endswith(".json") and backup.is_file():
            result["backup_path"] = str(backup)
            report = backup_root / ("migration-" + name[len("state-"):])
            try:
                saved = json.loads(report.read_text(encoding="utf-8"))
                if isinstance(saved, dict) and saved.get("ok") is True and saved.get("round_trip_equal") is True:
                    result["verification"].update(round_trip_equal=True,
                        legacy_unchanged=saved.get("legacy_unchanged") is True,
                        counts=saved.get("counts"), verified_at_migration=True)
            except (OSError, ValueError, UnicodeError):
                # The live database is still valid when an optional receipt is unavailable.
                pass
    return result


def maintain(action, payload, *, host_data_dir):
    """Finite actions; the core owns host_data_dir and renderer never supplies it."""
    _input(action, payload)
    root = Path(host_data_dir).resolve() / "sillytavern"
    try:
        before = _status(root)
        if action == "status":
            return before
        if before["storage_mode"] == "empty":
            raise HostError("ST_STORAGE_MIGRATION_NOT_REQUIRED", 409, "当前没有需要迁移的旧存档；请正常打开小剧场。")
        report = migrate(root)
        after = _status(root)
        after.update(restart_required=True,
                     detail="存储已核对完成。请正常重开应用，让小剧场使用已安装版本接续；本次没有重新发送模型请求。")
        after["verification"].update(report)
        if report.get("legacy_backup"):
            after["backup_path"] = report["legacy_backup"]
        return after
    except (OSError, sqlite3.Error) as exc:
        _storage_failure(exc)
    except (ValueError, UnicodeError) as exc:
        raise HostError("ST_STORAGE_INVALID", 409, "小剧场存储状态无法解析；已有文件保留。",
                        reason=type(exc).__name__) from exc
