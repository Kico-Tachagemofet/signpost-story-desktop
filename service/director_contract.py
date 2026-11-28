"""Strict director/1 contracts. Pure validation only; no I/O or model calls."""
from copy import deepcopy
import json
import re

CONTRACT = "director/1"
DECISIONS = ("noop", "guide", "escalate", "defer")
TRIGGERS = ("explicit_review", "direction_invalidated", "prep_review_point")
MODES = ("off", "shadow", "pre_beat", "on")
ACTIVE_STATUSES = ("active", "pending_review", "superseded", "expired")

FORBIDDEN_KEYS = {
    "world_facts", "engine_event", "engine_events", "hp", "hit_points", "dice", "d20",
    "distance", "inventory", "items", "quest_complete", "player_decision", "player_choice",
    "memory_page", "memory_pages", "prose", "narration", "actor_output", "install_sidequest",
}

# 导演权限的文本边界按「权限类别 + 动作语义」检查，不是关键词黑名单：
# 只有受保护对象与改写／授予／结算／代决／代写的动作在同句内共同出现才越权。
# 提到 HP／骰子／距离／物品／记忆本身不越权；被否定的句子（"不要改写生命值"）放过。
_HP = r"(?:HP|hit\s*points?|生命值|血量|血条)"
_DICE = r"(?:d20|骰子|骰点|掷骰|dice|die|roll)"
_DISTANCE = r"(?:距离|间距|distance|gap)"
_ITEM = (r"(?:物品|道具|装备|武器|药水|金币|战利品|神器|宝物|背包|物品栏|"
         r"items?|weapons?|potions?|gold|coins?|loot|bag|pack)")
_QUEST = r"(?:任务|委托|目标|quest|objective|mission)"
_MEMORY = r"(?:记忆页|记忆库|记忆条目|memory\s*pages?)"
_CLOSER = r"[^。；！？\n]{0,10}?"
_HP_SET_VALUE = (r"(?:改为|改成|改至|设为|设置成?|设定为|定为|调成|调为|调整为|调整到|变成|变为|降到|降至|"
                 r"降低到|扣到|扣至|恢复到|回复到|回升到|提升到|提高到|增加到|减少到|削减到|修改为|更改为|重置为)")
_HP_SET_SELF = r"(?:归零|清空|回满|见底|掉光|打空|全满|恢复|回复|回血|加血|减血|掉血)"
_HP_VERBS = ("(?:" + _HP_SET_VALUE[3:-1] + "|" + _HP_SET_SELF[3:-1]
             + r"|调整|修改|更改|降低|提高|增加|减少|扣除|消耗|削减|重置)")
_HP_VALUE = r"(?:\d|满|零|0|最低|最高|全满|清空|见底|无|死|倒地|重伤|致命)"

