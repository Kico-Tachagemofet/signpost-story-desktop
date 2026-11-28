"""Screenshot-compatible local symbols; the caller owns durable draw journaling.

No startup draw, model invocation or source-profile write occurs here. The host
must durably write STARTED before draw() and COMPLETED after it. A draw that may
have consumed randomness must never be retried under a new identity silently.
"""
from __future__ import annotations

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import secrets


RESOURCE_ROOT = Path(__file__).resolve().parent / "spirit_resources"
TOOLS = ("tarot", "supplement", "astro", "wordcards", "yijing", "jiaobei", "lenormand")
CORE = ("tarot", "astro", "wordcards", "yijing")
LABELS = dict(zip(TOOLS, ("塔罗六位", "奇迹补牌", "占星骰子", "字卡", "易经", "筊杯", "雷诺曼")))
LENORMAND = [
    "1-Rider", "2-Clover", "3-Ship", "4-House", "5-Tree", "6-Clouds",
    "7-Snake", "8-Coffin", "9-Bouquet", "10-Scythe", "11-Whip", "12-Birds",
    "13-Child", "14-Fox", "15-Bear", "16-Stars", "17-Stork", "18-Dog",
    "19-Tower", "20-Garden", "21-Mountain", "22-Crossroads", "23-Mice",
    "24-Heart", "25-Ring", "26-Book", "27-Letter", "28-Gentleman", "29-Lady",
    "30-Lily", "31-Sun", "32-Moon", "33-Key", "34-Fish", "35-Anchor", "36-Cross",
]


class SpiritToolError(ValueError):
    def __init__(self, code, detail, status=422):
        super().__init__(detail)
        self.code, self.detail, self.status = code, detail, status


