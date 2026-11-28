"""Source-bound, cancellable voice jobs and derived caches.

Lock order is Host.lock -> this service's lock. Network requests never run under
either lock. Only a fresh explicit job/retry may initiate a paid request.
"""
from __future__ import annotations

from collections import OrderedDict, deque
from copy import deepcopy
import hashlib
import json
import logging
import os
from pathlib import Path
import re
import threading
import time
import uuid

from . import speech
from .gamestore import GameDir
from .model_layer import CancelToken
from .voice_provider import ElevenLabsProvider, PREVIEW_TEXT, MAX_AUDIO_BYTES
from .voice_translation import VoiceTranslator
from .voice_settings import (MODEL, NAME, VOICE_ID, VoiceError, digest, normalize,
                             settings_signature, translator_signature, voice_for)


_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_EVENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}$")
_HEX = re.compile(r"^[a-f0-9]{32,64}$")
_RUNNING = ("queued", "translating", "generating")
_PUBLIC = ("job_id", "status", "audio_id", "media_type", "text", "speaker", "kind", "prose_span", "cached", "error")
_INTERNAL = ("_locator", "_source_hash", "_config_sig", "_dedup", "_uncertain", "_preview", "_voice_id", "_cache_key", "_bad_cache")
_STORAGE_LOG = logging.getLogger(__name__)


def _atomic(path, data):
    path = Path(path)
    temporary = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    operation = "open"
    try:
        with temporary.open("wb") as handle:
            operation = "write"
            handle.write(data); handle.flush(); os.fsync(handle.fileno())
        operation = "replace"
        for attempt, delay in enumerate((0, 0.02, 0.04, 0.08, 0.16), 1):
            if delay: time.sleep(delay)
            try:
                os.replace(temporary, path)
                if attempt > 1:
                    _STORAGE_LOG.info("voice cache replace recovered operation=replace attempts=%s", attempt)
                break
            except OSError as exc:
                retryable = os.name == "nt" and getattr(exc, "winerror", None) in (5, 32, 33)
                if not retryable or attempt == 5:
                    raise
                _STORAGE_LOG.warning("voice cache replace busy operation=replace attempt=%s errno=%s winerror=%s",
                                     attempt, exc.errno, getattr(exc, "winerror", None))
    except OSError as exc:
        exc.voice_cache_operation = operation
        raise
    finally:
        try: temporary.unlink(missing_ok=True)
        except OSError: pass


def effective_source_events(meta, events, branch):
    """Read-only lineage with the tightest cap carried through all ancestors."""
    branches = meta.get("branches")
    if not isinstance(branches, dict) or branch not in branches:
        raise VoiceError("SOURCE_STALE", "这段正文不在所选分支里。")
    chain, current, cap = {}, branch, None
    while current is not None:
        if current in chain or current not in branches or not isinstance(branches[current], dict):
            raise VoiceError("SOURCE_UNAVAILABLE", "这份历史的分支资料暂时无法核对。")
        chain[current] = cap
        info = branches[current]
        parent = info.get("parent")
        if parent is not None:
            fork = info.get("fork_seq")
            if type(fork) is not int or fork < 0:
                raise VoiceError("SOURCE_UNAVAILABLE", "这份历史的分支资料暂时无法核对。")
            cap = fork if cap is None else min(cap, fork)
        current = parent
    view = [e for e in events if isinstance(e, dict) and e.get("branch_id") in chain
            and type(e.get("seq")) is int and (chain[e["branch_id"]] is None or e["seq"] <= chain[e["branch_id"]])]
    voided = set()
    for event in view:
        if event.get("type") == "record.voided":
            payload = event.get("payload") or {}
            for key in ("target_ids", "cascade"):
                if isinstance(payload.get(key), list):
                    voided.update(x for x in payload[key] if isinstance(x, str))
    return [e for e in view if e.get("event_id") not in voided]


