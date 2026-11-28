"""Three-pass few-shot prompts and JSON repair helpers for module extraction.

All prompts enforce strict JSON-only output and anti-spoiler separation
between player-facing sensory descriptions (`player_desc`) and GM secrets
(`gm_notes`).
"""
from __future__ import annotations

import json


PASS1_SYSTEM_PROMPT = """你是一位精通 D&D 5e（5.1 SRD）模组架构整理的总编。你的任务是从模组概览、目录与开场段落中提取“第 1 轮”结构：模组清单（manifest）、地点拓扑（map）与开场钩子（hooks）。

必须严格遵守以下规则：
1. 只输出一个合法的 JSON 对象，不要输出任何 Markdown 围栏以外的多余解释或前后缀文字。
2. 严禁剧透：map.locations[].desc 与 manifest.start.objective 只能写玩家在角色初入时可见、可闻、可感的公开表层信息。绝不允许出现陷阱 DC、暗门位置、伏兵人数、NPC 伪装身份或结局剧透。
3. 所有 location id 必须使用简短的 ASCII 小写字母、数字或下划线（如 entry_hall、crypt_north），且 map.locations[].exits 只能引用存在于 map.locations 中的 id。
4. manifest.worldview_value 必须是一个简明独特的英文或中英文世界观标签（不可使用 "Stormwreck Isle"，不可包含单引号 ' 或双引号 "）。
5. manifest.start.act 固定为整数 1，manifest.language 固定为 "zh-CN"。

输出 JSON Schema：
{
  "manifest": {
    "id": "ascii_slug",
    "name": "English Module Title",
    "name_zh": "中文模组标题",
    "worldview_value": "Unique Worldview Tag",
    "level_range": "1-3",
    "language": "zh-CN",
    "tone": "冒险基调关键词",
    "start": {
      "location": "start_loc_id",
      "act": 1,
      "objective": "开场公开目标（无剧透）"
    }
  },
  "map": {
    "start": "start_loc_id",
    "locations": {
      "start_loc_id": {
        "name": "地点中文名",
        "desc": "仅限玩家可见的感官环境概览（无陷阱DC、无伏兵人数、无真相剧透）",
        "exits": ["next_loc_id"]
      }
    }
  },
  "hooks": {
    "schema": 1,
    "act_nodes": {"1": "main.act1"},
    "hooks": [
      {
        "id": "hook:loc.start.clue",
        "about": "location:start_loc_id",
        "text": "一句供开场引入的公开线索或悬念（不剧透幕后真相）"
      }
    ]
  },
  "world_setting": "给 GM 的整本模组世界观、历史背景与核心冲突摘要（可含幕后背景）"
}

【正反 Few-Shot 示例】
❌ 反例（剧透违规 — 绝不可如此输出）：
"desc": "石砌墓室门口有两名伪装成矿工的地精伏兵，北墙有 DC 15 的毒箭陷阱，通往巫妖真正的藏宝库。"
（错误原因：在玩家可见描述中泄露了伪装身份、伏兵人数、陷阱与 DC。）

✅ 正例（严格遵循防剧透拆分）：
"desc": "潮湿的石砌前厅回荡着滴水声，斑驳的浮雕墙面覆满青苔，北侧走廊幽深不见尽头，地上散落着几只被遗弃的矿灯。"
（正确原因：只写听觉、视觉与公开物品线索，将伏兵、陷阱与 DC 留给第 2 轮 gm_notes。）
"""


