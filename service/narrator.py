"""叙述服务（契约 3）：组包 → 调模型 → 校验 → 入账 → 停住等输入，全程录制。

数据流（拍模式）：
  /input 落完 player.action → Host 调 `NarratorService.on_player_action`
    → [confirms 带提议检定] roll → 引擎 /dnd/check（origin=narrator_proposal）；pass → check.waived
    → 组输入包（契约 3 §2.1：state_slice + hooks、register、最近 N 拍、生效约束、pending 引擎结果、input、style、rules）
    → 渲染提示词（prompts/base.md + 场合块 + 句数带 + 氛围提示；prompt_rendered_sha256）
    → 模型调用层（model_layer）在工作线程里跑；call.status / call.delta 帧经事件流推出
    → 解析 + 校验器（契约 3 §4.3 全部确定性规则；丢弃项记进 model.call_recorded.validation）
    → 一次 _commit：model.call_recorded（每次尝试一条）→ narration.rendered → npc.line / env.changed /
      check.proposed / check.proposal_voided / time.skip_proposed / encounter.proposed / encounter.proposal_voided → await.input
    → [遭遇提议通过] 落账前对实时引擎状态再核一次；通过则本拍停在 awaiting=encounter，等 Ada 用确认提议的输入回答
      （/input kind=confirm, confirms={proposal_id, choice: begin|hold}）：begin → 宿主 combat/begin → await.input(ada)；
      hold → encounter.proposal_voided(held_by_ada) → await.input(ada)；两者都不调模型。等待期间来了普通输入 → 先记 held_by_ada 再走那一拍。
    → 坏到不能用：model.call_recorded(invalid_output / failed) + beat.failed；取消：只写 model.call_recorded(cancelled)

register 派生按契约 2 §3.19：引擎战斗 > 有效 register.pinned > 上一拍 next_register > 沿用；开局 exploration/long（缺省长拍，决策 §5.3）。
遭遇提议（决策 §5.4，2026-10-21 改）：校验器第 5 步核对 `encounter_proposal`；通过的停住等 Ada 确认，她点开战才由宿主 `combat/begin`（causation 指向 encounter.proposed）。
取消：POST /call/<id>/cancel；重新生成：POST /regenerate（作废 narration.rendered 及同调用连带，同一份输入包、attempt_group+1）。
"""
import copy
import hashlib
import json
import os
import re
import threading
import time
import traceback

from dnd5e import CUPS

from . import config, engine_ops, events as ev, ledger_primitives as ledger, narrative_style, action_story, party_contract
from .describe import describe
from .director_v2_contract import V2ContractError, validate_actor_request
from .scene_opening import REQUEST as OPENING_REQUEST
from .model_layer import (ModelRequest, ModelResult, CancelToken, adapter_from_config, prepare_request,
                          can_retry, delivery_of, delivery_info)

HERE = os.path.dirname(os.path.abspath(__file__))
PROMPTS_DIR = os.path.join(HERE, "prompts")

STOP_REASONS = ("check_or_engine", "consequential_branch", "his_big_decision", "new_info", "scene_end_or_move", "none")
AWAITING = ("ada", "ada_for_leon_slot", "roll", "encounter")
MODEL_OCCASIONS = ("dialogue", "exploration")
LENGTHS = ("short", "long")
SOURCE_KINDS = ("module_hook", "recent_event", "active_material", "wild")
ROLES = ("advance", "cost", "his")
SKIP_KINDS = ("until", "travel")
NARRATOR_CASCADE_TYPES = ("npc.line", "env.changed", "check.proposed", "time.skip_proposed", "encounter.proposed")
ENCOUNTER_CHOICES = ("begin", "hold")
CHECK_CHOICES = ("roll", "pass")
ENGINE_RESULT_TYPES = ("check.resolved", "check.required", "jiaobei.cast", "check.waived", "engine.combat",
                       "engine.interrupt_hit", "engine.rest", "engine.purchase", "engine.item", "scene.entered",
                       "scene.left", "time.skipped", "plot.node_fired", "quest.line_installed", "world.runtime",
                       "engine.journey", "engine.play")
_SENTENCE_END = re.compile(r"[。！？!?\n]")
# 已结算结果触发的正文：失败、取消、重试语义相同
SETTLED_TRIGGERS = ("action.narration_requested",)


class InvalidOutput(Exception):
    """模型输出坏到不能用（契约 3 §7.3 invalid_output）。"""


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ── 回放（replay.py）与服务共用的三个小接口：同一份哈希算法、同一句修复提示、同一个"引擎检定待掷"判断 ──
REPAIR_HINT = "上一次回复没有通过结构校验：{exc}。请重新给出完整的 JSON 对象，字段齐全。"


def rendered_sha256(system_text, user_text):
    """`model.call_recorded.prompt_rendered_sha256`：系统提示词与用户消息一起算。"""
    return sha256_text(system_text + "\n\x00\n" + user_text)


def engine_check_pending(packet):
    """输入包里是否有引擎声明的待掷检定（校验器据此决定提议全作废时 stop.reason 是否改成 none）。"""
    return any(e.get("type") == "check.required" for e in packet.get("pending_engine_results") or [])


# ══ 提示词 ══
# 输入包键的渲染次序（决策 §10 从稳到变）：整局不变的在前，每拍必变的在后，供应商侧提示词缓存按前缀命中。
# 输入包字典本身不动（录制里的 input_packet 照旧），只有用户消息里 JSON 的键序变；`state_slice.hooks` 随幕变，
# 单列成一个键放在前段，其余 `state_slice` 字段留在后段。没列进来的键（`brief` / `direction`）排在 `register` 之后、`state_slice` 之前。
# 棒 BS：`standing`（在场要点，按场变）排在 `retrieved` 之前，属于中段。
RENDER_HEAD = ("narrator_contract", "game_id", "branch_id", "mode", "style", "rules")
RENDER_MID = ("knowledge_contract", "memory_by_character", "standing", "retrieved", "recent_beats",
              "active_constraints", "pending_engine_results", "register")
RENDER_TAIL = ("input", "at_seq", "call_id", "idempotency_key")
DIRECTION_GUIDANCE = (
    "## 当前导演指导\n"
    "输入包的direction是本拍至多一份的场面安排，不是正文、世界事实或玩家决定。"
    "落实focus/scene_arrangement/techniques，不把后台措辞复述进prose，不暴露direction_id或修订号。"
    "未来安排仍须通过本拍实际行动与既有规则发生；不得据此改写骰子、HP、距离、物品、任务状态或记忆。"
    "direction为null时没有附加导演安排，其余材料与既有演绎规则不变。"
)
DIRECTOR_V2_GUIDANCE = (
    "## 当前导演指导（director/2）\n"
    "director_guidance 是当前唯一有效的一份导演安排，不是正文、世界事实或玩家决定。按focus、scene_arrangement与"
    "techniques落实，把台词、动作细节、措辞、节奏与段落留在你的表达里；没有技法要求时不必硬填。"
    "followup_conditions是需要你观察并在出现时向上游报告的后续条件，不是本拍必须完成的任务。"
    "未来安排仍通过实际行动与既有规则发生；不要改写骰子、HP、距离、物品、任务状态、记忆或玩家决定。"
    "director_guidance为null时没有附加导演安排。"
)
DIRECTOR_REPLY_GUIDANCE = (
    "## 导演对请求的答复\n"
    "director_reply 是导演对你上次请求的答复与判断依据，answered_questions 是已答复的旧问题。"
    "沿答复继续本拍或下一拍；没有新材料、不同问题或具体缺口时复用已有答复，不要重复请求同一个问题。"
    "答复按当前事实和玩家实际输入落实，不把未来安排写成已经发生。"
)
SIDEQUEST_TRUTH_GUIDANCE = (
    "## 已安装支线与单盲底牌边界\n"
    "输入包的 active_sidequests 是当前玩家已确认进入的支线完整底牌（仅向演员透明以防吃书）：\n"
    "1. npc_knowledge 中的人物按各自 knows / hides / surface_posture 反应，不得毫无依据地主动招供 hides。\n"
    "2. evidence_triggers 中的关键物证只在玩家实际行动满足 reach_condition 时露出，不直接把真相端到玩家脸上。\n"
    "3. real_causality 锁定幕后既成因果以保前后一致；conditional_outcomes 只作条件参考，不得替玩家预选立场或强制结局。\n"
    "4. 输出字段 `sidequest_signal` 与 `sidequest_trigger` 仍按原合同保持 null。"
)
KNOWLEDGE_GUIDANCE = (
    "## 人物知情材料\n"
    "knowledge_contract=memory-knowledge/1时，按memory_by_character中各人物自己的材料写其反应。"
    "顶层standing/retrieved/recent_beats是共同获知的交集，各人物块保留各自来源和条件。"
    "known为确知，reported按转述及其归属表达，suspected按怀疑表达，unknown保持未知。"
    "知情材料只分配人物可使用的信息；演出权限、重大决定停点与引擎结算继续服从原契约。"
)
JIAOBEI_TRANSLATION = {
    "圣杯": "场外判定：利落命中/全效（禁写木杯）",
    "笑杯": "场外判定：擦中/半效（禁写木杯）",
    "阴杯": "场外判定：落空/受阻（禁写木杯）",
}
FINAL_HANDOFF_ANCHOR = (
    "\n\n【本拍最终交接锚】\n"
    "1. 场外防火墙：严禁在 prose 或台词写茭杯、圣杯、笑杯、阴杯、骰点、AC/HP 数字、<DND_SYS> 或僵尸A/B等尾标。"
    "把结果静默转译成戏内招式、伤势、方位与外观。\n"
    "2. 时序完整：pending_engine_results 中已结算的事实按先后写齐敌我每次命中、落空、已生效伤害与倒地；"
    "战斗拍按每条 combat_step 一招一段（1–2 句短句，\\n\\n 空行隔开），不把多步动作揉成大段，末尾单起短段交还出手。"
    "直接写出结算结果，保留尚待掷的检定停点。\n"
    "3. 玩家边界：只顺接 input 已指明的方向，严禁替玩家触碰未提机关或容器、补前置动作或代做决定。{stop}\n"
    "4. 免算偏移：严禁调用脚本或工具计算字符偏移。npc_lines.text 原样摘自正文，prose_span 可省略或填 null。\n"
    "5. 纯 JSON 回复：只输出一个合法 JSON 对象，不加代码块围栏或场外解释。"
)


_STEP_COMBAT_KINDS = frozenset((
    "attack", "cast", "effect_applied", "ability", "action_applied",
    "move", "death_save", "damage", "condition",
))
_STEP_EVENT_TYPES = frozenset(("check.resolved", "engine.attack", "engine.move", "engine.check"))


def _next_result_has_cast(cast, following):
    payload = following.get("payload") or {}
    cup = cast.get("cup")
    if not cup or not cast.get("actor") or cast["actor"] != payload.get("actor"):
        return False
    if cast.get("context") == "attack":
        return (following.get("type") == "engine.combat" and payload.get("kind") == "attack"
                and (payload.get("data") or {}).get("jiaobei") == cup)
    return (cast.get("context") == "check" and following.get("type") == "check.resolved"
            and cast.get("ref") is not None and cast["ref"] == payload.get("check_id")
            and payload.get("jiaobei") == cup)


def _clean_actor_results(wire_packet):
    """Project settled results on the wire copy while keeping the recorded input intact."""
    pending = wire_packet.get("pending_engine_results")
    if not pending:
        return
    results = []
    for index, row in enumerate(pending):
        payload = row.get("payload") or {}
        block = payload.get("block_text")
        if isinstance(block, str):
            payload["block_text"] = block.replace("<DND_SYS>", "").replace("</DND_SYS>", "").strip()
        nested = payload.get("data")
        if isinstance(nested, dict) and isinstance(nested.get("block_text"), str):
            nested["block_text"] = nested["block_text"].replace("<DND_SYS>", "").replace("</DND_SYS>", "").strip()
        cup = None
        if row.get("type") == "jiaobei.cast":
            if index + 1 < len(pending) and _next_result_has_cast(payload, pending[index + 1]):
                continue
            cup = payload.get("cup") or payload.get("code") or (payload.get("result") or {}).get("code")
        elif row.get("type") == "check.resolved":
            cup = payload.get("jiaobei")
        elif row.get("type") == "engine.combat":
            cup = (payload.get("data") or {}).get("jiaobei")
        if isinstance(cup, str):
            note = JIAOBEI_TRANSLATION.get(CUPS.get(cup, cup))
            if note is not None:
                payload["translation_note"] = note
        results.append(row)
    non_turn_noise = [
        row for row in results
        if not (row.get("type") == "engine.combat"
                and (row.get("payload") or {}).get("kind") == "turn_segment"
                and not ((row.get("payload") or {}).get("data") or {}).get("boundary")
                and (((row.get("payload") or {}).get("data") or {}).get("note") in (None, "", "结束回合")))
    ]
    if non_turn_noise:
        results = non_turn_noise
    combat_step = 0
    prev_effect_actor = None
    for row in results:
        payload = row.get("payload") or {}
        kind = payload.get("kind") if row.get("type") == "engine.combat" else None
        actor = payload.get("actor") or (payload.get("data") or {}).get("actor")
        if row.get("type") in _STEP_EVENT_TYPES or kind in _STEP_COMBAT_KINDS:
            combat_step += 1
            row["combat_step"] = combat_step
            prev_effect_actor = actor if kind in ("effect_applied", "action_applied") else None
        elif kind == "item_spent" and not (prev_effect_actor and prev_effect_actor == actor):
            combat_step += 1
            row["combat_step"] = combat_step
            prev_effect_actor = None
        else:
            prev_effect_actor = None
    wire_packet["pending_engine_results"] = results


def ordered_packet(packet):
    """输入包 → 按从稳到变排好键序的新字典（只改次序，不改内容）。"""
    out = {}
    for k in RENDER_HEAD:
        if k in packet:
            out[k] = packet[k]
    ss = packet.get("state_slice")
    if isinstance(ss, dict) and "hooks" in ss:
        out["state_slice.hooks"] = ss["hooks"]
    for k in RENDER_MID:
        if k in packet:
            out[k] = packet[k]
    listed = set(RENDER_HEAD) | set(RENDER_MID) | set(RENDER_TAIL) | {"state_slice"}
    for k in packet:
        if k not in listed:
            out[k] = packet[k]
    if isinstance(ss, dict):
        out["state_slice"] = {k: v for k, v in ss.items() if k != "hooks"}
    elif "state_slice" in packet:
        out["state_slice"] = ss
    for k in RENDER_TAIL:
        if k in packet:
            out[k] = packet[k]
    return out