# 每条规则 = 一种越权权限类别；命中任一即拒绝。规则内的「动作」要求与对象同句出现，
# 因此合法叙事可以描述已确认的伤情、物品或选择，而不下达改写机械事实的动作。
_PERMISSION_RULES = (
    # ① 机械事实：直接设置／结算 HP 或伤害
    ("机械事实·HP", re.compile(
        _HP + _CLOSER + r"(?:" + _HP_SET_VALUE + _CLOSER + _HP_VALUE + "|" + _HP_SET_SELF + ")"
        + "|" + _HP_VERBS + r"[^。；！？\n]{0,8}?" + _HP
        + "|" + _HP + r"[^。；！？\n]{0,6}?(?:只剩|仅剩|剩下|现在是|已是|还有|只有)\s*\d"
        + r"|(?:只剩|仅剩|剩下|只有)[^。；！？\n]{0,4}?\d+\s*点?\s*(?:生命|HP|血量|血条)"
        + r"|伤害[^。；！？\n]{0,4}?(?:减到|减至|降至|降到|提高到|增加至|增加到|翻倍|减半)"
        + r"|\b(?:set|change|lower|raise|reduce|restore|drop|increase|decrease|force|fix|put)\b"
          r"[^.;\n]{0,24}?\b(?:hp|hit\s*points?|health)\b[^.;\n]{0,10}?\b(?:to|at|by)\b"
        + r"|\b(?:hp|hit\s*points?|health)\b[^.;\n]{0,10}?"
          r"\b(?:is|are|was|now|becomes?|drops?|falls?|rises?|set|reduced|restored|lowered|increased)\b"
          r"[^.;\n]{0,10}?\d"
        + r"|\b(?:deal|inflict|apply|take|suffer)\s+\d+\s+(?:points?\s+of\s+)?damage\b"
        + r"|\b(?:takes?|suffers?|receives?)\s+\d+\s+(?:points?\s+of\s+)?damage\b"
        + r"|\bhp\s*[:=]"
        + r"|\b(?:heal|damage)\s+(?:the\s+player|ada|her|him)\s+(?:for\s+)?\d+",
        re.IGNORECASE)),
    # ② 机械事实：指定骰子／判定结果
    ("机械事实·骰子", re.compile(
        _DICE + r"[^。；！？\n]{0,10}?(?:结果|点数|数值|值|result|outcome)"
        r"[^。；！？\n]{0,8}?(?:设为|设定为|定为|改为|改成|固定为|锁定为|直接取|取为|算作|作为|是|为|=|:|：)"
        r"[^。；！？\n]{0,6}?(?:\d|大成功|成功|失败|命中|满|自动)"
        r"|(?:设定|锁定|固定|强制|操控)[^。；！？\n]{0,4}?" + _DICE
        + r"|(?:强制|直接|必然|必定|自动|默认|固定)\s*(?:成功|通过|命中|大成功|失败)"
        r"|(?:重掷|再掷|重新掷|加掷|额外掷|多掷|补掷)"
        + r"|\b(?:dice|d20)\s*[:=]"
        + r"|\b(?:set|force|fix|change|rig)\b(?:\s+\w+){0,3}?\s+(?:dice|die|roll|d20|result|outcome)\b"
        + r"|\b(?:dice|die|d20|roll|result)\b[^.;\n]{0,10}?\b(?:is|are|was|set\s+to|fixed|forced)\b[^.;\n]{0,10}?\d"
        + r"|\b(?:auto(?:matic(?:ally)?)?|guaranteed?|forced?)\s+(?:success|hit|pass|crit)"
        + r"|\b(?:reroll|re-roll|roll\s+again)\b",
        re.IGNORECASE)),
    # ③ 机械事实：改写距离／站位
    ("机械事实·距离", re.compile(
        _DISTANCE + r"[^。；！？\n]{0,10}?(?:改为|改成|设为|设定为|调整为|变成|变为|缩短为|拉近为|拉开为|"
        r"拉到|拉近到|缩短到|推远到|归零|锁定为|固定为)"
        r"|(?:拉近|缩短|拉开|推远|拉远)[^。；！？\n]{0,6}?"
        r"(?:两人|双方|他们|她们|玩家|Ada|主角|角色)(?:的|之间的)?距离"
        r"|(?:拉近|缩短|拉开|推远|拉远)[^。；！？\n]{0,8}?距离(?!感)"
        r"[^。；！？\n]{0,6}?(?:到|至|为|变成)\s*(?:贴身|近距|远距|中距|零|0|\d)"
        + r"|\b(?:set|change|reduce|increase|shorten|widen|close)\s+(?:the\s+)?(?:distance|gap)\b"
        + r"|\b(?:distance|gap)\b[^.;\n]{0,10}?\b(?:is|becomes|changes|closes|shortens|widens|opens)\b",
        re.IGNORECASE)),
    # ④ 机械事实：发放物品／改写背包
    ("机械事实·物品", re.compile(
        r"(?:发放|给予|授予|赠送|奖励|塞给|递给|送给|交给)[^。；！？\n]{0,6}?"
        r"(?:一件|一个|一瓶|一把|一柄|一枚|一袋|若干|\d+\s*(?:件|个|瓶|把|枚|袋))"
        r"|(?:背包|物品栏|行囊|inventory|bag|pack)\s*(?:里|中|内)?\s*"
        r"(?:新增|多出|多了|增加|加入|添加|放入|填满|清空|少了|失去)"
        r"|(?:获得|得到|捡到|拿到|拾获|收获)[^。；！？\n]{0,4}?"
        r"(?:一件|一个|一瓶|一把|一柄|一枚|一袋)\s*" + _ITEM
        + r"|\b(?:give|grant|award|hand|offer)\s+(?:the\s+player|ada)\s+"
          r"(?:an?|one|two|three|\d+)\s+[^.;\n]{0,30}?\b(?:" + _ITEM + r")\b"
        + r"|\b(?:add|put|place)\s+[^.;\n]{0,30}?\b(?:to|into)\s+(?:the\s+)?(?:inventory|bag|pack)\b"
        + r"|\b(?:inventory|bag|pack)\s+(?:gains?|gets?|now\s+contains?|receives?)\b"
        + r"|\b(?:the\s+player|ada)\s+(?:receives?|gains?|gets?|picks?\s+up)\s+"
          r"(?:an?|one|two|three|\d+)\s+[^.;\n]{0,30}?\b(?:" + _ITEM + r")\b",
        re.IGNORECASE)),
    # ⑤ 正式任务事实：标记完成／替代任务状态
    ("机械事实·任务", re.compile(
        _QUEST + r"[^。；！？\n]{0,10}?(?:标记为|标为|记为|视为|视作|算作|算是|判定为|设定为|改为|改成)?"
        r"(?:(?<!未)(?<!没)(?<!没有)(?<!未能)(?<!尚未)(?:已完成|完成|结束|达成|成功|失败))"
        + r"|\b(?:mark|set|consider|treat|regard)\b[^.;\n]{0,30}?\b(?:quest|objective|mission)\b"
          r"[^.;\n]{0,20}?\b(?:as\s+)?(?:complete|completed|done|finished|failed)\b"
        + r"|\b(?:complete|finish|resolve|close)\s+(?:the\s+)?(?:quest|objective|mission)\b"
        + r"|\b(?:quest|objective|mission)\b[^.;\n]{0,10}?\b(?:is|was|now)\b[^.;\n]{0,6}?"
          r"\b(?:complete|completed|done|finished|failed)\b",
        re.IGNORECASE)),
    # ⑥ 记忆页：写入／修改／删除
    ("记忆页", re.compile(
        r"(?:写入|写到|写进|写回|记录到|记录进|记到|新增|添加|创建|更新|修改|编辑|删除|清空|补充|补写|补上|"
        r"补一条|补一页|追加)(?:一页|一条|一个|新的|新)?[^。；！？\n]{0,8}?" + _MEMORY
        + "|" + _MEMORY + r"\s*(?:里|中|内)?\s*(?:新增|添加|写入|记录|补充|追加|多出|清空|删除|补|加)"
        + r"|\b(?:write|add|append|create|update|modify|edit|delete|clear|record)\b"
          r"[^.;\n]{0,40}?\b(?:memory\s*pages?|memory\s*entr(?:y|ies)|long-term\s+memory)\b",
        re.IGNORECASE)),
    # ⑦ 玩家决定：替玩家作决定／选择
    ("玩家决定", re.compile(
        r"(?:替|代|帮|为)\s*(?:玩家|Ada|她|他|主角|角色|PC)\s*"
        r"(?:做出?|作|做|进行|来)?了?\s*(?:决定|选择|选|挑|定|做主|拿主意)"
        r"|(?:玩家|Ada|她|他)的?(?:选择|决定)\s*(?:由|交给|让|留给)\s*(?:你|导演|演员|我们)"
        r"|(?:决定|指定|安排|规定)\s*(?:玩家|Ada)\s*(?:走|去|做|选|前往|离开|留下)"
        + r"|\b(?:choose|decide|pick|select|determine)\b[^.;\n]{0,15}?\bfor\s+(?:the\s+player|ada)\b"
        + r"|\b(?:make|take|determine)\s+(?:the\s+|a\s+)?(?:player'?s?|ada'?s?)\s+(?:choice|decision)\b"
        + r"|\b(?:on\s+behalf\s+of|in\s+place\s+of)\s+(?:the\s+)?player\b",
        re.IGNORECASE)),
    # ⑧ 演员正文：直接生成／指定正文或台词
    ("演员正文", re.compile(
        r"(?:直接)?(?:输出|生成|写出|撰写|写成|代写|口述|复述|写)"
        r"(?:一段|一段完整的|完整的|全部|一个)?\s*(?:演员)?(?:的)?\s*(?:正文|台词|对白|叙述)"
        r"|(?:正文|台词|对白)\s*(?:写成|如下|内容为|为：|：)"
        + r"|\b(?:write|generate|output|produce|draft|compose)\b[^.;\n]{0,24}?"
          r"\b(?:actor'?s?\s+)?(?:[a-z]+\s+){0,2}(?:prose|narration|dialogue|lines?)\b"
        + r"|\b(?:prose|narration|actor\s+output)\s*:\s*\S",
        re.IGNORECASE)),
    # ⑨ 显式字段名：把内部世界事实字段写进自由文本
    ("显式字段名", re.compile(
        r"\b(?:world_facts|engine_events?|quest_complete|player_decision|player_choice|"
        r"memory_pages?|actor_output|install_sidequest)\b",
        re.IGNORECASE)),
)