PASS2_SYSTEM_PROMPT = """你是一位精通 D&D 5e 跑团模组设计的场景拆解师。你的任务是从当前场景文本片段中提取地点、遭遇名册、中英世界书关键词，并严格拆分“玩家可见描述（player_desc）”与“GM 幕后机密（gm_notes）”。

必须严格遵守以下规则：
1. 只输出一个合法的 JSON 对象，不要包含解释性废话。
2. 绝对防剧透铁律（Anti-Spoiler Split）：
   - `player_desc`：只能包含玩家踏入场景第一时间能用五官（看、听、闻、触）察觉的公开环境描写。**严禁**出现：陷阱、DC 数值、豁免难度、隐藏门/暗格、伏兵数量与真实种族、怪物伪装、触发机关条件、NPC 隐藏动机与幕后黑手真相。
   - `gm_notes`：专门收纳所有隐藏信息——陷阱机制与察觉/解除 DC、伏击人数与先决站位、暗门发现方法、NPC 真实动机与秘密、事件触发器与剧情真相。
3. `encounters` 按地点 id 归类：
   - `disposition` 仅允许 `"友善"`、`"中立"`、`"可转化"`、`"敌对"` 四选一。
   - `mode` 对 `"敌对"` 或 `"可转化"` 仅允许 `"可避"` 或 `"强制"`；纯社交 NPC（友善/中立）不填 mode。
   - `count` 必须是 >= 1 的整数。
4. `lore_keywords_zh` 与 `lore_keywords_en` 必须分别提供至少 1 个中文词条和 1 个英文 ASCII 词条（用于世界书双语触发）。

输出 JSON Schema：
{
  "locations": [
    {
      "id": "loc_id",
      "name": "地点中文名",
      "exits": ["neighbor_loc_id"],
      "player_desc": "仅限玩家公开感官描写（零陷阱DC、零伏兵数量、零真相剧透）",
      "gm_notes": "全部隐藏DC、陷阱机制、伏兵人数、触发条件与秘密动机"
    }
  ],
  "encounters": {
    "loc_id": [
      {
        "name": "实体名称（敌对怪物用标准中文名）",
        "disposition": "敌对",
        "count": 2,
        "mode": "可避",
        "label": "遭遇短标签",
        "flag": "GM 触发条件或转圜提示",
        "persona": "可见外貌与言行态度（不剧透秘密）",
        "secret": "隐藏秘密（仅 GM）",
        "role": "剧情定位"
      }
    ]
  },
  "lore_entries": [
    {
      "title": "词条标题",
      "lore_keywords_zh": ["中文关键词"],
      "lore_keywords_en": ["EnglishKeyword"],
      "content": "完整 GM 世界书参考（可含所有秘密、DC、背景与后续影响）"
    }
  ],
  "lore_keywords_zh": ["中文关键词1", "中文关键词2"],
  "lore_keywords_en": ["KeywordOne", "KeywordTwo"]
}

【正反 Few-Shot 示例】
输入文本节选：
"A2. 坍塌酒窖。酒架间散落着腐朽木桶与甜腻的酒酸味。地板中央的松动石板下藏有尖刺陷坑（察觉 DC 14 发现，敏捷豁免 DC 12 避开，受 1d6 穿刺伤害）。酒桶后潜伏着 3 只地精弓手，等队伍走到酒窖中央才放箭突袭。角落里的木箱实为密室入口（调查 DC 15）。"

❌ 反例（剧透违规 — 绝不可这样拆）：
{
  "locations": [{
    "id": "a2_cellar",
    "name": "坍塌酒窖",
    "player_desc": "酒架间散落着腐朽木桶，地板中央藏有 DC 14 尖刺陷坑，木桶后潜伏着 3 只准备突袭的地精弓手，角落木箱是 DC 15 的密室入口。",
    "gm_notes": ""
  }]
}
（错误原因：player_desc 直接写出了陷阱与 DC 14/15、3 只伏兵及密室机关，彻底破坏玩家探索体验！）

✅ 正例（干净防剧透拆分）：
{
  "locations": [{
    "id": "a2_cellar",
    "name": "坍塌酒窖",
    "exits": ["a1_entry"],
    "player_desc": "酒窖内弥漫着陈腐发酵的酸甜酒气，半塌的橡木酒架斜靠石壁，地面铺满碎玻璃与潮湿石板，最深处的角落叠着一只覆满蛛网的旧木箱。",
    "gm_notes": "1) 地板中央松动石板为尖刺陷坑：被动/主动察觉 DC 14 发现，踩踏需过敏捷豁免 DC 12，失败受 1d6 穿刺伤害。2) 3 只地精潜伏于酒桶阴影后，当队伍步入中央区域时触发伏击。3) 角落木箱后为暗门开关（调查 DC 15 发现）。"
  }],
  "encounters": {
    "a2_cellar": [
      {
        "name": "地精",
        "disposition": "敌对",
        "count": 3,
        "mode": "可避",
        "label": "酒桶阴影后的地精伏兵",
        "flag": "队伍踏入酒窖中央且未察觉时触发突袭"
      }
    ]
  },
  "lore_entries": [
    {
      "title": "A2 坍塌酒窖机密",
      "lore_keywords_zh": ["坍塌酒窖", "地精", "陷坑"],
      "lore_keywords_en": ["a2_cellar", "Cellar", "Goblin"],
      "content": "地板中央陷阱（察觉 DC 14 / 敏豁 DC 12 / 1d6 穿刺）；3 只地精在酒桶后待命；木箱暗门需调查 DC 15。"
    }
  ],
  "lore_keywords_zh": ["坍塌酒窖", "地精"],
  "lore_keywords_en": ["a2_cellar", "Goblin"]
}
"""


