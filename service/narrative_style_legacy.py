"""Presentation-only narrative profiles; no game-state or dice operations.

The existing prompt files remain the default profile byte for byte. Sultan uses
their common contract plus the approved style text, not a second game authority.
"""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re

STYLES = ("default", "sultan", "modular")
VERSION = "narrative-style/1"
PRESENTATION_SCHEMA = "actor-presentation/1"
MODULE_ROOT = Path(__file__).parent / "prompts" / "style-module"


def validate_setting(value):
    if not isinstance(value, str) or value not in STYLES:
        raise ValueError("narrative_style 只收 default / sultan / modular")
    return value


def selected(packet):
    return validate_setting((packet.get("rules") or {}).get("narrative_style", "default"))


def freeze(packet, value):
    """Change only the style selector. Missing is the legacy default encoding."""
    name = validate_setting(value)
    if name == "default":
        (packet.get("rules") or {}).pop("narrative_style", None)
    else:
        packet.setdefault("rules", {})["narrative_style"] = name
    return name


def prompt_packet(packet):
    """Keep machine routing and legacy quotas out of assembled actor prompts.

    Keep the recorded input intact for regeneration/fact comparison; only the
    wire presentation of the style block drops the default sentence quotas.
    """
    mode = selected(packet)
    guidance = packet.get("director_guidance")
    has_presentation = isinstance(guidance, dict) and "presentation" in guidance
    if mode == "default" and not has_presentation:
        return packet
    result = dict(packet)
    if mode != "default":
        result["style"] = deepcopy(packet.get("style") or {})
        result["style"].pop("beat_sentences", None)
    if has_presentation:
        # Keep the recorded packet intact for regeneration. The actor receives
        # the assembled prose instructions, never the machine routing object.
        result["director_guidance"] = deepcopy(guidance)
        result["director_guidance"].pop("presentation", None)
    return result


