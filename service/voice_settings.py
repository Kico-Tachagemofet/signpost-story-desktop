"""Validated local voice configuration. Credentials remain references only."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import math
import re


MODEL = "eleven_v4"
VOICE_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")
NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$")
DEFAULT_SPEECH = {
    "enabled": False, "autoplay": False, "narration": False, "model": MODEL,
    "key_ref": None, "voices": {"default": "", "narrator": "", "Leon": "", "Ada": ""},
    "stability": 0.5, "similarity_boost": 0.6, "playback_rate": 1,
}


class VoiceError(Exception):
    """Only fixed, user-facing details cross the HTTP boundary."""
    def __init__(self, code, detail, status=409, *, uncertain=False, cache_kind=None):
        super().__init__(detail)
        self.code, self.detail, self.status, self.uncertain = code, detail, status, uncertain
        self.cache_kind = cache_kind

    def body(self):
        return {"ok": False, "error": {"code": self.code, "detail": self.detail}}


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def key_ref(value):
    if value is None:
        return None
    if (not isinstance(value, dict) or set(value) != {"store", "name"}
            or value.get("store") not in ("os_keychain", "env")
            or not isinstance(value.get("name"), str) or not NAME.fullmatch(value["name"])):
        raise VoiceError("SPEECH_SETTINGS_INVALID", "语音密钥需要有效的保存位置和名字。", 422)
    return deepcopy(value)


def normalize(value):
    if value is None:
        return deepcopy(DEFAULT_SPEECH)
    if not isinstance(value, dict) or any(k not in DEFAULT_SPEECH for k in value):
        raise VoiceError("SPEECH_SETTINGS_INVALID", "语音设置包含尚未支持的项目。", 422)
    out = {**deepcopy(DEFAULT_SPEECH), **deepcopy(value)}
    for key in ("enabled", "autoplay", "narration"):
        if type(out[key]) is not bool:
            raise VoiceError("SPEECH_SETTINGS_INVALID", "语音、自动播放和旁白需要开关值。", 422)
    if out["model"] != MODEL:
        raise VoiceError("MODEL_UNAVAILABLE", "当前朗读只支持 Eleven v4。", 422)
    for key, lo, hi in (("stability", 0, 1), ("similarity_boost", 0, 1), ("playback_rate", 0.5, 2)):
        val = out[key]
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val) or not lo <= val <= hi:
            raise VoiceError("SPEECH_SETTINGS_INVALID", "语音参数超出可用范围。", 422)
    voices = out["voices"]
    if not isinstance(voices, dict) or any(k not in DEFAULT_SPEECH["voices"] for k in voices):
        raise VoiceError("SPEECH_SETTINGS_INVALID", "声音分配需要默认、主持人和角色的声音。", 422)
    out["voices"] = {**DEFAULT_SPEECH["voices"], **voices}
    if any(not isinstance(v, str) or (v and not VOICE_ID.fullmatch(v)) for v in out["voices"].values()):
        raise VoiceError("SPEECH_SETTINGS_INVALID", "请选择有效的声音。", 422)
    out["key_ref"] = key_ref(out["key_ref"])
    return out


def translator_selection(config):
    from .model_roles import resolve_role
    selected = resolve_role(config, "speech_translation")
    if selected["state"] != "ready":
        raise VoiceError("TRANSLATION_NOT_CONFIGURED", "请先为英文旁白选择独立的翻译供应商和模型。")
    role = deepcopy(config["roles"]["speech_translation"])
    role["model"] = selected["model"]
    return role, deepcopy(selected["provider"])


def translator_signature(config):
    role, provider = translator_selection(config)
    safe_provider = {k: provider.get(k) for k in ("id", "kind", "base_url", "key_ref")}
    return digest({"version": "speech-translation/1", "role": role, "provider": safe_provider})


def settings_signature(config):
    speech = normalize(config.get("speech"))
    # Local playback rate and autoplay do not alter a paid synthesis or its cache.
    speech.pop("playback_rate", None); speech.pop("autoplay", None)
    roles = config.get("roles") if isinstance(config.get("roles"), dict) else {}
    role = roles.get("speech_translation")
    providers = config.get("providers") if isinstance(config.get("providers"), list) else []
    selected = next((p for p in providers if isinstance(p, dict) and isinstance(role, dict) and p.get("id") == role.get("provider")), None)
    provider = {k: selected.get(k) for k in ("id", "kind", "base_url", "key_ref")} if selected else None
    return digest({"speech": speech, "translation_role": role, "translation_provider": provider})


def voice_for(settings, speaker):
    voice_id = settings["voices"].get(speaker) or settings["voices"]["default"]
    if not voice_id:
        raise VoiceError("VOICE_NOT_SELECTED", "请先为这个角色选择声音，或设置默认声音。")
    return voice_id