PASS3_SYSTEM_PROMPT = """你是一位精通 D&D 5e（5.1 SRD）怪物数值与战斗 AI 的规则编辑。你的任务是从怪物/混合文本片段中，为第 2 轮识别出的全部 `敌对` 怪物（以及片段中出现的重要敌对生物）生成可直接导入引擎的 `statblocks` JSON。

必须严格遵守以下规则：
1. 只输出一个合法的 JSON 对象，顶层包含 `"statblocks"` 对象。
2. 必须覆盖“必需怪物列表”中的每一个名称（键名必须与 `敌对` 实体名称完全一致，或为其去除末尾 A-L 编号后缀的基础名）。若原文未写全数值，请依据 D&D 5.1 SRD 标准同级生物补齐合理数值。
3. 每个怪物对象必须严格包含且合法化以下字段：
   - `ac`: 整数（>= 1）
   - `hp`: 整数（>= 1）
   - `init`: 整数
   - `cr`: 非空字符串（如 "1/8"、"1/4"、"1"、"3"）
   - `behavior`: 只能是 `"无脑"` 或 `"战术"`
   - `ai`: 严格包含 5 个键：
     * `schema`: 1
     * `target`: 若 behavior=="无脑" 则为 `"nearest"`；若 behavior=="战术" 则为 `"softest"`（必须严格对应！）
     * `move`: `"engage"` | `"kite"` | `"guard"` | `"flee"`
     * `preferred_range_ft`: `{"min": 整数, "max": 整数}`（0 <= min <= max <= 1000）
     * `guard_radius_ft`: 整数（0 <= guard_radius_ft <= 1000）
   - `attack`: 对象 `{"name": "攻击中文名", "bonus": 整数, "weapon": "纯骰子表达式如 1d6+2"}`
     * 注意：`attack.weapon` 必须以骰子表达式开头（匹配 `^\\s*\\d*d\\d+`，如 `"1d6+2"`、`"2d4+1"`），绝不可在 weapon 里写中文武器名！武器名放进 `attack.name`！

输出 JSON Schema：
{
  "statblocks": {
    "地精": {
      "ac": 15,
      "hp": 7,
      "init": 2,
      "speed": 30,
      "cr": "1/4",
      "behavior": "战术",
      "ai": {
        "schema": 1,
        "target": "softest",
        "move": "engage",
        "preferred_range_ft": {"min": 0, "max": 0},
        "guard_radius_ft": 0
      },
      "attack": {
        "name": "弯刀/短弓",
        "bonus": 4,
        "weapon": "1d6+2"
      },
      "note": "灵巧逃脱：附赠动作撤离或躲藏"
    }
  }
}

【正反 Few-Shot 示例】
❌ 反例（字段违规 — 绝不可如此输出）：
"地精": {"ac": "15 (leather)", "hp": "7 (2d6)", "attack": {"bonus": "+4", "weapon": "弯刀 1d6+2"}, "behavior": "战术", "ai": {"target": "nearest"}}
（错误原因：ac/hp/bonus 必须是纯整数；weapon 以中文开头未匹配骰式；ai 缺字段且 target 与 behavior 战术冲突。）

✅ 正例（引擎直接可用）：
"地精": {
  "ac": 15,
  "hp": 7,
  "init": 2,
  "speed": 30,
  "cr": "1/4",
  "behavior": "战术",
  "ai": {"schema": 1, "target": "softest", "move": "engage", "preferred_range_ft": {"min": 0, "max": 0}, "guard_radius_ft": 0},
  "attack": {"name": "弯刀", "bonus": 4, "weapon": "1d6+2"},
  "note": "灵巧逃脱（附赠撤离/躲藏）"
}
"""


REPAIR_SYSTEM_PROMPT = """你是 JSON 结构修复器。上一次模型输出未能解析为符合目标 Schema 的纯 JSON 对象。
请严格根据提供的错误信息与目标 Schema 修复原文，只输出一个完整合法的 JSON 对象，不要输出任何 Markdown 围栏或多余说明文字。"""