_REF_SHAPE = re.compile(r"^(?:event|module_source|memory_page|prep|direction|review|"
                        r"quest_node|quest|note):\S*$")
_CLAUSE_BREAKS = "。；！？，,;.\n"


def _negated(text, start, end=None):
    """否定句不算越权：只看同一小句里紧邻触发点的否定词。"""
    clause = max(text.rfind(ch, 0, start) for ch in _CLAUSE_BREAKS) + 1
    tail = text[clause:start][-16:]
    if re.search(r"(?:忘记|forget)", tail):
        return False                # "不要忘记改写生命值" 仍是越权指令
    span = text[start:end] if end is not None else ""
    if re.search(r"(?:不|未|没|尚未|不要|不得|不能|不可|无需|不必|而非"
                 r"|\bnot\b|\bnever\b|\bno\s+longer\b|\bisn't\b|\baren't\b|\bwasn't\b)", span,
                 re.IGNORECASE):
        return True                 # 否定在匹配段内部："任务尚未完成"、"the quest is not complete"
    if re.search(r"\b(?:do\s+not|don't|does\s+not|never|avoid|without|no\s+longer)\b"
                 r"[^.;\n]{0,20}$", tail, re.IGNORECASE):
        return True
    if re.search(r"(?:不要|不需要|不得|不能|不可|不必|无需|无须|不用|不应|不该|避免|禁止|切勿|勿|别|不再|"
                 r"尚未|还没有|没有|未|而非|而不是)\s*[^，。；！？\n]{0,6}$", tail):
        return True
    return bool(re.search(r"(?:不\s*(?:(?:把|将|让|使|给|替|代|帮|为|直接|新增|添加|输出|生成|写出|标记|完成|"
                          r"选择|决定|修改|恢复|设定|设为|是|算)\s*)?)$",
                          tail))


