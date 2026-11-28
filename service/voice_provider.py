"""ElevenLabs v4 adapter. Fixed origin, bounded calls, no automatic retries."""
from __future__ import annotations

import hashlib
import json
import logging
import queue
import threading
import time

import httpx

from . import speech
from .model_layer import local_http_setup_error
from .voice_settings import MODEL, VOICE_ID, VoiceError


API_ORIGIN = "https://api.elevenlabs.io"
_LOG = logging.getLogger(__name__)
PREVIEW_TEXT = "The tide is quiet tonight. Shall we continue?"
MAX_AUDIO_BYTES = 24 * 1024 * 1024
MAX_JSON_BYTES = 4 * 1024 * 1024


class ElevenLabsProvider:
    def __init__(self, secrets_lookup, *, transport=None, timeout_s=60):
        self.secrets_lookup = secrets_lookup
        self.transport = transport  # Private test injection; never populated from settings.
        self.timeout_s = min(120, max(1, timeout_s))
        self._models = {}
        self._models_lock = threading.Lock()
        self._connections = threading.BoundedSemaphore(3)

    def _key(self, settings):
        name = (settings.get("key_ref") or {}).get("name")
        value = self.secrets_lookup(name) if name else None
        if not value:
            raise VoiceError("SPEECH_KEY_MISSING", "请先保存 ElevenLabs 的 API 密钥。")
        return str(value)

    def _request(self, method, path, settings, token, *, body=None, params=None, audio=False):
        if token.cancelled:
            raise VoiceError("CANCELLED", "本次朗读已停止。")
        key = self._key(settings)
        results, holders = queue.Queue(maxsize=1), {}
        sent = threading.Event()
        cap = MAX_AUDIO_BYTES if audio else MAX_JSON_BYTES
        wait_until = time.monotonic() + self.timeout_s
        while not self._connections.acquire(timeout=0.05):
            if token.cancelled: raise VoiceError("CANCELLED", "本次朗读已停止。")
            if time.monotonic() >= wait_until: raise VoiceError("VOICE_CONNECTION_TIMEOUT", "连接语音服务超时，请稍后再试。")

        def run():
            try:
                with httpx.Client(timeout=httpx.Timeout(self.timeout_s, connect=10), transport=self.transport,
                                  follow_redirects=False, trust_env=self.transport is None) as client:
                    holders["client"] = client
                    sent.set()
                    with client.stream(method, API_ORIGIN + path, params=params,
                                       headers={"xi-api-key": key, "Accept": "audio/mpeg" if audio else "application/json"}, json=body) as response:
                        holders["response"] = response
                        chunks, size = [], 0
                        for chunk in response.iter_bytes():
                            if token.cancelled:
                                raise VoiceError("CANCELLED", "本次朗读已停止。", uncertain=method == "POST")
                            size += len(chunk)
                            if size > cap:
                                raise VoiceError("VOICE_RESPONSE_INVALID", "语音服务返回的内容超过处理范围。", uncertain=method == "POST")
                            chunks.append(chunk)
                        results.put((response.status_code, response.headers.get("content-type", "").split(";")[0].lower(), b"".join(chunks)))
            except BaseException as exc:
                results.put(exc)
            finally:
                self._connections.release()

        thread = threading.Thread(target=run, name="elevenlabs-request", daemon=True)
        thread.start()
        deadline = time.monotonic() + self.timeout_s
        while True:
            if token.cancelled or time.monotonic() >= deadline:
                # Closing on a daemon avoids waiting for an unresponsive upstream socket.
                def close():
                    for obj in list(holders.values()):
                        try: obj.close()
                        except Exception: pass
                threading.Thread(target=close, name="elevenlabs-close", daemon=True).start()
                if token.cancelled:
                    raise VoiceError("CANCELLED", "本次朗读已停止。", uncertain=method == "POST" and sent.is_set())
                raise VoiceError("OUTCOME_UNKNOWN" if method == "POST" else "VOICE_CONNECTION_TIMEOUT",
                                 "上次生成结果未确认。" if method == "POST" else "连接语音服务超时，请稍后再试。",
                                 uncertain=method == "POST")
            try:
                result = results.get(timeout=0.05)
                break
            except queue.Empty:
                continue
        if isinstance(result, VoiceError):
            raise result
        if isinstance(result, BaseException):
            local_error = local_http_setup_error(result) if not sent.is_set() else None
            if local_error:
                raise VoiceError(local_error["code"], local_error["detail"], uncertain=False) from None
            raise VoiceError("OUTCOME_UNKNOWN" if method == "POST" else "VOICE_CONNECTION_FAILED",
                             "上次生成结果未确认。" if method == "POST" else "暂时连接不上语音服务。",
                             uncertain=method == "POST") from None
        status, media, data = result
        if status in (401, 403):
            raise VoiceError("SPEECH_AUTH_FAILED", "ElevenLabs 密钥或当前账户权限不可用。")
        if status == 429:
            raise VoiceError("SPEECH_RATE_LIMITED", "语音服务暂时达到调用上限，请稍后再试。")
        if status == 404:
            raise VoiceError("VOICE_UNAVAILABLE", "所选声音或 Eleven v4 当前不可用，请刷新声音列表。")
        if status >= 500 and method == "POST":
            raise VoiceError("OUTCOME_UNKNOWN", "上次生成结果未确认。", uncertain=True)
        if not 200 <= status < 300:
            raise VoiceError("VOICE_REQUEST_REJECTED", "语音服务未接受这次请求，请检查声音和账户设置。")
        if audio:
            good = ((media == "audio/mpeg" and (data.startswith(b"ID3") or len(data) > 1 and data[0] == 255 and data[1] & 224 == 224))
                    or (media in ("audio/wav", "audio/x-wav") and data.startswith(b"RIFF") and data[8:12] == b"WAVE")
                    or (media == "audio/ogg" and data.startswith(b"OggS")))
            if not good:
                raise VoiceError("OUTCOME_UNKNOWN", "语音服务的返回内容无法播放，生成结果未确认。", uncertain=True)
            return {"data": data, "media_type": media}
        try:
            return json.loads(data)
        except (ValueError, UnicodeError):
            raise VoiceError("VOICE_RESPONSE_INVALID", "语音服务返回的资料无法读取。") from None

    def model_available(self, settings, token):
        identity = hashlib.sha256(self._key(settings).encode()).hexdigest()
        with self._models_lock:
            cached = self._models.get(identity)
            if cached and time.monotonic() - cached[0] < 120:
                return cached[1]
        models = self._request("GET", "/v1/models", settings, token)
        available = isinstance(models, list) and any(isinstance(m, dict) and m.get("model_id") == MODEL
                                                   and m.get("can_do_text_to_speech") is True for m in models)
        with self._models_lock:
            self._models = {identity: (time.monotonic(), available)}
        return available

    def list_voices(self, settings, cursor, token):
        if cursor is not None and (not isinstance(cursor, str) or len(cursor) > 2048):
            raise VoiceError("VALIDATION", "声音列表分页标识无效。", 422)
        available = self.model_available(settings, token)
        params = {"page_size": 100}
        if cursor: params["next_page_token"] = cursor
        raw = self._request("GET", "/v2/voices", settings, token, params=params)
        if not isinstance(raw, dict) or not isinstance(raw.get("voices"), list):
            raise VoiceError("VOICE_RESPONSE_INVALID", "语音服务返回的声音列表无法读取。")
        voices = [{"voice_id": v["voice_id"], "name": str(v.get("name") or "未命名声音")[:200]}
                  for v in raw["voices"] if isinstance(v, dict) and isinstance(v.get("voice_id"), str) and VOICE_ID.fullmatch(v["voice_id"])]
        cursor = raw.get("next_page_token") if raw.get("has_more") else None
        if cursor is not None and (not isinstance(cursor, str) or not cursor or len(cursor) > 2048):
            raise VoiceError("VOICE_RESPONSE_INVALID", "声音列表分页资料无法读取。")
        return {"ok": True, "voices": voices, "next_cursor": cursor, "model_available": available}

    def synthesize(self, settings, voice_id, text, token, *, allow_any_tags=False):
        if not VOICE_ID.fullmatch(voice_id):
            raise VoiceError("VOICE_NOT_SELECTED", "请选择有效的声音。", 422)
        parsed = speech.audio_text_loose(text) if allow_any_tags else speech._audio_text(text)
        if not parsed or len(text) > 10000:
            raise VoiceError("SPEECH_TEXT_INVALID", "这一段不是可直接朗读的英文，或已超过 v4 的单次长度。", 422)
        plain, tags = parsed
        if speech._only_punctuation(plain) and not tags:
            raise VoiceError("SPEECH_TEXT_INVALID", "这一段不是可直接朗读的英文，或已超过 v4 的单次长度。", 422)
        if not allow_any_tags and speech._only_punctuation(plain) and not any(t in speech.SOUND_LABELS for t in tags):
            raise VoiceError("SPEECH_TEXT_INVALID", "这一段不是可直接朗读的英文，或已超过 v4 的单次长度。", 422)
        if not self.model_available(settings, token):
            raise VoiceError("MODEL_UNAVAILABLE", "当前账户尚不能使用 Eleven v4，请检查账户权限。")
        _LOG.info("voice request settings stability=%s similarity=%s model=%s",
                  settings["stability"], settings["similarity_boost"], MODEL)
        body = {"model_id": MODEL, "text": text, "language_code": "en", "voice_settings": {
            "stability": settings["stability"], "similarity_boost": settings["similarity_boost"]}}
        return self._request("POST", "/v1/text-to-speech/" + voice_id, settings, token,
                             body=body, params={"output_format": "mp3_44100_128"}, audio=True)