def _module(name):
    spec = importlib.util.spec_from_file_location("_spirit_vetted_" + name, RESOURCE_ROOT / "tools" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


lite = _module("lite_manual")
prayer_bundle = _module("prayer_bundle")
channel_gate = _module("channel_gate")


def _profile_file(root, value, *, directory=False, limit=4 * 1024 * 1024):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError("Profile resource needs a relative path")
    path = root / value
    resolved = path.resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ValueError("Profile resource escapes its own directory")
    for part in (path, *path.parents):
        if part == root.parent:
            break
        if part.is_symlink():
            raise ValueError("Profile resource cannot be a symbolic link")
    if not (path.is_dir() if directory else path.is_file()):
        raise ValueError("Profile resource is missing")
    if not directory and path.stat().st_size > limit:
        raise ValueError("Profile resource exceeds local limit")
    return path


class SpiritTools:
    def __init__(self, profile_dir=None, state_dir=None, *, rng=None, wordcards_override=None):
        self.rng = rng if rng is not None else secrets.SystemRandom()
        self.profile_dir = Path(profile_dir).expanduser() if profile_dir else None
        self.state_dir = Path(state_dir) if state_dir else None
        self.profile = {}
        self.resources = {"tarot_cards": 92, "wordcards": 0, "yijing": {"hexagrams": 0}}
        self.wordcards = []
        self._wordcards_override = None
        self.corpus = {}
        self.prayer_sha256 = None
        self._talisman = None
        self._gate = None
        self.ready = False
        self.error = None
        self._load()
        if wordcards_override is not None:
            self.set_wordcards(wordcards_override)

    def set_wordcards(self, cards):
        """Application-owned pool for this source; keep the profile file intact."""
        if (not isinstance(cards, list) or len(cards) < 3
                or not all(isinstance(card, str) and card.strip() for card in cards)
                or len(set(cards)) != len(cards)):
            raise SpiritToolError('WORDCARDS_INVALID', '字卡池需要至少三张不重复的非空字卡。', 422)
        self._wordcards_override = deepcopy(cards)
        self.wordcards = deepcopy(self._wordcards_override)
        self.resources['wordcards'] = len(cards)

    def _load(self):
        self.ready = False
        self.error = None
        self.failed_check = None
        stage = "profile"
        try:
            if self.profile_dir:
                root = self.profile_dir
                path = _profile_file(root, "profile.json")
                profile = json.loads(path.read_text(encoding="utf-8"))
                required = {"profile_id", "display_name", "display_title", "identity_code", "talisman_file",
                            "talisman_sha256", "prayer_bundle_file", "prayer_bundle_sha256", "prayer_payload_sha256",
                            "wordcard_pool", "yijing_dir"}
                if not isinstance(profile, dict) or not required <= profile.keys():
                    raise ValueError("Profile identity or integrity fields are incomplete")
                if profile["display_name"] != "Leon" or profile["profile_id"] != "leon-ancunin":
                    raise ValueError("This protected profile must identify Leon")
                if len(lite.get_standard_deck()) != 78 or len(lite.get_full_deck()) != 92:
                    raise ValueError("Lite tarot deck identity is incomplete")
                self.profile = profile
                stage = "talisman"
                talisman = _profile_file(root, profile["talisman_file"], limit=16 * 1024 * 1024)
                self._talisman = talisman.read_bytes()
                if hashlib.sha256(self._talisman).hexdigest() != profile["talisman_sha256"]:
                    raise ValueError("Talisman checksum does not match the configured profile")
                if not self._talisman.startswith(b"\x89PNG\r\n\x1a\n"):
                    raise ValueError("Profile talisman is not a PNG")
                stage = "prayer"
                prayer_file = _profile_file(root, profile["prayer_bundle_file"])
                prayer = prayer_bundle.load_bundle(prayer_file)
                if prayer["bundle_sha256"] != profile["prayer_bundle_sha256"] or prayer["payload_sha256"] != profile["prayer_payload_sha256"]:
                    raise ValueError("Prayer integrity does not match the configured profile")
                if any(x in prayer["text"].lower() for x in ("we claim", "please serve as the landlord")):
                    raise ValueError("Profile contains an obsolete channel declaration")
                if not prayer["text"].rstrip().endswith("Under your Law, I speak with you."):
                    raise ValueError("Profile closing declaration is incomplete")
                self.prayer_sha256 = prayer["payload_sha256"]
                # Keep only the hash; prayer text never enters model or public status.
                stage = "wordcards"
                word_file = _profile_file(root, profile["wordcard_pool"]["file"])
                if lite.sha256_path(word_file) != profile["wordcard_pool"]["sha256"]:
                    raise ValueError("Word-card checksum does not match the configured profile")
                self.wordcards = lite.load_wordcards(word_file)
                stage = "yijing"
                self.yijing_dir = _profile_file(root, profile["yijing_dir"], directory=True)
                self.resources = {"wordcards": len(self.wordcards), "tarot_cards": 92,
                    "yijing": lite.validate_yijing_data(self.yijing_dir), "random_draws": 0}
                if self.state_dir:
                    self._gate = channel_gate.ChannelGate(self.state_dir, profile["profile_id"])
            else:
                stage = "yijing"
                self.yijing_dir = RESOURCE_ROOT / "method" / "data" / "yijing"
                self.resources["yijing"] = lite.validate_yijing_data(self.yijing_dir)
            self.corpus = lite.load_yijing_corpus(self.yijing_dir)
            if self._wordcards_override is not None:
                self.set_wordcards(self._wordcards_override)
            self.ready = True
        except Exception:
            # Absolute private paths and prayer snippets must not escape errors.
            self.failed_check = stage
            component = {"profile": "通道身份配置", "talisman": "符印文件", "prayer": "祷文资料",
                         "wordcards": "专属字卡资料", "yijing": "易经资料"}[stage]
            self.error = component + "校验未通过，请重新选择完整资料或恢复原文件。"
            self.wordcards, self.corpus, self._talisman = [], {}, None

    def status(self):
        protected = self.profile_dir is not None
        held = self.ready and (not self._gate or self._gate.is_held)
        channel = {
            "state": ("HELD" if held else "SEALED") if protected else "UNPROTECTED",
            "protected": protected, "ready": self.ready, "profile_id": self.profile.get("profile_id"),
            "display_name": self.profile.get("display_name"), "display_title": self.profile.get("display_title"),
            "prayer_sha256": self.prayer_sha256, "error": self.error, "failed_check": self.failed_check,
        }
        entries = []
        for tool in TOOLS:
            available = held and (tool != "wordcards" or bool(self.wordcards))
            reason = None if available else (self.error or ("通道已封存" if protected and not held else "请配置专属字卡资料"))
            entries.append({"id": tool, "label": LABELS[tool], "available": available, "reason": reason})
        return {"tools": entries, "channel": channel, "resources": deepcopy(self.resources)}

    def set_channel(self, state):
        if state not in ("HELD", "SEALED") or not self.profile_dir or not self.state_dir:
            raise SpiritToolError("CHANNEL_UNAVAILABLE", "当前没有可管理的本地保护通道。")
        if state == "HELD":
            self._load()
            if not self.ready:
                raise SpiritToolError("CHANNEL_INVALID", self.error)
            self._gate.hold()
        else:
            if self._gate is None:
                raise SpiritToolError("CHANNEL_INVALID", self.error or "通道资料不完整。")
            self._gate.seal()
        return self.status()

    def talisman(self):
        if not self.ready or self._talisman is None:
            raise SpiritToolError("TALISMAN_UNAVAILABLE", "当前符印未通过资料校验。", 404)
        return self._talisman, "image/png"

    def draw(self, tool, latest=None, *, preset=None):
        if preset is not None:
            from .spirit_spreads import validate_snapshot, SpreadError
            try:
                preset = validate_snapshot(preset)
            except SpreadError as exc:
                raise SpiritToolError(exc.code, exc.detail, exc.status) from exc
            if tool != "tarot":
                raise SpiritToolError("SPREAD_INVALID", "牌阵选择仅用于塔罗主牌。")
        if tool not in TOOLS:
            raise SpiritToolError("TOOL_UNKNOWN", "没有这个符号工具。")
        available = next(x for x in self.status()["tools"] if x["id"] == tool)
        if not available["available"]:
            raise SpiritToolError("TOOL_UNAVAILABLE", available["reason"], 409)
        latest = latest or {}
        parent_id = None
        if tool == "supplement":
            tarot = latest.get("tarot") or {}
            if not tarot or not (tarot.get("raw") or {}).get("miracle_positions"):
                return {"tool": tool, "raw": {}, "formatted": "当前没有需要奇迹补牌的塔罗结果；未消耗随机数。", "status": "skipped"}
            parent_id = tarot.get("draw_id")
            if not isinstance(parent_id, str) or not parent_id:
                raise SpiritToolError("TAROT_ID_MISSING", "请先核对这组塔罗的原始记录。")
            raw, formatted = lite.draw_supplements(tarot["raw"], self.rng)
        elif tool == "tarot":
            if preset is None or preset["id"] == "lite_six":
                raw, formatted = lite.draw_tarot(self.rng)
            else:
                from .spirit_spreads import draw_custom_tarot
                raw, formatted = draw_custom_tarot(preset, rng=self.rng,
                    standard=lite.get_standard_deck(), deck=lite.get_full_deck())
        elif tool == "astro":
            raw, formatted = lite.draw_astro(self.rng)
        elif tool == "wordcards":
            raw, formatted = lite.draw_wordcards(self.wordcards, self.rng)
        elif tool == "yijing":
            raw, formatted = lite.draw_yijing(self.yijing_dir, self.rng, corpus=self.corpus)
        elif tool == "jiaobei":
            a, b = self.rng.choice(["Yin", "Yang"]), self.rng.choice(["Yin", "Yang"])
            result, cn = ("HOLY_CUP", "圣杯（确认）") if a != b else (("LAUGHING_CUP", "笑杯（有保留）") if a == "Yang" else ("YIN_CUP", "阴杯（否定）"))
            raw = {"cup1": a, "cup2": b, "result": result, "result_cn": cn}
            formatted = f"=== 筊杯 ===\n{a}/{b} -- {cn}"
        else:
            cards = self.rng.sample(LENORMAND, 3)
            raw = {"cards": cards}
            formatted = "=== LENORMAND ===\n" + "\n".join(f"{i}. {card}" for i, card in enumerate(cards, 1))
        item = {"tool": tool, "raw": raw, "formatted": formatted, "status": "completed"}
        if parent_id:
            item["parent_tarot_id"] = parent_id
        return item

    def packet(self, latest, metadata=None):
        metadata = metadata or {}
        accepted = {k: deepcopy(v) for k, v in latest.items() if k in TOOLS and isinstance(v, dict) and v.get("status", "completed") == "completed"}
        tarot = accepted.get("tarot") or {}
        supplement = accepted.get("supplement")
        if supplement and (not tarot.get("draw_id") or supplement.get("parent_tarot_id") != tarot.get("draw_id")):
            accepted.pop("supplement", None)
        missing = [key for key in CORE if key not in accepted]
        if (tarot.get("raw") or {}).get("miracle_positions") and "supplement" not in accepted:
            missing.append("supplement")
        selected = [accepted[k] for k in TOOLS if k in accepted]
        if missing:
            formatted = ('已有材料：' + '、'.join(LABELS[item['tool']] for item in selected)
                         + '\n未提供：' + '、'.join(LABELS[k] for k in missing) + '\n没有自动补抽。\n\n'
                         + '\n\n'.join(item.get('formatted') or json.dumps(item['raw'], ensure_ascii=False) for item in selected))
        else:
            values = {"timestamp": str(metadata.get("timestamp", "")), "session_id": str(metadata.get("session_id", "")),
                      "identity_code": self.profile.get("identity_code", "local-symbols"), "prayer_sha256": self.prayer_sha256 or "未启用"}
            formatted = lite.format_lite_packet(values, {k: v for k, v in accepted.items() if k in TOOLS[:5]})
            if metadata.get("question"):
                formatted = "问题：" + str(metadata["question"]) + "\n\n" + formatted
            extras = [item.get('formatted') or json.dumps(item['raw'], ensure_ascii=False)
                      for item in selected if item['tool'] in ('jiaobei', 'lenormand')]
            if extras:
                formatted += '\n\n' + '\n\n'.join(extras)
        return {"complete": not missing, "missing": missing, "items": selected,
                'present': [item['tool'] for item in selected],
                "raw": {x["tool"]: x["raw"] for x in selected}, "formatted": formatted}
