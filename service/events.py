"""事件日志（契约 2 §2 信封、§5.1 存储；契约 5 §5.5 写入顺序）。

职责：
- 生成 event_id（ULID 形态：48 位毫秒时间 + 80 位随机，Crockford base32，26 字符，按时间可排序）。
- 把事件草稿装进信封（v / event_id / game_id / branch_id / seq / ts / source / type / payload_v /
  beat_id / scene_id / causation_id / call_id / request_id / engine_revision / payload）。
- 追加式写 `events.jsonl`：每行一个完整事件，写后 flush + fsync。
- 重开时整文件扫描：末行不完整（崩溃时写了一半）→ 截断到最后一个完整行，并把截断情况报给宿主，
  由宿主在下一条写入前补一条 `beat.failed(log_truncated)`。中间行损坏属于另一类问题，报 LogCorrupt，
  宿主按 NEEDS_RECOVERY 处理。

seq 的分配、分支谱系、作废视图都在宿主（host.py），本模块只管"一行一行往后写、一行一行读回来"。
"""
import json
import os
import secrets
import time
from datetime import datetime, timezone

from . import config

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_last_ulid_ms = 0
_last_ulid_rand = 0


def new_ulid():
    """ULID：同一毫秒内连续生成时随机部分单调递增，保证按字符串排序即按生成顺序。"""
    global _last_ulid_ms, _last_ulid_rand
    ms = int(time.time() * 1000)
    if ms == _last_ulid_ms:
        _last_ulid_rand += 1
        rand = _last_ulid_rand
    else:
        rand = secrets.randbits(80)
        _last_ulid_ms, _last_ulid_rand = ms, rand
    value = (ms << 80) | (rand & ((1 << 80) - 1))
    out = []
    for _ in range(26):
        out.append(_CROCKFORD[value & 31])
        value >>= 5
    return "".join(reversed(out))


def now_iso():
    """本地时区的 ISO 时间串（`ts` 只作显示，顺序以 seq 为准）。"""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


ENVELOPE_KEYS = ("v", "event_id", "game_id", "branch_id", "seq", "ts", "source", "type", "payload_v",
                 "beat_id", "scene_id", "causation_id", "call_id", "request_id", "engine_revision", "payload")

SOURCES = ("engine", "player", "narrator", "sidebar", "author")


def draft(type_, payload, source="engine", causation_id=None, call_id=None, payload_v=1):
    """事件草稿：产生方只填类型、来源、payload；信封其余字段由宿主在追加时补齐。"""
    return {"type": type_, "source": source, "payload": payload, "payload_v": payload_v,
            "causation_id": causation_id, "call_id": call_id}


def envelope(draft_event, *, game_id, branch_id, seq, beat_id, scene_id, request_id, engine_revision):
    """把草稿装进契约 2 §2 的信封。字段顺序固定，便于人读日志。"""
    if draft_event.get("source") not in SOURCES:
        raise ValueError(f"事件来源必须是 {SOURCES} 之一：{draft_event.get('source')!r}")
    # 草稿可以自带 event_id（同一批里后一条要引用前一条时，宿主先生成再装信封；棒 4 带入 / 过期用）
    return {
        "v": config.EVENT_ENVELOPE_V,
        "event_id": draft_event.get("event_id") or new_ulid(),
        "game_id": game_id,
        "branch_id": branch_id,
        "seq": int(seq),
        "ts": now_iso(),
        "source": draft_event["source"],
        "type": draft_event["type"],
        "payload_v": int(draft_event.get("payload_v") or 1),
        "beat_id": beat_id,
        "scene_id": scene_id,
        "causation_id": draft_event.get("causation_id"),
        "call_id": draft_event.get("call_id"),
        "request_id": request_id,
        "engine_revision": engine_revision,
        "payload": draft_event.get("payload") or {},
    }


class LogCorrupt(Exception):
    """日志中间某行解析不了：不是崩溃截断那种末行问题，由宿主转成 NEEDS_RECOVERY。"""


class EventLog:
    """一局的 `events.jsonl`。open() 扫描全文到内存；append() 逐行写并 fsync；close() 关句柄。"""

    def __init__(self, path):
        self.path = path
        self.events = []
        self._fh = None
        self.truncated_bytes = 0        # open() 时截掉的半行字节数（0 = 文件完整）

    def open(self):
        self.events = []
        self.truncated_bytes = 0
        if os.path.exists(self.path):
            with open(self.path, "rb") as f:
                raw = f.read()
            good_end = 0
            lines = raw.split(b"\n")
            for i, line in enumerate(lines):
                is_last = i == len(lines) - 1
                if not line.strip():
                    if is_last:
                        break
                    good_end += len(line) + 1
                    continue
                try:
                    ev = json.loads(line.decode("utf-8"))
                    if not isinstance(ev, dict) or "seq" not in ev:
                        raise ValueError("not an event")
                except Exception as exc:
                    if is_last:
                        # 末行没写完（没有换行或 JSON 不完整）：按契约 2 §5.1 截断
                        self.truncated_bytes = len(raw) - good_end
                        break
                    raise LogCorrupt(f"events.jsonl 第 {i + 1} 行解析失败：{exc}") from exc
                self.events.append(ev)
                good_end += len(line) + (0 if is_last else 1)
            if self.truncated_bytes:
                with open(self.path, "r+b") as f:
                    f.truncate(good_end)
                    f.flush()
                    os.fsync(f.fileno())
        self._fh = open(self.path, "ab")
        return self.events

    def append(self, envelopes):
        """逐条追加，整批 flush + fsync 一次（同一次写操作的事件是一批）。"""
        if self._fh is None:
            raise RuntimeError("EventLog 未 open")
        for ev in envelopes:
            line = json.dumps(ev, ensure_ascii=False, separators=(",", ":")) + "\n"
            self._fh.write(line.encode("utf-8"))
        self._fh.flush()
        os.fsync(self._fh.fileno())
        self.events.extend(envelopes)

    def close(self):
        if self._fh is not None:
            try:
                self._fh.close()
            finally:
                self._fh = None