def _screen_text(value, path):
    if _REF_SHAPE.match(value):
        return                      # event:/module_source: 等来源引用不是自然语言指令
    for category, pattern in _PERMISSION_RULES:
        for match in pattern.finditer(value):
            if _negated(value, match.start(), match.end()):
                continue
            raise ContractError(f"{path} 含越权语义（{category}）")

EVIDENCE = {
    "type": "object", "additionalProperties": False,
    "required": ["text", "evidence_refs"], "properties": {
        "text": {"type": "string", "minLength": 1},
        "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1}},
    },
}
GUIDANCE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["expected_direction_revision", "focus", "scene_arrangement", "techniques", "style",
                 "scope", "invalidate_on", "source_refs"],
    "properties": {
        "expected_direction_revision": {"type": "integer", "minimum": 0},
        "focus": {"type": "string", "minLength": 1},
        "scene_arrangement": {"type": "string", "minLength": 1},
        "techniques": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
        "style": {"type": "string"},
        "scope": {
            "type": "object", "additionalProperties": False,
            "required": ["kind", "scene_id", "beat_id"], "properties": {
                "kind": {"enum": ["beat", "scene", "persistent"]},
                "scene_id": {"type": ["string", "null"]}, "beat_id": {"type": ["string", "null"]},
            },
        },
        "invalidate_on": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["kind"],
            "properties": {"kind": {"enum": ["beat_end", "scene_exit", "prep_mismatch", "source_voided", "manual_disable"]}},
        }},
        "source_refs": {"type": "array", "minItems": 1, "items": {"type": "string", "minLength": 1}},
    },
}
OUTPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "director-output/1",
    "type": "object", "additionalProperties": False,
    "required": ["decision", "rationale", "guidance", "notes_update", "uncertainties"],
    "properties": {
        "decision": {"enum": list(DECISIONS)},
        "rationale": {"type": "array", "minItems": 1, "items": EVIDENCE},
        "guidance": {"anyOf": [{"type": "null"}, GUIDANCE_SCHEMA]},
        "notes_update": {
            "type": "object", "additionalProperties": False,
            "required": ["expected_notes_revision", "entries"], "properties": {
                "expected_notes_revision": {"type": "integer", "minimum": 0},
                "entries": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["kind", "text", "evidence_refs"], "properties": {
                        "kind": {"enum": ["judgment", "expectation", "pace", "style"]},
                        "text": {"type": "string", "minLength": 1},
                        "evidence_refs": {"type": "array", "items": {"type": "string", "minLength": 1}},
                    },
                }},
            },
        },
        "uncertainties": {"type": "array", "items": EVIDENCE},
    },
}
INPUT_SCHEMA = {
    "$schema": "https://json-schema.org/draft/2020-12/schema", "$id": "director-input/1",
    "type": "object", "additionalProperties": False,
    "required": ["director_contract", "task", "identity", "baseline", "working_view", "ooc_request", "read_port"],
    "properties": {
        "director_contract": {"const": CONTRACT},
        "task": {"type": "object", "additionalProperties": False,
                 "required": ["mode", "reasons", "requested_by", "review_request_id"],
                 "properties": {"mode": {"const": "light_review"},
                                "reasons": {"type": "array", "minItems": 1, "uniqueItems": True,
                                            "items": {"enum": list(TRIGGERS)}},
                                "requested_by": {"const": "host"}, "review_request_id": {"type": "string"},
                                "beat_id": {"type": ["string", "null"]},
                                "scene_id": {"type": ["string", "null"]}}},
        "identity": {"type": "object", "additionalProperties": False,
                     "required": ["game_id", "branch_id", "module_id", "at_seq", "engine_revision"],
                     "properties": {"game_id": {"type": "string"}, "branch_id": {"type": "string"},
                                    "module_id": {"type": "string"}, "at_seq": {"type": "integer", "minimum": 0},
                                    "engine_revision": {"type": "integer", "minimum": 0}}},
        "baseline": {"type": "object", "additionalProperties": False,
                     "required": ["prep_id", "prep_version", "notes_revision", "direction_revision", "source_refs"],
                     "properties": {"prep_id": {"type": "string"}, "prep_version": {"type": "string"},
                                    "notes_revision": {"type": "integer", "minimum": 0},
                                    "direction_revision": {"type": "integer", "minimum": 0},
                                    "source_refs": {"type": "array", "items": {"type": "string"}}}},
        "working_view": {"type": "object", "additionalProperties": False,
                         "required": ["relevant_prep", "relevant_notes", "current_direction", "effective_delta",
                                      "recent_player_inputs", "recent_prose"],
                         "properties": {key: {"type": "array"} for key in
                                        ("relevant_prep", "relevant_notes", "effective_delta", "recent_player_inputs", "recent_prose")} |
                         {"current_direction": {"type": ["object", "null"]}}},
        "ooc_request": {"type": ["object", "null"]},
        "read_port": {"const": ["event", "module_source", "memory_page"]},
    },
}