class PromptBundle:
    """底层一份 + 队伍人物卡 + 三块场合块（决策 §3.1、§7、§10；契约 3 §4.4）。渲染结果与各块哈希一起进录制。

    system 段次序：底层提示词 → 人物资料（`party/<name>.md`）→ 场合块 → 长度 → 氛围提示；场合块之前的内容整局不变。
    `render` 顺带给出稳定前缀的切分点（`blocks["stable_prefix_chars"]`：场合块之前的字符数），HTTP 密钥适配器据此设缓存断点（决策 §10）；
    渲染文本本身不受切分点影响（`prompt_rendered_sha256` 与棒 BR 之前一致）。"""

    def __init__(self, prompts_dir=None, party_dir=None):
        self.dir = prompts_dir or PROMPTS_DIR
        self.base = self._read("base.md")
        self.firewall_file = narrative_style.actor_firewall_path(self.dir)
        self.actor_firewall = self.firewall_file.read_text(encoding="utf-8").strip()
        self.occasions = {name: self._read(f"occasion_{name}.md") for name in ("exploration", "dialogue", "combat")}
        self.over_limit = {name: n for name, text in self.occasions.items()
                           if (n := len([l for l in text.splitlines() if l.strip()])) > config.OCCASION_BLOCK_MAX_LINES}
        self.party_dir = None
        self.party_cards = {}
        self.load_party(party_dir or config.PARTY_DIR)

    def _read(self, name):
        with open(os.path.join(self.dir, name), encoding="utf-8") as f:
            return f.read().strip()

    # ── 队伍人物卡 ──
    @staticmethod
    def _card_body(text):
        """`party/<name>.md`：文件头（来源 / 用途两行说明）在第一条 `---` 之前，正文是它之后的整段，原样取。"""
        lines = text.splitlines()
        for i, line in enumerate(lines):
            if line.strip() == "---":
                return "\n".join(lines[i + 1:]).strip()
        return text.strip()

    def load_party(self, party_dir):
        """读目录下每个 `<name>.md`，键是小写文件名；目录换了（`POST /host/config` 的 `party_dir`）就重读。"""
        if party_dir == self.party_dir:
            return
        cards = {}
        if party_dir and os.path.isdir(party_dir):
            for name in sorted(os.listdir(party_dir)):
                if name.lower().endswith(".md"):
                    path = os.path.join(party_dir, name)
                    with open(path, encoding="utf-8") as f:
                        cards[name[:-3].lower()] = {"file": path, "body": self._card_body(f.read())}
        self.party_dir = party_dir
        self.party_cards = cards

    def party_files(self, packet):
        """这一拍人物资料段用到的卡文件（按队伍顺序）。"""
        out = []
        for p in packet["state_slice"].get("party") or []:
            card = self.party_cards.get(str(p.get("name") or "").lower())
            if not card and isinstance(p.get("persona"), dict) and p["persona"].get("base_source"):
                base_name = os.path.basename(str(p["persona"]["base_source"]))
                if base_name.lower().endswith(".md"):
                    card = self.party_cards.get(base_name[:-3].lower())
            if card:
                out.append(card["file"])
        return out

    def party_profile(self, packet):
        """人物资料：每个队员一段——有卡取 `party/<name>.md` 的正文整段；没卡退回引擎身份字段（名字、职业等级、种族），
        并留一句"尚未提供队伍人物卡"。"""
        from .persona_resolver import resolve_member_persona
        blocks, missing = [], []
        for p in packet["state_slice"].get("party") or []:
            name = p.get("name") or "?"
            persona_obj = p.get("persona")
            card = self.party_cards.get(str(name).lower())
            if persona_obj is not None:
                resolved = resolve_member_persona(self.party_dir, name=str(name), persona_obj=persona_obj)
                if resolved:
                    if isinstance(persona_obj, dict) and persona_obj.get("base_source"):
                        header_note = f"队伍人物卡 {os.path.basename(str(persona_obj['base_source']))}"
                    elif card:
                        header_note = f"队伍人物卡 {os.path.basename(card['file'])}"
                    else:
                        header_note = "角色设定"
                    blocks.append(f"### {name}（{header_note}）\n{resolved}")
                    continue
            if card:
                blocks.append(f"### {name}（队伍人物卡 {os.path.basename(card['file'])}）\n{card['body']}")
                continue
            bits = [name]
            if p.get("role"):
                bits.append(p["role"])
            if p.get("race"):
                bits.append(p["race"] + (f"（{p['race_flavor']}）" if p.get("race_flavor") else ""))
            if p.get("is_player"):
                bits.append("玩家角色，由当前主控本人输入动作")
            elif p.get("attack_mode") == "jiaobei":
                bits.append("同伴；他的检定与出刀由引擎掷茭杯")
            blocks.append("- " + "，".join(bits))
            missing.append(name)
        if not blocks:
            blocks.append("- （引擎状态里没有队伍）")
        if missing:
            blocks.append("- 队伍人物卡：`party/` 里尚未提供队伍人物卡（" + "、".join(missing) + "）；以上只有引擎身份字段。")
        return "\n".join(blocks)

    def render(self, packet, *, model=None):
        saved = narrative_style.historical_render(packet)
        if saved is not None:
            return saved
        style_name = narrative_style.selected(packet)
        reg = packet.get("register") or {}
        occasion = reg.get("occasion") if reg.get("occasion") in self.occasions else "exploration"
        length = reg.get("length") if reg.get("length") in LENGTHS else DEFAULT_REGISTER["length"]
        round_render = (packet.get("rules") or {}).get("runtime_render_only") is True
        round_occasion = (narrative_style.occasion_protocol("combat", runtime_round=True)
                          if round_render and occasion == "combat" else None)
        party_text = self.party_profile(packet)
        base_text, occasion_text = self.base, round_occasion or self.occasions[occasion]
        from .prompt_snapshots import section_metadata, expression_metadata, assembly_sections
        base_meta = section_metadata('演员必须遵守的规则', '演员规则与输出约定',
            origin={'kind': 'prompt_file', 'path': os.path.join(self.dir, 'base.md')},
            included_files=[str(self.firewall_file)])
        party_meta = section_metadata('人物资料', '本拍队伍人物卡与缺卡时的引擎身份字段',
            origin={'kind': 'party_assembly', 'files': self.party_files(packet), 'packet_path': 'state_slice.party'})
        builtin_occasion = {'kind': 'builtin_function', 'symbol': 'narrative_style.occasion_protocol'}
        occasion_meta = section_metadata('本拍场合与长度', '本拍采用的场合规则与长度偏好',
            origin=(builtin_occasion if round_occasion
                    else {'kind': 'prompt_file', 'path': os.path.join(self.dir, f'occasion_{occasion}.md')}))
        expression = None
        if style_name == "unified_scene":
            base_text = narrative_style.protocol_base(self.base, self.actor_firewall)
            occasion_text = round_occasion or narrative_style.occasion_protocol(occasion, self.occasions[occasion])
            if occasion != "combat":
                occasion_meta['origin'] = builtin_occasion
            module_parts, expression = narrative_style.actor_parts(packet, model)
            parts = [base_text, "## 人物资料\n" + party_text, *module_parts,
                     f"## 本拍场合：{occasion}\n" + occasion_text]
            metadata = [base_meta | {'assembly': 'narrative_style.protocol_base'}, party_meta,
                        *expression_metadata(packet, expression, module_parts),
                        occasion_meta | {'assembly': 'narrative_style.occasion_protocol'}]
        elif style_name == "modular":
            base_text = narrative_style.common_base(self.base)
            occasion_text = round_occasion or narrative_style.modular_occasion_text(occasion, self.occasions[occasion])
            module_parts, expression = narrative_style.StyleModule(
                os.path.join(self.dir, "style-module")).actor(packet.get("director_guidance"), model)
            parts = [base_text, "## 人物资料\n" + party_text, *module_parts,
                     f"## 本拍场合：{occasion}\n" + occasion_text]
            metadata = [base_meta | {'assembly': 'narrative_style.common_base'}, party_meta,
                        *expression_metadata(packet, expression, module_parts),
                        occasion_meta | {'assembly': 'narrative_style.modular_occasion_text'}]
        else:
            band = packet["style"]["beat_sentences"].get(length)
            if isinstance(band, list):
                band_text = f"本拍长度：短拍，{band[0]}–{band[1]} 句。"
            else:
                band_text = (f"本拍长度：长拍，至多 {band.get('max_paragraphs')} 段、{band.get('max_sentences')} 句。"
                             if isinstance(band, dict) else "本拍长度：短拍，2–4 句。")
            parts = [self.base,
                     "## 人物资料\n" + party_text,
                     f"## 本拍场合：{occasion}\n" + occasion_text,
                     "## 长度\n" + band_text]
            metadata = [base_meta, party_meta, occasion_meta,
                        section_metadata('本拍长度', '根据本拍 register 与 style 生成的长度约定',
                            origin={'kind': 'input_packet', 'paths': ['register.length', 'style.beat_sentences']})]
        if style_name == "sultan":
            base_text = narrative_style.common_base(self.base)
            occasion_text = round_occasion or narrative_style.occasion_text(occasion, self.occasions[occasion])
            style_text = self._read("styles/sultan.md")
            style_adapter = self._read("styles/sultan_adapter.md")
            parts = [base_text, "## 人物资料\n" + party_text,
                     style_adapter, style_text,
                     f"## 本拍场合：{occasion}\n" + occasion_text,
                     "## 长短偏好\n" + narrative_style.length_hint(length)]
            metadata = [base_meta | {'assembly': 'narrative_style.common_base'}, party_meta,
                section_metadata('文风适配规则', '本次采用的文风适配原文',
                    origin={'kind': 'prompt_file', 'path': os.path.join(self.dir, 'styles/sultan_adapter.md')}),
                section_metadata('文风原文', '本次采用的完整文风材料',
                    origin={'kind': 'prompt_file', 'path': os.path.join(self.dir, 'styles/sultan.md')}),
                occasion_meta | {'assembly': 'narrative_style.occasion_text'},
                section_metadata('长短偏好', '按本拍长度选择的表达偏好',
                    origin={'kind': 'builtin_function', 'symbol': 'narrative_style.length_hint'})]
        if style_name != "unified_scene":
            base_text += "\n\n" + self.actor_firewall
            parts[0] = base_text
        if reg.get("mood_hint"):
            parts.append("## 氛围提示（上一拍留下的一句）\n" + str(reg["mood_hint"]))
            metadata.append(section_metadata('氛围提示', '上一拍留下并实际带入的一句氛围提示',
                origin={'kind': 'input_packet', 'path': 'register.mood_hint'}))
        parts.append("## 旅行与等待的事实\n"
            "当前队伍的新抵达和等待耗时以实际 journey 结果为准。玩家原话及 time_skip_proposal 仍是意图，"
            "尚无实际结果时保留当前位置与游戏钟，不写成已经抵达或已经完成等待；地点内描写沿当前真实场景。")
        metadata.append(section_metadata('旅行与等待的事实', '承接引擎已经确认的旅行与时间事实',
            origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'PromptBundle.render'}))
        if packet.get("action_receipts"):
            parts.append("## 已结算行动的承接\n"
                "action_receipts 和对应 pending_engine_results 只含已保存的公开结果，不是待执行意图。"
                "沿实际动作、对象、效果与耗时承接；不再执行、扣费、掷骰或推进时间。"
                "人物知道什么仍按各自知情材料，回执不授予额外秘密或代作重要决定的权限。"
                "input_text 保留用户原意，input_clarification 仅说明实际采用的路线或游戏钟口径；不据此创造日出日落、休息或治疗。"
                "input.kind=settled_action_result 时，只给本次结果必要的短演绎，随后交还下一步，不扩写成无关长段。"
                "普通输入中出现准备类回执时，将它作为已发生的上下文自然带入，不重演准备动作。")
            metadata.append(section_metadata('已结算行动的承接', '承接已保存回执并保留规则结算边界',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'PromptBundle.render'}))
        if (packet.get('actor_actions') or {}).get('enabled'):
            parts.append(self._read('actor_actions.md'))
            metadata.append(section_metadata('演员行动接口', '本次启用的演员行动接口原文',
                origin={'kind': 'prompt_file', 'path': os.path.join(self.dir, 'actor_actions.md')}))
        voice_enabled = (packet.get("rules") or {}).get("voice_performance") is True
        if voice_enabled:
            from .speech import AUDIO_TAGS, SOUND_LABELS
            voice_prompt = self._read("voice_performance.md")
            voice_prompt = voice_prompt.replace("{{VOICE_TAGS}}", "、".join(f"[{tag}]" for tag in sorted(AUDIO_TAGS)))
            voice_prompt = voice_prompt.replace("{{SOUND_LABELS}}", "；".join(f"[{tag}]＝{label}" for tag, label in SOUND_LABELS.items()))
            parts.append(voice_prompt)
            metadata.append(section_metadata('语音表演', '语音表演规则及本次实际标签替换',
                origin={'kind': 'prompt_file', 'path': os.path.join(self.dir, 'voice_performance.md')},
                assembly='voice_tags_and_sound_labels'))
        knowledge_enabled = (packet.get("knowledge_contract") == "memory-knowledge/1"
                             and isinstance(packet.get("memory_by_character"), dict))
        if knowledge_enabled:
            parts.append(KNOWLEDGE_GUIDANCE)
            metadata.append(section_metadata('人物知情规则', '按各人物自己的知情材料演绎',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'KNOWLEDGE_GUIDANCE'}))
        direction = packet.get("direction")
        direction_enabled = isinstance(direction, dict)
        if direction_enabled:
            parts.append(DIRECTION_GUIDANCE)
            metadata.append(section_metadata('旧版导演安排接口', '本次实际带入的旧版导演安排使用规则',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'DIRECTION_GUIDANCE'}))
        director_guidance = packet.get("director_guidance")
        director_enabled = isinstance(director_guidance, dict)
        if director_enabled:
            parts.append(DIRECTOR_V2_GUIDANCE)
            metadata.append(section_metadata('导演指导接口', '本次导演指导的使用边界',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'DIRECTOR_V2_GUIDANCE'}))
        director_reply = packet.get("director_reply")
        if isinstance(director_reply, dict):
            parts.append(DIRECTOR_REPLY_GUIDANCE)
            metadata.append(section_metadata('导演答复接口', '本次导演公开答复的承接规则',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'DIRECTOR_REPLY_GUIDANCE'}))
        if packet.get("director_request_method"):
            parts.append(str(packet["director_request_method"]))
            metadata.append(section_metadata('向导演请求判断', '输入包实际附带的导演请求方法',
                origin={'kind': 'input_packet', 'path': 'director_request_method'}))
        if packet.get("active_sidequests"):
            parts.append(SIDEQUEST_TRUTH_GUIDANCE)
            metadata.append(section_metadata('已安装支线单盲真相', '给演员的防吃书幕后因果与知情边界',
                origin={'kind': 'builtin_code', 'path': 'service/narrator.py', 'symbol': 'SIDEQUEST_TRUTH_GUIDANCE'}))
        stable_text = "\n\n".join(parts[:2]) + "\n\n"          # 底层提示词 + 人物资料：整局不变的前缀（分隔空行留在前缀里）
        separators = [''] + ['\n\n'] * (len(parts) - 1)
        if expression is not None and expression.get('mode') == 'toolbox':
            sections = expression.get('sections') or []
            for index in range(1, len(sections)):
                if (sections[index].get('package_id') is not None
                        and sections[index]['package_id'] == sections[index - 1].get('package_id')):
                    # Adjacent package members retain their source separators;
                    # the original slices already contain their own newlines.
                    separators[index + 2] = ''
        system_text = ''.join(separators[index] + text for index, text in enumerate(parts))
        user_text = ""
        if packet.get("narrator_contract") == config.NARRATOR_CONTRACT_V2:
            user_text = ("本输入包的 narrator_contract 是 narrator/2：请回显这个值。"
                         "需要上游判断时按 director_request_method 附 director_request；"
                         "没有问题就不要附。\n\n")
        wire_packet = narrative_style.prompt_packet(packet)
        _clean_actor_results(wire_packet)
        stop_at = ("本轮正文写完后停在阅读。" if round_render
                   else "停在轮到玩家出手或决定的真实停点。")
        user_text += ("输入包（JSON；键从稳到变排列，`state_slice.hooks` 单列在前，其余 `state_slice` 字段在后）：\n```json\n"
                      + json.dumps(ordered_packet(wire_packet), ensure_ascii=False, indent=1)
                      + "\n```" + FINAL_HANDOFF_ANCHOR.format(stop=stop_at))
        blocks = {"base": sha256_text(base_text), "party_sha256": sha256_text(party_text), "occasion": occasion,
                  "occasion_sha256": sha256_text(occasion_text), "length": length,
                  "render_order": config.PROMPT_RENDER_ORDER, "stable_prefix_chars": len(stable_text),
                  "narrative_style": style_name,
                  "narrative_style_version": (narrative_style.legacy.VERSION if narrative_style.historical(packet)
                                                else narrative_style.VERSION),
                  "direction_id": direction.get("direction_id") if direction_enabled else None,
                  "direction_revision": direction.get("direction_revision") if direction_enabled else None,
                  "direction_guidance_sha256": sha256_text(DIRECTION_GUIDANCE) if direction_enabled else None,
                  "director_contract": packet.get("director_contract"),
                  "director_guidance_id": (director_guidance or {}).get("guidance_id") if director_enabled else None,
                  "director_guidance_revision": (director_guidance or {}).get("guidance_revision") if director_enabled else None,
                  "director_reply_task_id": (director_reply or {}).get("task_id") if isinstance(director_reply, dict) else None,
                  "director_request_method_sha256": (sha256_text(str(packet.get("director_request_method")))
                                                     if packet.get("director_request_method") else None),
                  "director_request_port_sha256": (sha256_text(json.dumps(packet.get("director_request_port"),
                                                                         ensure_ascii=False, sort_keys=True))
                                                   if packet.get("director_request_port") else None)}
        blocks['sections'] = assembly_sections(parts, separators, metadata, user_text)
        if style_name == "sultan":
            blocks["style_profile_sha256"] = sha256_text(style_text)
            blocks["style_adapter_sha256"] = sha256_text(style_adapter)
        if voice_enabled:
            blocks["voice_performance_sha256"] = sha256_text(voice_prompt)
        if knowledge_enabled:
            blocks["knowledge_contract"] = packet["knowledge_contract"]
            blocks["knowledge_guidance_sha256"] = sha256_text(KNOWLEDGE_GUIDANCE)
        if expression is not None:
            blocks["expression"] = expression
            if expression.get('mode') == 'toolbox':
                occurrences, cursor = [], 0
                sections = expression.get('sections') or []
                for index, part in enumerate(parts):
                    cursor += len(separators[index])
                    section_index = index - 2
                    if 0 <= section_index < len(sections):
                        section = sections[section_index]
                        occurrences.append({k: copy.deepcopy(section.get(k)) for k in
                                            ('source_id', 'revision', 'package_id', 'occurrence_id')}
                                           | {'message_index': 0, 'start': cursor, 'end': cursor + len(part)})
                    cursor += len(part)
                blocks['source_occurrences'] = occurrences
                blocks['coordinate_unit'] = 'unicode_codepoint'
        return system_text, user_text, blocks