class StyleModule:
    """Read only manifest-listed sources; selectors are IDs, never paths.

    The manifest version and readable source IDs travel with the actual request.
    No configuration or file fingerprint is required to enable this mode.
    """

    def __init__(self, root=None):
        self.root = Path(root or MODULE_ROOT).resolve()
        self.manifest = json.loads((self.root / "routing_manifest.json").read_text(encoding="utf-8"))
        if self.manifest.get("schema") != "style-module-manifest/1" or self.manifest.get("mode") != "modular":
            raise ValueError("文风清单版本或模式不受支持")
        rows = self.manifest["scene_blocks"]
        self.blocks = {row["id"]: row for row in rows}
        if len(self.blocks) != len(rows):
            raise ValueError("文风清单含重复积木 ID")
        files = [self.manifest["base_file"], self.manifest["director_prompt_file"]]
        files.extend(row["file"] for row in rows)
        files.extend(row["file"] for row in self.manifest["model_adapters"])
        self.files = frozenset(files)
        for file in self.files:
            self._path(file)

    def _path(self, file):
        if (not isinstance(file, str) or not file or "\\" in file
                or ":" in file or Path(file).is_absolute()
                or any(part in ("", ".", "..") for part in file.split("/"))):
            raise ValueError("文风来源必须位于清单目录内")
        path = (self.root / file).resolve()
        if not path.is_relative_to(self.root):
            raise ValueError("文风来源超出清单目录")
        return path

    def read(self, file):
        if file not in self.files:
            raise ValueError("文风来源不在清单白名单内")
        return self._path(file).read_text(encoding="utf-8").strip()

    def validate(self, value):
        if value is None:
            return None
        keys = {"schema", "blocks", "scale", "length", "narrative_stop"}
        if not isinstance(value, dict) or set(value) != keys:
            raise ValueError("presentation 字段必须符合 actor-presentation/1")
        if value["schema"] != PRESENTATION_SCHEMA:
            raise ValueError("presentation.schema 必须是 actor-presentation/1")
        blocks = value["blocks"]
        limit = min(2, self.manifest["selection"]["max_blocks"])
        if not isinstance(blocks, list) or len(blocks) > limit:
            raise ValueError("presentation.blocks 只收零至两块")
        seen = set()
        for block in blocks:
            if not isinstance(block, str) or block not in self.blocks:
                raise ValueError("presentation.blocks 含未知积木 ID")
            if block in seen:
                raise ValueError("presentation.blocks 含重复积木 ID")
            seen.add(block)
        for group in self.manifest["selection"]["exclusive_groups"].values():
            if len(seen.intersection(group)) > 1:
                raise ValueError("presentation.blocks 含互斥积木")
        for key, table in (("scale", "scales"), ("length", "length_bands")):
            if not isinstance(value[key], str) or value[key] not in self.manifest[table]:
                raise ValueError(f"presentation.{key} 不在清单内")
        stop = value["narrative_stop"]
        if not isinstance(stop, str) or not stop.strip() or len(stop) > 2000:
            raise ValueError("presentation.narrative_stop 需要非空有界停点")
        return {**deepcopy(value), "narrative_stop": stop.strip()}

    def adapters(self, purpose, model):
        # Match the model actually sent for this purpose. Connection type,
        # display labels and reasoning effort are deliberately not inputs.
        pattern = self.manifest["model_matching"]["model_name_regex"]
        family = "gpt" if isinstance(model, str) and re.match(pattern, model, re.IGNORECASE) else None
        rows = [row for row in self.manifest["model_adapters"]
                if purpose in row["purposes"] and family == row["model_family"]]
        reason = ("model_name_regex" if rows else "purpose_has_no_writing_adapter"
                  if purpose not in ("beat", "director", "director_light") else
                  "model_unknown" if not model else "model_name_unmatched")
        return rows, {"purpose": purpose, "model": model or None, "family": family,
                      "pattern": pattern, "reason": reason}

    def _audit(self, purpose, model, presentation=None, guidance=None):
        adapters, match = self.adapters(purpose, model)
        guidance = guidance if isinstance(guidance, dict) else {}
        return {"mode": "modular", "manifest_version": self.manifest["version"],
                "presentation": deepcopy(presentation), "sources": [],
                "model_match": match, "adapter_ids": [row["id"] for row in adapters],
                "guidance_id": guidance.get("guidance_id"),
                "guidance_revision": guidance.get("guidance_revision")}

    def actor(self, guidance, model):
        guidance = guidance if isinstance(guidance, dict) else {}
        presentation = self.validate(guidance.get("presentation"))
        audit = self._audit("beat", model, presentation, guidance)
        files = [("actor_base", self.manifest["base_file"])]
        adapters, _ = self.adapters("beat", model)
        files.extend((row["id"], row["file"]) for row in adapters)
        if presentation is not None:
            files.extend((block, self.blocks[block]["file"]) for block in presentation["blocks"])
        parts = [self.read(file) for _, file in files]
        audit["sources"] = [{"id": id_, "file": file} for id_, file in files]
        if presentation is not None:
            band = self.manifest["length_bands"][presentation["length"]]
            hanzi, paragraphs = band["hanzi_approx"], band["paragraphs_approx"]
            parts.append("## 本轮表达\n"
                         + "覆盖范围：" + self.manifest["scales"][presentation["scale"]] + "。\n"
                         + f"篇幅软目标：约 {hanzi[0]}—{hanzi[1]} 汉字、{paragraphs[0]}—{paragraphs[1]} 段；"
                         "这是展开密度的参考，材料较少时完成焦点即可收短，不为达到下限补事件或凑字。\n"
                         + "叙事停点：" + presentation["narrative_stop"] + "\n"
                         "到达此处或底层正式停点即可结束；这份表达安排不增加事实、人物决定或引擎结算权限。")
        return parts, audit

    def director(self, purpose, model, *, routing=True):
        audit = self._audit(purpose, model)
        if purpose not in ("director", "director_light"):
            return [], audit
        files = [("director_routing", self.manifest["director_prompt_file"])] if routing else []
        adapters, _ = self.adapters(purpose, model)
        files.extend((row["id"], row["file"]) for row in adapters)
        parts = [self.read(file) for _, file in files]
        audit["sources"] = [{"id": id_, "file": file} for id_, file in files]
        if routing:
            parts.append("本次 director/2 的 guidance 在原字段之外支持可选 presentation，"
                         "其 schema 为 actor-presentation/1；仅在 replace 的完整指导中填写，可省略或置空。"
                         "keep / withdraw 仍使用 guidance=null，沿用时不另交选择对象。")
        elif parts:
            parts.append("本次使用旧 director/1 合同，只填写其原有字段；presentation 选择仅用于 director/2。")
        return parts, audit


def validate_presentation(value):
    return StyleModule().validate(value) if value is not None else None


def director_parts(mode, purpose, model, *, routing=True):
    if validate_setting(mode) != "modular":
        return [], None
    return StyleModule().director(purpose, model, routing=routing)