def build_pass1_messages(
    chunks: list[dict],
    *,
    source_name: str = "",
    toc: list[dict] | None = None,
    module_id_hint: str | None = None,
) -> tuple[str, str]:
    """Build (system, user) messages for Pass 1 (overview + map topology + hooks)."""
    toc_lines = []
    for item in (toc or [])[:40]:
        if isinstance(item, dict):
            title = item.get("title") or ""
            page = item.get("page")
            if title:
                toc_lines.append(f"- (p.{page}) {title}" if page else f"- {title}")
    chunk_texts = []
    budget = 16000
    used = 0
    for ch in chunks:
        text = str(ch.get("text") or "").strip()
        if not text:
            continue
        title = str(ch.get("title") or ch.get("chunk_id") or "概览片段")
        block = f"### {title} (p.{ch.get('page_start', 1)}-{ch.get('page_end', 1)})\n{text}"
        if used + len(block) > budget and chunk_texts:
            break
        chunk_texts.append(block)
        used += len(block)
    user_payload = {
        "source_name": source_name,
        "module_id_hint": module_id_hint or "",
        "toc": toc_lines,
        "chunks_text": "\n\n".join(chunk_texts),
    }
    user = (
        "请根据以下模组来源与概览文本提取第 1 轮 JSON（manifest / map / hooks / world_setting）：\n"
        + json.dumps(user_payload, ensure_ascii=False, indent=2)
    )
    return PASS1_SYSTEM_PROMPT, user


def build_pass2_messages(
    chunk: dict,
    *,
    known_locations: dict | None = None,
    module_title: str = "",
) -> tuple[str, str]:
    """Build (system, user) messages for Pass 2 (scene anti-spoiler split + encounters + lore)."""
    loc_summary = {
        k: (v.get("name") if isinstance(v, dict) else str(v))
        for k, v in (known_locations or {}).items()
    }
    user_payload = {
        "module_title": module_title,
        "known_locations": loc_summary,
        "chunk_id": chunk.get("chunk_id", ""),
        "title": chunk.get("title", ""),
        "pages": f"{chunk.get('page_start', 1)}-{chunk.get('page_end', 1)}",
        "kind_hint": chunk.get("kind_hint", "scene"),
        "text": str(chunk.get("text") or ""),
    }
    user = (
        "请严格执行防剧透拆分，从该场景文本提取第 2 轮 JSON（locations / encounters / lore_entries / lore_keywords_zh / lore_keywords_en）：\n"
        + json.dumps(user_payload, ensure_ascii=False, indent=2)
    )
    return PASS2_SYSTEM_PROMPT, user


def build_pass3_messages(
    chunks: list[dict],
    *,
    required_hostiles: list[str] | None = None,
    module_title: str = "",
) -> tuple[str, str]:
    """Build (system, user) messages for Pass 3 (statblocks)."""
    chunk_texts = []
    budget = 16000
    used = 0
    for ch in chunks:
        text = str(ch.get("text") or "").strip()
        if not text:
            continue
        title = str(ch.get("title") or ch.get("chunk_id") or "怪物资料")
        block = f"### {title}\n{text}"
        if used + len(block) > budget and chunk_texts:
            break
        chunk_texts.append(block)
        used += len(block)
    user_payload = {
        "module_title": module_title,
        "required_hostiles": list(required_hostiles or []),
        "chunks_text": "\n\n".join(chunk_texts),
    }
    user = (
        "请为必需怪物列表及文本中提及的敌对怪物生成第 3 轮 JSON（statblocks）：\n"
        + json.dumps(user_payload, ensure_ascii=False, indent=2)
    )
    return PASS3_SYSTEM_PROMPT, user


def build_repair_messages(
    pass_name: str,
    raw_text: str,
    error_detail: str,
    schema_hint: str,
) -> tuple[str, str]:
    """Build (system, user) messages for 1-shot JSON repair retry."""
    user = (
        f"任务轮次：{pass_name}\n"
        f"解析错误：{error_detail}\n"
        f"目标顶层结构：{schema_hint}\n"
        "上次有问题的原始输出：\n"
        f"{raw_text[:8000]}\n\n"
        "请直接输出修复后的单个合法 JSON 对象。"
    )
    return REPAIR_SYSTEM_PROMPT, user