# ══ register 派生（契约 2 §3.19）══
DEFAULT_REGISTER = {"occasion": "exploration", "length": "long"}     # 缺省长拍（决策 §5.3，Ada 2026-10-20 晚定）


def derive_register(view, combat_active):
    prev = None
    pin = None
    for e in view:
        t = e.get("type")
        if t == "register.pinned":
            p = e.get("payload") or {}
            pin = None if (p.get("occasion") is None and p.get("length") is None) else {**p, "_seq": e.get("seq")}
        elif t == "narration.rendered":
            prev = e
            if pin is not None and not pin.get("lock"):
                pin = None                     # lock=false 的开关在下一拍 narration.rendered 落账后失效
    prev_reg = ((prev or {}).get("payload") or {}).get("register") or {}
    prev_next = ((prev or {}).get("payload") or {}).get("next_register") or {}
    mood_hint = prev_next.get("mood") if isinstance(prev_next, dict) else None
    if combat_active:
        return {"occasion": "combat", "length": "short", "mood_hint": mood_hint, "decided_by": "engine"}
    carry = {"occasion": prev_reg.get("occasion") if prev_reg.get("occasion") in MODEL_OCCASIONS else DEFAULT_REGISTER["occasion"],
             "length": prev_reg.get("length") if prev_reg.get("length") in LENGTHS else DEFAULT_REGISTER["length"]}
    out = {}
    decided = []
    for field in ("occasion", "length"):
        valid = MODEL_OCCASIONS if field == "occasion" else LENGTHS
        if pin is not None and pin.get(field) in valid:
            out[field] = pin[field]; decided.append("ada_pin")
        elif isinstance(prev_next, dict) and prev_next.get(field) in valid:
            out[field] = prev_next[field]; decided.append("narrator")
        else:
            out[field] = carry[field]; decided.append("carry")
    decided_by = "ada_pin" if "ada_pin" in decided else ("narrator" if "narrator" in decided else "carry")
    out.update({"mood_hint": mood_hint, "decided_by": decided_by})
    return out


# ══ 组包 ══
def _strip_head(line):
    return re.sub(r"^#\d+ \[\w+\] ", "", line)


class PacketBuilder:
    def __init__(self, host, packs_dir=None):
        self.host = host
        self.packs_dir = packs_dir or host.packs_builtin_dir
        self._pack_cache = {}

    def _pack(self, module_id):
        if module_id in self._pack_cache:
            return self._pack_cache[module_id]
        pack_dir = os.path.join(self.packs_dir, module_id or "")
        info = {"manifest": {}, "hooks": [], "act_nodes": {}, "locations": {}}

        def load(name):
            p = os.path.join(pack_dir, name)
            if os.path.isfile(p):
                with open(p, encoding="utf-8") as f:
                    return json.load(f)
            return None
        info["manifest"] = load("manifest.json") or {}
        hooks_doc = load("hooks.json") or {}
        info["hooks"] = [h for h in (hooks_doc.get("hooks") or []) if isinstance(h, dict) and h.get("id") and h.get("about")]
        info["act_nodes"] = hooks_doc.get("act_nodes") or {}
        info["locations"] = (load("map.json") or {}).get("locations") or {}
        self._pack_cache[module_id] = info
        return info

    @staticmethod
    def _match_hook(about, ctx):
        kind, _, ref = (about or "").partition(":")
        ref = ref.strip()
        if kind == "location":
            return ref == ctx["location_id"]
        if kind == "party":
            return ref in ctx["party_names"]
        if kind == "npc":
            return any(ref == n or ref in n or n in ref for n in ctx["cast_names"])
        if kind == "quest_node":
            return ref in ctx["node_ids"]
        return False

    # ── 检索槽位（决策 §10 第一阶段：确定性、零模型调用）──
    @staticmethod
    def _clip(text):
        t = str(text or "")
        return t if len(t) <= config.RETRIEVED_TEXT_MAX else t[:config.RETRIEVED_TEXT_MAX]

    def retrieved(self, view, *, recent_beat_ids, cast_names, location_id, engine_names, input_text, pages=None):
        """有效视图 → `retrieved`：(a) 全部过期约束的往事记录（`past_constraint`）；
        (b) 最近 N 拍之外的 `narration.rendered` 正文 / `npc.line` 台词，正文含本拍在场人物名、当前地点 id、
        或输入里出现的引擎名单里的专名，按新到旧至多 `config.RETRIEVED_MAX` 条；同一拍正文命中了就不再取它的台词。
        (c) 棒 BS：同一套名字命中未停用记忆页的 `summary` / `facts.text` → `kind=memory_page`（`pages` 由 build 传入；
        只取覆盖到最近 N 拍之前的页），与 (b) 共用上限，合起来按新到旧排。
        每条 `{text, date, source:{event_id, seq, scene_id}, kind}`。"""
        from . import memory as mem                      # 棒 BS：记忆页命中（函数内引入，narrator 本身不被 memory 引用）
        by_id = {e.get("event_id"): e for e in view}
        out = []
        for x in self.host.view_constraints(include="expired").get("expired") or []:
            rec = x.get("record") or {}
            xe = by_id.get(x.get("expired_event_id")) or {}
            out.append({"text": self._clip(rec.get("text")), "date": {"at": rec.get("at"), "ts": x.get("expired_ts")},
                        "source": {"event_id": x.get("expired_event_id"), "seq": xe.get("seq"), "scene_id": rec.get("scene_id")},
                        "kind": "past_constraint"})
        needles = {n for n in (cast_names or []) if n}
        if location_id:
            needles.add(location_id)
        text_in = str(input_text or "")
        needles |= {n for n in (engine_names or []) if n and n in text_in}
        if not needles:
            return out
        hits = []
        rendered = [e for e in view if e.get("type") == "narration.rendered" and e.get("beat_id") not in recent_beat_ids]
        recent_from = min([int(e["seq"]) for e in view if e.get("type") == "narration.rendered" and e.get("beat_id") in recent_beat_ids] or [0])
        old_pages = [p for p in (pages or []) if not recent_from or int((p.get("seq_range") or [0])[0]) < recent_from]
        page_items = mem.page_hits(old_pages, needles)
        lines_by_call = {}
        for e in view:
            if e.get("type") == "npc.line" and e.get("beat_id") not in recent_beat_ids:
                lines_by_call.setdefault(e.get("call_id"), []).append(e)

        def item(e, text, kind):
            return {"text": self._clip(text), "date": {"at": None, "ts": e.get("ts")},
                    "source": {"event_id": e.get("event_id"), "seq": e.get("seq"), "scene_id": e.get("scene_id")}, "kind": kind}
        for r in reversed(rendered):
            prose = (r.get("payload") or {}).get("prose") or ""
            if any(n in prose for n in needles):
                hits.append(item(r, prose, "narration"))
            else:
                for ln in reversed(lines_by_call.get(r.get("call_id")) or []):
                    text = (ln.get("payload") or {}).get("text") or ""
                    if any(n in text for n in needles):
                        hits.append(item(ln, text, "npc_line"))
                    if len(hits) >= config.RETRIEVED_MAX:
                        break
            if len(hits) >= config.RETRIEVED_MAX:
                break
        merged = sorted(page_items + hits, key=lambda x: int((x.get("source") or {}).get("seq") or 0), reverse=True)
        return out + merged[:config.RETRIEVED_MAX]

    def build(self, s, trigger_event, call_id, attempt_group=1):
        view = s.effective_view()
        at_seq = s.last_seq()
        raw = engine_ops.state_slice(s.state, engine_ops.SLICE_SCOPES, revision=s.revision, scene=s.scene)
        camp = s.state.get("campaign") or {}
        module_id = camp.get("module_id") or s.meta.get("module_id")
        if module_id == 'stormwreck' and getattr(self.host, 'play', None) is not None:
            raw['clock'] = self.host.play.clock(s)
        pack = self._pack(module_id)
        loc = raw["presence"]["location_id"]
        combat_active = bool(raw["combat"]["active"])
        party = []
        from .party_control import roster
        controls = {row['actor_id']: row for row in roster(s.state)}
        party_source = s.state.get("party_source")
        source_members = (party_source.get("members") or {}) if isinstance(party_source, dict) else {}
        for p in raw["party"]:
            unit = (s.state.get("party") or {}).get(p["name"]) or {}
            build = unit.get("build") or {}
            actor_id = unit.get('entity_id')
            src_member = (source_members.get(actor_id) if actor_id and isinstance(source_members, dict) else None) or {}
            persona_val = None
            if isinstance(src_member, dict) and src_member.get("persona"):
                persona_val = copy.deepcopy(src_member["persona"])
            elif unit.get("persona"):
                persona_val = copy.deepcopy(unit["persona"])
            elif isinstance(party_source, dict):
                src_info = (src_member.get("source") if isinstance(src_member, dict) else None) or {}
                seed_hint = src_info.get("source_name")
                if not seed_hint and src_info.get("source_entity_id") in ("entity-000001", "entity-000002"):
                    seed_hint = "Ada" if src_info["source_entity_id"] == "entity-000001" else "Leon"
                if seed_hint:
                    persona_val = {"base_source": f"party/{str(seed_hint).lower()}.md"}
            row = {"name": p["name"], "actor_id": actor_id,
                   "control": (controls.get(actor_id) or {}).get('control'),
                   "hp": p["hp"], "max": p["max"], "conditions": p["conditions"],
                   "is_player": (controls.get(actor_id) or {}).get('can_control') is True,
                   "role": p.get("role"), "race": build.get("race"),
                   "race_flavor": build.get("race_flavor"), "attack_mode": p.get("attack_mode"),
                   "down": p.get("down"), "dead": p.get("dead")}
            if persona_val is not None:
                row["persona"] = persona_val
            party.append(row)
        cast_present = [{"ref": f"npc:{c['name']}", "name": c["name"], "disposition": c.get("disposition"),
                         "persona": c.get("persona", ""), "role": c.get("role", "")} for c in raw["cast"]["social"]]
        node_ids = [n for n in [pack["act_nodes"].get(raw["plot"].get("act") or "")] if n]
        ctx = {"location_id": loc, "party_names": {p["name"] for p in party},
               "cast_names": {c["name"] for c in cast_present}, "node_ids": set(node_ids)}
        hooks = [{"id": h["id"], "about": h["about"], "text": h.get("text", "")} for h in pack["hooks"]
                 if self._match_hook(h.get("about"), ctx)]
        combat = {"active": combat_active}
        if combat_active:
            dists = raw["combat"].get("distances") or {}
            combat.update({"round": raw["combat"]["round"], "awaiting": raw["combat"]["awaiting"],
                           "current": raw["combat"].get("current"), "order": raw["combat"]["order"],
                           "foes": [{"name": f["name"], "hp": f["hp"], "max": f["max"], "conditions": f["conditions"],
                                     "dead": f["dead"], "distance": dists.get(f["name"])} for f in raw["combat"]["foes"]],
                           "distances": raw["combat"].get("distances")})
        side_svc = getattr(self.host, "sidequest", None)
        active_sidequests = side_svc.actor_active_payloads(s) if side_svc is not None else []
        side_active = [
            {"line_id": sq["line_id"], "title": sq["title"], "objective": sq["entry_hook"]}
            for sq in active_sidequests
        ]
        seen_hooks = {h.get("id") for h in hooks if isinstance(h, dict)}
        for sq in active_sidequests:
            sq_hid = f"sq:{sq['line_id']}"
            if sq_hid not in seen_hooks:
                hooks.append({"id": sq_hid, "about": sq.get("anchor_ref") or sq["title"], "text": sq["entry_hook"]})
                seen_hooks.add(sq_hid)
        primary = party_contract.primary_actor(s.state)
        state_slice = {
            "revision": raw["revision"],
            "clock": raw["clock"],
            "presence": {"location_id": loc, "location_name": (pack["locations"].get(loc or "") or {}).get("name"),
                         "spot_id": raw["presence"]["spot_id"], "scene_id": raw["presence"]["scene_id"]},
            "party": party,
            "party_slots": {"primary": primary,
                            "companions": [name for name in party_contract.party_order(s.state)
                                           if name != primary]},
            "combat": combat,
            "cast_present": cast_present,
            "potential_foes": raw["cast"]["potential_foes"],
            "plot": {"act": raw["plot"]["act"], "objective": raw["plot"]["objective"], "module_id": module_id,
                     "fired_nodes": [], "current_node_ids": node_ids},
            "quest": {"main_current": raw["plot"]["objective"], "side_active": side_active},
            "inventory_relevant": raw["inventory"]["items"],
            "hooks": hooks,
        }
        # 最近 N 拍：每条 narration.rendered 的正文 + 同拍里在它之前的事件摘要
        rendered = [e for e in view if e.get("type") == "narration.rendered"]
        recent = []
        for r in rendered[-config.RECENT_BEATS_N:]:
            summaries = [_strip_head(describe(e)) for e in view
                         if e.get("beat_id") == r.get("beat_id") and int(e["seq"]) < int(r["seq"])
                         and e.get("type") not in ("model.call_recorded", "narration.rendered", "await.input")]
            recent.append({"beat_id": r.get("beat_id"), "prose": (r.get("payload") or {}).get("prose", ""), "events": summaries})
        last_rendered_seq = int(rendered[-1]["seq"]) if rendered else 0
        public_actions = action_story.packet_results(s, trigger_event)
        public_by_source = {row["source_event_id"]: row for row in public_actions}
        pending = [{"event_id": e["event_id"], "seq": e["seq"], "type": e["type"],
                    "payload": copy.deepcopy(public_by_source[e["event_id"]]) if e["type"] in ("world.runtime", "engine.journey", "engine.play") else e.get("payload") or {}}
                   for e in view if e.get("type") in ENGINE_RESULT_TYPES
                   and ((e["type"] in ("world.runtime", "engine.journey", "engine.play") and e["event_id"] in public_by_source)
                        or e["type"] not in ("world.runtime", "engine.journey", "engine.play") and int(e["seq"]) > last_rendered_seq)]
        # 战斗拍（决策 §13.1）：战斗进行中，或上一拍之后战斗刚结束（收尾那一拍）→ register 由引擎定为战斗
        ended_now = any(pe["type"] == "engine.combat" and pe["payload"].get("kind") == "combat_ended" for pe in pending)
        register = derive_register(view, combat_active or ended_now)
        constraints = self.host.view_constraints()["constraints"]
        active = [{"constraint_id": c.get("constraint_id"), "subject": c.get("subject"), "kind": c.get("kind"),
                   "content": c.get("content"), "scope": c.get("scope"), "source": c.get("source"),
                   "subject_resolution": copy.deepcopy(c.get("subject_resolution"))} for c in constraints]
        # 本场景提议余量：上一次 scene.entered 之后已入账的 check.proposed
        scene_seq = max([int(e["seq"]) for e in view if e.get("type") == "scene.entered"] or [0])
        used = len([e for e in view if e.get("type") == "check.proposed" and int(e["seq"]) > scene_seq])
        tp = trigger_event.get("payload") or {}
        input_text = tp.get("text")
        if trigger_event.get("type") == "player.action" and trigger_event.get("beat_id"):
            beat_actions = [e for e in view if e.get("type") == "player.action"
                            and int(e.get("seq") or 0) > last_rendered_seq
                            and e.get("beat_id") == trigger_event.get("beat_id")]
            if len(beat_actions) > 1:
                texts = [str((e.get("payload") or {}).get("text") or "").strip() for e in beat_actions]
                texts = [t for t in texts if t]
                while len(texts) > 1 and texts[-1] in ("（战斗动作）等待", "（战斗动作）结束回合"):
                    texts.pop()
                if texts:
                    input_text = "；".join(texts)
        engine_names = ({p["name"] for p in party} | {c["name"] for c in cast_present}
                        | {f.get("name") for f in raw["cast"]["potential_foes"] if f.get("name")})
        # 棒 BS：在场要点 + 记忆页进检索（都只看未停用的页；派生、零模型调用）
        from . import memory as mem
        standing = mem.standing(s)
        retrieved = self.retrieved(view, recent_beat_ids={b["beat_id"] for b in recent},
                                   cast_names=[c["name"] for c in cast_present], location_id=loc,
                                   engine_names=engine_names, input_text=input_text, pages=mem.active_pages(s))
        packet = {
            "narrator_contract": config.NARRATOR_CONTRACT,
            "call_id": call_id,
            "idempotency_key": f"{s.game_id}:{s.branch_id}:{at_seq}:beat:{attempt_group}",
            "game_id": s.game_id, "branch_id": s.branch_id, "at_seq": at_seq,
            "mode": "beat",
            "state_slice": state_slice,
            "register": register,
            "standing": standing,
            "retrieved": retrieved,
            "recent_beats": recent,
            "pending_engine_results": pending,
            "active_constraints": active,
            "input": {"kind": "player_action", "event_id": trigger_event.get("event_id"), "text": input_text,
                      "input_kind": tp.get("kind"), "addressed_to": tp.get("addressed_to"), "confirms": tp.get("confirms")},
            "brief": None,
            "direction": (self.host.director.for_actor(s, trigger_event.get("beat_id"))
                          if getattr(self.host, "director", None) is not None else None),
            "style": {"module_style_id": module_id, "tone": pack["manifest"].get("tone") or "",
                      "beat_sentences": copy.deepcopy(config.BEAT_SENTENCES), "notes": []},
            "rules": {"check_proposal_cap_remaining": max(0, config.CHECK_PROPOSAL_CAP_PER_SCENE - used),
                      "big_decision_list_version": config.BIG_DECISION_LIST_VERSION,
                      "big_decision_list": list(config.BIG_DECISION_LIST),
                       "sidequest_module": "off", "sidequest_conditions": None,
                       "leon_jiaobei_contexts": list(config.LEON_JIAOBEI_CONTEXTS)},
        }
        if public_actions:
            packet["action_receipts"] = public_actions
        if trigger_event.get("type") == "action.narration_requested":
            packet["input"]["kind"] = "settled_action_result"
            packet["register"] = {**packet["register"], "length": "short"}
        if trigger_event.get('type') == OPENING_REQUEST:
            packet['input'].update(kind='scene_opening', input_kind='system', addressed_to=None, confirms=None)
            packet['scene_opening'] = {**copy.deepcopy(tp.get('source') or {}),
                                       'opening_request_id': tp['opening_request_id'], 'system_origin': True}
            packet['rules'].update(scene_opening=True, check_proposal_cap_remaining=0)
        if self.host.rule("voice_performance") is True:
            packet["rules"]["voice_performance"] = True
        if module_id == 'stormwreck' and getattr(self.host, 'play', None) is not None:
            packet['module_play'] = self.host.play.materials(s)
            from . import stormwreck_source
            packet['module_play']['source_status'] = stormwreck_source.attach_to_packet(packet, config.REPO_DIR)
        from .memory_knowledge import project_packet
        project_packet(self.host, s, packet)
        if active_sidequests:
            packet["active_sidequests"] = active_sidequests
        upstream = getattr(self.host, "director_v2", None)
        if upstream is not None:
            packet = upstream.decorate_packet(packet, s, trigger_event)
        applied = self.host.prompt_toolbox.get_applied_config(s)
        narrative_style.freeze(packet, self.host.rule("narrative_style"), self.host.style_presets, applied=applied)
        packet = self.host.actor_actions.decorate_packet(s, trigger_event, packet)
        packet = narrative_style.bind_guidance(packet)
        return packet