def latest_expression(view):
    """Describe the last actual actor request, without rendering or model work."""
    for event in reversed(view):
        if event.get("type") != "model.call_recorded":
            continue
        record = event.get("payload") or {}
        if record.get("purpose") != "beat":
            continue
        blocks = record.get("prompt_blocks") or {}
        packet = record.get("input_packet") or {}
        if not blocks and not packet:
            continue
        expression = blocks.get("expression")
        return {"recorded": True, "call_id": record.get("call_id") or event.get("call_id"),
                "event_id": event.get("event_id"), "beat_id": event.get("beat_id"),
                "status": record.get("status"), "model": record.get("model"),
                "mode": blocks.get("narrative_style") or (packet.get("rules") or {}).get("narrative_style", "default"),
                "assembly": deepcopy(expression) if isinstance(expression, dict) else None}
    return {"recorded": False}


def _replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("叙述提示词结构已变化，文风适配需要核对")
    return text.replace(old, new, 1)


def common_base(base):
    """Select the shared rules from the mixed legacy base without editing it.

    Heading and exact-clause checks deliberately fail rather than silently
    dropping contracts if another change reorganizes the base in the future.
    """
    if base.count("\n## 文风\n") != 1:
        raise ValueError("底层提示词缺少唯一文风分节")
    core, default_style = base.split("\n## 文风\n", 1)
    before, sep, rest = core.partition("\n## 长短\n")
    if not sep or rest.count("\n## 输出结构\n") != 1:
        raise ValueError("底层提示词缺少长短/输出结构分节")
    core = before.rstrip() + "\n\n## 输出结构\n" + rest.split("\n## 输出结构\n", 1)[1]
    core = _replace_once(core,
        '这份底层提示词占主导；它后面接一小块"本拍场合"、一个句数带和一句氛围提示，三者只做补充。',
        "这份底层提示词的职责、事实来源、停点与输出契约占主导；文风、场合和长短偏好只改变表达。")
    core = _replace_once(core,
        "正文，简体中文，句数不超过本拍句数带。每句台词（英文加中文）自成一段，叙述另起段，段与段之间空一行（两个换行）；",
        "正文使用简体中文。同一人物同一话头的连续发言可合成一段，先完整英文后对应中文；叙述另起段，段与段之间空一行（两个换行）；")
    # These mixed style-section bullets are actual constraints, not the default
    # pacing. Keep them verbatim, including party-card voices and bilingual text.
    prefixes = ("- 人物关系是活人之间的事", "- 检定失败只取消", "- 人物说话各有口气",
                "- 所有人物台词先英后中", "- 他的负面照写")
    lines = default_style.splitlines()
    shared = []
    for prefix in prefixes:
        matches = [line for line in lines if line.startswith(prefix)]
        if len(matches) != 1:
            raise ValueError("底层人物/事实约束已变化，文风适配需要核对")
        shared.append(matches[0])
    mechanical = "数字照引擎，血量、伤害、敌人数量以输入包为准，战斗里他的茭杯结果（`jiaobei.cast`）是已经发生的事，你写它的场面。"
    if default_style.count(mechanical) != 1:
        raise ValueError("底层骰子事实约束已变化，文风适配需要核对")
    return core.rstrip() + "\n\n## 共用人物与事实约束\n\n- " + mechanical + "\n" + "\n".join(shared)


def occasion_text(name, original):
    """Retain the existing occasion's protocol, excluding default prose pacing."""
    if name == "dialogue":
        return "\n".join(line for line in original.splitlines()
                         if not line.startswith(("对话拍：", "环境只用")))
    if name == "exploration":
        return "\n".join(line for line in original.splitlines()
                         if not line.startswith(("探索拍：", "他不是每拍都开口")))
    if name == "combat":
        return _replace_once(original, "短句，动作一个接一个；", "")
    raise ValueError("未知叙述场合")


def modular_occasion_text(name, original):
    text = occasion_text(name, original)
    if name == "exploration":
        text = "\n".join(line for line in text.splitlines() if not line.startswith("眼下没有赌注时"))
    return text


def length_hint(length):
    return ("本拍偏短：简洁交代当前已发生的事情，保留必要的连贯对白；不按固定句数切碎。"
            if length == "short" else
            "本拍偏长：按当前事件与完整话头组织篇幅；不设两段或十二句的文风上限，仍在底层规定的决定点停住。")


def runtime_supplement(text, packet):
    if selected(packet) == "default":
        return text
    return _replace_once(text, "用短句组织这一轮的动作与人物反应", "叙述这一轮已结算的动作与人物反应")