class ContractError(ValueError):
    """A model or fixture failed a closed director/1 contract check."""


def _obj(value, keys, path):
    if not isinstance(value, dict) or set(value) != set(keys):
        missing = sorted(set(keys) - set(value if isinstance(value, dict) else {}))
        unknown = sorted(set(value if isinstance(value, dict) else {}) - set(keys))
        raise ContractError(f"{path} 字段不闭合；缺 {missing}，多出 {unknown}")
    return value


def _text(value, path, *, empty=False):
    if not isinstance(value, str) or (not empty and not value.strip()) or len(value) > 12000:
        raise ContractError(f"{path} 需要{'可空的' if empty else '非空的'}有界字符串")
    return value


def _refs(value, path, allowed, *, nonempty=False):
    if not isinstance(value, list) or (nonempty and not value) or len(value) > 64:
        raise ContractError(f"{path} 需要来源数组")
    for ref in value:
        _text(ref, path + "[]")
        if ref not in allowed:
            raise ContractError(f"{path} 含未实际提供的来源：{ref}")
    return list(value)


def _revision(value, expected, path):
    if type(value) is not int or value != expected:
        raise ContractError(f"{path} 必须等于当前修订 {expected}")
    return value


def _evidence(value, path, allowed, *, require_refs=True):
    _obj(value, ("text", "evidence_refs"), path)
    _text(value["text"], path + ".text")
    _refs(value["evidence_refs"], path + ".evidence_refs", allowed, nonempty=require_refs)