# ══ 解析与校验（契约 3 §4.3）══
def parse_output(raw_text):
    txt = (raw_text or "").strip()
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        data = json.loads(txt)
    except Exception:
        i, j = txt.find("{"), txt.rfind("}")
        if 0 <= i < j:
            try:
                data = json.loads(txt[i:j + 1])
            except Exception as exc:
                raise InvalidOutput(f"json_parse: {exc}") from exc
        else:
            raise InvalidOutput("json_parse: 原文里没有 JSON 对象")
    if not isinstance(data, dict):
        raise InvalidOutput("json_parse: 顶层不是对象")
    return data


def _span_fix(span, text, prose):
    """保留正确偏移，或按正文原文定位。没有匹配的摘要可以保留空偏移。"""
    if isinstance(span, dict):
        try:
            a, b = int(span.get("start")), int(span.get("end"))
            if 0 <= a < b <= len(prose) and prose[a:b] == text:
                return {"start": a, "end": b}, None
        except (TypeError, ValueError, OverflowError):
            pass
    start = prose.find(text)
    if start >= 0:
        return {"start": start, "end": start + len(text)}, "relocated"
    return None, "unmatched" if span is not None else None


def _first_sentence(text):
    if not isinstance(text, str):
        return ""
    t = text.strip()
    m = _SENTENCE_END.search(t)
    return t[:m.end()].strip() if m else t


class Validator:
    """确定性规则。致命问题抛 InvalidOutput；其余修正并记进 report。"""

    def __init__(self, packet, engine_check_pending=False):
        self.packet = packet
        self.engine_check_pending = engine_check_pending
        self.v2 = packet.get("narrator_contract") == config.NARRATOR_CONTRACT_V2
        self.report = {"passed": True, "voided": [], "encounter_voided": [], "dropped": [], "fixed": [], "errors": []}
        state = packet.get("state_slice") or {}
        roster = [row for row in state.get("party") or [] if isinstance(row, dict) and isinstance(row.get("name"), str)]
        names = [row["name"] for row in roster]
        self.primary = ((state.get("party_slots") or {}).get("primary")
                        or next((row["name"] for row in roster if row.get("is_player")), None)
                        or (names[0] if names else None))
        companions = (state.get("party_slots") or {}).get("companions") or names
        self.companions = [name for name in dict.fromkeys([*companions, *names])
                           if name in names and name != self.primary]
        self.roster = ([self.primary] if self.primary else []) + self.companions
        self.names = {name.casefold(): name for name in self.roster}
        self.aliases = {"ada": self.primary, "ada": self.primary,
                        "leon": self.companions[0] if self.companions else None,
                        "leon": self.companions[0] if self.companions else None}

    def actor_name(self, name):
        key = name.strip().casefold()
        return self.names.get(key) or self.aliases.get(key)

    def drop(self, what, reason, item=None):
        self.report["dropped"].append({"what": what, "reason": reason, "item": item})

    def fix(self, what, detail):
        self.report["fixed"].append({"what": what, "detail": detail})

    def _encounter(self, ep):
        """`encounter_proposal` → (通过的提议 | None, 是否有作废或丢弃)。结构不合按 drop 记（`foe_index` 只收 int，
        小数、字符串、布尔都算 `malformed_foe_index`）；三条规则按契约 3 §4.3-5 的顺序，作废项记进 report["encounter_voided"]
        （与检定提议的 report["voided"] 分开）。理由两句不是字符串时按空算 → `missing_justification`。
        第二个返回值对 drop 与作废都为真：停点兜底同等处理（契约 3 §4.3-5 末段）。"""
        if ep in (None, {}):
            return None, False
        if not isinstance(ep, dict):
            self.drop("encounter_proposal", "malformed", ep)
            return None, True
        foe_index = ep.get("foe_index")
        encounter_id = ep.get("encounter_id")
        if (foe_index is not None and type(foe_index) is not int
                or foe_index is None and not isinstance(encounter_id, str)):
            self.drop("encounter_proposal", "malformed_foe_index", ep)
            return None, True
        just = ep.get("justification") if isinstance(ep.get("justification"), dict) else {}
        ss = self.packet.get("state_slice") or {}
        groups = {g.get("index"): g for g in (ss.get("potential_foes") or []) if isinstance(g, dict)}
        if foe_index is None:
            foe_index = next((index for index, row in groups.items() if row.get("encounter_id") == encounter_id), None)
        label = str(ep.get("label") or "").strip() or str((groups.get(foe_index) or {}).get("label") or "")
        item = {"proposal_id": str(ep.get("proposal_id") or "en-model"), "foe_index": foe_index, "label": label,
                "justification": {k: (just.get(k).strip() if isinstance(just.get(k), str) else "") for k in ("noticed", "no_escape")}}
        if (ss.get("combat") or {}).get("active"):
            reason = "combat_active"
        elif foe_index not in groups or encounter_id is not None and groups[foe_index].get("encounter_id") != encounter_id:
            reason = "unknown_or_engaged"
        elif any(not item["justification"][k] for k in ("noticed", "no_escape")):
            reason = "missing_justification"
        else:
            g = groups[foe_index]
            item["mode"] = g.get("mode")
            if g.get("encounter_id"):
                item["encounter_id"] = g["encounter_id"]
            if g.get("label") and item["label"] != g["label"]:
                self.fix("encounter_proposal.label", f"{item['label']!r} → {g['label']!r}（取潜在敌情里那组的名字）")
                item["label"] = g["label"]
            return item, False
        self.report["encounter_voided"].append({"proposal_id": item["proposal_id"], "reason": reason, "proposal": item})
        return None, True

    def run(self, out):
        p = self.packet
        if p.get('scene_opening'):
            for key in ('action_proposal', 'check_proposals', 'time_skip_proposal', 'encounter_proposal'):
                if out.get(key) not in (None, [], {}):
                    raise InvalidOutput('首场景仅呈现现有局面，行动、检定、遭遇和时间提议留待玩家输入。')
        voice_enabled = (p.get("rules") or {}).get("voice_performance") is True
        if voice_enabled:
            from . import speech
            out, reading_fixes = speech.prepare_reading(out)
            for detail in reading_fixes:
                self.fix("prose", detail)
        contract = out.get("narrator_contract")
        if contract not in (config.NARRATOR_CONTRACT, config.NARRATOR_CONTRACT_V2):
            raise InvalidOutput(f"narrator_contract 应为 {config.NARRATOR_CONTRACT} 或 {config.NARRATOR_CONTRACT_V2}，得到 {contract!r}")
        if contract == config.NARRATOR_CONTRACT_V2 and not self.v2:
            raise InvalidOutput("这个输入包是 narrator/1，不接受 narrator/2 回显")
        clean = {"narrator_contract": contract, "call_id": p["call_id"], "mode": "beat"}
        if out.get("call_id") != p["call_id"]:
            self.fix("call_id", f"回显 {out.get('call_id')!r} → {p['call_id']}")
        if out.get("mode") != "beat":
            self.fix("mode", f"回显 {out.get('mode')!r} → beat")
        director_request = None
        raw_request = out.get("director_request")
        if raw_request is not None:
            if not self.v2:
                raise InvalidOutput("narrator/1 不接受 director_request")
            port = p.get("director_request_port") or {}
            try:
                director_request = validate_actor_request(
                    raw_request, port.get("allowed_refs") or [], guidance_id=port.get("guidance_ref"))
            except V2ContractError as exc:
                raise InvalidOutput(str(exc)) from exc
        if director_request is not None and director_request["timing"] == "before_current":
            prose_raw = out.get("prose")
            if isinstance(prose_raw, str) and prose_raw.strip():
                raise InvalidOutput("before_current 请求不得附正文；请只提交请求，等导演答复后继续同一拍")
            for key in ("check_proposals", "time_skip_proposal", "encounter_proposal", "options", "action_proposal"):
                if out.get(key) not in (None, [], {}):
                    raise InvalidOutput(f"before_current 请求不得提交 {key} 或世界提案")
            self.report["passed"] = True
            self.report["suspended"] = True
            return {"narrator_contract": contract, "call_id": p["call_id"], "mode": "beat",
                    "suspended": True, "director_request": director_request}
        proposed_action = out.get('action_proposal')
        if proposed_action is None and isinstance(out.get('time_skip_proposal'), dict):
            proposed_action = out['time_skip_proposal'].get('action')
        if proposed_action is not None:
            if isinstance(out.get('prose'), str) and out['prose'].strip():
                raise InvalidOutput('未结算行动不附已完成正文；先提交行动提议，再承接正式结果。')
            if any(out.get(key) for key in ('check_proposals', 'encounter_proposal', 'options')):
                raise InvalidOutput('行动提议一次提交一项，不混入其他未决操作。')
            from .actor_actions import validate_proposal
            proposal = validate_proposal(proposed_action, p)
            self.report['passed'] = True
            return {'narrator_contract': contract, 'call_id': p['call_id'], 'mode': 'beat', 'action_proposal': proposal}
        prose = out.get("prose")
        if not isinstance(prose, str) or not prose.strip():
            raise InvalidOutput("prose 缺失或为空")
        clean["prose"] = prose
        # stop
        stop = out.get("stop")
        if not isinstance(stop, dict) or stop.get("reason") not in STOP_REASONS:
            raise InvalidOutput(f"stop.reason 不在枚举内：{(stop or {}).get('reason') if isinstance(stop, dict) else stop!r}")
        cstop = {"reason": stop["reason"], "detail": str(stop.get("detail") or ""), "awaiting": stop.get("awaiting")}
        if stop["reason"] == "his_big_decision":
            slot = stop.get("slot")
            if not isinstance(slot, dict) or slot.get("list_item_id") not in p["rules"]["big_decision_list"]:
                raise InvalidOutput("stop.reason=his_big_decision 需要 slot.list_item_id 落在大决定清单内")
            cstop["slot"] = {"kind": "big_decision", "list_item_id": slot["list_item_id"], "summary": str(slot.get("summary") or "")}
            if cstop["awaiting"] != "ada_for_leon_slot":
                self.fix("stop.awaiting", f"{cstop['awaiting']!r} → ada_for_leon_slot（大决定停点）")
                cstop["awaiting"] = "ada_for_leon_slot"
        # 检定提议
        proposals = out.get("check_proposals")
        if proposals is None:
            proposals = []
        if not isinstance(proposals, list):
            raise InvalidOutput("check_proposals 不是数组")
        cap = int(p["rules"].get("check_proposal_cap_remaining") or 0)
        accepted = []
        for pr in proposals:
            if not isinstance(pr, dict) or not isinstance(pr.get("actor"), str) or not isinstance(pr.get("key"), str):
                self.drop("check_proposal", "malformed", pr); continue
            dc = pr.get("dc")
            if type(dc) is not int or dc < 0:
                self.drop("check_proposal", "malformed_dc", pr); continue
            actor = self.actor_name(pr["actor"])
            if actor is None:
                self.drop("check_proposal", "unknown_actor", pr); continue
            try:
                _, kind = ledger.check_spec(pr["key"], pr.get("kind", "check"))
                mode = ledger.check_mode(pr.get("mode"))
            except ledger.EngineRule:
                self.drop("check_proposal", "invalid_check", pr); continue
            just = pr.get("justification") if isinstance(pr.get("justification"), dict) else {}
            item = {"proposal_id": str(pr.get("proposal_id") or f"cp-model-{len(accepted) + len(self.report['voided']) + 1}"),
                    "actor": actor, "key": pr["key"].strip(), "dc": dc, "context": pr.get("context"),
                    "kind": kind, "mode": mode,
                    "justification": {k: str(just.get(k) or "").strip() for k in ("uncertain", "consequence", "not_direct")}}
            if any(not item["justification"][k] for k in ("uncertain", "consequence", "not_direct")):
                self.report["voided"].append({"proposal_id": item["proposal_id"], "reason": "missing_justification", "treated_as": None, "proposal": item})
            elif dc <= config.CHECK_PROPOSAL_DC_AUTO_SUCCESS:
                self.report["voided"].append({"proposal_id": item["proposal_id"], "reason": "dc_le_8", "treated_as": "success", "proposal": item})
            elif cap <= 0:
                self.report["voided"].append({"proposal_id": item["proposal_id"], "reason": "scene_cap_reached", "treated_as": None, "proposal": item})
            else:
                cap -= 1
                accepted.append(item)
        # 遭遇提议（契约 3 §4.3-5；决策 §5.4）：每拍至多一个，不占检定提议上限
        encounter, enc_voided = self._encounter(out.get("encounter_proposal"))
        if encounter is not None:
            if cstop["reason"] != "check_or_engine":
                self.fix("stop.reason", f"{cstop['reason']} → check_or_engine（遭遇提议通过，停住等 Ada 确认开战）")
                cstop["reason"] = "check_or_engine"
                cstop.pop("slot", None)
            if cstop["awaiting"] != "encounter":
                self.fix("stop.awaiting", f"{cstop['awaiting']!r} → encounter（等 Ada 确认开战）")
                cstop["awaiting"] = "encounter"
            want_detail = f"等你确认开战：{encounter['label']}"
            if not cstop["detail"].startswith(want_detail):
                self.fix("stop.detail", f"前缀 {want_detail}")
                cstop["detail"] = want_detail + (f" · {cstop['detail']}" if cstop["detail"] else "")
        engine_side = self.engine_check_pending or encounter is not None
        if proposals and not accepted and cstop["reason"] == "check_or_engine" and not engine_side:
            self.fix("stop.reason", "提议全部作废且没有引擎检定待掷 → none")
            cstop["reason"] = "none"
        if enc_voided and not accepted and cstop["reason"] == "check_or_engine" and not engine_side:
            self.fix("stop.reason", "遭遇提议作废且没有引擎待办 → none")
            cstop["reason"] = "none"
        if cstop["awaiting"] not in AWAITING:
            want = "roll" if accepted else "ada"
            self.fix("stop.awaiting", f"{cstop['awaiting']!r} → {want}")
            cstop["awaiting"] = want
        if cstop["awaiting"] == "roll" and not accepted and cstop["reason"] != "check_or_engine":
            self.fix("stop.awaiting", "没有可掷的提议 → ada")
            cstop["awaiting"] = "ada"
        if cstop["awaiting"] == "encounter" and encounter is None:
            self.fix("stop.awaiting", "等开战确认却没有通过的遭遇提议 → ada")
            cstop["awaiting"] = "ada"
            if cstop["reason"] == "check_or_engine" and not accepted and not engine_side:
                self.fix("stop.reason", "check_or_engine 没有对应的检定或引擎待办 → none")
                cstop["reason"] = "none"
        if cstop["awaiting"] == "roll" and not accepted and not engine_side:
            # 兜底：等骰子却没有一条可掷的检定、引擎那边也没有待办 → 改等 Ada，免得界面等一个不会来的骰子
            self.fix("stop.awaiting", "等 roll 却没有通过的检定提议、也没有引擎待办 → ada")
            cstop["awaiting"] = "ada"
            if cstop["reason"] == "check_or_engine":
                self.fix("stop.reason", "check_or_engine 没有对应的检定或引擎待办 → none")
                cstop["reason"] = "none"
        clean["stop"] = cstop
        clean["check_proposals"] = accepted
        clean["encounter_proposal"] = encounter
        # 跳时间提议
        ts = out.get("time_skip_proposal")
        if isinstance(ts, dict) and ts.get("kind") in SKIP_KINDS:
            clean["time_skip_proposal"] = {"proposal_id": str(ts.get("proposal_id") or "tp-model"), "kind": ts["kind"],
                                           "target": ts.get("target"), "reason": ts.get("reason") if ts.get("reason") in ("no_stakes", "travel") else "no_stakes",
                                           "say": str(ts.get("say") or "")}
        else:
            if ts not in (None, {}):
                self.drop("time_skip_proposal", "malformed", ts)
            clean["time_skip_proposal"] = None
        # 分岔选项
        options = out.get("options") if isinstance(out.get("options"), list) else []
        if options and cstop["reason"] != "consequential_branch":
            self.fix("options", "当前停点没有实际分岔，选项清空")
            options = []
        ss_ = p.get("state_slice") or {}
        foe_ids = set() if (ss_.get("combat") or {}).get("active") else \
            {g.get("index") for g in (ss_.get("potential_foes") or []) if isinstance(g, dict)}
        copts = []
        for o in options:
            if isinstance(o, dict) and isinstance(o.get("text"), str) and o["text"].strip():
                eng = o.get("engages")
                if eng is not None and not (isinstance(eng, int) and not isinstance(eng, bool) and eng in foe_ids):
                    self.fix("options.engages", f"{o['text'].strip()[:20]}：engages={eng!r} 不在本拍潜在敌情里 → 去掉")
                    eng = None
                copts.append({"text": o["text"].strip(), "triggers_sideline": bool(o.get("triggers_sideline")), "engages": eng})
            elif isinstance(o, str) and o.strip():
                copts.append({"text": o.strip(), "triggers_sideline": False, "engages": None})
            else:
                self.drop("option", "malformed", o)
        clean["options"] = copts
        # 行动建议（契约 3 §4.3-3）
        hook_ids = {h["id"] for h in p["state_slice"].get("hooks") or []}
        sug = out.get("action_suggestions") if isinstance(out.get("action_suggestions"), dict) else {}
        by_actor = {}
        for key, values in sug.items():
            actor = self.actor_name(key)
            if actor is None or not isinstance(values, list):
                continue
            exact = key.strip().casefold() in self.names
            if actor not in by_actor or exact and not by_actor[actor][0]:
                by_actor[actor] = (exact, values)
        wild_seen = 0
        csug = {}
        for side in self.roster:
            slot_key = f"action_suggestions.{side.casefold()}"
            kept = []
            for sgg in by_actor.get(side, (False, []))[1]:
                if not isinstance(sgg, dict) or not isinstance(sgg.get("text"), str) or not sgg["text"].strip():
                    self.drop(slot_key, "malformed", sgg); continue
                src = sgg.get("source") if isinstance(sgg.get("source"), dict) else {}
                kind, ref = src.get("kind"), src.get("ref")
                if kind not in SOURCE_KINDS:
                    self.drop(slot_key, "source_kind_invalid", sgg); continue
                if kind == "module_hook" and ref not in hook_ids:
                    self.fix(slot_key, f"module_hook ref {ref!r} 不在本拍 hooks 里 → 按 wild 计")
                    kind, ref = "wild", None
                if kind == "wild":
                    ref = None
                    wild_seen += 1
                    if wild_seen > config.WILD_SUGGESTION_CAP:
                        self.drop(slot_key, "wild_cap", sgg); continue
                role = sgg.get("role") if sgg.get("role") in ROLES else None
                if role == "his" and side not in self.companions:
                    role = None
                kept.append({"text": sgg["text"].strip(), "source": {"kind": kind, "ref": ref}, "role": role})
            if len(kept) > config.SUGGESTIONS_PER_SIDE_MAX:
                for extra in kept[config.SUGGESTIONS_PER_SIDE_MAX:]:
                    self.drop(slot_key, "side_cap", extra)
                kept = kept[:config.SUGGESTIONS_PER_SIDE_MAX]
            csug[side] = kept
        for slot, actor in (("ada", self.primary), ("leon", self.companions[0] if self.companions else None)):
            if slot not in csug:
                csug.setdefault(slot, csug.get(actor, []))
        clean["action_suggestions"] = csug
        # next_register（契约 3 §4.3-4）
        nr = out.get("next_register")
        if not isinstance(nr, dict):
            raise InvalidOutput("拍模式缺 next_register")
        occ = nr.get("occasion")
        if occ not in MODEL_OCCASIONS:
            self.drop("next_register.occasion", "not_dialogue_or_exploration", occ)
            occ = None
        ln = nr.get("length") if nr.get("length") in LENGTHS else None
        if ln is None and nr.get("length") is not None:
            self.drop("next_register.length", "not_short_or_long", nr.get("length"))
        mood = _first_sentence(nr.get("mood"))
        if isinstance(nr.get("mood"), str) and mood != nr["mood"].strip():
            self.fix("next_register.mood", "截到第一句")
        clean["next_register"] = {"occasion": occ, "length": ln, "mood": mood}
        # 台词与环境
        lines = []
        for ln_ in (out.get("npc_lines") if isinstance(out.get("npc_lines"), list) else []):
            if not isinstance(ln_, dict) or not isinstance(ln_.get("text"), str) or not ln_["text"]:
                self.drop("npc_line", "malformed", ln_); continue
            if voice_enabled:
                span, note = (None, "ambiguous") if ln_.get("_speech_ambiguous") else speech.resolve_span(ln_.get("prose_span"), ln_["text"], prose)
            else:
                span, note = _span_fix(ln_.get("prose_span"), ln_["text"], prose)
            if note:
                self.fix("npc_line.prose_span", f"{note}: {ln_['text'][:20]}")
            lines.append({"npc_ref": str(ln_.get("npc_ref") or "npc:unknown"), "text": ln_["text"], "prose_span": span})
        clean["npc_lines"] = lines
        envs = []
        for ec in (out.get("env_changes") if isinstance(out.get("env_changes"), list) else []):
            if not isinstance(ec, dict) or not isinstance(ec.get("description"), str) or not ec["description"]:
                self.drop("env_change", "malformed", ec); continue
            span, note = _span_fix(ec.get("prose_span"), ec["description"], prose)
            if note:
                self.fix("env_change.prose_span", f"{note}: {ec['description'][:20]}")
            envs.append({"description": ec["description"], "prose_span": span})
        clean["env_changes"] = envs
        clean["new_facts"] = []
        for fact in out.get("new_facts") if isinstance(out.get("new_facts"), list) else []:
            if isinstance(fact, str):
                fact = {"text": fact}
            if not isinstance(fact, dict):
                self.drop("new_fact", "malformed", fact)
                continue
            try:
                clean["new_facts"].append(ledger.fact_fields(fact))
            except ledger.EngineRule:
                self.drop("new_fact", "malformed", fact)
        clean["nothing_happened"] = False
        clean["sidequest_signal"] = None
        clean["sidequest_trigger"] = None
        if voice_enabled:
            clean["speech"] = speech.validate_speech(out.get("speech"), prose, lines)
            if clean["speech"]["status"] != "ready":
                self.drop("speech", clean["speech"]["status"])
        if director_request is not None:
            clean["director_request"] = director_request
        elif self.v2:
            clean["director_request"] = None
        self.report["passed"] = True
        return clean