class VoiceService:
    def __init__(self, host, provider=None, translator=None, *, max_pending=8):
        self.host = host
        self.provider = provider or ElevenLabsProvider(host.secret_lookup)
        self.translator = translator or VoiceTranslator(host.secret_lookup)
        self.root = Path(host.data_dir) / "derived" / "speech"
        self.root.mkdir(parents=True, exist_ok=True)
        for folder in ("audio", "translations"):
            (self.root / folder).mkdir(exist_ok=True)
        self.max_pending = max_pending
        self._lock = threading.RLock()
        self._condition = threading.Condition(self._lock)
        self._queue, self._jobs, self._requests, self._dedup = deque(), OrderedDict(), OrderedDict(), {}
        self._epoch, self._closed, self._receipt_error = 0, False, False
        self._load_receipts()
        host.voice = self
        self._worker = threading.Thread(target=self._work, name="voice-jobs", daemon=True)
        self._worker.start()

    def _load_receipts(self):
        path = self.root / "requests.json"
        if not path.exists(): return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("version") != "voice-jobs/1" or not isinstance(data.get("jobs"), list) or not isinstance(data.get("requests"), dict):
                raise ValueError()
            if len(data["jobs"]) > 256 or len(data["requests"]) > 4096:
                raise ValueError()
            for job in data["jobs"]:
                if not isinstance(job, dict) or not isinstance(job.get("job_id"), str) or not _HEX.fullmatch(job["job_id"]):
                    raise ValueError()
                if job.get("status") in _RUNNING:
                    job["_uncertain"] = job["status"] != "queued"
                    job.update(status="failed", error={"code": "INTERRUPTED", "detail": "上次准备已中断，未自动重新请求。"})
                elif job.get("status") == "ready":
                    job.update(status="cancelled", error={"code": "CANCELLED", "detail": "重新打开后不会自动继续播放。"})
                job["_token"], job["_epoch"] = CancelToken(), self._epoch
                job["_token"].cancel()
                self._jobs[job["job_id"]] = job
                if job.get("_uncertain") and isinstance(job.get("_dedup"), str): self._dedup[job["_dedup"]] = job["job_id"]
            for rid, record in data["requests"].items():
                if (not NAME.fullmatch(rid) or not isinstance(record, dict) or record.get("job_id") not in self._jobs
                        or not isinstance(record.get("fingerprint"), str) or len(record["fingerprint"]) != 64):
                    raise ValueError()
                self._requests[rid] = record
        except (OSError, ValueError, TypeError, KeyError):
            # Losing an uncertain paid receipt must not silently unlock repetition.
            self._receipt_error = True

    def _persist(self):
        data = {"version": "voice-jobs/1", "requests": self._requests,
                "jobs": [{k: deepcopy(job[k]) for k in (*_PUBLIC, *_INTERNAL) if k in job} for job in self._jobs.values()]}
        try: _atomic(self.root / "requests.json", json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except OSError as exc:
            self._receipt_error = True
            self.host.log.warning("voice cache write failed operation=%s errno=%s winerror=%s",
                                  getattr(exc, "voice_cache_operation", "unknown"), exc.errno, getattr(exc, "winerror", None))
            raise VoiceError("VOICE_CACHE_UNAVAILABLE", "朗读缓存暂时无法保存，本次没有继续请求。") from None

    def _public(self, job):
        return {k: deepcopy(job[k]) for k in _PUBLIC if k in job and (k not in ("audio_id", "media_type", "text", "cached") or job["status"] == "ready")}

    def _locator(self, body):
        if isinstance(body, dict) and body.get("kind") in ("st_text", "st_say"):
            if set(body) - {"kind", "request_id", "text", "speaker"}:
                raise VoiceError("VALIDATION", "小剧场朗读只接受文本与说话人。", 422)
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise VoiceError("VALIDATION", "这一段没有可朗读的文字。", 422)
            if len(text) > 6000:
                raise VoiceError("VALIDATION", "这一段太长，请分段朗读。", 422)
            return {"kind": body["kind"], "text": text.strip(),
                    "speaker": str(body.get("speaker") or "narrator")[:80]}
        if not isinstance(body, dict) or set(body) != {"request_id", "game_id", "branch_id", "event_id", "prose_span"}:
            raise VoiceError("VALIDATION", "朗读需要一段已保存正文的位置。", 422)
        if any(not isinstance(body[k], str) or not _ID.fullmatch(body[k]) for k in ("game_id", "branch_id")):
            raise VoiceError("VALIDATION", "存档或分支标识无效。", 422)
        if not isinstance(body["event_id"], str) or not _EVENT.fullmatch(body["event_id"]):
            raise VoiceError("VALIDATION", "正文标识无效。", 422)
        if not isinstance(body["prose_span"], dict) or set(body["prose_span"]) != {"start", "end"} or any(type(body["prose_span"][k]) is not int for k in ("start", "end")):
            raise VoiceError("VALIDATION", "正文位置需要起点和终点。", 422)
        return {k: deepcopy(body[k]) for k in ("game_id", "branch_id", "event_id", "prose_span")}

    def _read_source(self, locator):
        if locator.get("kind") in ("st_text", "st_say"):
            text = locator["text"]
            # st_text: original story line, translated (and tagged) first.
            # st_say: already the English read-aloud script supplied by the model.
            spoken = text.strip() if locator["kind"] == "st_say" else None
            speaker = str(locator.get("speaker") or "narrator")[:80]
            if speaker in ("旁白", "叙述", "narrator", "Narrator"):
                speaker = "narrator"
            mode = "dialogue" if locator["kind"] == "st_say" or speaker != "narrator" else "narration"
            return {"hash": digest({locator["kind"]: text, "speaker": speaker}), "source": text, "text": spoken,
                    "kind": "dialogue" if locator["kind"] == "st_say" else "narration",
                    "speaker": speaker, "prose_span": None,
                    "context": {"mode": mode, "speaker": speaker, "scope": "sillytavern"}}
        game, branch = locator["game_id"], locator["branch_id"]
        active = self.host.session
        if active is not None and active.game_id == game:
            meta, events = active.meta, active.log.events
        else:
            gdir = GameDir(self.host.games_root, game)
            try:
                meta_path, events_path = Path(gdir.game_json), Path(gdir.events_path)
                before = (meta_path.stat().st_mtime_ns, events_path.stat().st_mtime_ns, events_path.stat().st_size)
                if before[2] > 128 * 1024 * 1024: raise ValueError()
                meta = json.loads(meta_path.read_text(encoding="utf-8"))
                with events_path.open(encoding="utf-8") as handle:
                    events = [json.loads(line) for line in handle if line.strip()]
                after = (meta_path.stat().st_mtime_ns, events_path.stat().st_mtime_ns, events_path.stat().st_size)
                if before != after: raise ValueError()
            except (OSError, ValueError, TypeError):
                raise VoiceError("SOURCE_UNAVAILABLE", "这份历史正在变化或暂时无法读取，请稍后再试。") from None
        view = effective_source_events(meta, events, branch)
        matches = [e for e in view if e.get("event_id") == locator["event_id"] and e.get("game_id") == game and e.get("type") == "narration.rendered"]
        if len(matches) != 1:
            raise VoiceError("SOURCE_STALE", "这段正文已撤回、替换或不在所选分支里。")
        payload = matches[0].get("payload")
        if not isinstance(payload, dict) or not isinstance(payload.get("prose"), str):
            raise VoiceError("SOURCE_UNAVAILABLE", "这段正文暂时无法核对。")
        prose = payload["prose"]
        span = speech.valid_span(locator.get("prose_span"), prose)
        lines = [line for line in payload.get("npc_lines", []) if isinstance(line, dict)] if isinstance(payload.get("npc_lines"), list) else []
        units, _ = speech._source_units(prose, lines)
        selected = [u for u in units if span and u[:2] == span]
        if len(selected) != 1:
            raise VoiceError("SOURCE_STALE", "请选择一段完整、说话人明确的正文。")
        a, b, kind, speaker = selected[0]
        source_hash = digest({"locator": locator, "payload": payload})
        validated = speech.validate_speech(payload.get("speech"), prose, lines)
        existing = next((s["text"] for s in validated["segments"] if s["prose_span"] == {"start": a, "end": b} and s["kind"] == kind and s["speaker"] == speaker), None)
        if existing is None and kind == "dialogue":
            candidate = speech.english_source(prose[a:b])
            single = {"version": "speech/1", "language": "en", "segments": [{"kind": kind, "speaker": speaker,
                       "text": candidate, "prose_span": {"start": a, "end": b}}]}
            check = speech.validate_speech(single, prose, lines)
            existing = check["segments"][0]["text"] if check["segments"] else None
        elif existing is None and kind == "narration":
            candidate = prose[a:b].strip()
            parsed = speech._audio_text(candidate)
            if parsed and not parsed[1] and any(c.isalpha() for c in parsed[0]) and "`" not in candidate:
                existing = candidate
        return {"hash": source_hash, "source": prose[a:b], "kind": kind, "speaker": speaker, "text": existing,
                "prose_span": {"start": a, "end": b}, "context": {"before": prose[max(0, a - 200):a], "after": prose[b:b + 200],
                  "names": list(dict.fromkeys(str(l.get("npc_ref"))[:80] for l in lines if l.get("npc_ref")))[:12]}}

    def _snapshot(self, locator, *, preview=False, preview_voice=None):
        if self.host.shutting_down or self._closed:
            raise VoiceError("SPEECH_DISABLED", "朗读服务已经停止。")
        config = deepcopy(self.host.host_config)
        settings = normalize(config.get("speech"))
        if not preview and not settings["enabled"]:
            raise VoiceError("SPEECH_DISABLED", "请先在设置中启用朗读。")
        source = {"hash": digest({"preview": PREVIEW_TEXT}), "source": PREVIEW_TEXT, "text": PREVIEW_TEXT,
                  "kind": "preview", "speaker": "preview", "prose_span": None, "context": {}} if preview else self._read_source(locator)
        if source["kind"] == "narration" and not settings["narration"]:
            raise VoiceError("NARRATION_DISABLED", "旁白朗读尚未开启。")
        if source["kind"] == "dialogue" and not source["text"]:
            raise VoiceError("SPEECH_TEXT_UNAVAILABLE", "这句台词还没有可核对的英文朗读稿。")
        trans_sig = translator_signature(config) if source["text"] is None else None
        voice = preview_voice if preview else voice_for(settings, source["speaker"])
        if not isinstance(voice, str) or not VOICE_ID.fullmatch(voice):
            raise VoiceError("VOICE_NOT_SELECTED", "请先选择声音。", 422)
        fingerprint = digest({"source": source["hash"], "voice": voice, "model": MODEL,
                              "stability": settings["stability"], "similarity": settings["similarity_boost"],
                              "translation": trans_sig, "text": source["text"]})
        return config, settings, source, voice, trans_sig, fingerprint

    def _add(self, rid, locator, *, preview=False, preview_voice=None, retry_of=None, refresh_bad_cache=False):
        if not isinstance(rid, str) or not NAME.fullmatch(rid):
            raise VoiceError("VALIDATION", "这次朗读缺少有效的请求编号。", 422)
        request_hash = digest({"locator": locator, "preview": preview, "voice": preview_voice, "retry_of": retry_of})
        with self.host.lock:
            config, settings, source, voice, trans_sig, fingerprint = self._snapshot(locator, preview=preview, preview_voice=preview_voice)
            with self._condition:
                if self._receipt_error:
                    raise VoiceError("VOICE_CACHE_UNAVAILABLE", "朗读回执暂时无法读取或保存，请先检查本地数据。")
                previous = self._requests.get(rid)
                if previous:
                    if previous["fingerprint"] != request_hash:
                        raise VoiceError("REQUEST_CONFLICT", "同一个朗读请求编号对应了不同内容。", 409)
                    return {"ok": True, "job": self._public(self._jobs[previous["job_id"]])}
                if len(self._requests) >= 4096:
                    self._prune()
                    if len(self._requests) >= 4096:
                        raise VoiceError("VOICE_QUEUE_FULL", "朗读请求记录较多，请先处理旧请求。")
                old = self._jobs.get(self._dedup.get(fingerprint))
                if old and (old["status"] in _RUNNING or old["status"] == "ready" and old["_epoch"] == self._epoch
                            or old.get("_uncertain") and retry_of is None):
                    self._requests[rid] = {"fingerprint": request_hash, "job_id": old["job_id"]}
                    self._persist()
                    return {"ok": True, "job": self._public(old)}
                if sum(j["status"] in _RUNNING for j in self._jobs.values()) >= self.max_pending:
                    raise VoiceError("VOICE_QUEUE_FULL", "正在准备的片段较多，请稍后再点。")
                self._prune()
                jid = uuid.uuid4().hex
                job = {"job_id": jid, "status": "queued", "kind": source["kind"], "speaker": source["speaker"],
                       "prose_span": source["prose_span"], "_locator": locator, "_preview": preview, "_voice_id": voice,
                       "_source_hash": source["hash"], "_config_sig": settings_signature(config), "_dedup": fingerprint,
                       "_epoch": self._epoch, "_token": CancelToken(), "_uncertain": False, "_paid_started": False,
                       "_config": config, "_settings": settings, "_source": source, "_translation_sig": trans_sig}
                job["_refresh_bad_cache"] = refresh_bad_cache
                self._jobs[jid] = job
                self._requests[rid] = {"fingerprint": request_hash, "job_id": jid}
                self._dedup[fingerprint] = jid
                self._persist()  # A durable receipt exists before any external request.
                self._queue.append(jid); self._condition.notify()
                return {"ok": True, "job": self._public(job)}

    def _prune(self):
        if len(self._jobs) < 256: return
        for jid, job in list(self._jobs.items()):
            if job["status"] not in _RUNNING and not job.get("_uncertain"):
                del self._jobs[jid]
                self._requests = OrderedDict((rid, value) for rid, value in self._requests.items() if value["job_id"] != jid)
                if self._dedup.get(job.get("_dedup")) == jid: self._dedup.pop(job["_dedup"], None)
                if len(self._jobs) < 192: return
        if len(self._jobs) >= 256:
            raise VoiceError("VOICE_QUEUE_FULL", "未确认的朗读请求较多，请先处理旧请求。")

    def submit(self, body):
        return self._add(body.get("request_id") if isinstance(body, dict) else None, self._locator(body))

    def preview(self, body):
        if not isinstance(body, dict) or set(body) != {"request_id", "voice_id"}:
            raise VoiceError("VALIDATION", "试听需要声音和请求编号。", 422)
        return self._add(body["request_id"], None, preview=True, preview_voice=body["voice_id"])

    def retry(self, jid, body):
        if not isinstance(body, dict) or set(body) != {"request_id"}:
            raise VoiceError("VALIDATION", "重新生成需要新的请求编号。", 422)
        with self._lock:
            previous = self._jobs.get(jid)
            if not previous: raise VoiceError("JOB_NOT_FOUND", "找不到这次朗读。", 404)
            if previous["status"] not in ("failed", "cancelled"):
                raise VoiceError("JOB_NOT_RETRYABLE", "这次朗读仍在准备或已经可播放。")
            locator, preview, voice = deepcopy(previous.get("_locator")), previous.get("_preview", False), previous.get("_voice_id")
            refresh_bad_cache = previous.get("_bad_cache") if (previous.get("error") or {}).get("code") == "VOICE_CACHE_INVALID" else None
        return self._add(body["request_id"], locator, preview=preview, preview_voice=voice, retry_of=jid, refresh_bad_cache=refresh_bad_cache)

    def _binding(self, job):
        # Caller holds Host.lock. Never acquire Host.lock while owning _lock.
        if self.host.shutting_down or self._closed or job["_token"].cancelled or job["_epoch"] != self._epoch:
            raise VoiceError("CANCELLED", "本次朗读已停止。")
        if settings_signature(self.host.host_config) != job["_config_sig"]:
            raise VoiceError("CONFIG_CHANGED", "朗读设置已经改变，请重新选择片段。")
        if not job.get("_preview") and self._read_source(job["_locator"])["hash"] != job["_source_hash"]:
            raise VoiceError("SOURCE_STALE", "这段正文已改变，请重新选择片段。")

    def _set_status(self, job, status, paid=False):
        with self.host.lock:
            self._binding(job)
            with self._lock:
                job["status"], job["_paid_started"] = status, paid
                self._persist()

    def _cache_json(self, path, cache_kind):
        if not path.exists(): return None
        try: return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            raise VoiceError("VOICE_CACHE_INVALID", "这段朗读的缓存无法读取，可手动重新生成。", uncertain=True, cache_kind=cache_kind) from None

    def _audio_cache(self, cache_key):
        meta = self._cache_json(self.root / "audio" / (cache_key + ".json"), "audio")
        if meta is None: return None
        try:
            data = (self.root / "audio" / (cache_key + ".bin")).read_bytes()
            if not data or len(data) > MAX_AUDIO_BYTES or hashlib.sha256(data).hexdigest() != meta["sha256"]:
                raise ValueError()
            if meta.get("media_type") not in ("audio/mpeg", "audio/wav", "audio/x-wav", "audio/ogg"):
                raise ValueError()
            return data, meta["media_type"]
        except (OSError, KeyError, TypeError, ValueError):
            raise VoiceError("VOICE_CACHE_INVALID", "这段朗读的缓存无法读取，可手动重新生成。", uncertain=True, cache_kind="audio") from None

    def _ready(self, job, text, cache_key, media_type, cached):
        with self.host.lock:
            self._binding(job)
            with self._lock:
                job.update(status="ready", audio_id=uuid.uuid4().hex, media_type=media_type, text=text, cached=cached,
                           _cache_key=cache_key, _paid_started=False, _uncertain=False)
                self._persist()

    def _execute(self, job):
        with self.host.lock: self._binding(job)
        is_st = (job.get("_locator") or {}).get("kind") in ("st_text", "st_say")
        translation_version = "voice-translation/3" if is_st else "voice-translation/1"
        text, source = job["_source"]["text"], job["_source"]
        if text is None:
            translation_key = digest({"source": job["_source_hash"], "config": job["_translation_sig"]})
            path = self.root / "translations" / (translation_key + ".json")
            found = None if job.get("_refresh_bad_cache") == "translation" else self._cache_json(path, "translation")
            if found is not None:
                text = found.get("text") if isinstance(found, dict) else None
                valid = speech.audio_text_loose(text) if is_st else speech._audio_text(text)
                if (not valid or len(text) > 10000 or found.get("version") != translation_version
                        or found.get("source_hash") != job["_source_hash"] or found.get("selection") != job["_translation_sig"]
                        or found.get("text_sha256") != hashlib.sha256(text.encode("utf-8")).hexdigest()):
                    raise VoiceError("VOICE_CACHE_INVALID", "这段英文旁白缓存无法读取，可手动重新生成。", uncertain=True, cache_kind="translation")
            else:
                self._set_status(job, "translating", paid=True)
                text = self.translator.translate(job["_config"], source["source"], source["context"], job["_token"])
                valid = speech.audio_text_loose(text) if is_st else speech._audio_text(text)
                if not valid or len(text) > 10000:
                    raise VoiceError("TRANSLATION_INVALID", "英文旁白尚未准备完整。")
                with self.host.lock:
                    self._binding(job)
                    with self._lock:
                        _atomic(path, json.dumps({"version": translation_version, "text": text,
                                "source_hash": job["_source_hash"], "selection": job["_translation_sig"],
                                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()}, ensure_ascii=False).encode("utf-8"))
                        job["_paid_started"] = False
        valid = speech.audio_text_loose(text) if is_st else speech._audio_text(text)
        if not valid or len(text) > 10000:
            raise VoiceError("SPEECH_TEXT_INVALID", "这一段不是可朗读的英文，或已超过单次长度。")
        settings = job["_settings"]
        cache_key = digest({"source": job["_source_hash"], "text": text, "voice": job["_voice_id"], "model": MODEL,
                            "translation": job["_translation_sig"], "stability": settings["stability"],
                            "similarity_boost": settings["similarity_boost"], "format": "mp3_44100_128"})
        cached = None if job.get("_refresh_bad_cache") == "audio" else self._audio_cache(cache_key)
        if cached:
            return self._ready(job, text, cache_key, cached[1], True)
        self._set_status(job, "generating", paid=True)
        if is_st:
            audio = self.provider.synthesize(settings, job["_voice_id"], text, job["_token"], allow_any_tags=True)
        else:
            audio = self.provider.synthesize(settings, job["_voice_id"], text, job["_token"])
        with self.host.lock:
            self._binding(job)
            with self._lock:
                _atomic(self.root / "audio" / (cache_key + ".bin"), audio["data"])
                _atomic(self.root / "audio" / (cache_key + ".json"), json.dumps({"media_type": audio["media_type"],
                        "sha256": hashlib.sha256(audio["data"]).hexdigest()}).encode())
                self._ready(job, text, cache_key, audio["media_type"], False)

    def _work(self):
        while True:
            with self._condition:
                self._condition.wait_for(lambda: self._closed or self._queue)
                if self._closed: return
                job = self._jobs.get(self._queue.popleft())
                if not job or job["status"] != "queued": continue
            try: self._execute(job)
            except BaseException as exc:
                known = isinstance(exc, VoiceError)
                with self._lock:
                    uncertain = (exc.uncertain if known else bool(job.get("_paid_started")))
                    job["_uncertain"] = bool(job.get("_uncertain") or uncertain)
                    if known and exc.cache_kind: job["_bad_cache"] = exc.cache_kind
                    if job["status"] != "cancelled":
                        job["status"] = "cancelled" if known and exc.code in ("CANCELLED", "SOURCE_STALE", "CONFIG_CHANGED") else "failed"
                        job["error"] = {"code": exc.code if known else "VOICE_FAILED",
                                        "detail": exc.detail if known else "这次朗读没有完成，请稍后手动再试。"}
                    if job.get("_uncertain") and job["status"] == "cancelled":
                        job["error"] = {"code": "OUTCOME_UNKNOWN", "detail": "已停止播放；上次生成结果未确认。"}
                    if not job.get("_uncertain") and self._dedup.get(job["_dedup"]) == job["job_id"]:
                        self._dedup.pop(job["_dedup"], None)
                    try: self._persist()
                    except VoiceError: pass

    def get(self, jid):
        with self.host.lock:
            with self._lock:
                job = self._jobs.get(jid)
                if not job: raise VoiceError("JOB_NOT_FOUND", "找不到这次朗读。", 404)
            if job["status"] in (*_RUNNING, "ready"):
                try: self._binding(job)
                except VoiceError as exc: self.cancel(jid, reason=exc.code)
            with self._lock: return {"ok": True, "job": self._public(job)}

    def cancel(self, jid, reason="CANCELLED"):
        with self.host.lock, self._lock:
            job = self._jobs.get(jid)
            if not job: raise VoiceError("JOB_NOT_FOUND", "找不到这次朗读。", 404)
            if job["status"] in (*_RUNNING, "ready"):
                job["_token"].cancel()
                job["_uncertain"] = bool(job.get("_uncertain") or job.get("_paid_started"))
                job["status"] = "cancelled"
                job["error"] = {"code": "OUTCOME_UNKNOWN" if job["_uncertain"] else reason,
                                "detail": "已停止播放；上次生成结果未确认。" if job["_uncertain"] else "本次朗读已停止。"}
                if not job["_uncertain"] and self._dedup.get(job["_dedup"]) == jid: self._dedup.pop(job["_dedup"], None)
                self._persist()
            return {"ok": True, "job": self._public(job)}

    def cancel_all(self, reason="CANCELLED"):
        with self.host.lock, self._condition:
            self._epoch += 1
            for job in self._jobs.values():
                if job["status"] in (*_RUNNING, "ready"):
                    job["_token"].cancel()
                    job["_uncertain"] = bool(job.get("_uncertain") or job.get("_paid_started"))
                    job["status"] = "cancelled"
                    job["error"] = {"code": "OUTCOME_UNKNOWN" if job["_uncertain"] else reason,
                                    "detail": "已停止播放；上次生成结果未确认。" if job["_uncertain"] else "本次朗读已停止。"}
                    if not job["_uncertain"] and self._dedup.get(job["_dedup"]) == job["job_id"]:
                        self._dedup.pop(job["_dedup"], None)
            self._queue.clear(); self._condition.notify_all()
            try: self._persist()
            except VoiceError: pass  # Optional voice storage cannot block closing the game.

    def on_commit(self, session, events):
        if any(e.get("type") in ("record.voided", "branch.forked") for e in events):
            self.cancel_all("SOURCE_STALE")

    def audio(self, audio_id):
        if not isinstance(audio_id, str) or not _HEX.fullmatch(audio_id):
            raise VoiceError("AUDIO_NOT_FOUND", "找不到这段音频。", 404)
        with self.host.lock:
            with self._lock:
                job = next((j for j in self._jobs.values() if j.get("audio_id") == audio_id), None)
            if not job or job["status"] != "ready": raise VoiceError("AUDIO_NOT_FOUND", "这段音频已停止或尚未准备好。", 404)
            self._binding(job)
            try:
                found = self._audio_cache(job["_cache_key"])
            except VoiceError as exc:
                if exc.code == "VOICE_CACHE_INVALID":
                    with self._lock:
                        job.update(status="failed", _uncertain=True, _bad_cache="audio",
                                   error={"code": exc.code, "detail": exc.detail})
                        self._persist()
                raise
            if not found: raise VoiceError("AUDIO_NOT_FOUND", "这段音频缓存已不存在。", 404)
            return found

    def voices(self, cursor=None):
        with self.host.lock:
            settings = normalize(self.host.host_config.get("speech"))
        return self.provider.list_voices(settings, cursor, CancelToken())

    def close(self):
        with self.host.lock:
            self.cancel_all()
            with self._condition:
                self._closed = True; self._condition.notify_all()