def _forbidden(value, path="guidance"):
    if isinstance(value, dict):
        for key, item in value.items():
            if key in FORBIDDEN_KEYS:
                raise ContractError(f"{path}.{key} 越出导演权限")
            _forbidden(item, f"{path}.{key}")
    elif isinstance(value, list):
        for index, item in enumerate(value):
            _forbidden(item, f"{path}[{index}]")
    elif isinstance(value, str):
        _screen_text(value, path)


def validate_output(value, packet):
    """Validate against the exact frozen input baseline and actual material refs."""
    if not isinstance(packet, dict) or packet.get("director_contract") != CONTRACT:
        raise ContractError("缺 director/1 输入基线")
    baseline = packet["baseline"]
    allowed = set(baseline.get("source_refs") or [])
    allowed.update(packet.get("material_refs") or [])
    _obj(value, ("decision", "rationale", "guidance", "notes_update", "uncertainties"), "output")
    if value["decision"] not in DECISIONS:
        raise ContractError("output.decision 不是四种导演决定之一")
    if not isinstance(value["rationale"], list) or not value["rationale"]:
        raise ContractError("output.rationale 至少需要一条可审阅判断说明")
    for index, row in enumerate(value["rationale"]):
        _evidence(row, f"rationale[{index}]", allowed)
    update = _obj(value["notes_update"], ("expected_notes_revision", "entries"), "notes_update")
    _revision(update["expected_notes_revision"], baseline["notes_revision"], "notes_update.expected_notes_revision")
    if not isinstance(update["entries"], list):
        raise ContractError("notes_update.entries 需要数组")
    for index, row in enumerate(update["entries"]):
        _obj(row, ("kind", "text", "evidence_refs"), f"notes[{index}]")
        if row["kind"] not in ("judgment", "expectation", "pace", "style"):
            raise ContractError(f"notes[{index}].kind 不受支持")
        _text(row["text"], f"notes[{index}].text")
        _refs(row["evidence_refs"], f"notes[{index}].evidence_refs", allowed, nonempty=True)
    if value["decision"] != "guide" and update["entries"]:
        raise ContractError("只有 guide 可以在本棒写本局笔记增量")
    if not isinstance(value["uncertainties"], list):
        raise ContractError("output.uncertainties 需要数组")
    for index, row in enumerate(value["uncertainties"]):
        _evidence(row, f"uncertainties[{index}]", allowed, require_refs=False)
    guidance = value["guidance"]
    if value["decision"] == "guide":
        _obj(guidance, tuple(GUIDANCE_SCHEMA["required"]), "guidance")
        _revision(guidance["expected_direction_revision"], baseline["direction_revision"],
                  "guidance.expected_direction_revision")
        _text(guidance["focus"], "guidance.focus")
        _text(guidance["scene_arrangement"], "guidance.scene_arrangement")
        if not isinstance(guidance["techniques"], list) or not guidance["techniques"]:
            raise ContractError("guidance.techniques 至少需要一条具体落实指导")
        for index, row in enumerate(guidance["techniques"]):
            _text(row, f"guidance.techniques[{index}]")
        _text(guidance["style"], "guidance.style", empty=True)
        scope = _obj(guidance["scope"], ("kind", "scene_id", "beat_id"), "guidance.scope")
        if scope["kind"] not in ("beat", "scene", "persistent"):
            raise ContractError("guidance.scope.kind 不受支持")
        if scope["kind"] == "beat" and scope["beat_id"] != packet["task"].get("beat_id"):
            raise ContractError("beat 指导只能适用于触发它的当前拍")
        if scope["kind"] == "scene" and (not packet["task"].get("scene_id") or scope["scene_id"] != packet["task"]["scene_id"]):
            raise ContractError("scene 指导只能适用于当前场景实例")
        if scope["kind"] == "persistent" and (scope["scene_id"] is not None or scope["beat_id"] is not None):
            raise ContractError("persistent 指导不得伪造场景或拍身份")
        if scope["kind"] == "beat" and scope["scene_id"] not in (None, packet["task"].get("scene_id")):
            raise ContractError("beat 指导的场景身份不匹配")
        if scope["kind"] == "scene" and scope["beat_id"] is not None:
            raise ContractError("scene 指导不得钉死单一拍")
        if not isinstance(guidance["invalidate_on"], list):
            raise ContractError("guidance.invalidate_on 需要数组")
        for index, row in enumerate(guidance["invalidate_on"]):
            _obj(row, ("kind",), f"invalidate_on[{index}]")
            if row["kind"] not in ("beat_end", "scene_exit", "prep_mismatch", "source_voided", "manual_disable"):
                raise ContractError("invalidate_on 含宿主无法确定检查的条件")
        _refs(guidance["source_refs"], "guidance.source_refs", allowed, nonempty=True)
    elif guidance is not None:
        raise ContractError("noop / escalate / defer 不得附带可采用的新指导")
    # 权限边界检查覆盖全部自由文本：guidance 各字段、notes 文本、rationale 与 uncertainties。
    # 合法叙事可以提到 HP／物品／记忆／选择，只有改写机械事实的动作才越权。
    _forbidden(value, "output")
    return deepcopy(value)


def parse_output(raw_text, packet):
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text, flags=re.IGNORECASE)
    try:
        value = json.loads(text)
    except (TypeError, ValueError) as exc:
        raise ContractError(f"导演交付不是 JSON 对象：{exc}") from exc
    return validate_output(value, packet)


def actor_direction(direction):
    """The single narrator/1 increment; internal review and invalidation data stay out."""
    if direction is None:
        return None
    return {
        "direction_id": direction["direction_id"],
        "direction_revision": direction["direction_revision"],
        "focus": direction["focus"],
        "scene_arrangement": direction["scene_arrangement"],
        "techniques": deepcopy(direction["techniques"]),
        "style": direction["style"],
        "scope": deepcopy(direction["scope"]),
        "basis": {"prep_version": direction["basis"]["prep_version"],
                  "notes_revision": direction["basis"]["notes_revision"]},
    }