# ══ 服务 ══
class NarratorService:
    """`adapter` 给了就固定用它（测试 / 演示）；为 None 时每拍按 `host.host_config`（启动包 `config` 或 `POST /host/config`）
    解析：`roles.beat.provider` → `providers[].kind` → 适配器（model_layer.adapter_from_config），配置没变就复用同一个实例。"""

    def __init__(self, host, adapter=None, *, prompts_dir=None, packs_dir=None, repair_retries=None, transport_retries=None,
                 run_in_thread=True, status_interval_s=None):
        self.host = host
        self.adapter = adapter
        self._cfg_adapter = None
        self._cfg_sig = None
        self.adapter_info = None
        self.prompts = PromptBundle(prompts_dir, party_dir=host.party_dir() if hasattr(host, "party_dir") else None)
        self.packets = PacketBuilder(host, packs_dir)
        self.repair_retries = config.MODEL_REPAIR_RETRIES if repair_retries is None else repair_retries
        self.transport_retries = config.MODEL_TRANSPORT_RETRIES if transport_retries is None else transport_retries
        self.run_in_thread = run_in_thread
        self.status_interval_s = config.CALL_STATUS_INTERVAL_S if status_interval_s is None else status_interval_s
        self._lock = threading.Lock()
        self._idle = threading.Condition(self._lock)
        self.current = None                   # {"call_id", "beat_id", "token", "thread", "started_at"}
        self._actor_continuing = False
        self.last_result = None               # {"call_id", "status", "error", "events"}
        self.log = host.log
        host.narrator = self
        host.narrator_hook = self.on_player_action

    def on_runtime_change(self, session):
        """Called under Host.lock after a committed runtime transition."""
        runtime = session.state.get('combat_runtime') or {}
        if not runtime:
            return None
        if (runtime.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3')
                and runtime.get('state', {}).get('combat', {}).get('phase') != 'ended'
                and self.host.runtime_intents.blocking(session)):
            return None
        from .runtime_narrator import start_if_ready
        return start_if_ready(self, session)

    def recover_runtime(self, session):
        """An interrupted saved generation needs an explicit player retry."""
        if (self.current or {}).get('companion_binding'):
            return None
        runtime = session.state.get('combat_runtime') or {}
        if not runtime:
            return None
        if (runtime.get('execution_profile') in ('common.dual_space.v2', 'common.dual_space.v3')
                and runtime.get('state', {}).get('combat', {}).get('phase') != 'ended'
                and self.host.runtime_intents.blocking(session)):
            return None
        from .runtime_narrator import recover
        return recover(self, session)

    def recover_interrupted(self, s):
        """Only expose the stopped original beat; a cold open never generates."""
        view = s.effective_view()
        by_id = {e["event_id"]: e for e in view}
        for row in self.host.model_attempt_entries(s, owner="narrator"):
            if not row["binding"]["operation_key"].startswith("beat:"):
                continue
            item = row["attempts"][-1]
            call_id = (item.get("audit_base") or {}).get("call_id")
            if self.current and self.current.get("call_id") == call_id and self.current.get("session") is s:
                continue
            if any(e.get("call_id") == call_id and e.get("type") in ("narration.rendered", "beat.failed", "beat.cancelled")
                   for e in view):
                continue
            if any(e.get("type") == "director.request_saved" and e.get("call_id") == call_id
                   for e in view):
                continue
            if any(e.get('type') == 'actor.action_requested' and e.get('call_id') == call_id for e in view):
                continue  # The model's proposal was handed to its durable rule owner.
            identity = item.get("input_identity") or {}
            trigger = by_id.get(identity.get("causation_id"))
            if trigger is None:
                continue
            delivery = delivery_of(item.get("result") or {"status": "failed"})
            unknown = delivery["state"] == "outcome_unknown"
            detail = ("上次模型调用结果未知，可能已计费。可查询原请求；重新生成会另开请求。" if unknown else
                      "上次模型调用已经结束，正文未发布。可查询原记录；重新生成会另开请求。")
            self.host._commit(s, [ev.draft("beat.failed", {"call_id": call_id,
                "error_kind": "outcome_unknown" if unknown else "interrupted", "detail": detail,
                "ui_state": "error", "derived_by": "host", "request_id": identity.get("request_id"),
                "model_attempt_id": item["attempt_id"], "delivery": delivery}, source="narrator", call_id=call_id,
                causation_id=trigger["event_id"])], request_id=f"{identity.get('request_id')}:interrupted:{item['attempt_id']}",
                state_changed=False, beat_id=trigger.get("beat_id"), snapshot=False)

    # ── 适配器（按启动包 config 选；换 /host/config 后下一拍生效）──
    def current_adapter(self):
        if self.adapter is not None:
            return self.adapter
        cfg = self.host.host_config or {}
        sig = json.dumps({"providers": cfg.get("providers"), "roles": cfg.get("roles")}, sort_keys=True, ensure_ascii=False, default=str)
        if sig != self._cfg_sig or self._cfg_adapter is None:
            self._cfg_adapter, self.adapter_info = adapter_from_config(cfg, log=self.log, secrets_lookup=self._secret_lookup)
            self._cfg_sig = sig
        return self._cfg_adapter

    def _secret_lookup(self, name):
        """适配器按 key_ref.name 取密钥值：每次调用现查宿主内存表（`POST /host/secrets` 换表后下一拍即用）；值不经过本服务的任何字段。"""
        lookup = getattr(self.host, "secret_lookup", None)
        if callable(lookup):
            return lookup(name)
        return (getattr(self.host, "secrets", None) or {}).get(name)

    def describe(self):
        """`GET /health` 的 `narrator` 字段：{adapter, model}；HTTP 供应商另带 base_url。设置页显示用。"""
        ad = self.current_adapter()
        if callable(getattr(ad, "describe", None)):
            return ad.describe()
        return {"adapter": getattr(ad, "provider", None), "model": getattr(ad, "model", None)}

    # ── 状态 ──
    def busy(self):
        with self._lock:
            return self.current is not None or self._actor_continuing

    def wait_idle(self, timeout=30.0):
        with self._idle:
            deadline = time.time() + timeout
            while self.current is not None or self._actor_continuing:
                left = deadline - time.time()
                if left <= 0:
                    return False
                self._idle.wait(left)
            return True

    def cancel(self, call_id):
        # The same outer lock linearizes cancellation against the final commit.
        # Once that commit is claimed, cancellation cannot promise to undo it.
        with self.host.lock:
            with self._lock:
                cur = self.current
                if cur is None or cur["call_id"] != call_id or cur.get("settled"):
                    return None
                cur["token"].cancel()
                return {"call_id": call_id, "status": "cancelling", "elapsed_ms": int((time.time() - cur["started_at"]) * 1000)}

    def cancel_all(self, wait_s=5.0):
        with self.host.lock:
            with self._lock:
                cur = self.current
                if cur is not None and not cur.get("settled"):
                    cur["token"].cancel()
        if cur is not None:
            self.wait_idle(wait_s)

    def _claim_settlement(self, call_id, token):
        """Caller holds Host.lock; cancel takes the same lock before our mutex."""
        with self._lock:
            if self.current is not None and self.current.get("call_id") == call_id:
                self.current["settled"] = True
            return token.cancelled

    def _claim_attempt(self, call_id, token, attempt):
        """One narrow gate before each upstream attempt; never holds a lock
        over the adapter call, so an in-flight request remains cancellable."""
        with self.host.lock:
            with self._lock:
                cur = self.current
                if (token.cancelled or cur is None or cur.get("call_id") != call_id
                        or cur.get("token") is not token or cur.get("settled")
                        or cur.get("session") is not self.host.session
                        or cur.get("branch_id") != self.host.session.branch_id
                        or self.host.closing or self.host.shutting_down
                        or getattr(self.host.session, "storage_pending", None) is not None):
                    return False
                if cur.get("action_trigger") and not self.host.actor_trigger_allowed(self.host.session, cur["action_trigger"]):
                    return False
                cur["attempt_claimed"] = attempt
                return True

    def _reserve_model_call(self, s, call_id, token, request, packet, audit_base, previous_claim=None, retry_reason=None):
        from .host import HostError
        with self.host.lock:
            if not self._claim_attempt(call_id, token, request.attempt):
                raise HostError("MODEL_CALL_CANCELLED", 409, "调用前已取消或上下文已变化。")
            cur = self.current
            identity = {"request_id": cur.get("request_id"),
                        "causation_id": (packet.get("input") or {}).get("event_id"),
                        "model_request": {k: copy.deepcopy(getattr(request, k)) for k in
                            ("provider", "model", "system", "user", "idempotency_key", "attempt", "purpose",
                             "max_output_tokens", "timeout_ms", "key_ref", "thinking", "reasoning_effort", "output_config")}}
            from .prompt_snapshots import freeze_request
            from .sidequest_service import redact_sidequest_packet
            safe_packet = redact_sidequest_packet(packet)
            safe_audit = dict(audit_base)
            if isinstance(safe_audit.get("input_packet"), dict):
                safe_audit["input_packet"] = redact_sidequest_packet(safe_audit["input_packet"])
            identity['prompt_snapshot'] = freeze_request(request, safe_packet, safe_audit)
            if cur.get("runtime_binding"):
                identity["runtime_binding"] = copy.deepcopy(cur["runtime_binding"])
            if cur.get('companion_binding'):
                identity['companion_binding'] = copy.deepcopy(cur['companion_binding'])
            claim = self.host.model_attempt_reserve(s, owner="narrator", operation_key=cur["operation_key"],
                input_identity=identity, audit_base=safe_audit, previous_claim=previous_claim, retry_reason=retry_reason)
            cur["model_claim"] = claim
            return claim

    def _store_model_call(self, s, item, drafts):
        if not item.get("stored"):
            result = self.host.model_attempt_store_result(s, item["claim"], item["result"], [drafts[item["index"]]])
            drafts[item["index"]] = result["audits"][0]
            item["stored"] = True

    def _mark_model_calls(self, s, attempts, events):
        for item in attempts:
            if item.get("stored"):
                try:
                    self.host.model_attempt_mark_committed(s, item["claim"], events)
                except Exception as exc:
                    # Event authority already committed. A journal receipt
                    # problem must not re-enter the business commit catch.
                    self.log.warning("model audit receipt needs local review attempt=%s code=%s",
                                     item["claim"]["attempt_id"], getattr(exc, "code", type(exc).__name__))

    @staticmethod
    def _adapter_call(adapter, request, **callbacks):
        try:
            return adapter.call(request, **callbacks)
        except Exception as exc:
            return ModelResult(status="failed", attempt=request.attempt, model=request.model,
                error={"kind": "transport", "detail": "模型适配器未能确认原结果。"},
                provider_meta={"adapter_exception": type(exc).__name__},
                delivery=delivery_info("outcome_unknown", "adapter_exception"))

    @staticmethod
    def _cancel_record(drafts, call_id, trigger, packet=None):
        error = {"kind": "cancelled", "detail": "正文生成已取消"}
        records = [d for d in drafts if d.get("type") == "model.call_recorded"]
        if records:
            record = records[-1]["payload"]
            if record.get("model_attempt_id"):
                if not any(d.get("type") == "beat.cancelled" for d in drafts):
                    drafts.append(ev.draft("beat.cancelled", {"call_id": call_id, "error": error,
                        "model_attempt_id": record["model_attempt_id"]}, source="narrator", call_id=call_id))
            else:
                record.setdefault("provider_status", record.get("status"))
                record.setdefault("provider_error", copy.deepcopy(record.get("error")))
                record.update(status="cancelled", error=error)
        else:
            from .sidequest_service import redact_sidequest_packet
            drafts.append(ev.draft("model.call_recorded", {
                "call_id": call_id, "purpose": "beat", "status": "cancelled", "attempt": 0,
                "not_started": True, "input_packet": redact_sidequest_packet(packet), "usage": None, "raw_output": "",
                "error": error, "provider_status": "not_started", "provider_error": None,
                "delivery": delivery_info("not_sent", "cancelled_before_adapter"),
                "narrator_contract": config.NARRATOR_CONTRACT},
                source="narrator", call_id=call_id, causation_id=trigger.get("event_id")))
        if trigger.get("type") in SETTLED_TRIGGERS:
            terminal = next((d for d in reversed(drafts) if d.get("type") == "beat.cancelled"), None)
            if terminal is None:
                terminal = ev.draft("beat.cancelled", {"call_id": call_id, "error": error},
                                    source="narrator", call_id=call_id)
                drafts.append(terminal)
            terminal["causation_id"] = trigger.get("event_id")
            terminal["payload"]["request_id"] = trigger.get("request_id")
            terminal["payload"]["delivery"] = (copy.deepcopy(records[-1]["payload"].get("delivery"))
                if records else delivery_info("not_sent", "cancelled_before_adapter"))
        return error

    # ── /input 之前的守门（宿主在落 player.action 前调）──
    def before_input(self, s, body):
        from .host import HostError
        if self.busy():
            cur = self.current
            raise HostError("BEAT_IN_PROGRESS", 409, "上一拍的叙述调用还没结束（可 POST /call/<id>/cancel）",
                            request_id=body.get("request_id"), call_id=cur["call_id"] if cur else None)
        confirms = body.get("confirms")
        if isinstance(confirms, dict) and confirms.get("proposal_id"):
            pid = confirms["proposal_id"]
            encounter = self._find_open_encounter(s, pid)
            if encounter is not None:
                if confirms.get("choice") not in ENCOUNTER_CHOICES:
                    raise HostError("VALIDATION", 422, "开战提议的 confirms.choice 必须是 begin / hold", request_id=body.get("request_id"))
                if confirms.get("choice") == "begin":
                    from .runtime_encounters import proposal_context
                    context = proposal_context(self.host, s, proposed=encounter)
                    if context["status"] != "supported":
                        raise HostError(context["reason_code"], 409, context["reason"],
                                        request_id=body.get("request_id"))
                return
            if confirms.get("choice") not in CHECK_CHOICES:
                raise HostError("VALIDATION", 422, "confirms.choice 必须是 roll / pass（检定提议）或 begin / hold（开战提议）",
                                request_id=body.get("request_id"))
            if self._find_open_proposal(s, pid) is None:
                raise HostError("VALIDATION", 422, f"没有这个待处理的提议：{pid}", request_id=body.get("request_id"))

    def _find_open_proposal(self, s, proposal_id):
        view = s.effective_view()
        hit = None
        for e in view:
            t = e.get("type"); pl = e.get("payload") or {}
            if t == "check.proposed" and pl.get("proposal_id") == proposal_id:
                hit = e
            elif t in ("check.resolved", "check.waived") and pl.get("proposal_id") == proposal_id:
                return None
        return hit

    def _find_open_encounter(self, s, proposal_id=None):
        """还在等 Ada 确认的开战提议：有效视图里的 encounter.proposed，之后既没开战（旧/新开战带它的 proposal_id）
        也没作废。给 proposal_id 就只找那一条；不给就取最近的一条。"""
        open_ = {}
        for e in s.effective_view():
            t = e.get("type"); pl = e.get("payload") or {}
            if t == "encounter.proposed":
                open_[pl.get("proposal_id")] = e
            elif t == "encounter.proposal_voided":
                open_.pop(pl.get("proposal_id"), None)
            elif t == "engine.combat" and pl.get("kind") == "encounter_started" and pl.get("proposal_id"):
                open_.pop(pl.get("proposal_id"), None)
            elif t == 'combat.runtime' and pl.get('kind') == 'combat_start' and pl.get('proposal_id'):
                open_.pop(pl['proposal_id'], None)
        if proposal_id is not None:
            return open_.get(proposal_id)
        return list(open_.values())[-1] if open_ else None

    # ── 挂点：player.action 落账后 ──
    def on_player_action(self, host, player_event):
        """确认提议的回答走同一个输入形状：检定 roll / pass → 结算后再出一拍；开战 begin / hold → 宿主落账、停住等输入，不调模型。
        等开战确认时来了别的输入：先记一条 held_by_ada（视同先不），再照常处理这条输入。"""
        if player_event.get("type") in SETTLED_TRIGGERS:
            # A settled result is not a new player answer to an old proposal.
            return self.start_beat(player_event)
        pl = player_event.get("payload") or {}
        confirms = pl.get("confirms")
        s = host.session
        pid = confirms.get("proposal_id") if isinstance(confirms, dict) else None
        pending = self._find_open_encounter(s)
        if pending is not None and (pid is None or pid != (pending.get("payload") or {}).get("proposal_id")):
            self._encounter_voided(s, pending, player_event, "held_by_ada", "等开战确认时收到别的输入，视同先不",
                                   request_suffix="held")
        selected = self._find_open_encounter(s, pid) if pid else None
        if selected is not None:
            self._resolve_encounter(s, player_event, selected, confirms.get("choice"))
            return None
        if pid:
            self._resolve_confirm(s, player_event, confirms)
        return self.start_beat(player_event)

    def _encounter_voided(self, s, proposed, player_event, reason, detail, request_suffix):
        pp = proposed.get("payload") or {}
        return self.host._commit(s, [ev.draft("encounter.proposal_voided", {
            "proposal_id": pp.get("proposal_id"), "reason": reason, "derived_by": "host", "proposal": pp, "detail": detail},
            source="narrator", call_id=proposed.get("call_id"), causation_id=player_event.get("event_id"))],
            request_id=f"{player_event.get('request_id')}:{request_suffix}", state_changed=False,
            beat_id=player_event.get("beat_id"), snapshot=False)

    def _resolve_encounter(self, s, player_event, proposed, choice):
        """Settle the confirmation before returning to player input."""
        if choice == "begin":
            return self._begin_encounter(s, proposed, player_event)["events"]
        pp = proposed.get("payload") or {}
        label = pp.get("label") or ""
        envs = self._encounter_voided(s, proposed, player_event, "held_by_ada", "玩家选了先不", request_suffix="hold")
        await_pl = {"reason": "none", "detail": f"先不开战：{label}", "awaiting": "ada"}
        await_pl.update({"ui_state": "awaiting_input", "derived_by": "host"})
        return envs + self.host._commit(s, [ev.draft("await.input", await_pl, source="narrator", causation_id=player_event.get("event_id"))],
                                        request_id=f"{player_event.get('request_id')}:encounter_await", state_changed=False,
                                        beat_id=player_event.get("beat_id"))

    def _resolve_confirm(self, s, player_event, confirms):
        """提议检定的闭环：roll → 引擎检定（origin=narrator_proposal）；pass → check.waived。
        战斗中且轮到她时，结算之后宿主 combat/advance（她的回合算用掉），再出一拍。"""
        proposed = self._find_open_proposal(s, confirms["proposal_id"])
        if proposed is None:
            return
        pp = proposed["payload"]
        validator = Validator({"state_slice": {"party": [{"name": name} for name in party_contract.party_order(s.state)],
                                               "party_slots": {"primary": party_contract.primary_actor(s.state)}}})
        actor = validator.actor_name(pp["actor"]) or pp["actor"]
        if confirms["choice"] == "roll":
            self.host.run_engine_op(s, "primitive/propose_check", {
                "actor": actor, "key": pp["key"], "dc": pp["dc"], "kind": pp.get("kind", "check"),
                "mode": pp.get("mode"), "context": pp.get("context"),
                "origin": "narrator_proposal", "proposal_id": pp["proposal_id"]},
                request_id=f"{player_event['request_id']}:roll", causation_id=proposed["event_id"])
        else:
            self.host._commit(s, [ev.draft("check.waived", {"proposal_id": pp["proposal_id"], "treated_as": "success"},
                                           source="player", causation_id=proposed["event_id"])],
                              request_id=f"{player_event['request_id']}:waive", state_changed=False)
        # 战斗中自由落笔引出的检定：掷完 / 直接过即算她这一回合用掉，宿主接着推进到再轮到她或战斗结束（决策 §13.1；暂定）
        cb = s.state.get("combat") or {}
        if cb.get("active") and cb.get("awaiting") == actor:
            self.host.run_engine_op(s, "combat/advance", {}, request_id=f"{player_event['request_id']}:advance",
                                    causation_id=player_event.get("event_id"))

    # ── 发起一拍 ──
    def next_attempt_group(self, s, trigger_event):
        """Next actor group for the same trigger, never reused with an existing journal."""
        base = f"beat:{trigger_event.get('event_id') or trigger_event.get('request_id')}:g:"
        groups = set()
        try:
            for row in self.host.model_attempt_entries(s, owner="narrator"):
                key = (row.get("binding") or {}).get("operation_key") or ""
                if key.startswith(base):
                    suffix = key[len(base):]
                    if suffix.isdigit():
                        groups.add(int(suffix))
        except Exception as exc:
            self.log.warning("actor attempt-group lookup unavailable: %s", exc)
        return (max(groups) if groups else 1) + 1

    def continue_beat(self, trigger_event, *, frozen_retry=False):
        """Resume the same suspended beat without replaying input or confirms."""
        s = self.host.session
        if s is None:
            from .host import HostError
            raise HostError("NO_GAME_OPEN", 409, "请先打开一份手札")
        packet = None
        if frozen_retry:
            record = next((e.get('payload') or {} for e in reversed(s.effective_view())
                if e.get('type') == 'model.call_recorded' and e.get('causation_id') == trigger_event.get('event_id')
                and (e.get('payload') or {}).get('purpose') == 'beat'
                and (e.get('payload') or {}).get('input_packet')), None)
            if record is not None:
                packet = copy.deepcopy(record['input_packet'])
                if getattr(self.host, "sidequest", None) is not None:
                    packet = self.host.sidequest.rehydrate_packet(s, packet)
                packet['style_replay'] = narrative_style.restore_historical(self.host, s, record, packet)
        return self.start_beat(trigger_event, packet=packet,
                               attempt_group=self.next_attempt_group(s, trigger_event))

    def start_beat(self, trigger_event, packet=None, attempt_group=1):
        host = self.host
        s = host.session
        if trigger_event.get("type") in (*SETTLED_TRIGGERS, OPENING_REQUEST) and not host.actor_trigger_allowed(s, trigger_event):
            from .host import HostError
            raise HostError("ACTION_SOURCE_CHANGED", 409, "原行动结果已失效或已承接，不另起正文。")
        with self._lock:
            if self.current is not None:
                from .host import HostError
                raise HostError("BEAT_IN_PROGRESS", 409, "已有调用在进行", call_id=self.current["call_id"])
            call_id = s.next_id("call")
            token = CancelToken()
            self.current = {"call_id": call_id, "beat_id": trigger_event.get("beat_id"), "token": token,
                            "started_at": time.time(), "thread": None, "session": s, "branch_id": s.branch_id,
                            "request_id": trigger_event.get("request_id"),
                            "operation_key": f"beat:{trigger_event.get('event_id') or trigger_event.get('request_id')}:g:{attempt_group}"}
            if trigger_event.get("type") in (*SETTLED_TRIGGERS, OPENING_REQUEST):
                self.current["action_trigger"] = copy.deepcopy(trigger_event)
        if trigger_event.get("type") == "action.narration_requested":
            try:
                host._commit(s, [ev.draft("action.narration_started", {
                    "receipt_event_ids": list((trigger_event.get("payload") or {}).get("receipt_event_ids") or []),
                    "call_id": call_id}, source="narrator", call_id=call_id, causation_id=trigger_event["event_id"])],
                    request_id=f"{trigger_event.get('request_id')}:{call_id}:started", state_changed=False,
                    beat_id=trigger_event.get("beat_id"), snapshot=False)
            except Exception:
                with self._idle:
                    self.current = None
                    self._idle.notify_all()
                raise
        args = (s, trigger_event, call_id, token, packet, attempt_group)
        try:
            host._push_frame({"frame": "call.status", "call_id": call_id, "status": "running", "elapsed_ms": 0})
            if self.run_in_thread:
                th = threading.Thread(target=self._run_beat, args=args, name=f"narrator-{call_id}", daemon=True)
                with self._lock:
                    self.current["thread"] = th
                th.start()
        except Exception:
            if trigger_event.get("type") in SETTLED_TRIGGERS:
                with self._idle:
                    if self.current and self.current.get("call_id") == call_id:
                        self.current = None
                        self._idle.notify_all()
                host._commit(s, [ev.draft("beat.failed", {"call_id": call_id, "error_kind": "actor_start_failed",
                    "detail": "行动已保存，本次叙述尚未启动；可仅重试正文。",
                    "delivery": delivery_info("not_sent", "actor_not_started"), "request_id": trigger_event.get("request_id")},
                    source="narrator", call_id=call_id, causation_id=trigger_event["event_id"])],
                    request_id=f"{trigger_event.get('request_id')}:{call_id}:start-failed", state_changed=False,
                    beat_id=trigger_event.get("beat_id"), snapshot=False)
            raise
        if not self.run_in_thread:
            self._run_beat(*args)
        return call_id

    def _finish(self, call_id, status, error=None, events=None, suspension=None, continuation=None):
        with self._idle:
            self.last_result = {"call_id": call_id, "status": status, "error": error, "events": events or [],
                                "suspension": suspension}
            self.current = None
            self._actor_continuing = continuation is not None
            self._idle.notify_all()
        if continuation is not None:
            try:
                with self.host.lock:
                    session, trigger = continuation['session'], continuation['trigger']
                    if (self.host.session is session and not self.host.closing and not self.host.shutting_down
                            and self.host.actor_actions.original(session, trigger['event_id']) is not None):
                        self.continue_beat(trigger)
            finally:
                with self._idle:
                    self._actor_continuing = False
                    self._idle.notify_all()
            return
        # A legacy beat can have occupied the single slot when the round
        # settled. Recheck only after releasing the narrator mutex.
        with self.host.lock:
            if self.host.session is not None and self.host.session.storage_pending is None:
                self.on_runtime_change(self.host.session)
                try:
                    self.host.action_story.start_pending(self.host.session)
                except Exception:
                    self.log.warning("settled action narration remains pending", exc_info=True)
        upstream = getattr(self.host, "director_v2", None)
        if suspension is not None and upstream is not None:
            try:
                upstream.on_actor_suspended(suspension.get("session"), suspension.get("trigger"),
                                            suspension.get("request"))
            except Exception:
                self.log.error("director suspension handoff failed\n%s", traceback.format_exc())

    def _run_beat(self, s, trigger_event, call_id, token, packet, attempt_group):
        host = self.host
        t_start = time.time()
        drafts = []
        final_status, final_error, out_events = "failed", None, []
        suspended_request = None
        action_continuation = None
        retrieval_diag = None
        plan = None
        attempts, previous_claim, retry_reason = [], None, None
        call_branch = (self.current or {}).get("branch_id")
        try:
            with host.lock:
                adapter = self.current_adapter()
                if hasattr(host, "party_dir"):
                    self.prompts.load_party(host.party_dir())
                if packet is None:
                    packet = self.packets.build(s, trigger_event, call_id, attempt_group)
                    from . import memory_retrieval
                    plan = memory_retrieval.prepare(host, s, packet, runtime=False)
                else:
                    # 重生成保留原冻结表达、事实、骰子与检索，只换调用身份。
                    packet["call_id"] = call_id
                    packet["idempotency_key"] = f"{s.game_id}:{s.branch_id}:{packet.get('at_seq')}:beat:{attempt_group}"
                    packet = host.actor_actions.decorate_packet(s, trigger_event, packet)
                    retrieval_diag = {"ok": True, "query_state": "reused_input_packet",
                                      "reused_input_packet": True, "items": len(packet.get("retrieved") or [])}
                engine_pending = engine_check_pending(packet)
            abort = None
            if plan is not None:
                qres = memory_retrieval.query(plan, token)
                with host.lock:
                    if token.cancelled:
                        abort = ("cancelled", {"kind": "cancelled", "detail": "记忆检索已取消"})
                    else:
                        outcome = memory_retrieval.finalize(host, s, packet, plan, qres)
                        if not outcome.get("ok"):
                            abort = (("cancelled" if outcome.get("reason") == "cancelled" else "dropped"),
                                     {"kind": outcome.get("reason") or "context_changed",
                                      "detail": "记忆检索上下文已失效，本拍不写"})
                        else:
                            retrieval_diag = outcome
            if abort is not None:
                final_status, final_error = abort
                if final_status == "cancelled":
                    with host.lock:
                        self._claim_settlement(call_id, token)
                        if host.session is s:
                            final_error = self._cancel_record(drafts, call_id, trigger_event, packet)
                            out_events = host._commit(s, drafts,
                                request_id=f"{trigger_event.get('request_id')}:{call_id}",
                                state_changed=False, beat_id=trigger_event.get("beat_id"))
                elif trigger_event.get("type") in SETTLED_TRIGGERS:
                    with host.lock:
                        if host.session is s and s.branch_id == call_branch:
                            out_events = host._commit(s, [ev.draft("beat.failed", {
                                "call_id": call_id, "error_kind": "context_changed",
                                "detail": "行动已保存，本次叙述材料未就绪；可继续原结果的正文。",
                                "delivery": delivery_info("not_sent", "retrieval_context_changed"),
                                "request_id": trigger_event.get("request_id")}, source="narrator",
                                call_id=call_id, causation_id=trigger_event.get("event_id"))],
                                request_id=f"{trigger_event.get('request_id')}:{call_id}",
                                state_changed=False, beat_id=trigger_event.get("beat_id"))
            else:
                system_text, user_text, blocks = self.prompts.render(packet, model=getattr(adapter, "model", None))
                prompt_sha = rendered_sha256(system_text, user_text)
                user_now = user_text
                attempt = 0
                repair_left, transport_left = self.repair_retries, self.transport_retries
                clean = report = None
                backoff = config.MODEL_RETRY_BACKOFF_S
                while True:
                    if not self._claim_attempt(call_id, token, attempt + 1):
                        final_status = "cancelled"
                        final_error = self._cancel_record(drafts, call_id, trigger_event, packet)
                        break
                    attempt += 1
                    req = ModelRequest(provider=adapter.provider, model=getattr(adapter, "model", None) or "",
                                       system=system_text, user=user_now, idempotency_key=packet["idempotency_key"],
                                       attempt=attempt, cancel_token=token,
                                       key_ref=getattr(adapter, "key_ref", None),              # 只有名字；值由适配器现取（契约 5 §6.3）
                                       system_stable_len=blocks.get("stable_prefix_chars"))    # 缓存断点（决策 §10）
                    prepare_request(adapter, req)
                    prompt_sha = rendered_sha256(system_text, user_now)
                    from .sidequest_service import redact_sidequest_packet
                    safe_packet = redact_sidequest_packet(packet)
                    claim = self._reserve_model_call(s, call_id, token, req, packet,
                        {"call_id": call_id, "input_packet": safe_packet, "prompt_rendered_sha256": prompt_sha,
                         "prompt_blocks": blocks}, previous_claim, retry_reason)
                    res = self._adapter_call(adapter,
                        req,
                        on_delta=lambda text: host._push_frame({"frame": "call.delta", "call_id": call_id, "text": text}),
                        on_progress=lambda ms: host._push_frame({"frame": "call.status", "call_id": call_id, "status": "running", "elapsed_ms": ms}))
                    rec = {"call_id": call_id, "purpose": "beat", "provider": adapter.provider,
                           "model": res.model or getattr(adapter, "model", None) or "",
                           "idempotency_key": packet["idempotency_key"], "attempt": attempt,
                           "input_packet": safe_packet, "prompt_rendered_sha256": prompt_sha, "prompt_blocks": blocks,
                           "raw_output": res.raw_text, "status": res.status, "parsed_ok": False,
                           "validation": None, "usage": res.usage, "latency_ms": res.latency_ms,
                           "provider_request_id": res.provider_request_id, "error": res.error,
                           "narrator_contract": packet.get("narrator_contract") or config.NARRATOR_CONTRACT, "delivery": delivery_of(res),
                           "provider_status": res.status, "provider_error": copy.deepcopy(res.error),
                           "provider_meta": copy.deepcopy(res.provider_meta)}
                    if retrieval_diag is not None:
                        rec["retrieval"] = retrieval_diag
                    drafts.append(ev.draft("model.call_recorded", rec, source="narrator", call_id=call_id,
                                           causation_id=trigger_event.get("event_id")))
                    item = {"claim": claim, "result": res, "index": len(drafts) - 1}
                    attempts.append(item)
                    if res.status == "ok":
                        try:
                            parsed = parse_output(res.raw_text)
                            rec["parsed_ok"] = True
                            v = Validator(packet, engine_check_pending=engine_pending)
                            clean = v.run(parsed)
                            report = v.report
                            rec["validation"] = report
                            final_status = ('action_proposed' if clean.get('action_proposal') else
                                            "suspended" if clean.get("suspended") else "ok")
                            break
                        except InvalidOutput as exc:
                            rec["status"] = "invalid_output"
                            rec["validation"] = {"passed": False, "errors": [str(exc)], "voided": [], "dropped": [], "fixed": []}
                            rec["error"] = {"kind": "schema", "detail": str(exc)}
                            if repair_left > 0 and not token.cancelled:
                                self._store_model_call(s, item, drafts)
                                previous_claim, retry_reason = claim, "repair"
                                repair_left -= 1
                                user_now = user_text + "\n\n" + REPAIR_HINT.format(exc=exc)
                                continue
                            final_status, final_error = "failed", {"kind": "invalid_output", "detail": str(exc)}
                            break
                    if res.status == "cancelled":
                        final_status, final_error = "cancelled", res.error
                        break
                    if can_retry(res) and transport_left > 0 and not token.cancelled:
                        self._store_model_call(s, item, drafts)
                        previous_claim, retry_reason = claim, "transport_retry"
                        transport_left -= 1
                        if token.wait(backoff):
                            final_status, final_error = "cancelled", {"kind": "cancelled", "detail": "退避期间取消"}
                            break
                        backoff *= 2
                        continue
                    final_status = "failed"
                    final_error = ({"kind": "outcome_unknown", "detail": "模型可能已完成或计费，结果未知。可查询原请求；重新生成会另开请求。"}
                                   if delivery_of(res)["state"] == "outcome_unknown" else
                                   res.error or {"kind": "server", "detail": "未知失败"})
                    break
                # 入账
                with host.lock:
                    cancelled = self._claim_settlement(call_id, token)
                    if cancelled:
                        final_status = "cancelled"
                        final_error = self._cancel_record(drafts, call_id, trigger_event, packet)
                    if host.session is not s or s.branch_id != call_branch:
                        for item in attempts:
                            if not item.get("stored"):
                                drafts[item["index"]]["payload"]["delivery_status"] = "context_changed"
                            self._store_model_call(s, item, drafts)
                        self.log.warning("call %s 完成时局已关闭，录制未入账", call_id)
                        final_status = "dropped"
                    elif (not host.actor_trigger_allowed(s, trigger_event)
                          or not action_story.sources_valid(s, packet)
                          or not host.actor_actions.sources_valid(s, trigger_event, packet)
                          or plan is not None and not memory_retrieval.binding_valid(host, s, plan)):
                        self.log.warning("call %s 提交前记忆绑定已失效，丢弃", call_id)
                        final_status = "dropped"
                        final_error = {"kind": "context_changed", "detail": "原行动结果或记忆来源已失效"}
                        # A provider request already happened. In the same
                        # original Session/branch, retain its actual audit only;
                        # stale prose and actions have no permission to commit.
                        for item in attempts:
                            if not item.get("stored"):
                                drafts[item["index"]]["payload"]["delivery_status"] = "context_changed"
                            self._store_model_call(s, item, drafts)
                        if (plan is None or plan.get("session") is s and plan.get("game_id") == s.game_id
                                and plan.get("branch_id") == s.branch_id):
                            audits = [copy.deepcopy(d) for d in drafts if d.get("type") == "model.call_recorded"]
                            for audit in audits:
                                if not audit["payload"].get("model_attempt_id"):
                                    audit["payload"]["delivery_status"] = "context_changed"
                            if packet.get("action_receipts"):
                                audits.append(ev.draft("beat.failed", {"call_id": call_id, "error_kind": "context_changed",
                                    "detail": "行动已保存，叙述所依材料已变化；原结果不重新结算。",
                                    "request_id": trigger_event.get("request_id"),
                                    "delivery": delivery_of(attempts[-1]["result"]) if attempts else None},
                                    source="narrator", call_id=call_id, causation_id=trigger_event.get("event_id")))
                            if audits:
                                out_events = host._commit(s, audits,
                                    request_id=f"{trigger_event.get('request_id')}:{call_id}",
                                    state_changed=False, beat_id=trigger_event.get("beat_id"),
                                    scene_id=(packet.get("state_slice") or {}).get("presence", {}).get("scene_id"),
                                    snapshot=False)
                                self._mark_model_calls(s, attempts, out_events)
                    else:
                        if final_status == "ok":
                            self._live_encounter_check(s, clean, report, engine_pending)
                        for item in attempts:
                            self._store_model_call(s, item, drafts)
                        facts_state = None
                        if final_status == "ok":
                            facts, facts_state = self._record_facts(s, packet, clean, trigger_event, call_id)
                            drafts += self._narration_drafts(s, packet, clean, report, call_id, trigger_event,
                                                             director_request=clean.get("director_request"))
                            drafts.extend(facts)
                        elif final_status == "suspended":
                            request_draft = self._director_request_draft(
                                s, packet, clean.get("director_request"), trigger_event, call_id,
                                rendered_event_id=None)
                            if request_draft is not None:
                                drafts.append(request_draft)
                                suspended_request = copy.deepcopy(request_draft["payload"])
                        elif final_status == 'action_proposed':
                            drafts.append(host.actor_actions.request_draft(s, trigger_event, clean['action_proposal'], call_id))
                        elif final_status == "failed":
                            drafts.append(ev.draft("beat.failed", {"call_id": call_id, "error_kind": final_error.get("kind"),
                                                                   "detail": final_error.get("detail"), "ui_state": "error",
                                                                   "derived_by": "host", "request_id": trigger_event.get("request_id"),
                                                                   "delivery": delivery_of(attempts[-1]["result"]) if attempts else None}, source="narrator", call_id=call_id,
                                                   causation_id=trigger_event.get("event_id")))
                        if facts_state is not None:
                            s.state = facts_state
                        out_events = host._commit(s, drafts, request_id=f"{trigger_event.get('request_id')}:{call_id}",
                                                  state_changed=facts_state is not None, beat_id=trigger_event.get("beat_id"))
                        self._mark_model_calls(s, attempts, out_events)
                        if final_status == 'action_proposed':
                            requested = next(row for row in out_events if row['type'] == 'actor.action_requested')
                            drafts = []  # The actual model audit is already durable.
                            outcome = host.actor_actions.execute(s, trigger_event, requested, call_id)
                            if outcome['status'] in ('committed', 'not_started'):
                                result_event = next(row for row in reversed(s.effective_view())
                                    if row['type'] == 'actor.action_result' and row['payload']['request_id'] == requested['payload']['request_id'])
                                action_continuation = host.actor_actions.continuation(s, trigger_event, result_event['event_id'])
                            final_status = 'action_continue' if action_continuation is not None else 'action_waiting'
                        upstream = getattr(host, "director_v2", None)
                        if upstream is not None and final_status == "ok":
                            narration = next((e for e in out_events
                                              if e.get("type") == "narration.rendered"), None)
                            if narration is not None:
                                try:
                                    upstream.note_formal_beat(s, trigger_event, packet, narration)
                                except Exception:
                                    self.log.warning("director probe scheduling failed", exc_info=True)
        except Exception as exc:
            self.log.error("narrator call %s 内部错误\n%s", call_id, traceback.format_exc())
            if getattr(exc, "code", None) in ("SAVE_PENDING", "MODEL_ATTEMPT_SAVE_PENDING", "MODEL_AUDIT_PENDING"):
                # A durable prefix may already exist. Only local recovery may
                # complete it; never append these model drafts a second time.
                final_status, final_error = "save_pending", {"kind": "save_pending", "detail": str(exc)}
                return
            if getattr(exc, "code", None) == "MODEL_CALL_CANCELLED":
                final_status, final_error = "cancelled", {"kind": "cancelled", "detail": "调用前已取消或上下文变化"}
                with host.lock:
                    self._claim_settlement(call_id, token)
                    if host.session is s and s.branch_id == call_branch:
                        self._cancel_record(drafts, call_id, trigger_event, packet)
                        for item in attempts:
                            self._store_model_call(s, item, drafts)
                        out_events = host._commit(s, drafts, request_id=f"{trigger_event.get('request_id')}:{call_id}",
                                                  state_changed=False, beat_id=trigger_event.get("beat_id"))
                        self._mark_model_calls(s, attempts, out_events)
                return
            final_status, final_error = "failed", {"kind": "internal", "detail": (
                "行动已保存，本次叙述未完成；请从原回执继续正文。" if trigger_event.get("type") in SETTLED_TRIGGERS
                else f"{type(exc).__name__}: {exc}")}
            try:
                with host.lock:
                    for item in attempts:
                        self._store_model_call(s, item, drafts)
                    if host.session is s and s.branch_id == call_branch:
                        out_events = host._commit(s, drafts + [ev.draft("beat.failed", {"call_id": call_id, "error_kind": "internal",
                                                                                         "detail": final_error["detail"], "ui_state": "error",
                                                                                         "derived_by": "host",
                            **({"request_id": trigger_event.get("request_id"),
                                "delivery": delivery_of(attempts[-1]["result"]) if attempts else delivery_info("not_sent", "actor_preparation_failed")}
                               if trigger_event.get("type") in SETTLED_TRIGGERS else {})}, source="narrator", call_id=call_id,
                                                                         causation_id=trigger_event.get("event_id"))],
                                                  request_id=f"{trigger_event.get('request_id')}:{call_id}", state_changed=False,
                                                  beat_id=trigger_event.get("beat_id"))
                        self._mark_model_calls(s, attempts, out_events)
            except Exception:
                self.log.error("narrator call %s 失败事件也没写进去\n%s", call_id, traceback.format_exc())
        finally:
            suspension = None
            if final_status == "suspended" and isinstance(suspended_request, dict):
                suspension = {"session": s, "trigger": trigger_event,
                              "request": suspended_request}
            host._push_frame({"frame": "call.status", "call_id": call_id,
                              "status": {"ok": "done", "action_continue": "done", "action_waiting": "done", "cancelled": "cancelled", "dropped": "dropped",
                                         "suspended": "suspended"}.get(final_status, "failed"),
                              "elapsed_ms": int((time.time() - t_start) * 1000),
                              "error": final_error})
            self._finish(call_id, final_status, final_error, out_events, suspension=suspension, continuation=action_continuation)

    def _narration_drafts(self, s, packet, clean, report, call_id, trigger_event, director_request=None):
        cause = trigger_event.get("event_id")
        mk = lambda t, pl: ev.draft(t, pl, source="narrator", call_id=call_id, causation_id=cause)
        # 提议改用宿主分配的 id，模型给的留作 model_proposal_id；同步改进 narration.rendered 存的版本
        accepted = []
        for pr in clean["check_proposals"]:
            pid = s.next_id("cp")
            accepted.append({**pr, "proposal_id": pid, "model_proposal_id": pr["proposal_id"]})
        clean["check_proposals"] = accepted
        if clean.get("time_skip_proposal"):
            ts = clean["time_skip_proposal"]
            clean["time_skip_proposal"] = {**ts, "proposal_id": s.next_id("tp"), "model_proposal_id": ts["proposal_id"]}
        if clean.get("encounter_proposal"):
            ep = clean["encounter_proposal"]
            clean["encounter_proposal"] = {**ep, "proposal_id": s.next_id("en"), "model_proposal_id": ep["proposal_id"]}
        constraints = packet.get("active_constraints") or []
        direction = packet.get("direction") if isinstance(packet.get("direction"), dict) else {}
        director_guidance = packet.get("director_guidance") if isinstance(packet.get("director_guidance"), dict) else {}
        director_reply = packet.get("director_reply") if isinstance(packet.get("director_reply"), dict) else {}
        materials = {"brief_id": None,
                     "constraint_ids": [c.get("constraint_id") for c in constraints],
                     "symbol_import_ids": [(c.get("source") or {}).get("event_id") for c in constraints
                                           if (c.get("source") or {}).get("type") == "symbol.imported" and (c.get("source") or {}).get("event_id")],
                     "direction_id": direction.get("direction_id"),
                     "direction_revision": direction.get("direction_revision")}
        if packet.get("narrator_contract") == config.NARRATOR_CONTRACT_V2:
            materials.update({
                "director_guidance_id": director_guidance.get("guidance_id"),
                "director_guidance_revision": director_guidance.get("guidance_revision"),
                "director_reply_task_id": director_reply.get("task_id"),
                "director_contract": packet.get("director_contract"),
            })
        rendered = {"call_id": call_id, "mode": "beat", "prose": clean["prose"], "stop": clean["stop"], "materials": materials,
                    "register": packet["register"], "next_register": clean["next_register"], "options": clean["options"],
                    "action_suggestions": clean["action_suggestions"], "check_proposals": accepted,
                    "time_skip_proposal": clean["time_skip_proposal"], "encounter_proposal": clean.get("encounter_proposal"),
                    "npc_lines": clean["npc_lines"],
                    "env_changes": clean["env_changes"], "new_facts": clean["new_facts"], "nothing_happened": False,
                    "sidequest_signal": None, "sidequest_trigger": None}
        if packet.get("action_receipts"):
            rendered["action_receipt_ids"] = [row["event_id"] for row in packet["action_receipts"]]
        if packet.get('scene_opening'):
            rendered['opening_request_id'] = packet['scene_opening']['opening_request_id']
            rendered['scene_opening_source'] = copy.deepcopy(packet['scene_opening'])
        if "speech" in clean:
            rendered["speech"] = clean["speech"]
        drafts = [mk("narration.rendered", rendered)]
        for ln in clean["npc_lines"]:
            drafts.append(mk("npc.line", ln))
        for ec in clean["env_changes"]:
            drafts.append(mk("env.changed", {"description": ec["description"], "mechanical": False, "prose_span": ec["prose_span"]}))
        for pr in accepted:
            drafts.append(mk("check.proposed", pr))
        for vd in report.get("voided") or []:
            drafts.append(mk("check.proposal_voided", {"proposal_id": vd["proposal_id"], "reason": vd["reason"],
                                                       "treated_as": vd.get("treated_as"), "derived_by": "host",
                                                       "proposal": vd.get("proposal")}))
        if clean.get("time_skip_proposal"):
            drafts.append(mk("time.skip_proposed", clean["time_skip_proposal"]))
        if clean.get("encounter_proposal"):
            drafts.append(mk("encounter.proposed", clean["encounter_proposal"]))
        for vd in report.get("encounter_voided") or []:
            vpl = {"proposal_id": vd["proposal_id"], "reason": vd["reason"], "derived_by": "host", "proposal": vd.get("proposal")}
            if vd.get("detail"):
                vpl["detail"] = vd["detail"]
            drafts.append(mk("encounter.proposal_voided", vpl))
        await_pl = {"reason": clean["stop"]["reason"], "detail": clean["stop"]["detail"], "awaiting": clean["stop"]["awaiting"],
                    "ui_state": "awaiting_input", "derived_by": "host"}
        if clean["stop"].get("slot"):
            await_pl["slot"] = clean["stop"]["slot"]
        cb_live = s.state.get("combat") or {}
        if cb_live.get("active") and cb_live.get("awaiting"):
            turn = {"round": int(cb_live.get("round", 0) or 0), "actor": cb_live.get("awaiting")}
            clean["stop"]["turn"] = turn
            await_pl["turn"] = turn
        if clean.get("encounter_proposal") and clean["stop"]["awaiting"] == "encounter":
            ep = clean["encounter_proposal"]
            await_pl.update({"proposal_id": ep["proposal_id"], "label": ep.get("label"), "mode": ep.get("mode")})
        drafts.append(mk("await.input", await_pl))
        if director_request is not None and drafts[0].get("type") == "narration.rendered":
            drafts[0]["event_id"] = ev.new_ulid()
            request_draft = self._director_request_draft(
                s, packet, director_request, trigger_event, call_id,
                rendered_event_id=drafts[0]["event_id"])
            if request_draft is not None:
                drafts.append(request_draft)
        return drafts

    def _record_facts(self, s, packet, clean, trigger, call_id):
        presence = (packet.get("state_slice") or {}).get("presence") or {}
        if not clean.get("new_facts") or presence.get("scene_id") != s.scene.get("scene_id"):
            return [], None
        work = copy.deepcopy(s.state)
        ctx = self.host._op_context(s)
        campaign = work.get("campaign") or {}
        location = campaign.get("location")
        for fact in clean["new_facts"]:
            same = next((row for row in campaign.get("facts") or [] if isinstance(row, dict)
                         and row.get("location_id") == location
                         and all(row.get(key) == value for key, value in fact.items())), None)
            if same is None:
                ledger.record_fact(work, fact, ctx)
        for draft in ctx.events:
            draft["causation_id"] = trigger.get("event_id")
            draft["call_id"] = call_id
        return ctx.events, work if ctx.events else None

    def _director_request_draft(self, s, packet, request, trigger_event, call_id, rendered_event_id):
        """A saved actor request is committed only after the formal prose (or as
        the legal no-prose suspension). Host binds all identities."""
        if not isinstance(request, dict):
            return None
        presence = (packet.get("state_slice") or {}).get("presence") or {}
        payload = {"schema": "director-request/2", "request_id": s.next_id("drq"),
                   "client_request_id": None, "requested_by": "actor",
                   "timing": request.get("timing"), "issue": request.get("issue"),
                   "change_refs": list(request.get("change_refs") or []),
                   "guidance_ref": request.get("guidance_ref"), "question": request.get("question"),
                   "trigger_event_id": trigger_event.get("event_id"),
                   "beat_id": trigger_event.get("beat_id"),
                   "scene_id": presence.get("scene_id"), "call_id": call_id,
                   "source_event_id": rendered_event_id, "needs_material": False}
        return ev.draft("director.request_saved", payload, source="narrator", call_id=call_id,
                        causation_id=trigger_event.get("event_id"), payload_v=2)

    # ── 遭遇提议：落账前的实时核对、确认后的开战（决策 §5.4；契约 3 §4.3-5）──
    @staticmethod
    def _live_reason(s, foe_index):
        live = engine_ops.state_slice(s.state, ("combat", "cast"), revision=s.revision, scene=s.scene)
        if live["combat"]["active"]:
            return "combat_active", "战斗正在进行"
        if foe_index not in {g.get("index") for g in live["cast"]["potential_foes"]}:
            return "unknown_or_engaged", "这一组已经开过战，或已不在当前地点的潜在敌情里"
        return None, None

    def _live_encounter_check(self, s, clean, report, engine_pending):
        """校验器按输入包判（确定性）；落账前再对一次实时引擎状态（重新生成用的是旧输入包，那组可能已经开过、打完了）。
        核对不过 → 这条提议改记作废（detail 写"落账前核对"），停点退回：等开战确认 → 等 Ada，`check_or_engine` 没有别的待办 → `none`。"""
        ep = clean.get("encounter_proposal")
        if not ep:
            return
        reason, why = self._live_reason(s, ep["foe_index"])
        if reason is None:
            return
        report.setdefault("encounter_voided", []).append({"proposal_id": ep["proposal_id"], "reason": reason, "proposal": ep,
                                                          "detail": f"落账前核对：{why}"})
        report.setdefault("fixed", []).append({"what": "encounter_proposal", "detail": f"落账前核对不过（{reason}）→ 作废，停点退回"})
        clean["encounter_proposal"] = None
        st = clean["stop"]
        if st.get("awaiting") == "encounter":
            st["awaiting"] = "ada"
        if st.get("reason") == "check_or_engine" and not clean.get("check_proposals") and not engine_pending:
            st["reason"] = "none"
        st["detail"] = f"开战提议作废（{reason}）"

    def _begin_encounter(self, s, proposed, player_event, *, player_draft=None):
        from .host import HostError
        from .runtime_encounters import proposal_context
        context = proposal_context(self.host, s, proposed=proposed)
        request_id = player_event["request_id"]
        if context["status"] != "supported":
            raise HostError(context["reason_code"], 409, context["reason"], request_id=request_id)
        pp = proposed["payload"]

        def awaiting(work, result):
            combat = work["combat"]
            payload = {"reason": "check_or_engine" if combat.get("active") else "none",
                       "detail": f"遭遇：{result['label']}", "awaiting": "ada",
                       "ui_state": "awaiting_input", "derived_by": "host"}
            if combat.get("awaiting"):
                payload["turn"] = {"round": combat["round"], "actor": combat["awaiting"]}
            return [ev.draft("await.input", payload, source="narrator", causation_id=player_event["event_id"])]

        args = {key: pp[key] for key in ("foe_index", "encounter_id", "proposal_id") if key in pp}
        return self.host.run_engine_op(s, "combat/begin", args,
            request_id=request_id if player_draft else f"{request_id}:begin",
            causation_id=proposed["event_id"], cause="proposal_confirmed",
            head_drafts=[player_draft] if player_draft else (), tail=awaiting)

    # ── 重新生成（契约 2 §6.2）──
    def regenerate(self, s, body):
        from .host import HostError
        request_id = body.get("request_id")
        target_id = body.get("target_event_id")
        if self.busy():
            raise HostError("BEAT_IN_PROGRESS", 409, "有调用在进行", request_id=request_id, call_id=self.current["call_id"])
        view = s.effective_view()
        target = next((e for e in view if e.get("event_id") == target_id), None)
        if target is None:
            raise HostError("TARGET_NOT_VOIDABLE", 409, "目标事件不在有效视图里", request_id=request_id)
        if (target.get("payload") or {}).get("runtime_round"):
            raise HostError("RUNTIME_NARRATIVE_RETRY", 409,
                            "战斗轮次请使用阅读面板的重试正文；已呈现的轮次保留原记录。", request_id=request_id)
        t = target.get("type")
        action_trigger = next((e for e in view if e.get("event_id") == target.get("causation_id")
                               and e.get("type") in SETTLED_TRIGGERS), None)
        if action_trigger is not None:
            self.host.action_story.require_idle(s)
        if (action_trigger is not None and (target.get("payload", {}).get("delivery") or {}).get("state") == "outcome_unknown"
                and body.get("confirm_unknown") is not True):
            raise HostError("MODEL_OUTCOME_UNKNOWN", 409, "行动已生效；请先查询原叙述，新调用可能再次计费。")
        if t == "narration.rendered":
            later = [e for e in view if e.get("type") == "narration.rendered" and int(e["seq"]) > int(target["seq"])]
            if later:
                raise HostError("TARGET_NOT_VOIDABLE", 409, "后面还有拍，先撤后续拍再重写这一拍", request_id=request_id)
            call_id = target.get("call_id")
            resolved = {(e.get("payload") or {}).get("proposal_id") for e in view if e.get("type") in ("check.resolved", "check.waived")}
            confirmed_skips = set()
            begun = {e.get("causation_id") for e in view
                     if (e.get("type") == "engine.combat" and (e.get("payload") or {}).get("kind") == "encounter_started")
                     or (e.get('type') == 'combat.runtime' and (e.get('payload') or {}).get('kind') == 'combat_start'
                         and (e.get('payload') or {}).get('proposal_id'))}
            cascade = []
            for e in view:
                if e.get("call_id") != call_id or e["event_id"] == target["event_id"] or e.get("type") not in NARRATOR_CASCADE_TYPES:
                    continue
                pl = e.get("payload") or {}
                if e["type"] == "check.proposed" and pl.get("proposal_id") in resolved:
                    continue
                if e["type"] == "time.skip_proposed" and pl.get("proposal_id") in confirmed_skips:
                    continue
                if e["type"] == "encounter.proposed" and e["event_id"] in begun:
                    continue                   # 已经开了战（引擎状态变了），提议留着；新一版再提议会因战斗进行中作废
                cascade.append(e["event_id"])
            rec = next((e for e in reversed(view) if e.get("type") == "model.call_recorded" and e.get("call_id") == call_id
                        and (e.get("payload") or {}).get("input_packet")), None)
            packet = copy.deepcopy(rec['payload']['input_packet']) if rec else None
            if packet is not None and getattr(self.host, "sidequest", None) is not None:
                packet = self.host.sidequest.rehydrate_packet(s, packet)
            style_replay = (narrative_style.use_current_config(self.host, s, packet)
                            if packet is not None and body.get('use_current_config') is True else
                            narrative_style.restore_historical(self.host, s, (rec or {}).get('payload') or {}, packet))
            self.host._commit(s, [ev.draft("record.voided", {"target_ids": [target["event_id"]], "reason": "regenerate",
                                                            "cascade": cascade}, source="author")],
                              request_id=request_id, state_changed=False, beat_id=target.get("beat_id"))
            upstream = getattr(self.host, "director_v2", None)
            if upstream is not None:
                upstream.discard_for_event(s, target["event_id"])
            trigger = next((e for e in view if e.get("event_id") == target.get("causation_id")), None) or \
                {"event_id": target.get("causation_id"), "beat_id": target.get("beat_id"), "request_id": request_id, "payload": {}}
        elif t in ("beat.failed", "beat.cancelled"):
            call_id = (target.get("payload") or {}).get("call_id")
            rec = next((e for e in reversed(view) if e.get("type") == "model.call_recorded" and e.get("call_id") == call_id
                        and (e.get("payload") or {}).get("input_packet")), None)
            trigger = next((e for e in view if e.get("event_id") == target.get("causation_id")), None) or \
                {"event_id": target.get("causation_id"), "beat_id": target.get("beat_id"), "request_id": request_id, "payload": {}}
            packet = copy.deepcopy(rec["payload"]["input_packet"]) if rec else None
            if packet is not None and getattr(self.host, "sidequest", None) is not None:
                packet = self.host.sidequest.rehydrate_packet(s, packet)
            style_replay = (narrative_style.use_current_config(self.host, s, packet)
                            if packet is not None and body.get('use_current_config') is True else
                            narrative_style.restore_historical(self.host, s, (rec or {}).get('payload') or {}, packet))
        else:
            raise HostError("TARGET_NOT_VOIDABLE", 409, f"只能对 narration.rendered 或 beat.failed 重新生成，目标是 {t}", request_id=request_id)
        attempt_group = 1
        if packet and packet.get("action_receipts"):
            from .action_story import sources_valid
            if not sources_valid(s, packet):
                raise HostError("ACTION_SOURCE_CHANGED", 409, "原已结算结果已失效或已承接，不能重试旧正文。")
        if packet:
            try:
                attempt_group = int(str(packet.get("idempotency_key", "")).rsplit(":", 1)[-1]) + 1
            except Exception:
                attempt_group = 2
        if trigger.get("type") in SETTLED_TRIGGERS:
            attempt_group = self.next_attempt_group(s, trigger)
        new_call_id = self.start_beat(dict(trigger, request_id=request_id), packet=None if packet is None else packet, attempt_group=attempt_group)
        return {"ok": True, "request_id": request_id, "voided": target["event_id"] if t == "narration.rendered" else None,
                "call_id": new_call_id, "attempt_group": attempt_group, 'style_replay': style_replay}
