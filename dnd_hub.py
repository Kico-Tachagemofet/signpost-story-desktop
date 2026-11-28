# dnd_hub.py — 通用 D&D 引擎 · 状态 hub（CC-disk 权威层）
# ─────────────────────────────────────────────────────────────
# 确定性磁盘账本：自动记 HP/临时HP/法位/状态(带机械效果)/专注/死豁/位置/背包/敌情。
# 数学+真骰在 dnd5e.py/dice.py；这里是状态单一权威 + 干净渲染。
# 状态(condition)不再是纯备注：挂 CONDITION_EFFECTS 的机械标签，attack 解算时真读。
# 测试: 环境变量 DND_HUB 指到临时文件，不碰真账本。
#
# CLI:
#   python dnd_hub.py init [--force]
#   python dnd_hub.py show                       # 干净状态面板(队伍+位置/地图+战斗)
#   python dnd_hub.py damage <名> <n> [--crit] / heal <名> <n>     # party 或 foes 通用；heal 对死者报错(T-038)
#   python dnd_hub.py revive <名> [hp]           # 显式复活(dead→活·默认1血)；对活人幂等无害
#   python dnd_hub.py temp <名> <n>              # 给临时HP(取高不叠加)
#   python dnd_hub.py slot <名> use <环> / restore <名> <环> <n>
#   python dnd_hub.py bardic <名> use / restore [n]
#   python dnd_hub.py cond <名> add "<状态>" [--note x] [--src 法术] [--save Wis:13] [--once] [--conc]
#                     cond <名> clear "<状态>"
#   python dnd_hub.py conc <名> show / drop      # 专注：看/主动放掉(清其挂的状态)
#   python dnd_hub.py death <名> reset           # 重置某人的死亡豁免(掷死豁在 dnd5e.py death)
#   python dnd_hub.py move <地点id>              # 切位置(读地图·记 visited)
#   python dnd_hub.py encounters [地点id]        # 看某地点(默认当前)的潜在敌情(遭遇模型·T-015-A)
#   python dnd_hub.py gold <±n> / xp <名|all> <n>
#   python dnd_hub.py foe "<名>" <hp> <ac> [--note "x"] / foe-clear
#   python dnd_hub.py combat start "怪A,怪B" / end / round / next   # next 自动跳过 死亡/无法行动
#   python dnd_hub.py get <dot.path> / set <dot.path> <值>
#   python dnd_hub.py modules                     # T-039：列可挂载 pack（packs/*/manifest.json·含 invalid+errors）
#   python dnd_hub.py mount <id> [--fresh] [--force]  # T-039：原子切本（--fresh=新号从头·--force=跳过战斗中/同id已挂两道闸）
#   均可加 --json
# ─────────────────────────────────────────────────────────────

import sys, os, json, time, shutil, re, copy
from urllib.parse import quote
import spatial_graph
import spatial_view

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
HUB_PATH = os.environ.get("DND_HUB") or os.path.join(HERE, "dnd_hub.json")

# ── 状态机械效果表（condition → 标签集）。dnd5e.py attack 解算时读这些标签。──
#   atk_vs_adv     : 攻击「此单位」有优势
#   melee_autocrit : 近战命中「此单位」必暴击
#   cant_act       : 此单位无法行动（攻击被拦 / combat next 跳过）
#   self_atk_dis   : 此单位「自己出手」劣势
CONDITION_EFFECTS = {
    "被照亮": {"atk_vs_adv"},                                   # 妖火 Faerie Fire
    "麻痹":   {"atk_vs_adv", "melee_autocrit", "cant_act"},     # 定人术 Hold Person
    "昏迷":   {"atk_vs_adv", "melee_autocrit", "cant_act"},     # unconscious
    "失能":   {"cant_act"},                                     # incapacitated
    "倒地":   {"atk_vs_adv"},                                   # prone（近战，本游戏默认贴身）
    "致盲":   {"atk_vs_adv", "self_atk_dis"},
    "恐惧":   {"self_atk_dis"},                                 # frightened
    "中毒":   {"self_atk_dis"},                                 # poisoned
    "嘲笑":   {"self_atk_dis"},                                 # 恶意嘲笑 rider（once：下次攻击劣势）
}

STATE_SCHEMA = 7
SPATIAL_SCHEMA = 4
SPATIAL_LEGACY_SCHEMA = 1
SPATIAL_PREVIOUS_SCHEMA = 3
SPATIAL_OLDER_SCHEMA = 2
SPATIAL_STEP_FT = 10
GRAPH_STEP_FT = 5
MAX_ACTIVE_REGIONS = 64
MAX_REGION_EFFECTS = 8
MAX_MANUAL_MEMBERS = 256
MAX_REGION_LEDGER_ENTRIES = 1024
MAX_MOVE_SEGMENTS = 128
MAX_MOVE_EVENTS = 1024
AI_SCHEMA = 1
AI_RUNTIME_SCHEMA = 2
MAX_AI_RUNTIME_ACTORS = 256
AI_TARGETS = {"nearest", "softest"}
AI_MOVES = {"engage", "kite", "guard", "flee"}
_ENTITY_ID_RE = re.compile(r"^entity-(\d{6,})$")
_SCENE_ID_RE = re.compile(r"^scene-(\d{6,})$")
_REGION_ID_RE = re.compile(r"^region-(\d{6,})$")

DEFAULTS = {
    "meta": {"schema": STATE_SCHEMA, "entity_seq": 2, "scene_seq": 0, "region_seq": 0,
             "updated": "", "note": "通用 D&D hub 默认结构"},
    "campaign": {
        "name": "Stormwreck Isle",
        "map": os.path.join("packs", "stormwreck", "map.json"),
        "location": "", "visited": [],
        "act": "幕1 · 溺亡水手滩",                # 驱动世界书 03_轨道 的分幕门控($当前幕)；推进剧情时改它
        "objective": "脱身上岸 / 救被堵住的幸存者",
        "engaged": [],                            # T-015-A：已 begin 的遭遇组键 "<地点>#<序>"——潜在敌情排除它(防强制重触发/重显)
        "dispositions": {},                       # T-013：场景名册实体的运行时关系改动 {"<地点>#<序>": "敌对"|"友好"}——per-loc 黏着(沿 engaged)，重访记得
    },
    # 静态(ac/attack/sneak/con_save)与可变(hp/temp_hp/slots/conditions/concentration)同住一处。
    "party": {'Ada': {'entity_id': 'entity-000001',
             'role': 'Bard 5 / Lore',
             'controller': 'player',
             'auto': False,
             'hp': 38,
             'max': 38,
             'temp_hp': 0,
             'ac': 13,
             'init': 2,
             'con_save': 2,
             'speed': 30,
             'attack': {'name': '刺剑', 'bonus': 5, 'weapon': '1d8+2', 'mode': 'd20'},
             'spell_dc': 15,
             'spell_mod': 4,
             'slots': {'1': 4, '2': 3, '3': 2},
             'slots_max': {'1': 4, '2': 3, '3': 2},
             'spells': ['治疗真言', '不谐低语', '匕首之云', '恶意嘲笑', '妖火', '塔莎狂笑', '定人术', '小幻象'],
             'bardic': {'left': 4, 'max': 4, 'die': 'd8'},
             'saves': {'力量': 0, '敏捷': 5, '体质': 2, '智力': 1, '感知': 0, '魅力': 7},
             'abilities': {'力量': 0, '敏捷': 2, '体质': 2, '智力': 1, '感知': 0, '魅力': 4},
             'skills': {'游说': 7, '表演': 7, '洞悉': 3, '调查': 4},
             'conditions': {},
             'notes': '中性演示角色；旅途中收集故事的吟游诗人。',
             'behavior': '战术',
             'ai': {'schema': 1,
                    'target': 'softest',
                    'move': 'engage',
                    'preferred_range_ft': {'min': 0, 'max': 0},
                    'guard_radius_ft': 0},
             'build': {'race': 'Half-Elf',
                       'classes': [{'class': 'Bard',
                                    'subclass': 'Lore',
                                    'level': 5}],
                       'scores': {'力量': 10,
                                  '敏捷': 14,
                                  '体质': 14,
                                  '智力': 12,
                                  '感知': 10,
                                  '魅力': 18},
                       'attack_mode': 'd20'}},
     'Leon': {'entity_id': 'entity-000002',
              'role': 'Rogue 5 / Thief',
              'controller': 'autonomous_player',
              'auto': True,
              'hp': 38,
              'max': 38,
              'temp_hp': 0,
              'ac': 15,
              'init': 4,
              'con_save': 2,
              'speed': 30,
              'cunning_action': True,
              'attack': {'name': '短剑',
                         'bonus': 7,
                         'weapon': '1d6+4',
                         'sneak': '3d6',
                         'mode': 'd20'},
              'spells': ['小幻象'],
              'saves': {'力量': 0, '敏捷': 7, '体质': 2, '智力': 4, '感知': 1, '魅力': 0},
              'abilities': {'力量': 0, '敏捷': 4, '体质': 2, '智力': 1, '感知': 1, '魅力': 0},
              'skills': {'隐匿': 7, '巧手': 7, '察觉': 4, '调查': 4},
              'conditions': {},
              'notes': '中性演示角色；谨慎观察道路与遗迹的独立探路者。',
              'behavior': '战术',
              'ai': {'schema': 1,
                     'target': 'softest',
                     'move': 'engage',
                     'preferred_range_ft': {'min': 0, 'max': 0},
                     'guard_radius_ft': 0},
              'build': {'race': 'High Elf',
                        'classes': [{'class': 'Rogue',
                                     'subclass': 'Thief',
                                     'level': 5}],
                        'scores': {'力量': 10,
                                   '敏捷': 18,
                                   '体质': 14,
                                   '智力': 12,
                                   '感知': 12,
                                   '魅力': 10},
                        'attack_mode': 'd20'}}},
    "inventory": {'gold': 0, 'items': {}, 'xp': {'Ada': 0, 'Leon': 0}},
    "foes": {},
    "combat": {"active": False, "round": 0, "turn": 0, "turn_seq": 0, "order": []},
    "spatial": {"schema": SPATIAL_SCHEMA, "active": False, "model": "lane",
                "scene_instance_id": None, "scene_def_id": None, "revision": 0,
                "scene_snapshot": None, "step_ft": SPATIAL_STEP_FT,
                "positions": {}, "regions": {}},
}


# ── 读写(原子 + .bak) ──
def _iter_units(data):
    """稳定遍历所有战斗实体；dict 顺序来自 JSON 文档，旧档首次分配 ID 后即写死。"""
    for side in ("party", "foes"):
        units = data.get(side) or {}
        if not isinstance(units, dict):
            continue
        for name, unit in units.items():
            if isinstance(unit, dict):
                yield side, name, unit


def _seq_from_id(value, pattern):
    m = pattern.fullmatch(str(value or ""))
    return int(m.group(1)) if m else None


def _append_migration_diagnostic(meta, message):
    diagnostics = meta.get("migration_diagnostics")
    if not isinstance(diagnostics, list):
        diagnostics = []
        meta["migration_diagnostics"] = diagnostics
    if message not in diagnostics:
        diagnostics.append(message)


def default_ai_profile(target="softest", move="engage", min_ft=0, max_ft=0,
                       guard_radius_ft=0):
    """Return a fresh canonical ai1 profile; callers never share nested values."""
    return {"schema": AI_SCHEMA, "target": target, "move": move,
            "preferred_range_ft": {"min": min_ft, "max": max_ft},
            "guard_radius_ft": guard_radius_ft}


def statblock_ai_fields(statblock):
    """Materialize legacy mirror + canonical AI without hiding explicit bad data.

    Missing ``ai`` is the only legacy-default case.  If ``ai`` is explicitly present,
    even as None/{}, it is preserved for the strict preflight.  A missing behavior on
    an otherwise canonical profile is derived from target because behavior mirrors only
    that axis; an explicit conflicting behavior remains untouched and therefore invalid.
    """
    sb = statblock if isinstance(statblock, dict) else {}
    if "ai" not in sb:
        shadow = {"behavior": sb.get("behavior", "战术")}
        return shadow["behavior"], _legacy_ai_profile(shadow)
    ai = copy.deepcopy(sb.get("ai"))
    if "behavior" in sb:
        behavior = sb.get("behavior")
    elif isinstance(ai, dict) and ai.get("target") in AI_TARGETS:
        behavior = "无脑" if ai["target"] == "nearest" else "战术"
    else:
        behavior = None
    return behavior, ai


def _legacy_ai_profile(unit, meta=None, label="unit"):
    behavior = unit.get("behavior")
    if behavior == "无脑":
        target = "nearest"
    else:
        target = "softest"
        if behavior not in (None, "战术") and meta is not None:
            _append_migration_diagnostic(meta, f"{label} legacy behavior {behavior!r} 未知，按战术迁移")
    unit["behavior"] = "无脑" if target == "nearest" else "战术"
    return default_ai_profile(target=target)


def ai_profile_error(unit):
    """Strict ai1 + legacy mirror validator. Explicit bad data never falls back."""
    if not isinstance(unit, dict):
        return "单位不是对象"
    ai = unit.get("ai")
    if not isinstance(ai, dict):
        return "缺少 canonical ai"
    if set(ai) != {"schema", "target", "move", "preferred_range_ft", "guard_radius_ft"}:
        return "ai 键集合非法"
    if isinstance(ai.get("schema"), bool) or ai.get("schema") != AI_SCHEMA:
        return "ai.schema 非法或高于支持版本"
    if ai.get("target") not in AI_TARGETS or ai.get("move") not in AI_MOVES:
        return "ai target/move 非法"
    preferred = ai.get("preferred_range_ft")
    if not isinstance(preferred, dict) or set(preferred) != {"min", "max"}:
        return "ai.preferred_range_ft 非法"
    lo, hi = preferred.get("min"), preferred.get("max")
    radius = ai.get("guard_radius_ft")
    if any(isinstance(x, bool) or not isinstance(x, int) for x in (lo, hi, radius)):
        return "ai 英尺字段必须是真整数"
    if not (0 <= lo <= hi <= 1000 and 0 <= radius <= 1000):
        return "ai 英尺字段越界"
    behavior = unit.get("behavior")
    if behavior is not None:
        if behavior not in ("无脑", "战术"):
            return "legacy behavior 非法"
        mirror = "nearest" if behavior == "无脑" else "softest"
        if mirror != ai["target"]:
            return "ai target 与 behavior mirror 冲突"
    return None


def effective_ai_config(data, actor_id):
    side, name, unit = unit_by_entity_id(data, actor_id)
    if unit is None:
        raise ValueError("AI_TARGET_MISSING: actor entity_id 不存在")
    err = ai_profile_error(unit)
    if err:
        raise ValueError(f"AI_PROFILE_INVALID: {side}.{name}: {err}")
    return copy.deepcopy(unit["ai"])


def _guard_actor_ids(data):
    positions = ((data.get("spatial") or {}).get("positions") or {})
    out = set()
    if not isinstance(positions, dict):
        return out
    for eid in positions:
        _, _, unit = unit_by_entity_id(data, eid)
        if unit is not None and isinstance(unit.get("ai"), dict) and unit["ai"].get("move") == "guard":
            out.add(eid)
    return out


def sync_ai_runtime(data, preserve_existing=True):
    """Build the exact scene-owned guard anchor set without guessing display names."""
    cb = data.get("combat") or {}
    spatial = data.get("spatial") or {}
    if not cb.get("active") or not spatial.get("active"):
        cb.pop("ai_runtime", None)
        return None
    old = cb.get("ai_runtime") if preserve_existing else None
    old_actors = old.get("actors") if isinstance(old, dict) and isinstance(old.get("actors"), dict) else {}
    actors = {}
    positions = spatial.get("positions") or {}
    for eid in sorted(_guard_actor_ids(data)):
        previous = old_actors.get(eid)
        if preserve_existing and isinstance(previous, dict):
            actors[eid] = copy.deepcopy(previous)
        else:
            rec = positions.get(eid)
            model = spatial.get("model")
            if model == "graph":
                anchor = {"model": "graph",
                          "node_id": rec.get("node_id") if isinstance(rec, dict) else None}
            else:
                anchor = {"model": "lane",
                          "index": rec.get("index") if isinstance(rec, dict) else None}
            # Migration is read-only and must not invent or repair a bad locator.
            # Preserve an explicitly invalid marker so the whole-combat preflight
            # reports AI_RUNTIME_INVALID before hooks/dice instead of load() throwing.
            actors[eid] = {"guard_anchor": anchor}
    cb["ai_runtime"] = {"schema": AI_RUNTIME_SCHEMA,
                        "scene_instance_id": spatial.get("scene_instance_id"),
                        "actors": actors}
    return cb["ai_runtime"]


def ai_runtime_error(data):
    cb = data.get("combat")
    if not isinstance(cb, dict):
        return "combat 不是对象"
    runtime = cb.get("ai_runtime")
    if not cb.get("active"):
        return "inactive combat 不得保留 ai_runtime" if runtime is not None else None
    spatial = data.get("spatial") or {}
    if not isinstance(runtime, dict) or set(runtime) != {"schema", "scene_instance_id", "actors"}:
        return "active combat 缺失或 ai_runtime 键集合非法"
    if isinstance(runtime.get("schema"), bool) or runtime.get("schema") != AI_RUNTIME_SCHEMA:
        return "ai_runtime.schema 非法"
    if runtime.get("scene_instance_id") != spatial.get("scene_instance_id"):
        return "ai_runtime scene 不一致"
    actors = runtime.get("actors")
    if not isinstance(actors, dict) or len(actors) > MAX_AI_RUNTIME_ACTORS:
        return "ai_runtime.actors 非法或超限"
    if set(actors) != _guard_actor_ids(data):
        return "ai_runtime guard actor 集合不精确"
    for eid, rec in actors.items():
        if _seq_from_id(eid, _ENTITY_ID_RE) is None or not isinstance(rec, dict) or set(rec) != {"guard_anchor"}:
            return "ai_runtime actor 记录非法"
        anchor = rec.get("guard_anchor")
        model = spatial.get("model")
        if model == "lane":
            valid = (isinstance(anchor, dict) and set(anchor) == {"model", "index"}
                     and anchor.get("model") == "lane"
                     and not isinstance(anchor.get("index"), bool)
                     and isinstance(anchor.get("index"), int))
        else:
            nodes = (((spatial.get("scene_snapshot") or {}).get("mechanics") or {}).get("nodes") or {})
            valid = (isinstance(anchor, dict) and set(anchor) == {"model", "node_id"}
                     and anchor.get("model") == "graph"
                     and isinstance(anchor.get("node_id"), str)
                     and anchor.get("node_id") in nodes)
        if not valid:
            return "AI_GUARD_ANCHOR_MISSING: guard anchor 非法"
    return None


def assert_ai_mutable(data):
    meta = data.get("meta")
    if not isinstance(meta, dict):
        raise ValueError("AI_PROFILE_INVALID: meta 缺失")
    schema = meta.get("schema")
    if isinstance(schema, bool) or not isinstance(schema, int):
        raise ValueError("AI_PROFILE_INVALID: meta.schema 必须是真整数")
    if schema > STATE_SCHEMA:
        raise ValueError(f"AI_PROFILE_INVALID: meta.schema={schema} 高于支持的 {STATE_SCHEMA}")
    if schema == STATE_SCHEMA:
        for side, name, unit in _iter_units(data):
            err = ai_profile_error(unit)
            if err:
                raise ValueError(f"AI_PROFILE_INVALID: {side}.{name}: {err}")
        runtime_err = ai_runtime_error(data)
        if runtime_err:
            raise ValueError(f"AI_RUNTIME_INVALID: {runtime_err}")


def preflight_ai_combat(data):
    """Whole-combat no-dice/no-hook gate used by advance and initiative orchestration."""
    assert_ai_mutable(data)
    if (data.get("meta") or {}).get("schema") != STATE_SCHEMA:
        raise ValueError("AI_PROFILE_INVALID: combat preflight requires current state schema")
    spatial_err = spatial_runtime_error(data)
    if spatial_err:
        raise ValueError(f"AI_RUNTIME_INVALID: {spatial_err}")
    return True


def _spatial_schema_value(spatial):
    """严格解析 JSON schema integer；缺键=旧 v1 shape，显式非 int/布尔=None。"""
    if not isinstance(spatial, dict):
        return None
    if "schema" not in spatial:
        return SPATIAL_LEGACY_SCHEMA
    raw = spatial.get("schema")
    if isinstance(raw, bool) or not isinstance(raw, int):
        return None
    return raw


def _reserved_spatial_entity_ids(data):
    """保留 supported spatial.positions 的合法 ID（含 orphan）；allocator 不得让新单位继承旧 token。"""
    spatial = data.get("spatial")
    if not isinstance(spatial, dict):
        return set()
    if _spatial_schema_value(spatial) not in (SPATIAL_LEGACY_SCHEMA, SPATIAL_OLDER_SCHEMA,
                                              SPATIAL_PREVIOUS_SCHEMA, SPATIAL_SCHEMA):
        return set()
    positions = spatial.get("positions")
    if not isinstance(positions, dict):
        return set()
    reserved = {eid for eid in positions if _seq_from_id(eid, _ENTITY_ID_RE) is not None}
    regions = spatial.get("regions")
    if isinstance(regions, dict):
        for region in regions.values():
            if not isinstance(region, dict):
                continue
            candidates = [region.get("owner_entity_id")]
            members = region.get("manual_members")
            if isinstance(members, list):
                candidates.extend(members)
            for eid in candidates:
                if _seq_from_id(eid, _ENTITY_ID_RE) is not None:
                    reserved.add(eid)
    return reserved


def _ensure_entity_ids(data):
    """补齐/修复实体 ID；首个合法 ID 胜，重复/非法项走唯一 allocator。幂等且不按显示名计算。"""
    meta = data.setdefault("meta", {})
    try:
        seq = max(0, int(meta.get("entity_seq", 0) or 0))
    except (TypeError, ValueError):
        seq = 0
        _append_migration_diagnostic(meta, "meta.entity_seq 非法，已按现有实体 ID 重建")
    reserved = _reserved_spatial_entity_ids(data)
    for eid in reserved:
        seq = max(seq, _seq_from_id(eid, _ENTITY_ID_RE))
    seen = set()
    repair = []
    for side, name, unit in _iter_units(data):
        eid = unit.get("entity_id")
        parsed = _seq_from_id(eid, _ENTITY_ID_RE)
        if parsed is None or eid in seen:
            repair.append((side, name, unit, "重复" if eid in seen else "空或非法"))
            continue
        seen.add(eid)
        seq = max(seq, parsed)
    for side, name, unit, reason in repair:
        while True:
            seq += 1
            eid = f"entity-{seq:06d}"
            if eid not in seen and eid not in reserved:
                break
        old = unit.get("entity_id")
        unit["entity_id"] = eid
        seen.add(eid)
        _append_migration_diagnostic(
            meta, f"{side}.{name} 的 entity_id {reason}（{old!r}），已修复为 {eid}")
    meta["entity_seq"] = seq


def allocate_entity_id(data):
    """为新建实体分配全局唯一稳定 ID。调用者须把返回值写入单位对象。"""
    _ensure_entity_ids(data)
    meta = data.setdefault("meta", {})
    used = {u.get("entity_id") for _, _, u in _iter_units(data)} | _reserved_spatial_entity_ids(data)
    seq = int(meta.get("entity_seq", 0) or 0)
    while True:
        seq += 1
        eid = f"entity-{seq:06d}"
        if eid not in used:
            meta["entity_seq"] = seq
            return eid


def _allocate_scene_id(data):
    meta = data.setdefault("meta", {})
    try:
        seq = max(0, int(meta.get("scene_seq", 0) or 0))
    except (TypeError, ValueError):
        seq = 0
        _append_migration_diagnostic(meta, "meta.scene_seq 非法，已重建")
    current = ((data.get("spatial") or {}).get("scene_instance_id")
               if isinstance(data.get("spatial"), dict) else None)
    parsed = _seq_from_id(current, _SCENE_ID_RE)
    if parsed is not None:
        seq = max(seq, parsed)
    seq += 1
    meta["scene_seq"] = seq
    return f"scene-{seq:06d}"


def allocate_region_id(data):
    """Allocate a stable region instance ID; deleted IDs are never reused."""
    meta = data.setdefault("meta", {})
    try:
        seq = max(0, int(meta.get("region_seq", 0) or 0))
    except (TypeError, ValueError):
        seq = 0
        _append_migration_diagnostic(meta, "meta.region_seq 非法，已按现有 region ID 重建")
    regions = ((data.get("spatial") or {}).get("regions")
               if isinstance(data.get("spatial"), dict) else {})
    used = set()
    if isinstance(regions, dict):
        for rid in regions:
            parsed = _seq_from_id(rid, _REGION_ID_RE)
            if parsed is not None:
                seq = max(seq, parsed); used.add(rid)
    while True:
        seq += 1
        rid = f"region-{seq:06d}"
        if rid not in used:
            meta["region_seq"] = seq
            return rid


def _reserve_scene_sequence(data, scene_id):
    """把合法历史 scene id 计入 meta.scene_seq；返回是否合法，不创建 scene。"""
    meta = data.setdefault("meta", {})
    parsed = _seq_from_id(scene_id, _SCENE_ID_RE)
    if parsed is not None:
        try:
            seq = max(0, int(meta.get("scene_seq", 0) or 0))
        except (TypeError, ValueError):
            seq = 0
            _append_migration_diagnostic(meta, "meta.scene_seq 非法，已按现有 scene_instance_id 重建")
        meta["scene_seq"] = max(seq, parsed)
        return True
    return False


def _sync_active_scene_id(data, spatial):
    """把 active scene id 与 meta.scene_seq 对齐；合法旧 ID 不换，非法/缺失才唯一修复。"""
    meta = data.setdefault("meta", {})
    current = spatial.get("scene_instance_id")
    if _reserve_scene_sequence(data, current):
        return current
    replacement = _allocate_scene_id(data)
    spatial["scene_instance_id"] = replacement
    _append_migration_diagnostic(
        meta, f"active spatial.scene_instance_id 空或非法（{current!r}），已修复为 {replacement}")
    return replacement


def _inactive_spatial(revision=0):
    try:
        revision = max(0, int(revision or 0))
    except (TypeError, ValueError):
        revision = 0
    return {"schema": SPATIAL_SCHEMA, "active": False, "model": "lane",
            "scene_instance_id": None, "scene_def_id": None, "revision": revision,
            "scene_snapshot": None, "step_ft": SPATIAL_STEP_FT,
            "positions": {}, "regions": {}}


def _normalized_revision(meta, value):
    if isinstance(value, bool) or not isinstance(value, int):
        _append_migration_diagnostic(meta, f"spatial.revision 非法（{value!r}），已修复为 0")
        return 0
    if value < 0:
        _append_migration_diagnostic(meta, f"spatial.revision 为负（{value}），已修复为 0")
        return 0
    return value


def _validate_step_ft(meta, value):
    valid = isinstance(value, int) and not isinstance(value, bool) and value == SPATIAL_STEP_FT
    if not valid:
        _append_migration_diagnostic(
            meta, f"lane spatial.step_ft 必须为 {SPATIAL_STEP_FT}（收到 {value!r}），已修复")
    return SPATIAL_STEP_FT


def _strict_nonneg_int(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _safe_movement_request_id(value):
    return (isinstance(value, str) and 16 <= len(value) <= 128
            and all(ch.isascii() and (ch.isalnum() or ch in "-_.:") for ch in value))


def _valid_receipt_move(move):
    """Validate the persisted replay payload before it can cross the bridge again."""
    if not isinstance(move, dict):
        return False
    required = {
        "name", "intent", "dash", "disengage", "target", "from", "to", "steps",
        "before", "after", "oa", "moved", "stopped_reason", "remaining_steps",
        "dash_granted", "disengage_active",
    }
    if not required.issubset(move):
        return False
    if not isinstance(move.get("name"), str) or move.get("intent") not in ("pull", "approach"):
        return False
    if not isinstance(move.get("dash"), bool) or not isinstance(move.get("disengage"), bool):
        return False
    if move.get("target") is not None and not isinstance(move.get("target"), str):
        return False
    for key in ("from", "to", "steps", "remaining_steps"):
        if not _strict_nonneg_int(abs(move.get(key)) if key in ("from", "to")
                                  and isinstance(move.get(key), int) and not isinstance(move.get(key), bool)
                                  else move.get(key)):
            return False
    if not isinstance(move.get("before"), str) or not isinstance(move.get("after"), str):
        return False
    if not isinstance(move.get("oa"), list) or not isinstance(move.get("moved"), bool):
        return False
    if move.get("stopped_reason") is not None and not isinstance(move.get("stopped_reason"), str):
        return False
    return (isinstance(move.get("dash_granted"), bool)
            and isinstance(move.get("disengage_active"), bool))


def unit_by_entity_id(data, entity_id):
    """Resolve a stable entity ID without consulting mutable display names."""
    found = [(side, name, unit) for side, name, unit in _iter_units(data)
             if unit.get("entity_id") == entity_id]
    return found[0] if len(found) == 1 else (None, None, None)


def exact_entity_id(data, display_name):
    """Resolve a display name only when it is an exact, globally unique key."""
    found = [(side, name, unit) for side, name, unit in _iter_units(data)
             if name == display_name]
    if len(found) != 1:
        return None
    eid = found[0][2].get("entity_id")
    return eid if _seq_from_id(eid, _ENTITY_ID_RE) is not None else None


def _region_error(data, rid, region):
    if _seq_from_id(rid, _REGION_ID_RE) is None or not isinstance(region, dict):
        return "region ID/对象非法"
    if region.get("id") != rid or region.get("kind") != "spell_zone":
        return f"{rid} id/kind 非法"
    owner = region.get("owner_entity_id")
    if _seq_from_id(owner, _ENTITY_ID_RE) is None or unit_by_entity_id(data, owner)[2] is None:
        return f"{rid} owner_entity_id 非法或悬空"
    source = region.get("source")
    if (not isinstance(source, dict) or not isinstance(source.get("key"), str)
            or not source.get("key") or not isinstance(source.get("name"), str)
            or not isinstance(source.get("concentration"), bool)):
        return f"{rid} source 非法"
    geometry = region.get("geometry")
    if not isinstance(geometry, dict):
        return f"{rid} geometry 非法"
    model = geometry.get("model")
    if model == "lane":
        cells = geometry.get("cells")
        if (not isinstance(cells, list) or not cells or len(cells) > MAX_MOVE_SEGMENTS
                or len(cells) != len(set(cells))
                or any(isinstance(c, bool) or not isinstance(c, int) for c in cells)
                or geometry.get("scale_ft") != SPATIAL_STEP_FT
                or geometry.get("precision") not in ("coarse", "exact")):
            return f"{rid} lane geometry 非法"
        if "manual_members" in region:
            return f"{rid} lane region 不得含 manual_members"
    elif model == "graph":
        node_ids = geometry.get("node_ids")
        nodes = (((data.get("spatial") or {}).get("scene_snapshot") or {}).get("mechanics") or {}).get("nodes") or {}
        if (set(geometry) != {"model", "node_ids", "precision"}
                or geometry.get("precision") != "topological"
                or not isinstance(node_ids, list) or not node_ids or len(node_ids) > 128
                or len(node_ids) != len(set(node_ids))
                or any(not isinstance(node_id, str) or node_id not in nodes for node_id in node_ids)):
            return f"{rid} graph geometry 非法"
        if "manual_members" in region:
            return f"{rid} graph region 不得含 manual_members"
    elif model == "manual":
        members = region.get("manual_members")
        if (not isinstance(members, list) or len(members) > MAX_MANUAL_MEMBERS
                or len(members) != len(set(members))):
            return f"{rid} manual_members 非法"
        for eid in members:
            if _seq_from_id(eid, _ENTITY_ID_RE) is None or unit_by_entity_id(data, eid)[2] is None:
                return f"{rid} manual_members 含非法或悬空 entity ID"
    else:
        return f"{rid} geometry.model 未支持"
    effects = region.get("effects")
    if not isinstance(effects, list) or len(effects) > MAX_REGION_EFFECTS:
        return f"{rid} effects 非法或超限"
    effect_ids = set()
    for effect in effects:
        if not isinstance(effect, dict) or not isinstance(effect.get("id"), str) or not effect.get("id"):
            return f"{rid} effect ID 非法"
        if effect["id"] in effect_ids:
            return f"{rid} effect ID 重复"
        effect_ids.add(effect["id"])
        if (effect.get("type") != "damage" or effect.get("resolver") != "spell_damage"
                or not isinstance(effect.get("dice"), str) or not effect.get("dice")
                or not isinstance(effect.get("damage_type"), str)):
            return f"{rid}/{effect['id']} resolver 非法或未支持"
        triggers = effect.get("triggers")
        if not isinstance(triggers, list) or not triggers or len(triggers) > 16:
            return f"{rid}/{effect['id']} triggers 非法"
        seen = set()
        for trigger in triggers:
            if (not isinstance(trigger, dict)
                    or trigger.get("event") not in ("enter", "exit", "within", "turn_start", "turn_end")
                    or trigger.get("scope") != "turn"
                    or not isinstance(trigger.get("group"), str) or not trigger.get("group")):
                return f"{rid}/{effect['id']} trigger 非法"
            key = (trigger["event"], trigger["group"])
            if key in seen:
                return f"{rid}/{effect['id']} trigger 重复"
            seen.add(key)
    return None


def _valid_v3_receipt_move(move):
    if not isinstance(move, dict):
        return False
    required = {"name", "actor_entity_id", "intent", "movement_basis", "traversal",
                "from", "to", "spent_steps", "actual_segments", "ordered_events",
                "traversed", "position_changed", "oa", "stopped_reason",
                "remaining_steps", "dash_granted", "disengage_active"}
    if not required.issubset(move):
        return False
    if (not isinstance(move["name"], str)
            or _seq_from_id(move["actor_entity_id"], _ENTITY_ID_RE) is None
            or move["intent"] not in ("pull", "approach")
            or move["movement_basis"] not in ("speed", "action", "bonus_action", "reaction", "external")
            or move["traversal"] not in ("continuous", "teleport")):
        return False
    if any(isinstance(move[k], bool) or not isinstance(move[k], int)
           for k in ("from", "to", "spent_steps", "remaining_steps")):
        return False
    if move["spent_steps"] < 0 or move["remaining_steps"] < 0:
        return False
    segments = move["actual_segments"]
    events = move["ordered_events"]
    if (not isinstance(segments, list) or len(segments) > MAX_MOVE_SEGMENTS
            or not isinstance(events, list) or len(events) > MAX_MOVE_EVENTS):
        return False
    cursor = move["from"]
    spent = 0
    for seq, segment in enumerate(segments):
        if (not isinstance(segment, dict) or segment.get("seq") != seq
                or segment.get("from") != cursor
                or isinstance(segment.get("to"), bool) or not isinstance(segment.get("to"), int)
                or not _strict_nonneg_int(segment.get("cost_steps")) or segment.get("cost_steps") <= 0):
            return False
        cursor = segment["to"]
        spent += segment["cost_steps"]
    if spent != move["spent_steps"]:
        return False
    if not isinstance(move["traversed"], bool) or move["traversed"] != bool(segments):
        return False
    if not isinstance(move["position_changed"], bool) or move["position_changed"] != (move["to"] != move["from"]):
        return False
    for seq, event in enumerate(events):
        if not isinstance(event, dict) or event.get("seq") != seq or not isinstance(event.get("event"), str):
            return False
        rid = event.get("region_id")
        eid = event.get("entity_id")
        if rid is not None and _seq_from_id(rid, _REGION_ID_RE) is None:
            return False
        if eid is not None and _seq_from_id(eid, _ENTITY_ID_RE) is None:
            return False
    return (isinstance(move.get("oa"), list)
            and (move.get("stopped_reason") is None or isinstance(move.get("stopped_reason"), str))
            and isinstance(move.get("dash_granted"), bool)
            and isinstance(move.get("disengage_active"), bool))


RECEIPT2_KEYS = {"receipt_schema", "fingerprint", "plan", "move", "block",
                 "scene_instance_id", "turn_token", "revision_before", "revision_after"}


def _receipt2_hp_tail(result):
    """Frozen helper from the pre-E movement renderer (commit 0f10c1a)."""
    if result.get("_hp_after") is None:
        return None
    hp = result["_hp_after"]
    target = result["target"]
    base = f"{target} → {'毁灭/倒地' if hp <= 0 else str(hp) + 'HP'}"
    event = result.get("_event") or {}
    if event.get("dead"):
        base += " ☠"
    elif event.get("downed"):
        base += " 💀濒死"
    elif event.get("death_fail"):
        base += f" 💀死豁失败+{event['death_fail']}"
    return base


def _receipt2_cond_save_lines(saves):
    """Frozen T-049 condition-save lines used by the receipt2 renderer."""
    lines = []
    for save in (saves or []):
        trigger = "受伤·优势" if save.get("trigger") == "damage" else "回合末"
        line = (f"{save['name']} 重豁免（{save['spell']}·{trigger}）"
                f"{save.get('detail')}+{save['mod']}={save['total']} vs DC {save['dc']} → "
                + (("解除！" + "·".join(save.get("cleared") or []))
                   if save["success"] else "仍持续"))
        lines.append(line)
        if save.get("conc_released"):
            lines.append(f"  ⟳ {save['conc_released']} 的 {save['spell']} 专注解除（场上已无人受其控）")
    return lines


def _receipt2_block_v2(move):
    """Pure, versioned copy of pre-E ``dnd_bridge.move_block`` semantics.

    Receipt2 persisted both the outcome tree and this exact display artifact.  A
    canonical v2 renderer lets validation accept every genuine detailed historical
    shape while rejecting any added, dropped, reordered or edited public line.
    """
    name = move.get("name", "")
    if move.get("traversed", move.get("moved")):
        if move.get("intent") == "pull":
            label = "撤退(脱离)" if move.get("disengage") else (
                "疾跑" if move.get("dash") else "拉开")
        else:
            label = "疾跑" if move.get("dash") else "逼近"
        band = f"{move.get('before') or '?'}→{move.get('after') or '?'}"
        actual_segments = move.get("actual_segments") or []
        if actual_segments:
            actual_route = [actual_segments[0].get("from")]
            actual_route += [segment.get("to") for segment in actual_segments]
        else:
            actual_route = list(move.get("route") or []) if "actual_segments" not in move else []
        route = "→".join(str(value) for value in actual_route if value is not None)
        lines = [f"{name} {label}：{band}（移 {move.get('spent_steps', move.get('steps', 0))} 步"
                 + (f"；路径 {route}" if route else "") + "）"]
    else:
        lines = [f"{name} 原地（无处可移）"]
    for opportunity in move.get("oa", []):
        attacker, target = opportunity.get("attacker"), opportunity.get("target")
        if opportunity.get("hit") and opportunity.get("damage"):
            tail = _receipt2_hp_tail(opportunity)
            lines.append(f"{attacker} 借机攻击 {target}（反应）→ 伤害 {opportunity['damage']}"
                         + (f"｜{tail}" if tail else ""))
        else:
            lines.append(f"{attacker} 借机攻击 {target}（反应）→ 未中")
    for event in move.get("ordered_events") or []:
        if event.get("event") not in ("enter", "exit", "within"):
            continue
        lines.append(f"区域 {event.get('region_id')} · {event.get('event')}")
        for effect in event.get("effects") or []:
            if effect.get("suppressed"):
                lines.append(f"  {effect.get('effect_id')} 已在本回合触发·不重复")
            elif effect.get("applied"):
                result = effect.get("result") or {}
                lines.append(f"  {result.get('target') or name} 受 {effect.get('damage')} {effect.get('roll')}"
                             + (f" → HP {result.get('hp')}" if result.get("hp") else ""))
                lines += _receipt2_cond_save_lines(result.get("cond_saves"))
    if move.get("stopped_reason"):
        lines.append(f"移动中断：{move['stopped_reason']}")
    return "<DND_SYS>\n" + "\n".join("〔" + line + "〕" for line in lines if line) + "\n</DND_SYS>"


def _receipt2_error(rec, scene_id, turn_token, revision):
    if not isinstance(rec, dict) or set(rec) != RECEIPT2_KEYS or rec.get("receipt_schema") != 2:
        return "receipt2 键集合/schema 非法"
    if not isinstance(rec.get("fingerprint"), str) or re.fullmatch(r"[0-9a-f]{64}", rec["fingerprint"]) is None:
        return "receipt2 fingerprint 非法"
    plan, move = rec.get("plan"), rec.get("move")
    if (not isinstance(plan, dict) or set(plan) != {"actor_entity_id", "target_entity_id", "route"}
            or _seq_from_id(plan.get("actor_entity_id"), _ENTITY_ID_RE) is None
            or (plan.get("target_entity_id") is not None
                and _seq_from_id(plan.get("target_entity_id"), _ENTITY_ID_RE) is None)
            or not isinstance(plan.get("route"), list)
            or not all(isinstance(x, int) and not isinstance(x, bool) for x in plan["route"])
            or not _valid_v3_receipt_move(move)
            or plan.get("actor_entity_id") != move.get("actor_entity_id")
            or plan.get("target_entity_id") != move.get("target_entity_id")):
        return "receipt2 plan/move 非法"
    try:
        block_invalid = (not isinstance(rec.get("block"), str)
                         or len(rec["block"].encode("utf-8")) > 65536
                         or rec["block"] != _receipt2_block_v2(move))
    except (AttributeError, KeyError, TypeError, UnicodeError, ValueError):
        block_invalid = True
    if (block_invalid
            or rec.get("scene_instance_id") != scene_id or rec.get("turn_token") != turn_token
            or not _strict_nonneg_int(rec.get("revision_before"))
            or not _strict_nonneg_int(rec.get("revision_after"))
            or rec["revision_after"] < rec["revision_before"]
            or rec["revision_after"] > rec["revision_before"] + 1
            or rec["revision_after"] > revision):
        return "receipt2 block/identity/revision 非法"
    return None


def _spatial_runtime_error_v3(data):
    spatial = data.get("spatial")
    if not isinstance(spatial, dict) or _spatial_schema_value(spatial) != SPATIAL_SCHEMA:
        return None
    if not isinstance(spatial.get("active"), bool):
        return "spatial.active 非法"
    if (spatial.get("model") != "lane"
            or spatial.get("step_ft") != SPATIAL_STEP_FT
            or not _strict_nonneg_int(spatial.get("revision"))):
        return "spatial model/step_ft/revision 非法"
    positions = spatial.get("positions")
    if not isinstance(positions, dict):
        return "spatial.positions 非法"
    for eid, rec in positions.items():
        if (_seq_from_id(eid, _ENTITY_ID_RE) is None
                or unit_by_entity_id(data, eid)[2] is None
                or not isinstance(rec, dict)
                or isinstance(rec.get("index"), bool)
                or not isinstance(rec.get("index"), int)):
            return "spatial.positions 含非法或悬空记录"
    if not spatial.get("active"):
        cb = data.get("combat")
        if isinstance(cb, dict) and cb.get("active"):
            return "active combat 不允许 spatial.active=false"
        forbidden = ("movement", "idempotency", "region_ledger", "turn_phase")
        if (any(k in spatial for k in forbidden) or spatial.get("regions") != {}
                or spatial.get("scene_instance_id") is not None
                or spatial.get("scene_def_id") is not None):
            return "inactive spatial 含回合 runtime/regions"
        return None
    cb = data.get("combat")
    if not isinstance(cb, dict):
        return "combat 不是对象"
    if not cb.get("active"):
        return None
    if not _strict_nonneg_int(cb.get("turn_seq")) or cb.get("turn_seq") < 1:
        return "combat.turn_seq 非法"
    scene_id = spatial.get("scene_instance_id")
    if _seq_from_id(scene_id, _SCENE_ID_RE) is None:
        return "spatial.scene_instance_id 非法"
    regions = spatial.get("regions")
    if not isinstance(regions, dict) or len(regions) > MAX_ACTIVE_REGIONS:
        return "spatial.regions 非法或超限"
    for rid, region in regions.items():
        err = _region_error(data, rid, region)
        if err:
            return err
    current_name, current_side, current_key, current_unit = current_combat_actor(data)
    expected_actor_id = current_unit.get("entity_id") if current_unit else None
    if expected_actor_id is not None and _seq_from_id(expected_actor_id, _ENTITY_ID_RE) is None:
        return "当前 actor entity_id 非法"
    if expected_actor_id is not None and expected_actor_id not in positions:
        return "当前 actor 缺少 spatial position"
    # Current v3 scenes never synthesize positions during a mutation.  Every living,
    # addressable initiative entry must already belong to the scene; missing/removed
    # entries remain legal only when they no longer resolve to a live unit.
    for entry in cb.get("order") or []:
        if not isinstance(entry, dict):
            continue
        entry_unit = None
        entry_id = entry.get("entity_id")
        if isinstance(entry_id, str):
            entry_unit = unit_by_entity_id(data, entry_id)[2]
        if entry_unit is None:
            entry_name = entry.get("name")
            preferred = entry.get("side")
            sides = (preferred,) if preferred in ("party", "foes") else ("party", "foes")
            for candidate in sides:
                candidate_unit = (data.get(candidate) or {}).get(entry_name)
                if isinstance(candidate_unit, dict):
                    entry_unit = candidate_unit
                    break
        if entry_unit is not None and not is_dead(entry_unit):
            live_id = entry_unit.get("entity_id")
            if live_id not in positions:
                return "initiative 中存活单位缺少 spatial position"
    expected_token = (f"{scene_id}:turn-{cb['turn_seq']}:{expected_actor_id}"
                      if expected_actor_id else None)
    phase = spatial.get("turn_phase")
    ledger = spatial.get("region_ledger")
    if not isinstance(phase, dict) or not isinstance(ledger, dict):
        return "spatial turn_phase/region_ledger 缺失"
    if (phase.get("turn_token") != expected_token
            or not isinstance(phase.get("start_resolved"), bool)
            or not isinstance(phase.get("end_resolved"), bool)
            or not isinstance(phase.get("was_down_at_turn_start"), bool)
            or not isinstance(phase.get("newly_downed_by_start"), bool)):
        return "spatial.turn_phase 非法或与当前回合不一致"
    entries = ledger.get("entries")
    if ledger.get("turn_token") != expected_token or not isinstance(entries, list):
        return "spatial.region_ledger 非法或与当前回合不一致"
    if len(entries) > MAX_REGION_LEDGER_ENTRIES:
        return "spatial.region_ledger 超出上限"
    seen_entries = set()
    for entry in entries:
        if not isinstance(entry, dict):
            return "spatial.region_ledger entry 非法"
        rid, effect_id, eid, group = (entry.get("region_id"), entry.get("effect_id"),
                                      entry.get("entity_id"), entry.get("group"))
        key = (rid, effect_id, eid, group)
        if key in seen_entries:
            return "spatial.region_ledger entry 重复"
        seen_entries.add(key)
        region = regions.get(rid)
        if not region or unit_by_entity_id(data, eid)[2] is None or not isinstance(group, str) or not group:
            return "spatial.region_ledger 含悬空引用"
        effect = next((x for x in region.get("effects", []) if x.get("id") == effect_id), None)
        if not effect or group not in {x.get("group") for x in effect.get("triggers", [])}:
            return "spatial.region_ledger effect/group 悬空"
    movement = spatial.get("movement")
    idem = spatial.get("idempotency")
    if (movement is None) != (idem is None):
        return "spatial movement/idempotency 缓存不完整"
    if expected_actor_id is None and movement is not None:
        return "spatial 当前 actor 缺失但仍有移动缓存"
    if movement is None:
        return None
    if not isinstance(movement, dict) or movement.get("turn_token") != expected_token or movement.get("actor_id") != expected_actor_id:
        return "spatial.movement identity 非法"
    for key in ("base_speed_ft", "base_steps", "spent_steps", "request_count"):
        if not _strict_nonneg_int(movement.get(key)):
            return f"spatial.movement.{key} 非法"
    for key in ("dash_granted", "disengage_active", "accepted_move"):
        if not isinstance(movement.get(key), bool):
            return f"spatial.movement.{key} 非法"
    step_ft = spatial.get("step_ft")
    if movement["base_steps"] != movement["base_speed_ft"] // step_ft:
        return "spatial.movement base_speed_ft/base_steps 不一致"
    if movement["spent_steps"] > movement["base_steps"] * (2 if movement["dash_granted"] else 1):
        return "spatial.movement.spent_steps 超出冻结额度"
    if movement["accepted_move"] != (movement["request_count"] > 0):
        return "spatial.movement.accepted_move/request_count 不一致"
    if not isinstance(idem, dict) or idem.get("turn_token") != expected_token or idem.get("max_entries") != 64:
        return "spatial.idempotency identity 非法"
    order, items = idem.get("order"), idem.get("items")
    if (not isinstance(order, list) or not isinstance(items, dict)
            or len(order) != len(set(order)) or set(order) != set(items)
            or len(order) > 64 or not all(_safe_movement_request_id(x) for x in order)):
        return "spatial.idempotency order/items 非法或超限"
    for request_id in order:
        rec = items.get(request_id)
        if not isinstance(rec, dict):
            return "spatial.idempotency receipt 非法"
        try:
            payload_bytes = len(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except Exception:
            return "spatial.idempotency receipt 不可序列化"
        if payload_bytes > 65536:
            return "spatial.idempotency receipt payload 超限"
        fingerprint = rec.get("fingerprint")
        if not isinstance(fingerprint, str) or re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None:
            return "spatial.idempotency receipt fingerprint 非法"
        move = rec.get("move")
        if rec.get("receipt_schema") == 2:
            receipt_err = _receipt2_error(rec, scene_id, expected_token, spatial.get("revision", 0))
            if receipt_err:
                return receipt_err
        elif rec.get("receipt_schema") == 3:
            receipt_err = _receipt3_error(data, rec, scene_id, expected_token, spatial.get("revision", 0))
            if receipt_err:
                return receipt_err
        elif not _valid_receipt_move(move):
            return "spatial.idempotency legacy receipt move 非法"
        if (not isinstance(rec.get("block"), str)
                or rec.get("scene_instance_id") != scene_id
                or rec.get("turn_token") != expected_token
                or not _strict_nonneg_int(rec.get("revision_before"))
                or not _strict_nonneg_int(rec.get("revision_after"))
                or rec["revision_after"] < rec["revision_before"]
                or rec["revision_after"] > rec["revision_before"] + 1
                or rec["revision_after"] > spatial.get("revision", 0)):
            return "spatial.idempotency receipt 元数据非法"
    if movement["request_count"] < len(order):
        return "spatial movement request_count 小于 receipt 数"
    return None


def _public_locator_error(locator):
    if not isinstance(locator, dict) or not isinstance(locator.get("label"), str):
        return "public locator 非法"
    if locator.get("model") == "lane":
        if set(locator) != {"model", "index", "label"} or isinstance(locator.get("index"), bool) or not isinstance(locator.get("index"), int):
            return "public lane locator 非法"
    elif locator.get("model") == "graph":
        if set(locator) != {"model", "node_id", "label"} or not isinstance(locator.get("node_id"), str):
            return "public graph locator 非法"
    else:
        return "public locator model 非法"
    return None


PUBLIC_MOVE_KEYS = {"schema", "actor_entity_id", "actor_name", "request_mode", "intent",
                    "target_entity_id", "target_name", "from", "to", "actual_segments",
                    "spent_steps", "remaining_steps", "traversed", "position_changed",
                    "spatial_changed", "stopped_reason", "before", "after", "dash_granted",
                    "disengage_active", "oa_labels", "event_labels"}


def public_move_error(move):
    if not isinstance(move, dict) or set(move) != PUBLIC_MOVE_KEYS:
        return "public_move 键集合非法"
    if isinstance(move.get("schema"), bool) or move.get("schema") != 1:
        return "public_move.schema 非法"
    if _seq_from_id(move.get("actor_entity_id"), _ENTITY_ID_RE) is None or not isinstance(move.get("actor_name"), str):
        return "public_move actor 非法"
    if move.get("request_mode") not in ("intent", "destination"):
        return "public_move request_mode 非法"
    if move.get("intent") is not None and move.get("intent") not in ("pull", "approach"):
        return "public_move intent 非法"
    if move.get("target_entity_id") is not None and _seq_from_id(move.get("target_entity_id"), _ENTITY_ID_RE) is None:
        return "public_move target_entity_id 非法"
    if _public_locator_error(move.get("from")) or _public_locator_error(move.get("to")):
        return "public_move locator 非法"
    segments = move.get("actual_segments")
    if not isinstance(segments, list) or len(segments) > MAX_MOVE_SEGMENTS:
        return "public_move segments 非法或超限"
    cursor = move["from"]
    spent = 0
    for seq, segment in enumerate(segments):
        if (not isinstance(segment, dict) or set(segment) != {"seq", "from", "to", "cost_steps"}
                or segment.get("seq") != seq or segment.get("from") != cursor
                or _public_locator_error(segment.get("from")) or _public_locator_error(segment.get("to"))
                or not _strict_nonneg_int(segment.get("cost_steps")) or segment["cost_steps"] < 1):
            return "public_move segment 非法"
        cursor = segment["to"]; spent += segment["cost_steps"]
    if cursor != move["to"] or move.get("spent_steps") != spent:
        return "public_move path/spent 不一致"
    if any(not isinstance(move.get(key), bool) for key in
           ("traversed", "position_changed", "spatial_changed", "dash_granted", "disengage_active")):
        return "public_move bool 字段非法"
    if move["traversed"] != bool(segments) or move["position_changed"] != (move["from"] != move["to"]):
        return "public_move path flags 不一致"
    if not _strict_nonneg_int(move.get("remaining_steps")):
        return "public_move remaining_steps 非法"
    if any(not isinstance(move.get(key), list) or not all(isinstance(x, str) for x in move[key])
           for key in ("oa_labels", "event_labels")):
        return "public_move labels 非法"
    return None


RECEIPT3_REQUEST_INTENT_KEYS = {"model", "actor_name", "intent", "target_name",
                                "target_entity_id", "steps", "dash", "disengage"}
RECEIPT3_REQUEST_DESTINATION_KEYS = {"model", "actor_name", "destination", "steps",
                                     "dash", "disengage"}
RECEIPT3_PLAN_KEYS = {"actor_entity_id", "target_entity_id", "requested_destination",
                      "planned_destination", "planned_segments", "max_steps",
                      "movement_basis", "traversal"}
RECEIPT3_RESULT_KEYS = {"actor_entity_id", "actor_name", "request_mode", "intent",
                        "target_entity_id", "target_name", "from", "to", "actual_segments",
                        "spent_steps", "remaining_steps", "ordered_events", "oa", "traversed",
                        "position_changed", "spatial_changed", "stopped_reason", "before", "after",
                        "dash_granted", "disengage_active"}


def _internal_locator_error(locator, model=None):
    if not isinstance(locator, dict) or locator.get("model") not in ("lane", "graph"):
        return "internal locator 非法"
    if model is not None and locator.get("model") != model:
        return "internal locator model 不一致"
    if locator["model"] == "lane":
        if (set(locator) != {"model", "index"} or isinstance(locator.get("index"), bool)
                or not isinstance(locator.get("index"), int)):
            return "internal lane locator 非法"
    elif set(locator) != {"model", "node_id"} or not isinstance(locator.get("node_id"), str):
        return "internal graph locator 非法"
    return None


def _internal_segments_error(segments, model, start=None, end=None):
    if not isinstance(segments, list) or len(segments) > MAX_MOVE_SEGMENTS:
        return "internal segments 非法或超限"
    cursor = start
    spent = 0
    for seq, segment in enumerate(segments):
        if (not isinstance(segment, dict) or set(segment) != {"seq", "from", "to", "cost_steps"}
                or segment.get("seq") != seq or _internal_locator_error(segment.get("from"), model)
                or _internal_locator_error(segment.get("to"), model)
                or not _strict_nonneg_int(segment.get("cost_steps")) or segment["cost_steps"] < 1
                or (cursor is not None and segment["from"] != cursor)):
            return "internal segment 非法或不连续"
        cursor = segment["to"]
        spent += segment["cost_steps"]
    if end is not None and cursor != end:
        return "internal segment 终点不一致"
    return spent


RECEIPT3_STOP_REASONS = {"POSITION_CHANGED_BY_EFFECT", "REGION_MOVEMENT_STOPPED",
                         "SPATIAL_CAPACITY_BLOCKED", "SPATIAL_LOCATOR_INVALID",
                         "SPEED_REDUCED", "oa_incapacitated"}
RECEIPT3_BAND_NAMES = {"", "贴身", "近", "远"}


def receipt3_public_block(public):
    """Actual-only public block renderer for a receipt3 ``public_move``.

    Byte-identical to ``dnd_bridge._public_move_block``; the bridge delegates here so
    there is a single canonical renderer.  It can only see the public projection, never
    planned_segments / internal ids / hashes.
    """
    name = public.get("actor_name", "")
    if public.get("traversed"):
        if public.get("intent") == "pull":
            label = "撤退(脱离)" if public.get("disengage_active") else (
                "疾跑" if public.get("dash_granted") else "拉开")
        else:
            label = "疾跑" if public.get("dash_granted") else "逼近"
        band = f"{public.get('before') or '?'}→{public.get('after') or '?'}"
        segments = public.get("actual_segments") or []
        route = []
        if segments:
            route.append((segments[0].get("from") or {}).get("label", ""))
            route.extend((segment.get("to") or {}).get("label", "") for segment in segments)
        route_text = "→".join(lbl for lbl in route if lbl)
        lines = [f"{name} {label}：{band}（移 {public.get('spent_steps', 0)} 步"
                 + (f"；路径 {route_text}" if route_text else "") + "）"]
    else:
        lines = [f"{name} 原地（无处可移）"]
    lines.extend(public.get("oa_labels") or [])
    lines.extend(public.get("event_labels") or [])
    if public.get("stopped_reason"):
        lines.append(f"移动中断：{public['stopped_reason']}")
    return "<DND_SYS>\n" + "\n".join("〔" + line + "〕" for line in lines if line) + "\n</DND_SYS>"


def _receipt3_name_source(data):
    """Controlled, prune-surviving ``entity_id -> display name`` source for public labels.

    Names are taken from the frozen initiative ``combat.order`` (each entry carries the
    stable ``entity_id`` + the name it had when it entered the fight) with the live roster
    as a fallback.  During active combat ``prune_dead_foes`` deletes the dead unit from
    ``party/foes`` but deliberately leaves its ``combat.order`` entry, so a unit pruned
    later in the same turn is still resolvable here — an earlier receipt still replays.
    Public names are ALWAYS derived from this map via the receipt's stable entity IDs,
    never trusted from ``result``'s free-text name fields.
    """
    names = {}
    for entry in ((data.get("combat") or {}).get("order") or []):
        if isinstance(entry, dict):
            eid, nm = entry.get("entity_id"), entry.get("name")
            if isinstance(eid, str) and isinstance(nm, str):
                names.setdefault(eid, nm)
    for _side, name, unit in _iter_units(data):
        eid = unit.get("entity_id")
        if isinstance(eid, str) and isinstance(name, str):
            names.setdefault(eid, name)
    return names


def _receipt3_project_public(data, result, request_mode, names=None):
    """Deterministically project the *authoritative* receipt3 result into the single
    public_move allowed on the wire.  Locators come from the pinned snapshot via
    ``public_locator``; every player-visible NAME is resolved from stable entity IDs
    through ``_receipt3_name_source`` (never from result's free strings), so validation
    can exact-compare and a co-tampered result cannot inject text into the wire."""
    if names is None:
        names = _receipt3_name_source(data)
    actual = [{"seq": s["seq"], "from": public_locator(data, s["from"]),
               "to": public_locator(data, s["to"]), "cost_steps": s["cost_steps"]}
              for s in result["actual_segments"]]
    oa_labels = [f"{names.get(oa.get('attacker_entity_id'), '')} 借机攻击 "
                 f"{names.get(oa.get('target_entity_id'), '')}："
                 f"{'命中' if oa.get('hit') else '未中'}" for oa in result["oa"]]
    event_labels = [f"区域 {event['region_id']} · {event['event']}"
                    for event in result["ordered_events"]
                    if event.get("event") in ("enter", "exit", "within")]
    actor_id = result["actor_entity_id"]
    target_id = result["target_entity_id"] if request_mode == "intent" else None
    return {"schema": 1, "actor_entity_id": actor_id,
            "actor_name": names.get(actor_id, ""), "request_mode": request_mode,
            "intent": result["intent"] if request_mode == "intent" else None,
            "target_entity_id": target_id,
            "target_name": (names.get(target_id) if target_id is not None else None),
            "from": public_locator(data, result["from"]),
            "to": public_locator(data, result["to"]),
            "actual_segments": actual, "spent_steps": result["spent_steps"],
            "remaining_steps": result["remaining_steps"], "traversed": result["traversed"],
            "position_changed": result["position_changed"],
            "spatial_changed": result["spatial_changed"],
            "stopped_reason": result["stopped_reason"], "before": result["before"],
            "after": result["after"], "dash_granted": result["dash_granted"],
            "disengage_active": result["disengage_active"],
            "oa_labels": oa_labels, "event_labels": event_labels}


def receipt3_public_projection(data, result, request_mode):
    """Return the canonical (public_move, block) for a validated receipt3 result.

    The bridge writer and the hub validator both call this, so a legitimate write and
    its later validation cannot drift, and no tampered public_move/block survives.
    """
    public = _receipt3_project_public(data, result, request_mode)
    return public, receipt3_public_block(public)


# ── Versioned exact outcome validators (AK §6.4): the nested OA attack result and region
# ── effect outcome stored in receipt3 must NOT be free JSON.  These mirror the T-054C
# ── producers (dnd5e.attack / resolve_and_apply_attack / apply_damage_with_followup /
# ── _conc_save / repeat_cond_saves / _on_hit_saves / _resolve_region_event) exactly:
# ── known required/optional key sets, exact/type-checked nested objects, unknown keys
# ── rejected.  No keyword blacklist — closure over the legal key set is the whole point.

def _r3_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _r3_ints(v):
    return isinstance(v, list) and all(_r3_int(x) for x in v)


def _r3_strs(v):
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


_R3_EVENT_KEYS = {"dmg", "downed", "dead", "death_fail", "conc_save_dc", "conc_broken", "cond_dmg_saves"}


def _r3_event_error(ev):
    if not isinstance(ev, dict) or set(ev) != _R3_EVENT_KEYS:
        return "damage event 键集合非法"
    if (not _r3_int(ev["dmg"]) or not _r3_int(ev["death_fail"])
            or not (ev["conc_save_dc"] is None or _r3_int(ev["conc_save_dc"]))
            or any(not isinstance(ev[k], bool) for k in ("downed", "dead", "conc_broken", "cond_dmg_saves"))):
        return "damage event 字段类型非法"
    return None


_R3_CONC_SAVE_KEYS = {"d20", "mod", "total", "dc", "success", "spell"}


def _r3_conc_save_error(cs):
    if not isinstance(cs, dict) or set(cs) != _R3_CONC_SAVE_KEYS:
        return "conc_save 键集合非法"
    if (any(not _r3_int(cs[k]) for k in ("d20", "mod", "total", "dc"))
            or not isinstance(cs["success"], bool)
            or not (cs["spell"] is None or isinstance(cs["spell"], str))):
        return "conc_save 字段类型非法"
    return None


_R3_COND_SAVE_KEYS = {"name", "spell", "ability", "trigger", "adv", "d20", "detail",
                      "mod", "total", "dc", "success", "cleared", "conc_released"}


def _r3_cond_saves_error(lst):
    if not isinstance(lst, list):
        return "cond_saves 非法"
    for cs in lst:
        if not isinstance(cs, dict) or set(cs) != _R3_COND_SAVE_KEYS:
            return "cond_save 键集合非法"
        if (any(not isinstance(cs[k], str) for k in ("name", "spell", "ability", "trigger", "detail"))
                or any(not isinstance(cs[k], bool) for k in ("adv", "success"))
                or any(not _r3_int(cs[k]) for k in ("d20", "mod", "total", "dc"))
                or not _r3_strs(cs["cleared"])
                or not (cs["conc_released"] is None or isinstance(cs["conc_released"], str))):
            return "cond_save 字段类型非法"
    return None


_R3_ON_HIT_EXEMPT_KEYS = {"name", "cond", "exempt", "race"}
_R3_ON_HIT_NORMAL_KEYS = {"name", "cond", "ability", "d20", "detail", "mod", "total", "dc", "success", "exempt"}


def _r3_on_hit_error(lst):
    if not isinstance(lst, list):
        return "on_hit 非法"
    for oh in lst:
        if not isinstance(oh, dict) or not isinstance(oh.get("exempt"), bool):
            return "on_hit exempt 非法"
        if oh["exempt"]:
            if set(oh) != _R3_ON_HIT_EXEMPT_KEYS or any(not isinstance(oh[k], str) for k in ("name", "cond", "race")):
                return "on_hit exempt 记录非法"
        else:
            if (set(oh) != _R3_ON_HIT_NORMAL_KEYS
                    or any(not isinstance(oh[k], str) for k in ("name", "cond", "ability", "detail"))
                    or any(not _r3_int(oh[k]) for k in ("d20", "mod", "total", "dc"))
                    or not isinstance(oh["success"], bool)):
                return "on_hit normal 记录非法"
    return None


_R3_DAMAGE_RESULT_REQUIRED = {"target", "hp", "event"}
_R3_DAMAGE_RESULT_OPTIONAL = {"conc_save", "cond_saves"}


def _r3_damage_result_error(dr):
    if not isinstance(dr, dict):
        return "damage result 非法"
    keys = set(dr)
    if not (_R3_DAMAGE_RESULT_REQUIRED <= keys <= (_R3_DAMAGE_RESULT_REQUIRED | _R3_DAMAGE_RESULT_OPTIONAL)):
        return "damage result 键集合非法"
    if not isinstance(dr["target"], str) or not isinstance(dr["hp"], str):
        return "damage result target/hp 非法"
    if _r3_event_error(dr["event"]):
        return "damage result event 非法"
    if "conc_save" in dr and _r3_conc_save_error(dr["conc_save"]):
        return "damage result conc_save 非法"
    if "cond_saves" in dr and _r3_cond_saves_error(dr["cond_saves"]):
        return "damage result cond_saves 非法"
    return None


_R3_OA_REQUIRED = {"attacker", "target", "mode", "attacker_entity_id", "target_entity_id",
                   "adv_src", "dis_src", "autocrit_src", "_consume_once", "hit", "damage",
                   "crit", "_oa", "visibility"}
_R3_OA_OPTIONAL = {"jiaobei", "weapon_roll", "sneak_roll", "scale", "d20", "detail", "bonus",
                   "total", "ac", "fumble", "autocrit", "_event", "_hp_after", "_hp_max",
                   "_conc_save", "_cond_saves", "_on_hit"}


def _r3_oa_outcome_error(oa):
    """Exact validator for one OA attack outcome (result.oa[i] and ordered_events.oa.result)."""
    if not isinstance(oa, dict):
        return "OA 结果非法"
    keys = set(oa)
    if not (_R3_OA_REQUIRED <= keys <= (_R3_OA_REQUIRED | _R3_OA_OPTIONAL)):
        return "OA 结果键集合非法"
    if (any(not isinstance(oa[k], str) for k in ("attacker", "target", "mode",
                                                 "attacker_entity_id", "target_entity_id"))
            or oa["mode"] not in ("d20", "jiaobei") or oa["visibility"] != "abstract" or oa["_oa"] is not True
            or any(not _r3_strs(oa[k]) for k in ("adv_src", "dis_src", "autocrit_src", "_consume_once"))
            or not isinstance(oa["hit"], bool) or not _r3_int(oa["damage"]) or not isinstance(oa["crit"], bool)
            or _seq_from_id(oa["attacker_entity_id"], _ENTITY_ID_RE) is None
            or _seq_from_id(oa["target_entity_id"], _ENTITY_ID_RE) is None):
        return "OA 结果必备字段非法"
    for k in ("jiaobei", "detail", "scale"):
        if k in oa and not isinstance(oa[k], str):
            return f"OA {k} 非法"
    for k in ("weapon_roll", "sneak_roll"):
        if k in oa and not _r3_ints(oa[k]):
            return f"OA {k} 非法"
    for k in ("d20", "bonus", "total", "ac", "_hp_after", "_hp_max"):
        if k in oa and not _r3_int(oa[k]):
            return f"OA {k} 非法"
    if "fumble" in oa and not isinstance(oa["fumble"], bool):
        return "OA fumble 非法"
    if "autocrit" in oa and oa["autocrit"] is not True:
        return "OA autocrit 非法"
    if "_event" in oa and _r3_event_error(oa["_event"]):
        return "OA _event 非法"
    if "_conc_save" in oa and _r3_conc_save_error(oa["_conc_save"]):
        return "OA _conc_save 非法"
    if "_cond_saves" in oa and _r3_cond_saves_error(oa["_cond_saves"]):
        return "OA _cond_saves 非法"
    if "_on_hit" in oa and _r3_on_hit_error(oa["_on_hit"]):
        return "OA _on_hit 非法"
    return None


_R3_REGION_SUPPRESSED_KEYS = {"effect_id", "group", "applied", "suppressed"}
_R3_REGION_APPLIED_KEYS = {"effect_id", "group", "applied", "dice", "roll", "damage",
                           "damage_type", "result"}


def _r3_region_effect_error(eff):
    """Exact validator for one region effect outcome (ordered_events enter/exit/within)."""
    if not isinstance(eff, dict) or not isinstance(eff.get("applied"), bool):
        return "region effect applied 非法"
    if not isinstance(eff.get("effect_id"), str) or not isinstance(eff.get("group"), str):
        return "region effect id/group 非法"
    if not eff["applied"]:
        if set(eff) != _R3_REGION_SUPPRESSED_KEYS or eff.get("suppressed") != "already_triggered":
            return "region effect suppressed 非法"
    else:
        if set(eff) != _R3_REGION_APPLIED_KEYS:
            return "region effect applied 键集合非法"
        if (not isinstance(eff["dice"], str) or not _r3_ints(eff["roll"]) or not _r3_int(eff["damage"])
                or not (eff["damage_type"] is None or isinstance(eff["damage_type"], str))):
            return "region effect applied 字段非法"
        if _r3_damage_result_error(eff["result"]):
            return "region effect result 非法"
    return None


def _receipt3_error(data, rec, scene_id, turn_token, revision):
    required = {"receipt_schema", "fingerprint_schema", "fingerprint", "request_mode",
                "request", "plan", "result", "public_move", "block", "scene_instance_id",
                "turn_token", "revision_before", "revision_after"}
    if not isinstance(rec, dict) or set(rec) != required:
        return "receipt3 键集合非法"
    if rec.get("receipt_schema") != 3 or isinstance(rec.get("receipt_schema"), bool) or rec.get("fingerprint_schema") != 3 or isinstance(rec.get("fingerprint_schema"), bool):
        return "receipt3 schema 非法"
    if not isinstance(rec.get("fingerprint"), str) or re.fullmatch(r"[0-9a-f]{64}", rec["fingerprint"]) is None:
        return "receipt3 fingerprint 非法"
    if rec.get("request_mode") not in ("intent", "destination") or rec.get("scene_instance_id") != scene_id or rec.get("turn_token") != turn_token:
        return "receipt3 identity 非法"
    if (not _strict_nonneg_int(rec.get("revision_before")) or not _strict_nonneg_int(rec.get("revision_after"))
            or rec["revision_after"] < rec["revision_before"]
            or rec["revision_after"] > rec["revision_before"] + 1
            or rec["revision_after"] > revision):
        return "receipt3 revision 非法"
    public = rec.get("public_move")
    if public_move_error(public) or not isinstance(rec.get("block"), str):
        return "receipt3 public/block 非法"
    request, plan, result = rec.get("request"), rec.get("plan"), rec.get("result")
    if not isinstance(request, dict) or not isinstance(plan, dict) or not isinstance(result, dict):
        return "receipt3 request/plan/result 非法"
    mode = rec["request_mode"]
    request_keys = (RECEIPT3_REQUEST_INTENT_KEYS if mode == "intent"
                    else RECEIPT3_REQUEST_DESTINATION_KEYS)
    model = request.get("model")
    if (set(request) != request_keys or model not in ("lane", "graph")
            or not isinstance(request.get("actor_name"), str)
            or (request.get("steps") is not None
                and (not _strict_nonneg_int(request["steps"]) or request["steps"] < 1))
            or not isinstance(request.get("dash"), bool)
            or not isinstance(request.get("disengage"), bool)):
        return "receipt3 request exact schema 非法"
    if mode == "intent":
        if (request.get("intent") not in ("pull", "approach")
                or not isinstance(request.get("target_name"), str)
                or (request.get("target_entity_id") is not None
                    and _seq_from_id(request.get("target_entity_id"), _ENTITY_ID_RE) is None)):
            return "receipt3 intent request 非法"
    elif _internal_locator_error(request.get("destination"), model):
        return "receipt3 destination request 非法"
    if set(plan) != RECEIPT3_PLAN_KEYS:
        return "receipt3 plan exact schema 非法"
    if (_seq_from_id(plan.get("actor_entity_id"), _ENTITY_ID_RE) is None
            or (plan.get("target_entity_id") is not None
                and _seq_from_id(plan.get("target_entity_id"), _ENTITY_ID_RE) is None)
            or (plan.get("requested_destination") is not None
                and _internal_locator_error(plan.get("requested_destination"), model))
            or _internal_locator_error(plan.get("planned_destination"), model)
            or not _strict_nonneg_int(plan.get("max_steps"))
            or plan.get("movement_basis") not in ("speed", "action", "bonus_action", "reaction", "external")
            or plan.get("traversal") not in ("continuous", "teleport")):
        return "receipt3 plan 字段非法"
    if mode == "intent" and plan.get("requested_destination") is not None:
        return "receipt3 intent plan 不得含 requested destination"
    if mode == "destination" and plan.get("requested_destination") != request.get("destination"):
        return "receipt3 destination plan/request 不一致"
    planned_spent = _internal_segments_error(plan.get("planned_segments"), model,
                                             start=result.get("from"),
                                             end=plan.get("planned_destination"))
    if isinstance(planned_spent, str) or planned_spent > plan["max_steps"]:
        return "receipt3 planned segments 非法"
    if set(result) != RECEIPT3_RESULT_KEYS:
        return "receipt3 result exact schema 非法"
    if (_seq_from_id(result.get("actor_entity_id"), _ENTITY_ID_RE) is None
            or not isinstance(result.get("actor_name"), str) or result.get("request_mode") != mode
            or (result.get("target_entity_id") is not None
                and _seq_from_id(result.get("target_entity_id"), _ENTITY_ID_RE) is None)
            or _internal_locator_error(result.get("from"), model)
            or _internal_locator_error(result.get("to"), model)
            or not _strict_nonneg_int(result.get("remaining_steps"))
            or (result.get("stopped_reason") is not None and not isinstance(result.get("stopped_reason"), str))
            or not isinstance(result.get("before"), str) or not isinstance(result.get("after"), str)
            or not isinstance(result.get("ordered_events"), list)
            or len(result["ordered_events"]) > MAX_MOVE_EVENTS or not isinstance(result.get("oa"), list)
            or any(not isinstance(result.get(key), bool) for key in
                   ("traversed", "position_changed", "spatial_changed", "dash_granted", "disengage_active"))):
        return "receipt3 result 字段非法"
    if mode == "destination" and any(result.get(key) is not None for key in ("intent", "target_entity_id", "target_name")):
        return "receipt3 destination result 混入 intent"
    if mode == "intent" and result.get("intent") not in ("pull", "approach"):
        return "receipt3 intent result 非法"
    actual_spent = _internal_segments_error(result.get("actual_segments"), model,
                                            start=result.get("from"), end=result.get("to"))
    if (isinstance(actual_spent, str) or result.get("spent_steps") != actual_spent
            or result["traversed"] != bool(result["actual_segments"])
            or result["position_changed"] != (result["from"] != result["to"])
            or rec["revision_after"] - rec["revision_before"] != int(result["spatial_changed"])):
        return "receipt3 result path/revision 非法"
    for seq, event in enumerate(result["ordered_events"]):
        if not isinstance(event, dict) or event.get("seq") != seq:
            return "receipt3 ordered event 非法"
        kind = event.get("event")
        if kind == "oa_window":
            expected = {"seq", "event", "entity_id", "segment_seq", "visibility"}
        elif kind == "oa":
            expected = {"seq", "event", "entity_id", "reactor_entity_id", "segment_seq", "result"}
        elif kind in ("enter", "exit", "within"):
            expected = {"seq", "event", "region_id", "entity_id", "segment_seq", "effects"}
        else:
            return "receipt3 ordered event discriminator 非法"
        if set(event) != expected or not _strict_nonneg_int(event.get("segment_seq")):
            return "receipt3 ordered event exact schema 非法"
        # Anchor ids to safe *formats* (not current existence) so region-drop / prune
        # mid-move stays legal, and run the versioned exact outcome validators on the
        # nested result / effects so they can never be free JSON (AK §6.4).
        if kind in ("enter", "exit", "within"):
            if (_seq_from_id(event.get("region_id"), _REGION_ID_RE) is None
                    or _seq_from_id(event.get("entity_id"), _ENTITY_ID_RE) is None
                    or not isinstance(event.get("effects"), list)):
                return "receipt3 region event 标识/effects 非法"
            for effect in event["effects"]:
                effect_err = _r3_region_effect_error(effect)
                if effect_err:
                    return f"receipt3 region effect: {effect_err}"
        else:
            if _seq_from_id(event.get("entity_id"), _ENTITY_ID_RE) is None:
                return "receipt3 oa event entity 标识非法"
            if kind == "oa":
                if _seq_from_id(event.get("reactor_entity_id"), _ENTITY_ID_RE) is None:
                    return "receipt3 oa event reactor 标识非法"
                oa_result_err = _r3_oa_outcome_error(event.get("result"))
                if oa_result_err:
                    return f"receipt3 oa event result: {oa_result_err}"
    # --- Identity binding.  public_move/block are re-derived from result via the shared
    # --- canonical projector and exact-compared below.  Every player-visible NAME is
    # --- resolved from stable entity IDs through the frozen initiative order
    # --- (_receipt3_name_source), NOT from result's free strings, so a co-tampered result
    # --- cannot inject text onto the wire; and because that order retains a unit's entry
    # --- through in-combat prune, an earlier receipt still replays after the unit is gone.
    # --- Non-name internal channels (bands / stop reasons / graph locators) stay anchored
    # --- to closed vocabularies / the pinned snapshot.
    model = request["model"]
    if result["before"] not in RECEIPT3_BAND_NAMES or result["after"] not in RECEIPT3_BAND_NAMES:
        return "receipt3 result band 非法"
    if result["stopped_reason"] is not None and result["stopped_reason"] not in RECEIPT3_STOP_REASONS:
        return "receipt3 result stopped_reason 非法"
    names = _receipt3_name_source(data)
    actor_id = result["actor_entity_id"]
    if actor_id not in names or result["actor_name"] != names[actor_id]:
        return "receipt3 result actor 名称未绑定权威 entity"
    if mode == "intent":
        target_id = result["target_entity_id"]
        if target_id is None:
            if result["target_name"] is not None:
                return "receipt3 result target_name 无对应 entity"
        elif target_id not in names or result["target_name"] != names[target_id]:
            return "receipt3 result target 名称未绑定权威 entity"
    # OA records must carry reactor/target entity IDs, agree 1:1 with the ordered_events
    # OA events, and their names must equal the authoritative name-source lookup.
    oa_events = [e for e in result["ordered_events"] if e.get("event") == "oa"]
    if len(result["oa"]) != len(oa_events):
        return "receipt3 result oa 与 ordered_events oa 事件数不一致"
    for oa, event in zip(result["oa"], oa_events):
        oa_err = _r3_oa_outcome_error(oa)   # versioned exact outcome validator (no free JSON)
        if oa_err:
            return f"receipt3 result oa: {oa_err}"
        reactor_id, oa_target_id = oa["attacker_entity_id"], oa["target_entity_id"]
        if (reactor_id != event.get("reactor_entity_id")
                or oa_target_id != event.get("entity_id")
                or reactor_id not in names or oa_target_id not in names
                or oa["attacker"] != names[reactor_id]
                or oa["target"] != names[oa_target_id]
                or event.get("result") != oa):
            return "receipt3 result oa 记录未绑定权威 entity 或与 ordered_events 不一致"
    if model == "graph":
        # Locators are the real internal-id channel: an @edge internal id or a fabricated
        # node id would otherwise fall through public_locator's label fallback and leak.
        # Snapshot nodes are pinned/immutable for the combat, so this survives prune.
        nodes = (((data.get("spatial") or {}).get("scene_snapshot") or {})
                 .get("mechanics", {}).get("nodes", {}))
        graph_locs = [result["from"], result["to"]]
        for segment in result["actual_segments"]:
            graph_locs.append(segment["from"])
            graph_locs.append(segment["to"])
        if any(loc.get("node_id") not in nodes for loc in graph_locs):
            return "receipt3 result graph locator 不在 pinned 快照"
    try:
        expected_public, expected_block = receipt3_public_projection(data, result, mode)
    except Exception:
        return "receipt3 public 投影失败"
    if public != expected_public or rec["block"] != expected_block:
        return "receipt3 public/block 与权威投影不一致"
    return None


def _graph_runtime_error(data):
    spatial = data.get("spatial") or {}
    snapshot = spatial.get("scene_snapshot")
    snap_err = spatial_graph.snapshot_error(snapshot)
    if snap_err:
        return f"{snap_err[0]}: {snap_err[1]}"
    if spatial.get("scene_def_id") != snapshot.get("scene_def_id") or spatial.get("step_ft") != GRAPH_STEP_FT:
        return "SPATIAL_SCENE_HASH_MISMATCH: scene_def/step 与 snapshot 不一致"
    positions = spatial.get("positions")
    if not isinstance(positions, dict) or len(positions) > 512:
        return "SPATIAL_LOCATOR_INVALID: graph positions 非法或超限"
    nodes = snapshot["mechanics"]["nodes"]
    roster = {unit.get("entity_id") for _, _, unit in _iter_units(data)}
    if set(positions) != roster:
        missing = roster - set(positions)
        return (("SPATIAL_LOCATOR_MISSING" if missing else "SPATIAL_LOCATOR_INVALID")
                + ": graph locator complete-set 不精确")
    occupancy = {node_id: 0 for node_id in nodes}
    for eid, rec in positions.items():
        unit = unit_by_entity_id(data, eid)[2]
        if not isinstance(rec, dict) or set(rec) != {"node_id"} or rec.get("node_id") not in nodes:
            return "SPATIAL_LOCATOR_INVALID: graph locator 形状或节点非法"
        if unit is None:
            return "SPATIAL_LOCATOR_INVALID: graph locator 悬空"
        if not is_dead(unit):
            occupancy[rec["node_id"]] += 1
    for node_id, count in occupancy.items():
        if count > nodes[node_id]["capacity"]:
            return "SPATIAL_CAPACITY_BLOCKED: graph occupancy 超过节点容量"
    regions = spatial.get("regions")
    if not isinstance(regions, dict) or len(regions) > MAX_ACTIVE_REGIONS:
        return "spatial.regions 非法或超限"
    for rid, region in regions.items():
        err = _region_error(data, rid, region)
        if err:
            return err
    cb = data.get("combat") or {}
    scene_id = spatial.get("scene_instance_id")
    if _seq_from_id(scene_id, _SCENE_ID_RE) is None or not cb.get("active"):
        return "graph combat/scene identity 非法"
    if not _strict_nonneg_int(cb.get("turn_seq")) or cb["turn_seq"] < 1:
        return "combat.turn_seq 非法"
    current = current_combat_actor(data)[3]
    expected_id = current.get("entity_id") if current else None
    token = f"{scene_id}:turn-{cb['turn_seq']}:{expected_id}" if expected_id else None
    phase, region_ledger = spatial.get("turn_phase"), spatial.get("region_ledger")
    if (not isinstance(phase, dict) or phase.get("turn_token") != token
            or not isinstance(region_ledger, dict) or region_ledger.get("turn_token") != token
            or not isinstance(region_ledger.get("entries"), list)):
        return "graph turn phase/region ledger 非法"
    movement, ledger = spatial.get("movement"), spatial.get("idempotency")
    if (movement is None) != (ledger is None):
        return "graph movement/idempotency 缓存不完整"
    if movement is None:
        return None
    if (not isinstance(movement, dict) or movement.get("turn_token") != token
            or movement.get("actor_id") != expected_id):
        return "graph movement identity 非法"
    for key in ("base_speed_ft", "base_steps", "spent_steps", "request_count"):
        if not _strict_nonneg_int(movement.get(key)):
            return f"graph movement.{key} 非法"
    for key in ("dash_granted", "disengage_active", "accepted_move"):
        if not isinstance(movement.get(key), bool):
            return f"graph movement.{key} 非法"
    if movement["base_steps"] != movement["base_speed_ft"] // GRAPH_STEP_FT:
        return "graph movement base steps 非法"
    if (not isinstance(ledger, dict) or ledger.get("turn_token") != token
            or ledger.get("max_entries") != 64 or not isinstance(ledger.get("order"), list)
            or not isinstance(ledger.get("items"), dict)
            or len(ledger["order"]) != len(set(ledger["order"]))
            or set(ledger["order"]) != set(ledger["items"]) or len(ledger["order"]) > 64):
        return "graph idempotency ledger 非法"
    for request_id in ledger["order"]:
        if not _safe_movement_request_id(request_id):
            return "graph request_id 非法"
        rec = ledger["items"][request_id]
        try:
            if len(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > 65536:
                return "graph receipt payload 超限"
        except Exception:
            return "graph receipt 不可序列化"
        if rec.get("receipt_schema") == 2:
            err = _receipt2_error(rec, scene_id, token, spatial.get("revision", 0))
            if err:
                return err
        elif rec.get("receipt_schema") == 3:
            err = _receipt3_error(data, rec, scene_id, token, spatial.get("revision", 0))
            if err:
                return err
        else:
            return "graph receipt schema 非法"
    return None


def spatial_runtime_error(data):
    """Validate current lane4/graph4 runtime without repairing it."""
    spatial = data.get("spatial")
    if not isinstance(spatial, dict) or _spatial_schema_value(spatial) != SPATIAL_SCHEMA:
        return None
    if not isinstance(spatial.get("active"), bool):
        return "spatial.active 非法"
    if not spatial.get("active"):
        if (spatial.get("model") != "lane" or spatial.get("scene_def_id") is not None
                or spatial.get("scene_snapshot") is not None or spatial.get("step_ft") != SPATIAL_STEP_FT):
            return "inactive spatial discriminant 非法"
        return _spatial_runtime_error_v3(data)
    if spatial.get("model") == "lane":
        if spatial.get("scene_def_id") is not None or spatial.get("scene_snapshot") is not None:
            return "active lane 不得含 scene definition/snapshot"
        return _spatial_runtime_error_v3(data)
    if spatial.get("model") == "graph":
        return _graph_runtime_error(data)
    return "spatial.model 非法"
    # The v2 validator below is intentionally retained as migration archaeology; v3
    # returns above and raw v2 is normalized before any current-runtime validation.
    if not spatial.get("active"):
        return None
    cb = data.get("combat")
    if not isinstance(cb, dict):
        return "combat 不是对象"
    # Combat shutdown is a supported cleanup transition: normalize/save immediately
    # replaces the stale active scene with an inactive spatial shell.
    if not cb.get("active"):
        return None
    if "turn_seq" in cb and (not _strict_nonneg_int(cb.get("turn_seq")) or cb.get("turn_seq") < 1):
        return "combat.turn_seq 非法"
    scene_id = spatial.get("scene_instance_id")
    if not isinstance(scene_id, str) or not scene_id:
        return "spatial.scene_instance_id 非法"
    movement = spatial.get("movement")
    ledger = spatial.get("idempotency")
    if (movement is None) != (ledger is None):
        return "spatial movement/idempotency 缓存不完整"
    expected_token = expected_actor_id = None
    current_name, current_side, current_key, current_unit = current_combat_actor(data)
    if current_unit:
        expected_actor_id = current_unit.get("entity_id")
        if _seq_from_id(expected_actor_id, _ENTITY_ID_RE) is None:
            return "当前 actor entity_id 非法"
        expected_token = f"{scene_id}:turn-{cb['turn_seq']}:{expected_actor_id}"
    elif movement is not None:
        return "spatial 当前 actor 缺失但仍有回合缓存"
    if movement is not None:
        if not isinstance(movement, dict):
            return "spatial.movement 不是对象"
        if not isinstance(movement.get("turn_token"), str) or not movement.get("turn_token"):
            return "spatial.movement.turn_token 非法"
        if _seq_from_id(movement.get("actor_id"), _ENTITY_ID_RE) is None:
            return "spatial.movement.actor_id 非法"
        if movement.get("turn_token") != expected_token:
            return "spatial.movement.turn_token 与当前回合不一致"
        if movement.get("actor_id") != expected_actor_id:
            return "spatial.movement.actor_id 与当前 actor 不一致"
        for key in ("base_steps", "spent_steps", "request_count"):
            if not _strict_nonneg_int(movement.get(key)):
                return f"spatial.movement.{key} 非法"
        for key in ("dash_granted", "disengage_active", "accepted_move"):
            if not isinstance(movement.get(key), bool):
                return f"spatial.movement.{key} 非法"
        if movement["spent_steps"] > movement["base_steps"] * (2 if movement["dash_granted"] else 1):
            return "spatial.movement.spent_steps 超出额度"
        try:
            expected_base = max(0, int(current_unit.get("speed", DEFAULT_SPEED)) // int(spatial.get("step_ft", POS_STEP_FT)))
        except (TypeError, ValueError, ZeroDivisionError):
            return "当前 actor 移速或 step_ft 非法"
        if movement["base_steps"] != expected_base:
            return "spatial.movement.base_steps 与当前 actor 不一致"
        if movement["accepted_move"] != (movement["request_count"] > 0):
            return "spatial.movement.accepted_move/request_count 不一致"
    if ledger is not None:
        if not isinstance(ledger, dict):
            return "spatial.idempotency 不是对象"
        if not isinstance(ledger.get("turn_token"), str) or not ledger.get("turn_token"):
            return "spatial.idempotency.turn_token 非法"
        if ledger.get("turn_token") != expected_token:
            return "spatial.idempotency.turn_token 与当前回合不一致"
        if ledger.get("max_entries") != 64 or isinstance(ledger.get("max_entries"), bool):
            return "spatial.idempotency.max_entries 非法"
        order, items = ledger.get("order"), ledger.get("items")
        if not isinstance(order, list) or not isinstance(items, dict):
            return "spatial.idempotency order/items 非法"
        if not all(_safe_movement_request_id(request_id) for request_id in order):
            return "spatial.idempotency request_id 非法"
        if len(order) != len(set(order)) or set(order) != set(items):
            return "spatial.idempotency order/items 不一致"
        if len(order) > 64:
            return "spatial.idempotency 超出上限"
        for request_id in order:
            rec = items.get(request_id)
            if not isinstance(rec, dict):
                return "spatial.idempotency receipt 非法"
            fingerprint = rec.get("fingerprint")
            if (not isinstance(fingerprint, str) or
                    re.fullmatch(r"[0-9a-f]{64}", fingerprint) is None or
                    not _valid_receipt_move(rec.get("move"))):
                return "spatial.idempotency receipt 内容非法"
            receipt_move = rec["move"]
            if (receipt_move["steps"] != abs(receipt_move["to"] - receipt_move["from"]) or
                    receipt_move["moved"] != (receipt_move["to"] != receipt_move["from"]) or
                    receipt_move["remaining_steps"] > movement["base_steps"] * 2):
                return "spatial.idempotency receipt move 不一致"
            if not isinstance(rec.get("block"), str):
                return "spatial.idempotency receipt block 非法"
            if not isinstance(rec.get("scene_instance_id"), str) or not isinstance(rec.get("turn_token"), str):
                return "spatial.idempotency receipt scene/turn 非法"
            if rec.get("scene_instance_id") != scene_id or rec.get("turn_token") != expected_token:
                return "spatial.idempotency receipt scene/turn 不一致"
            if not _strict_nonneg_int(rec.get("revision_before")) or not _strict_nonneg_int(rec.get("revision_after")):
                return "spatial.idempotency receipt revision 非法"
            if (rec["revision_after"] < rec["revision_before"] or
                    rec["revision_after"] > rec["revision_before"] + 1 or
                    rec["revision_after"] > spatial.get("revision", 0)):
                return "spatial.idempotency receipt revision 不一致"
            if rec["revision_after"] - rec["revision_before"] != int(receipt_move["moved"]):
                return "spatial.idempotency receipt move/revision 不一致"
        if movement["request_count"] < len(order):
            return "spatial movement request_count 小于 receipt 数"
    return None


def assert_spatial_mutable(data):
    """未知未来 spatial schema 必须 fail-closed，任何保存/空间 mutation 都不得覆盖它。"""
    spatial = data.get("spatial")
    if isinstance(spatial, dict):
        schema = _spatial_schema_value(spatial)
        if schema is None:
            raise ValueError("spatial.schema 非法，拒绝修改状态")
        if schema > SPATIAL_SCHEMA:
            raise ValueError(f"spatial.schema={schema} 高于引擎支持的 {SPATIAL_SCHEMA}，拒绝修改状态")
        if schema not in (SPATIAL_LEGACY_SCHEMA, SPATIAL_OLDER_SCHEMA,
                          SPATIAL_PREVIOUS_SCHEMA, SPATIAL_SCHEMA):
            raise ValueError(f"spatial.schema={schema} 非法，拒绝修改状态")
        runtime_error = spatial_runtime_error(data)
        if runtime_error:
            raise ValueError(f"spatial v4 运行态非法：{runtime_error}，拒绝修改状态")


def assert_graph_write_ready(data):
    """Unified first gate for every hub mutation while an active graph is pinned."""
    assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    if spatial.get("active") and spatial.get("model") == "graph":
        if (data.get("meta") or {}).get("schema") != STATE_SCHEMA:
            raise ValueError("SPATIAL_SCENE_HASH_MISMATCH: graph write requires state7")
        err = _graph_runtime_error(data)
        if err:
            raise ValueError(err)
        assert_ai_mutable(data)
    return True


def _cloud_region_effect(dice_expr="4d4"):
    return [{"id": "damage", "type": "damage", "resolver": "spell_damage",
             "source_spell_key": "cloud_of_daggers_2014",
             "source_tags": ["spell", "magical", "conjuration"],
             "dice": str(dice_expr or "4d4"), "damage_type": "slashing",
             "triggers": [
                 {"event": "enter", "scope": "turn", "group": "entry_damage"},
                 {"event": "turn_start", "scope": "turn", "group": "start_damage"},
             ]}]


def _migrate_legacy_zones(data, active_scene):
    """Migrate display-name concentration.zone to an honest manual region.

    No position inference is allowed: the old occupant may already have moved.
    """
    meta = data.setdefault("meta", {})
    spatial = data.get("spatial") or {}
    regions = spatial.setdefault("regions", {}) if active_scene else {}
    for side, caster_name, caster in _iter_units(data):
        cc = caster.get("concentration")
        if not isinstance(cc, dict) or not isinstance(cc.get("zone"), dict):
            continue
        zone = cc.get("zone") or {}
        if not active_scene:
            _append_migration_diagnostic(
                meta, f"{side}.{caster_name} 战斗外残留 legacy zone，已作为 stale concentration 移除")
            caster.pop("concentration", None)
            continue
        raw = zone.get("occupants") if isinstance(zone.get("occupants"), list) else None
        if raw is None:
            one = zone.get("occupant") if "occupant" in zone else zone.get("target")
            raw = [one] if one else []
        members = []
        for display_name in raw:
            eid = exact_entity_id(data, display_name)
            if eid is None:
                _append_migration_diagnostic(
                    meta, f"legacy zone occupant {display_name!r} 缺失或歧义，未绑定 entity ID")
                continue
            if eid not in members:
                members.append(eid)
        if len(regions) >= MAX_ACTIVE_REGIONS:
            _append_migration_diagnostic(meta, "legacy zone 迁移超过 64 个 active region，拒绝静默截断")
            raise ValueError("legacy zone 迁移超过 64 个 active region，拒绝修改状态")
        rid = allocate_region_id(data)
        spell_name = str(cc.get("spell") or "匕首之云")
        regions[rid] = {"id": rid, "kind": "spell_zone",
                        "owner_entity_id": caster.get("entity_id"),
                        "source": {"key": "cloud_of_daggers", "name": spell_name,
                                   "concentration": True},
                        "geometry": {"model": "manual"},
                        "manual_members": members,
                        "effects": _cloud_region_effect(zone.get("dice") or "4d4")}
        cc.pop("zone", None)
        cc["region_ids"] = [rid]


def normalize(data):
    """schema 2..6→7 + spatial v1/v2/v3→v4 lane (in-memory; GET never saves)."""
    if not isinstance(data, dict):
        raise ValueError("hub 顶层必须是对象")
    meta = data.setdefault("meta", {})
    raw_schema = meta.get("schema", 2)
    if ("schema" in meta and (isinstance(raw_schema, bool)
            or not isinstance(raw_schema, int) or raw_schema < 2 or raw_schema > STATE_SCHEMA)):
        # Explicit malformed/future state is inspectable but never normalized into a
        # writable current document.  The mutation gate will reject it unchanged.
        return data
    try:
        source_schema = int(raw_schema or 2)
    except (TypeError, ValueError):
        source_schema = 2
        _append_migration_diagnostic(meta, "meta.schema 非法，按 schema 2 迁移")
    _ensure_entity_ids(data)
    migrating_ai = source_schema < STATE_SCHEMA
    if migrating_ai:
        for side, name, unit in _iter_units(data):
            if "ai" not in unit:
                unit["ai"] = _legacy_ai_profile(unit, meta, f"{side}.{name}")
            else:
                # Validate explicit canonical data independently of its legacy mirror.
                # An unknown pre-state6 behavior may be normalized *to* a valid ai
                # target, but a bad canonical profile or a known conflicting mirror is
                # still explicit data and must remain fail-closed.
                canonical_probe = dict(unit)
                canonical_probe.pop("behavior", None)
                canonical_err = ai_profile_error(canonical_probe)
                if canonical_err:
                    # An explicit pre-state6 ai block is still explicit data: never
                    # overwrite it with a legacy default during migration.
                    _append_migration_diagnostic(
                        meta, f"{side}.{name} 显式 ai 非法：{canonical_err}")
                    continue
                behavior = unit.get("behavior")
                if behavior not in (None, "无脑", "战术"):
                    mirror = "无脑" if unit["ai"]["target"] == "nearest" else "战术"
                    _append_migration_diagnostic(
                        meta, f"{side}.{name} legacy behavior {behavior!r} 未知，"
                              f"按 canonical ai.target={unit['ai']['target']} 规范为{mirror}")
                    unit["behavior"] = mirror
                mirror_err = ai_profile_error(unit)
                if mirror_err:
                    _append_migration_diagnostic(
                        meta, f"{side}.{name} 显式 ai 非法：{mirror_err}")
    order = (data.get("combat") or {}).get("order")
    if isinstance(order, list):
        for entry in order:
            if not isinstance(entry, dict) or entry.get("entity_id") is not None:
                continue
            name = entry.get("name")
            preferred = entry.get("side")
            sides = (preferred,) if preferred in ("party", "foes") else ("party", "foes")
            for side in sides:
                unit = (data.get(side) or {}).get(name)
                if isinstance(unit, dict):
                    entry["entity_id"] = unit.get("entity_id")
                    break

    spatial = data.get("spatial")
    spatial_schema_invalid = False
    if isinstance(spatial, dict):
        spatial_schema = _spatial_schema_value(spatial)
        spatial_schema_invalid = ("schema" in spatial and
                                  (spatial_schema is None or spatial_schema not in
                                   (SPATIAL_LEGACY_SCHEMA, SPATIAL_OLDER_SCHEMA,
                                    SPATIAL_PREVIOUS_SCHEMA, SPATIAL_SCHEMA)))
    else:
        spatial_schema = 0
    if spatial_schema_invalid or (spatial_schema is not None and spatial_schema > SPATIAL_SCHEMA):
        # 显式非法 / 未来 schema：只读可继续展示旧字段；保存明确拒绝，绝不降级/覆盖结构。
        meta["schema"] = max(source_schema, STATE_SCHEMA)
        return data

    active_combat = bool((data.get("combat") or {}).get("active"))
    had_supported_spatial = isinstance(spatial, dict) and spatial_schema in (
        SPATIAL_LEGACY_SCHEMA, SPATIAL_OLDER_SCHEMA, SPATIAL_PREVIOUS_SCHEMA, SPATIAL_SCHEMA)
    was_legacy_spatial = had_supported_spatial and spatial_schema == SPATIAL_LEGACY_SCHEMA
    was_older_spatial = had_supported_spatial and spatial_schema == SPATIAL_OLDER_SCHEMA
    was_previous_spatial = had_supported_spatial and spatial_schema == SPATIAL_PREVIOUS_SCHEMA
    had_active_spatial = had_supported_spatial and bool(spatial.get("active"))
    # A current-schema document is an explicit contract, including its active flag.
    # Never reinterpret a malformed/inconsistent v3 scene as a missing legacy scene:
    # the strict validator must see the original shape and fail closed.
    current_spatial = had_supported_spatial and spatial_schema == SPATIAL_SCHEMA
    recovered_active_scene = active_combat and not had_active_spatial and not current_spatial
    supported_revision = (_normalized_revision(meta, spatial.get("revision", 0))
                          if had_supported_spatial else 0)
    if had_supported_spatial:
        _validate_step_ft(meta, spatial.get("step_ft", SPATIAL_STEP_FT))
    if not active_combat:
        if had_supported_spatial:
            stale_scene = spatial.get("scene_instance_id")
            if stale_scene and not _reserve_scene_sequence(data, stale_scene):
                _append_migration_diagnostic(
                    meta, f"inactive spatial.scene_instance_id 非法（{stale_scene!r}），清场时已丢弃")
        data["spatial"] = _inactive_spatial(supported_revision)
        data.setdefault("combat", {})["turn_seq"] = 0
        data.setdefault("combat", {}).pop("ai_runtime", None)
        for _, _, unit in _iter_units(data):
            unit.pop("pos", None)  # schema3 战斗外不继承上一场 compat mirror
    else:
        if not had_active_spatial and not current_spatial:
            positions = {}
            for _, _, unit in _iter_units(data):
                pos = unit.get("pos")
                if isinstance(pos, (int, float)):
                    positions[unit["entity_id"]] = {"index": int(pos)}
            spatial = {"schema": SPATIAL_SCHEMA, "active": True, "model": "lane",
                       "scene_instance_id": _allocate_scene_id(data), "scene_def_id": None,
                       "scene_snapshot": None,
                       "revision": 0, "step_ft": SPATIAL_STEP_FT, "positions": positions,
                       "regions": {}}
            data["spatial"] = spatial
        elif not current_spatial:
            spatial["schema"] = SPATIAL_SCHEMA
            spatial["active"] = True
            spatial["model"] = "lane"
            spatial.setdefault("scene_def_id", None)
            spatial["scene_snapshot"] = None
            spatial["revision"] = supported_revision
            spatial["step_ft"] = SPATIAL_STEP_FT
            if not isinstance(spatial.get("positions"), dict):
                spatial["positions"] = {}
            if not isinstance(spatial.get("regions"), dict):
                spatial["regions"] = {}
            _sync_active_scene_id(data, spatial)
            if was_legacy_spatial:
                spatial.pop("movement", None)
                spatial.pop("idempotency", None)
        else:
            # Current v3 is not repaired on read.  Missing/wrong regions, positions,
            # runtime or active state remain visible to assert_spatial_mutable().
            spatial = data.get("spatial")
        cb = data.setdefault("combat", {})
        if was_legacy_spatial or recovered_active_scene:
            cb["turn_seq"] = 1
        elif "turn_seq" not in cb:
            cb["turn_seq"] = 1
        positions = spatial.get("positions") if isinstance(spatial, dict) else None
        # The published v3 lane contract did not require dead party locators.  v4
        # needs a retained corpse locator so a future revive has one unambiguous
        # capacity target.  Only this narrow legacy hole may be synthesized.
        if was_previous_spatial and isinstance(positions, dict):
            for _, _, unit in (("party", name, unit)
                               for name, unit in (data.get("party") or {}).items()
                               if isinstance(unit, dict)):
                if is_dead(unit) and unit.get("entity_id") not in positions:
                    positions[unit["entity_id"]] = {"index": 0}
        # spatial 是 active combat 的权威；合法位置回填旧 mirror，缺位置则清除旧 mirror。
        for _, _, unit in _iter_units(data):
            rec = positions.get(unit["entity_id"]) if isinstance(positions, dict) else None
            idx = rec.get("index") if isinstance(rec, dict) else None
            if isinstance(idx, (int, float)):
                rec["index"] = int(idx)
                unit["pos"] = int(idx)  # compat mirror only
            else:
                unit.pop("pos", None)
        if was_older_spatial:
            movement = spatial.get("movement")
            if isinstance(movement, dict) and "base_speed_ft" not in movement:
                base_steps = movement.get("base_steps")
                if _strict_nonneg_int(base_steps):
                    movement["base_speed_ft"] = base_steps * SPATIAL_STEP_FT
        if was_legacy_spatial or was_older_spatial or recovered_active_scene:
            _migrate_legacy_zones(data, active_scene=True)
            current_name, current_side, current_key, current_unit = current_combat_actor(data)
            token = None
            if current_unit:
                token = f"{spatial['scene_instance_id']}:turn-{cb['turn_seq']}:{current_unit.get('entity_id')}"
            spatial["region_ledger"] = {"turn_token": token, "entries": []}
            spatial["turn_phase"] = {"turn_token": token, "start_resolved": True,
                                     "end_resolved": False,
                                     "was_down_at_turn_start": False,
                                     "newly_downed_by_start": False}
        elif _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
            # Current-schema explicit runtime is not repaired here; validator owns it.
            pass
        if migrating_ai:
            sync_ai_runtime(data, preserve_existing=True)
    if not active_combat:
        _migrate_legacy_zones(data, active_scene=False)
    meta["schema"] = max(source_schema, STATE_SCHEMA)
    meta.setdefault("scene_seq", 0)
    meta.setdefault("region_seq", 0)
    return data


def load_from(path):
    """按显式路径读状态（AZ 棒·按局状态文件入口）。缺档回 DEFAULTS；读后 normalize。
    load() 沿用进程级 HUB_PATH 调本函数，既有调用点行为不变。"""
    if not os.path.exists(path):
        return normalize(json.loads(json.dumps(DEFAULTS)))
    from atomic_io import read_bytes
    return normalize(json.loads(read_bytes(path).decode("utf-8")))

def save_to(data, path):
    """按显式路径写状态（AZ 棒·按局状态文件入口）：校验闸 + 临时文件 + fsync + 原子替换 + 一份 .bak。
    save() 沿用进程级 HUB_PATH 调本函数，既有调用点行为不变。"""
    assert_graph_write_ready(data)
    normalize(data)
    assert_ai_mutable(data)
    assert_graph_write_ready(data)
    data.setdefault("meta", {})["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
    from atomic_io import write_bytes_atomic
    payload = json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8")
    write_bytes_atomic(path, payload, backup=True)

def load():
    return load_from(HUB_PATH)

def save(data):
    save_to(data, HUB_PATH)


# ── 角色建卡 → 派生数值（T-035：结构化 build 是真相，派生值现推不存死数；升级=改 build 重推）──
SKILL_ABILITY = {
    "运动": "力量", "体操": "敏捷", "巧手": "敏捷", "隐匿": "敏捷",
    "奥秘": "智力", "历史": "智力", "调查": "智力", "自然": "智力", "宗教": "智力",
    "洞悉": "感知", "驯兽": "感知", "察觉": "感知", "医药": "感知", "求生": "感知",
    "游说": "魅力", "欺瞒": "魅力", "威吓": "魅力", "表演": "魅力"}
ABILITIES_6 = ["力量", "敏捷", "体质", "智力", "感知", "魅力"]
_CLASS_LIB = None
def class_lib():
    global _CLASS_LIB
    if _CLASS_LIB is None:
        try:
            with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "classes5e.json"), encoding="utf-8") as f:
                _CLASS_LIB = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        except Exception:
            _CLASS_LIB = {}
    return _CLASS_LIB

def _full_caster_table():
    """标准满施法者法术位表，供≥2 施法职业合并法位时按有效等级查表用（Y 棒·合并法位命门）。
    借 Bard 键读取——Bard/Cleric/Druid/Sorcerer/Wizard 五张满施法者表数值完全相同，
    class_lib() 已保证四表与 Bard 表相等（classes5e_test.py §「4 全施法者共表」断言），借哪张都一样。
    单职业路径（恰 1 个施法职业）不经过这里，直接查该职业自己的 spell_slots——不受本函数影响。"""
    return (class_lib().get("Bard", {}) or {}).get("spell_slots", {}) or {}

def _meets_req(scores, req):
    """scores(6维 dict) 是否满足 multiclass_req（AND 语义 dict，或 {"any":[...]} OR 语义）。
    返回 (是否满足, 缺什么描述列表[str])。req 为空/None → 视为无门槛，直接满足。"""
    if not req:
        return True, []
    if "any" in req:
        opt_labels = []
        for opt in req["any"]:
            ok, _ = _meets_req(scores, opt)
            if ok:
                return True, []
            opt_labels.append("或".join(f"{ab}{v}" for ab, v in opt.items()))
        return False, [" / ".join(opt_labels)]
    missing = []
    for ab, need in req.items():
        have = int(scores.get(ab, 10))
        if have < int(need):
            missing.append(f"{ab}{need}(现{have})")
    return (not missing), missing

def _multiclass_gate(build, target_class):
    """兼职双向门槛（Y 棒·规格 §5）：拿全新职业 target_class 前，
    现有每个职业的 multiclass_req 都要对着 build.scores 过一遍（出向·离开旧职业门槛）+
    target_class 自己的 multiclass_req 也要过（入向·进入新职业门槛）。
    只在『拿一个尚未持有的新职业』时调用；已在 build.classes 里的职业逐级升不走这道闸。
    返回 (是否满足, 缺什么描述列表[str])——缺什么列表非空即拒绝，逐条列给 GM/面板看。"""
    lib = class_lib()
    scores = (build or {}).get("scores") or {}
    missing = []
    for c in (build or {}).get("classes") or []:
        cname = c.get("class")
        ok, miss = _meets_req(scores, (lib.get(cname, {}) or {}).get("multiclass_req"))
        if not ok:
            missing.append(f"{cname}(出)需{('、'.join(miss))}")
    ok_t, miss_t = _meets_req(scores, (lib.get(target_class, {}) or {}).get("multiclass_req"))
    if not ok_t:
        missing.append(f"{target_class}(入)需{('、'.join(miss_t))}")
    return (not missing), missing

_FEAT_LIB = None
def feat_lib():
    """缓存加载 feats5e.json（滤 _ 前缀）。文件缺失/损坏 → {}（调用方须各自定义回退行为，不许崩）。"""
    global _FEAT_LIB
    if _FEAT_LIB is None:
        try:
            with open(os.path.join(HERE, "feats5e.json"), encoding="utf-8") as f:
                _FEAT_LIB = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        except Exception:
            _FEAT_LIB = {}
    return _FEAT_LIB

def feat_name(f):
    """build.feats 条目取名字：f 是 str（老档）或 {name, choice}（新落）都返回专长名。"""
    return f.get("name", "") if isinstance(f, dict) else f

def spell_name(s):
    """u.spells 条目取法术名：s 是 str（单/主职业·向后兼容）或 {name, cls}（Y 棒·多施法职业新落）都返回法术名。
    任何读 u["spells"]（判重/查库/可学过滤）的地方都要过这个，别直接当 str 用——漏一处=已知列表判重失效。"""
    return s.get("name", "") if isinstance(s, dict) else s

FEAT_POOL_FALLBACK = ["警觉", "演员", "强健", "谨慎", "守望者", "神射手", "战技大师", "魔法肇始"]  # feat_lib 加载失败时的硬编码回退（零回归）

def _feat_pool_from(fl):
    """专长库 dict → FEAT_POOL 列表；库为空（缺失/加载失败）→ 回退硬编码列表。拆成纯函数方便测试两种分支。"""
    return list(fl.keys()) if fl else list(FEAT_POOL_FALLBACK)

def _amod(score): return (int(score) - 10) // 2
def prof_bonus(total_level): return 2 + (int(total_level) - 1) // 4

def _pool_max(formula, clv, build):
    """资源池上限公式解析（Z 棒·白名单，超出白名单=抛异常不猜，见 classes5e.json._schema.resources）。
    formula: 'level'（=clv，该职业自己的等级）｜'fixed:N'（固定 N）｜'by_level:{阈值:值,...}'（向下取最近阈值，
    低于最小阈值→0）｜'prof'（=熟练加值，按角色总等级 total_level(build) 算，不是该职业单级）｜
    'ability:属性名'（=该属性调整值，min 1）。独立小函数，供 derive_character 逐职业调用+单测逐枚举覆盖。"""
    f = str(formula).strip()
    if f == "level":
        return int(clv)
    if f == "prof":
        return prof_bonus(total_level(build))
    if f.startswith("fixed:"):
        return int(f.split(":", 1)[1])
    if f.startswith("ability:"):
        ab = f.split(":", 1)[1]
        if ab not in ABILITIES_6:
            raise ValueError(f"_pool_max: ability 白名单里没有这个属性名：{ab!r}")
        scores = (build or {}).get("scores") or {}
        return max(1, _amod(scores.get(ab, 10)))
    if f.startswith("by_level:"):
        body = f.split(":", 1)[1].strip()
        if not (body.startswith("{") and body.endswith("}")):
            raise ValueError(f"_pool_max: by_level 格式错误（须 {{阈值:值,...}}）：{formula!r}")
        inner = body[1:-1].strip()
        table = {}
        if inner:
            for part in inner.split(","):
                kk, vv = part.split(":")
                table[int(kk.strip())] = int(vv.strip())
        best = 0
        for thr in sorted(table):
            if int(clv) >= thr:
                best = table[thr]
        return best
    raise ValueError(f"_pool_max: 公式超出白名单，不猜：{formula!r}")

def derive_character(build):
    """纯函数：从结构化 build 重推全部派生数值（不碰 state）。返回要写进角色档的静态字段 dict。
    build = {race,background,classes:[{class,subclass,level,hit_die}],scores{6维},casting_ability,attack_stat,
             attack_mode,save_prof[],skill_prof[],skill_expertise[],jack_of_all_trades,feats[]}"""
    lib = class_lib()
    classes = build.get("classes") or []
    total = sum(int(c.get("level", 0)) for c in classes)
    prof = prof_bonus(total)
    scores = build.get("scores", {})
    m = {a: _amod(scores.get(a, 10)) for a in ABILITIES_6}
    joat = bool(build.get("jack_of_all_trades"))
    sp = set(build.get("skill_prof", [])); ex = set(build.get("skill_expertise", []))
    svp = set(build.get("save_prof", [])); feats = build.get("feats", []) or []
    feat_names = [feat_name(f) for f in feats]                       # 双形兼容：str 或 {name,choice} 都取到名字
    fl = feat_lib()
    if fl:                                                            # 专长库正常加载：泛化读 mech 白名单
        init_bonus = sum(int(((fl.get(n) or {}).get("mech") or {}).get("init_bonus", 0)) for n in feat_names)
        hp_per_level_bonus = sum(int(((fl.get(n) or {}).get("mech") or {}).get("hp_per_level", 0)) for n in feat_names)
    else:                                                             # 加载失败 → 回退现硬编码行为（零回归·警觉+5）
        init_bonus = 5 if "警觉" in feat_names else 0
        hp_per_level_bonus = 0
    out = {"skills": {}}
    for s, ab in SKILL_ABILITY.items():
        v = m[ab]
        if s in ex:   v += 2 * prof
        elif s in sp: v += prof
        elif joat:    v += prof // 2
        out["skills"][s] = v
    out["saves"] = {a: m[a] + (prof if a in svp else 0) for a in ABILITIES_6}
    out["abilities"] = {a: m[a] + (prof // 2 if joat else 0) for a in ABILITIES_6}
    out["con_save"] = m["体质"] + (prof if "体质" in svp else 0)
    out["init"] = m["敏捷"] + init_bonus
    hp = 0                                                          # 首级满骰+体质，余级平均(骰//2+1)+体质
    for i, c in enumerate(classes):
        hd = int(c.get("hit_die") or (lib.get(c.get("class"), {}) or {}).get("hit_die", 8))
        for lv in range(int(c.get("level", 0))):
            hp += (hd if (i == 0 and lv == 0) else (hd // 2 + 1)) + m["体质"]
    out["max"] = hp + hp_per_level_bonus * total                    # 强健等专长：+n/级 × 总等级
    if build.get("attack_mode", "d20") != "jiaobei" and build.get("attack_stat"):
        out["attack_bonus"] = m[build["attack_stat"]] + prof     # 命中（茭杯免推）
    ca = build.get("casting_ability")
    camod = 0
    if ca:
        out["spell_dc"] = 8 + prof + m[ca]; out["spell_mod"] = m[ca]
        camod = m[ca]
    pools = {}                                                       # Z 棒：资源池——各职业各自等级各算各的池，键名不撞就并存
    for c in classes:                                              # 各职业随级表：pact/sneak/bardic/pools 各职业各查各的，无合并语义
        cd = lib.get(c.get("class"), {}) or {}; clv = int(c.get("level", 0))
        if cd.get("caster") == "pact":
            pst = cd.get("pact_slots") or {}; plt = cd.get("pact_slot_level") or {}
            if str(clv) in pst: out["pact_max"] = int(pst[str(clv)])
            if str(clv) in plt: out["pact_level"] = int(plt[str(clv)])
        if cd.get("sneak_attack") == "ceil_half_d6":
            out["sneak"] = f"{(clv + 1) // 2}d6"
        bd = cd.get("bardic_die")
        if bd:
            die = "d6"
            for thr in sorted((int(t) for t in bd), reverse=True):
                if clv >= thr: die = bd[str(thr)]; break
            out["bardic_die"] = die; out["bardic_max"] = max(1, m["魅力"])
        for pname, pspec in (cd.get("resources") or {}).items():      # Bard 历史特例不迁：Bard 无 resources 键，天然不进这里
            pmax = _pool_max(pspec.get("max"), clv, build)
            if pmax > 0:                                              # 空池不落键（同 slots_max 空表不落键的既有惯例）
                pools[pname] = {"max": pmax, "recover": pspec.get("recover", "long")}
    if pools:
        out["pools"] = pools

    # 合并法位（Y 棒·命门）：caster ∈ full/half 才参与（pact 永远排除单算，走上面 pact_max/pact_level）。
    #   恰 1 个施法职业 → 查它自己的表、自己的等级（单职业路径不变——零回归保证）。
    #   ≥2 个施法职业 → 有效等级 eff = Σ(full 级) + Σ(half 级//2)，查标准满施法者表（借 Bard 键·见 _full_caster_table）。
    caster_classes = [c for c in classes if (lib.get(c.get("class"), {}) or {}).get("caster") in ("full", "half")]
    if len(caster_classes) == 1:
        c0 = caster_classes[0]; cd0 = lib.get(c0.get("class"), {}) or {}; clv0 = int(c0.get("level", 0))
        tbl = cd0.get("spell_slots", {}).get(str(clv0))
        if tbl: out["slots_max"] = {str(k): int(v) for k, v in tbl.items()}    # half L1 表值={} → 空表不落键
    elif len(caster_classes) >= 2:
        eff = 0
        for c in caster_classes:
            cd = lib.get(c.get("class"), {}) or {}; clv = int(c.get("level", 0))
            eff += clv if cd.get("caster") == "full" else clv // 2            # half//2；third//3 留位未来（当前 12 职业无 third）
        if eff > 0:
            std_tbl = _full_caster_table().get(str(eff))
            if std_tbl: out["slots_max"] = {str(k): int(v) for k, v in std_tbl.items()}

    # 备卡师 prepared_max：各职业按自己的等级 + 自己的 casting_ability 现算（不再依赖 build.casting_ability 单值）。
    #   单个备卡职业 → u["prepared_max"] 标量（零回归）；≥2 个备卡职业 → dict {职业:数}。
    prepared = {}
    for c in classes:
        cd = lib.get(c.get("class"), {}) or {}
        pf = cd.get("prepare_formula")
        if not pf:
            continue
        clv = int(c.get("level", 0)); cab = cd.get("casting_ability")
        cmod = m.get(cab, 0) if cab else 0
        base = clv // 2 if pf == "half_level+mod" else clv
        prepared[c.get("class")] = max(1, base + cmod)
    if len(prepared) == 1:
        out["prepared_max"] = next(iter(prepared.values()))
    elif len(prepared) >= 2:
        out["prepared_max"] = prepared
    out["role"] = " / ".join(f"{c.get('class')} {c.get('level')}" + (f" ({c.get('subclass')})" if c.get('subclass') else "") for c in classes)
    return out

def apply_build(data, name):
    """把 derive_character 的派生值合并进角色档：覆盖静态字段，保留运行态(hp/当前法位/激励left/状态/装备/位置)。"""
    ns, k = find_unit(data, name)
    if not k: return None
    u = data[ns][k]; b = u.get("build")
    if not b: return None
    d = derive_character(b)
    for f in ("max", "saves", "abilities", "skills", "con_save", "init", "role"):
        u[f] = d[f]
    if "spell_dc" in d: u["spell_dc"] = d["spell_dc"]; u["spell_mod"] = d["spell_mod"]
    if "slots_max" in d: u["slots_max"] = d["slots_max"]          # 当前 slots 不动（升级补位走休整）
    if "pact_max" in d:                                            # 只派生+落账：left setdefault=max，升级后 min(现值,新max) 不凭空回蓝
        pact = u.setdefault("pact", {})
        pact["max"] = d["pact_max"]
        if "pact_level" in d: pact["level"] = d["pact_level"]
        pact.setdefault("left", pact["max"])
        pact["left"] = min(int(pact.get("left", pact["max"])), int(pact["max"]))
    if "prepared_max" in d: u["prepared_max"] = d["prepared_max"]  # 备卡师：只显示不强拦
    atk = u.setdefault("attack", {})
    if "attack_bonus" in d: atk["bonus"] = d["attack_bonus"]
    if "sneak" in d: atk["sneak"] = d["sneak"]
    if "bardic_die" in d:
        bd = u.setdefault("bardic", {})
        bd["die"] = d["bardic_die"]; bd["max"] = d["bardic_max"]; bd.setdefault("left", d["bardic_max"])
    if "pools" in d:                                                # Z 棒：同 pact 范式——left setdefault=max，升级后 min(现值,新max) 不凭空回蓝
        up = u.setdefault("pools", {})
        for pname, pspec in d["pools"].items():
            pd = up.setdefault(pname, {})
            pd["max"] = pspec["max"]; pd["recover"] = pspec["recover"]
            pd.setdefault("left", pd["max"])
            pd["left"] = min(int(pd.get("left", pd["max"])), int(pd["max"]))
    return d


# ── 建卡引擎（T-048）：结构化 spec → 校验 → build → apply_build 派生 → AC/攻击派生 → 入 party。──────
#   数值机制（HP/法位/池子/专精/施法DC……）全复用 derive_character/apply_build，不重复写第二套公式——
#   本节只新增两样 derive_character 没有的东西：AC 派生、装备→攻击(weapon 骰串+属性调) 派生。
_RACE_LIB = None
def race_lib():
    """缓存加载 races5e.json（滤 _ 前缀）。失败 → {}（调用方各自处理找不到种族的报错，不崩）。"""
    global _RACE_LIB
    if _RACE_LIB is None:
        try:
            with open(os.path.join(HERE, "races5e.json"), encoding="utf-8") as f:
                _RACE_LIB = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        except Exception:
            _RACE_LIB = {}
    return _RACE_LIB

_BG_LIB = None
def background_lib():
    """缓存加载 backgrounds5e.json（滤 _ 前缀）。失败 → {}。"""
    global _BG_LIB
    if _BG_LIB is None:
        try:
            with open(os.path.join(HERE, "backgrounds5e.json"), encoding="utf-8") as f:
                _BG_LIB = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        except Exception:
            _BG_LIB = {}
    return _BG_LIB

_EQUIP_LIB = None
def equipment_lib():
    """缓存加载 equipment5e.json（整份，含 weapons/armor/gear/tools 顶层键）。失败 → 空四件套。"""
    global _EQUIP_LIB
    if _EQUIP_LIB is None:
        try:
            with open(os.path.join(HERE, "equipment5e.json"), encoding="utf-8") as f:
                _EQUIP_LIB = json.load(f)
        except Exception:
            _EQUIP_LIB = {"weapons": {}, "armor": {}, "gear": {}, "tools": {}}
    return _EQUIP_LIB

_SPELL_LIB2 = None
def spell_lib():
    """缓存加载 spells5e.json（滤 _ 前缀）。dnd_bridge._spell_lib 是同文件另一份独立缓存（不同模块全局变量·
    同源同文件，本棒只读不改 spells5e.json，两边字段读法一致不会读岔）。失败 → {}。"""
    global _SPELL_LIB2
    if _SPELL_LIB2 is None:
        try:
            with open(os.path.join(HERE, "spells5e.json"), encoding="utf-8") as f:
                _SPELL_LIB2 = {k: v for k, v in json.load(f).items() if not k.startswith("_")}
        except Exception:
            _SPELL_LIB2 = {}
    return _SPELL_LIB2


STANDARD_ARRAY = [15, 14, 13, 12, 10, 8]
POINTBUY_BUDGET = 27
POINTBUY_COST = {8: 0, 9: 1, 10: 2, 11: 3, 12: 4, 13: 5, 14: 7, 15: 9}

def _validate_scores(spec_scores):
    """三模式属性校验（服务端从严，不信前端）：
    standard：values 须恰是 STANDARD_ARRAY 的一个排列（6 维各现一次，不多不少不换别的数）。
    pointbuy：每维 ∈[8,15]（越界即拒，不是「按0算」）、Σcost(POINTBUY_COST) 须恰为 27（超支/剩余都拒）。
    free：不校验，原样放行（GM/剧情号专用，标 scores_mode:"free"）。
    返回 (values_dict_or_None, mode_or_None, error_or_None)。"""
    if not isinstance(spec_scores, dict):
        return None, None, "scores 必须是 {mode, values} 结构的 dict"
    mode = spec_scores.get("mode")
    values = spec_scores.get("values")
    if mode not in ("standard", "pointbuy", "free"):
        return None, None, f"scores.mode 必须是 standard/pointbuy/free（收到 {mode!r}）"
    if not isinstance(values, dict) or set(values.keys()) != set(ABILITIES_6):
        return None, None, f"scores.values 须恰好含 6 维属性 {ABILITIES_6}（收到键 {sorted((values or {}).keys())}）"
    normalized = {}
    for a, v in values.items():
        if type(v) is int:                                 # bool 是 int 子类，但不能冒充属性值
            normalized[a] = v
        elif isinstance(v, str):
            s = v.strip()
            if not s or not s.lstrip("+-").isdigit():
                return None, None, "scores.values 的值必须都是整数"
            normalized[a] = int(s)
        else:                                              # float（含 15.0/15.9）一律拒，避免 int() 静默截断
            return None, None, "scores.values 的值必须都是整数"
    values = normalized
    if mode == "standard":
        if sorted(values.values()) != sorted(STANDARD_ARRAY):
            return None, None, (f"standard 模式须恰是 {sorted(STANDARD_ARRAY, reverse=True)} 的排列"
                                 f"（收到 {sorted(values.values(), reverse=True)}）")
    elif mode == "pointbuy":
        bad = sorted(a for a, v in values.items() if v not in POINTBUY_COST)
        if bad:
            return None, None, f"pointbuy 每维须在 8-15 区间内：{bad} 越界"
        total = sum(POINTBUY_COST[v] for v in values.values())
        if total != POINTBUY_BUDGET:
            return None, None, f"pointbuy 总花费须恰为 {POINTBUY_BUDGET} 点（收到 {total}）"
    return values, mode, None


# 种族加值自由文本 → 合法自选形状。races5e.json 全量勘察出的字面量固定表（新增文本模式需人工登记，不猜/不上正则臆测）。
_ASI_TEXT_SHAPES = {
    "自选两项不同属性各+1": {"fixed": {}, "n": 2, "each": 1, "exclude": []},
    "感知+2，自选一项其他属性+1": {"fixed": {"感知": 2}, "n": 1, "each": 1, "exclude": ["感知"]},
    "智力+2，自选一项其他属性+1": {"fixed": {"智力": 2}, "n": 1, "each": 1, "exclude": ["智力"]},
    "敏捷+2，自选一项其他属性+1": {"fixed": {"敏捷": 2}, "n": 1, "each": 1, "exclude": ["敏捷"]},
    "魅力+2，自选两项其他属性各+1": {"fixed": {"魅力": 2}, "n": 2, "each": 1, "exclude": ["魅力"]},
    "体质+2，自选一项其他属性+1": {"fixed": {"体质": 2}, "n": 1, "each": 1, "exclude": ["体质"]},
    "魅力+2，自选任意一项属性+1": {"fixed": {"魅力": 2}, "n": 1, "each": 1, "exclude": []},
    "自选两项属性分别+2/+1或自选三项属性+1": {"either": [
        {"fixed": {}, "n": 2, "exclude": [], "multiset": [2, 1]},
        {"fixed": {}, "n": 3, "each": 1, "exclude": []},
    ]},
}

def _check_asi_shape(shape, choice):
    """单个形状校验：choice(dict) 是否满足 shape（n/each/exclude 或 multiset）。返回 error_str 或 None(合法)。"""
    exclude = set(shape.get("exclude", []))
    for ab in choice:
        if ab not in ABILITIES_6:
            return f"未知属性：{ab}"
        if ab in exclude:
            return f"「{ab}」已由固定加值覆盖，自选须选其他属性"
    if "multiset" in shape:
        if len(choice) != shape["n"] or sorted((int(v) for v in choice.values()), reverse=True) != sorted(shape["multiset"], reverse=True):
            return f"自选加值须 {shape['n']} 项属性、数值恰为 {shape['multiset']} 的某种分配"
    else:
        if len(choice) != shape["n"]:
            return f"自选加值须恰好 {shape['n']} 项属性（收到 {len(choice)}）"
        if any(int(v) != shape["each"] for v in choice.values()):
            return f"自选加值每项须 +{shape['each']}"
    return None

def _resolve_race_asi(asi_field, choice):
    """asi_field：dict(固定，直接用，choice 若给了也不校验——多给不罚)｜str(自选文本，须 choice 校验+套用)。
    返回 (race_asi_dict_or_None, error_or_None)。调用方须先处理 asi_field is None
   （10 个必选亚种族的情形：create_character 选定 subrace 后取 subrace 自己的 asi 再调本函数，不会真传 None 进来）。"""
    if isinstance(asi_field, dict):
        return dict(asi_field), None
    if not isinstance(asi_field, str):
        return {}, None
    text = asi_field.strip()
    shape = _ASI_TEXT_SHAPES.get(text)
    if shape is None:
        return None, f"种族加值文本未登记解析规则，需人工处理：{text!r}"
    choice = choice or {}
    if not isinstance(choice, dict) or not choice:
        return None, f"该种族需要 race_asi_choice 指定自选加值（{text}）"
    if "either" in shape:
        errs = [_check_asi_shape(s, choice) for s in shape["either"]]
        if all(errs):
            return None, f"自选加值不满足任一合法形状（{text}）：" + "；".join(e for e in errs if e)
        fixed = {}
    else:
        err = _check_asi_shape(shape, choice)
        if err:
            return None, err
        fixed = shape.get("fixed", {})
    merged = dict(fixed)
    for ab, v in choice.items():
        merged[ab] = merged.get(ab, 0) + int(v)
    return merged, None


def _asi_ui_schema(asi_field):
    """把引擎已登记的 ASI 规则变成 UI 可消费的结构；未知文本 fail-closed，不让前端猜。"""
    if asi_field is None:
        return {"kind": "subrace_required"}
    if isinstance(asi_field, dict):
        return {"kind": "fixed", "fixed": dict(asi_field)}
    if not isinstance(asi_field, str):
        return {"kind": "unsupported", "text": repr(asi_field)}
    text = asi_field.strip()
    shape = _ASI_TEXT_SHAPES.get(text)
    if shape is None:
        return {"kind": "unsupported", "text": text}
    variants = shape.get("either") or [shape]
    return {
        "kind": "choice", "text": text,
        "variants": [
            {k: (dict(v) if k == "fixed" else list(v) if k in ("exclude", "multiset") else v)
             for k, v in variant.items()}
            for variant in variants
        ],
    }


def _spell_option(name, entry):
    """建卡 UI 的精简法术卡；只搬运库内字段，缺摘要时允许只显示名称。"""
    desc = str(entry.get("effect") or entry.get("desc") or "").splitlines()[0].strip()
    return {
        "name": name, "level": int(entry.get("level", -1)),
        "summary": desc, "school": entry.get("school"), "range": entry.get("range"),
        "cast": entry.get("cast"), "ritual": bool(entry.get("ritual", False)),
    }


def character_options(data=None):
    """建卡向导要的全部候选（纯查库，不改 state，供 UI 棒/桥 GET 端点拉）：
    12 职业(start_prof+L1 法术/戏法数+caster+子职列表)、种族(asi+是否必选亚种族+亚种族表)、
    背景(技能/工具/语言数)、装备(武器/护甲全表)、三种属性分配规则。
    data 参数预留（当前四库+法术库是全局单一来源，不吃 data；未来 pack 若声明卡池覆盖可在此读 data 扩展)。"""
    lib = class_lib()
    slib = spell_lib()
    classes_out = {}
    for cname, cd in lib.items():
        cantrip_choices = []
        spell_choices = []
        for sname, se in slib.items():
            classes = se.get("classes")
            if classes and cname not in classes:
                continue
            level = int(se.get("level", -1))
            if level == 0:
                cantrip_choices.append(_spell_option(sname, se))
            elif level == 1:
                spell_choices.append(_spell_option(sname, se))
        cantrip_choices.sort(key=lambda e: e["name"])
        spell_choices.sort(key=lambda e: e["name"])
        caster = cd.get("caster", "none")
        if caster == "pact":
            has_l1_slots = bool((cd.get("pact_slots") or {}).get("1"))
            resource_kind = "pact"
        else:
            has_l1_slots = bool((cd.get("spell_slots") or {}).get("1"))
            resource_kind = "slots" if cd.get("spell_slots") is not None else "none"
        if "spells_known" in cd:
            spell_limit = {"kind": "fixed", "value": int((cd.get("spells_known") or {}).get("1", 0))}
        elif cd.get("prepare_formula"):
            spell_limit = {
                "kind": "prepared", "formula": cd.get("prepare_formula"),
                "ability": cd.get("casting_ability"), "level": 1,
                "enabled": has_l1_slots,
            }
        else:
            spell_limit = {"kind": "fixed", "value": 0}
        classes_out[cname] = {
            "hit_die": cd.get("hit_die"), "caster": caster,
            "casting_ability": cd.get("casting_ability"), "start_prof": cd.get("start_prof"),
            "l1_cantrips": int((cd.get("cantrips_known") or {}).get("1", 0)),
            "l1_spells": int((cd.get("spells_known") or {}).get("1", 0)) if "spells_known" in cd else None,
            "prepare_formula": cd.get("prepare_formula"),
            "l1_has_slots": has_l1_slots, "resource_kind": resource_kind,
            "magic_active": bool(int((cd.get("cantrips_known") or {}).get("1", 0)) or
                                 (spell_limit.get("value", 0) if spell_limit.get("kind") == "fixed"
                                  else spell_limit.get("enabled", False))),
            "l1_spell_limit": spell_limit,
            "l1_cantrip_choices": cantrip_choices, "l1_spell_choices": spell_choices,
            "subclasses": sorted((cd.get("subclasses") or {}).keys()),
        }
    races_out = {}
    for rname, r in race_lib().items():
        races_out[rname] = {"size": r.get("size"), "speed": r.get("speed"), "asi": r.get("asi"),
                             "asi_schema": _asi_ui_schema(r.get("asi")),
                             "requires_subrace": r.get("asi") is None,
                             "subraces": {sn: {"asi": sv.get("asi"), "asi_schema": _asi_ui_schema(sv.get("asi"))}
                                          for sn, sv in (r.get("subraces") or {}).items()}}
    bgs_out = {}
    for bname, b in background_lib().items():
        skills = list(b.get("skills") or [])
        bad_skills = [s for s in skills if s not in SKILL_ABILITY]
        bgs_out[bname] = {
            "skills": skills, "tools": b.get("tools"), "languages_n": b.get("languages_n"),
            "supported": not bad_skills,
            "unsupported_reason": (f"背景技能仍是未结构化选择文本：{'、'.join(bad_skills)}" if bad_skills else None),
        }
    eq = equipment_lib()
    return {
        "classes": classes_out, "races": races_out, "backgrounds": bgs_out,
        "equipment": {"weapons": eq.get("weapons", {}), "armor": eq.get("armor", {})},
        "scores_rules": {"standard": sorted(STANDARD_ARRAY, reverse=True),
                          "pointbuy": {"budget": POINTBUY_BUDGET,
                                       "cost": {str(k): v for k, v in POINTBUY_COST.items()}, "range": [8, 15]},
                          "free": "不校验"},
        "abilities": list(ABILITIES_6),
    }


def create_character(data, spec):
    """T-048 建卡引擎：结构化 spec → 校验 → build → apply_build 派生 → AC/攻击派生 → 入 party。
    spec = {name, race, subrace?, race_asi_choice?, background, class, subclass?,
            scores{mode,values}, skill_choices[], spells?[], cantrips?[], equipment?{weapon,armor?,shield?}, feats?[]}。
    任何一步校验失败 → {"ok": False, "error": "..."}，data 全程零改动（只有全部校验通过后才在末尾一次性写入 data["party"]）。
    成功 → {"ok": True, "name", "role", "hp", "max", "ac", "attack", "narration"}。"""
    assert_graph_write_ready(data)
    spec = spec or {}
    name = str(spec.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "角色名不能为空"}
    if name in data.get("party", {}) or name in data.get("foes", {}):
        return {"ok": False, "error": f"重名：「{name}」已存在，换个名字"}

    # ── 种族 + 亚种族 + 种族加值 ──
    races = race_lib()
    race = spec.get("race")
    r = races.get(race)
    if not r:
        return {"ok": False, "error": f"未知种族：{race}（有：{'、'.join(sorted(races))}）"}
    subrace = spec.get("subrace")
    sub = None
    if r.get("asi") is None and not subrace:
        return {"ok": False, "error": f"「{race}」必须指定 subrace（该种族无固定基础加值，须先选亚种族）"}
    if subrace:
        sub = (r.get("subraces") or {}).get(subrace)
        if not sub:
            return {"ok": False, "error": f"「{race}」没有亚种族「{subrace}」（有：{'、'.join(r.get('subraces') or {})}）"}
    asi_source = sub.get("asi") if sub else r.get("asi")
    race_asi, err = _resolve_race_asi(asi_source, spec.get("race_asi_choice"))
    if err:
        return {"ok": False, "error": err}

    # ── 背景 ──
    bgs = background_lib()
    background = spec.get("background")
    bg = bgs.get(background)
    if not bg:
        return {"ok": False, "error": f"未知背景：{background}（有：{'、'.join(sorted(bgs))}）"}
    bg_skill_list = list(bg.get("skills") or [])
    bad_bg_skills = [s for s in bg_skill_list if s not in SKILL_ABILITY]
    if bad_bg_skills:
        return {"ok": False, "error": (f"背景「{background}」的技能选择尚未结构化，当前建卡向导不支持："
                                        f"{'、'.join(bad_bg_skills)}")}
    bg_skills = set(bg_skill_list)

    # ── 职业 + 子职 ──
    lib = class_lib()
    cls = spec.get("class")
    cd = lib.get(cls)
    if not cd:
        return {"ok": False, "error": f"未知职业：{cls}（须是 12 基础职业之一：{'、'.join(lib)}）"}
    subclass = spec.get("subclass")
    if subclass and subclass not in (cd.get("subclasses") or {}):
        return {"ok": False, "error": f"「{cls}」没有子职「{subclass}」（有：{'、'.join(cd.get('subclasses') or {})}）"}
    sp = cd.get("start_prof")
    if not sp:
        return {"ok": False, "error": f"「{cls}」缺 start_prof 数据（引擎配置问题，不是这份 spec 的错）"}

    # ── 属性三模式 + 种族加值合并 ──
    base_scores, scores_mode, err = _validate_scores(spec.get("scores"))
    if err:
        return {"ok": False, "error": err}
    final_scores = {a: min(20, int(base_scores[a]) + int(race_asi.get(a, 0))) for a in ABILITIES_6}

    # ── 职业技能选择（数量+候选合法）+ 背景技能去重（撞了明确拒绝，不静默吞）──
    want_n = int(sp["skills"]["n"]); skill_pool = set(sp["skills"]["from"])
    skill_choices = list(spec.get("skill_choices") or [])
    if len(skill_choices) != want_n:
        return {"ok": False, "error": f"「{cls}」须选 {want_n} 个技能（收到 {len(skill_choices)}）"}
    if len(set(skill_choices)) != len(skill_choices):
        return {"ok": False, "error": f"技能选择有重复：{skill_choices}"}
    bad_skills = [s for s in skill_choices if s not in skill_pool]
    if bad_skills:
        return {"ok": False, "error": f"「{cls}」技能候选里没有：{bad_skills}（候选：{'、'.join(sorted(skill_pool))}）"}
    dup_skills = [s for s in skill_choices if s in bg_skills]
    if dup_skills:
        return {"ok": False, "error": f"技能与背景「{background}」重复：{dup_skills}——请换一个不同的技能"}
    skill_prof = sorted(bg_skills | set(skill_choices))

    # ── 专长（可选。半 ASI 型专长仅支持候选恰 1 项时建卡自动应用；多候选须走升级时选，不在建卡阶段猜）──
    fl = feat_lib(); feat_entries = []; feat_score_bonus = {}
    for fname in (spec.get("feats") or []):
        fd = fl.get(fname)
        if not fd:
            return {"ok": False, "error": f"未知专长：{fname}"}
        fmech = fd.get("mech") or {}
        half_asi = fmech.get("half_asi")
        if half_asi:
            if len(half_asi) != 1:
                return {"ok": False, "error": f"专长「{fname}」需选属性（候选 {half_asi}）——建卡阶段仅支持恰 1 项候选的专长，多候选请改走升级时选"}
            ab = half_asi[0]
            feat_entries.append({"name": fname, "choice": {ab: 1}})
            feat_score_bonus[ab] = feat_score_bonus.get(ab, 0) + 1
        else:
            feat_entries.append(fname)
    if feat_score_bonus:
        final_scores = {a: min(20, v + feat_score_bonus.get(a, 0)) for a, v in final_scores.items()}
    m = {a: _amod(final_scores[a]) for a in ABILITIES_6}

    # ── 法术/戏法：L1 上限（已知制查表；备卡制走 prepare_formula，half caster 若 L1 空表→0·RAW 无位不给法）──
    cantrip_cap = int((cd.get("cantrips_known") or {}).get("1", 0))
    if "spells_known" in cd:
        spell_cap = int((cd.get("spells_known") or {}).get("1", 0))
    elif cd.get("prepare_formula"):
        l1_slots = (cd.get("spell_slots") or {}).get("1") or {}
        if cd.get("caster") == "half" and not l1_slots:
            spell_cap = 0                                   # Paladin：RAW L1 无法位，不给法术
        else:
            cab = cd.get("casting_ability"); cmod = m.get(cab, 0) if cab else 0
            base = 0 if cd["prepare_formula"] == "half_level+mod" else 1
            spell_cap = max(1, base + cmod)
    else:
        spell_cap = 0
    slib = spell_lib()
    cantrips = list(spec.get("cantrips") or [])
    spells = list(spec.get("spells") or [])
    if len(set(cantrips)) > cantrip_cap:
        return {"ok": False, "error": f"「{cls}」L1 最多选 {cantrip_cap} 个戏法（收到 {len(set(cantrips))}）"}
    if len(set(spells)) > spell_cap:
        return {"ok": False, "error": f"「{cls}」L1 最多选 {spell_cap} 个法术（收到 {len(set(spells))}）"}
    for label, names, want_lv in (("戏法", cantrips, 0), ("法术", spells, 1)):
        for nm in names:
            e = slib.get(nm)
            if not e:
                return {"ok": False, "error": f"未知{label}：{nm}"}
            if int(e.get("level", -1)) != want_lv:
                return {"ok": False, "error": f"{nm} 不是 {want_lv} 环{label}（实际 {e.get('level')} 环）"}
            e_classes = e.get("classes")
            if e_classes and cls not in e_classes:
                return {"ok": False, "error": f"「{cls}」学不了{label}「{nm}」（不在其可学列表内）"}

    # ── 装备 → 攻击派生（骰+属性调：远程/灵巧取敏，灵巧近战取高属，普通近战取力）+ AC 派生 ──
    eq = equipment_lib()
    espec = spec.get("equipment") or {}
    weapon_name = espec.get("weapon") or "徒手打击"
    w = (eq.get("weapons") or {}).get(weapon_name)
    if not w:
        return {"ok": False, "error": f"未知武器：{weapon_name}"}
    props = w.get("props") or ""
    is_ranged = "弹药" in props
    finesse = "灵巧" in props
    if is_ranged:
        atk_ability = "敏捷"
    elif finesse:
        atk_ability = "敏捷" if m["敏捷"] > m["力量"] else "力量"
    else:
        atk_ability = "力量"
    atk_mod = m[atk_ability]
    dice_str = str(w.get("dice", "1")).lower()
    if atk_mod > 0:
        weapon_dmg = f"{dice_str}+{atk_mod}"
    elif atk_mod < 0:
        weapon_dmg = f"{dice_str}{atk_mod}"
    else:
        weapon_dmg = dice_str

    armor_name = espec.get("armor")
    ac = 10 + m["敏捷"]                                     # 无甲缺省（武僧/蛮人无甲特防不做，见 report gap）
    if armor_name:
        a = (eq.get("armor") or {}).get(armor_name)
        if not a or a.get("type") == "盾":
            return {"ok": False, "error": f"未知护甲：{armor_name}"}
        dex_cap = a.get("dex_cap")
        if dex_cap is None:
            dex_contrib = m["敏捷"]
        elif int(dex_cap) == 0:
            dex_contrib = 0
        else:
            dex_contrib = min(m["敏捷"], int(dex_cap))
        ac = int(a["ac_base"]) + dex_contrib
    if espec.get("shield"):
        shield = (eq.get("armor") or {}).get("盾") or {}
        ac += int(shield.get("ac_bonus", 0))

    # ── 校验全过：从这里开始才组装 build + 写 data（拒绝路径到此为止 data 零改动）──
    build = {
        "race": race, "background": background,
        "classes": [{"class": cls, "subclass": subclass, "level": 1, "hit_die": int(cd.get("hit_die", 8))}],
        "scores": final_scores, "scores_mode": scores_mode,
        "attack_stat": atk_ability, "attack_mode": "d20", "speed": int(r.get("speed", DEFAULT_SPEED)),
        "save_prof": list(sp["save_prof"]), "skill_prof": skill_prof, "skill_expertise": [],
        "jack_of_all_trades": False, "feats": feat_entries,
    }
    if cd.get("casting_ability"):
        build["casting_ability"] = cd["casting_ability"]
    if subrace:
        build["subrace"] = subrace

    traits = [{"name": f.get("name", ""), "desc": f.get("desc", ""), "src": "race"} for f in (r.get("features") or [])]
    if sub:
        traits += [{"name": f.get("name", ""), "desc": f.get("desc", ""), "src": "subrace"} for f in (sub.get("features") or [])]
    bgf = bg.get("feature") or {}
    if bgf:
        traits.append({"name": bgf.get("name", ""), "desc": bgf.get("desc", ""), "src": "background"})

    unit = {"entity_id": allocate_entity_id(data),
            "conditions": {}, "notes": "", "temp_hp": 0, "reaction_used": False,
            "behavior": "战术", "ai": default_ai_profile(),
            "build": build, "traits": traits}
    if cantrips or spells:
        unit["spells"] = list(dict.fromkeys(cantrips + spells))    # 去重保序（set() 会打乱顺序，手动去重保留输入序）

    data.setdefault("party", {})[name] = unit
    apply_build(data, name)
    u = data["party"][name]
    u["hp"] = u["max"]
    u["speed"] = int(r.get("speed", DEFAULT_SPEED))                # 顶层字段才是 speed_steps()/移动经济实际读取处
    if "slots_max" in u:
        u["slots"] = dict(u["slots_max"])                          # 建卡=满位起步
    atk = u.setdefault("attack", {})
    atk["mode"] = "d20"; atk["weapon"] = weapon_dmg; atk["name"] = weapon_name
    u["ac"] = ac

    narration = (f"{name}（{race}" + (f"·{subrace}" if subrace else "") + f" {u['role']}）建卡完成：" +
                 f"HP {u['hp']}/{u['max']} · AC {u['ac']} · 攻击 {atk.get('bonus', 0):+d}（{weapon_name} {weapon_dmg}）")
    if "spell_dc" in u:
        narration += f" · 法术DC {u['spell_dc']}（法术调整 {u['spell_mod']:+d}）"
    out = {"ok": True, "name": name, "role": u["role"], "hp": u["hp"], "max": u["max"], "ac": u["ac"],
           "attack": dict(atk), "narration": narration}
    for key in ("spell_dc", "spell_mod", "slots", "slots_max", "pact"):
        if key in u:
            out[key] = dict(u[key]) if isinstance(u[key], dict) else u[key]
    return out


# ── XP 经济（T-035 阶段1）：CR→XP 给入 + 等级阈值。两张表在 classes5e.json(_前缀·class_lib 自动滤掉)。
#   纯查表、绝不掷骰；升级落地不在本层（只给 xp 数 + 标「可升级」，改 build/重推派生=阶段2）。
_XP_TABLES = None
def _xp_tables():
    global _XP_TABLES
    if _XP_TABLES is None:
        try:
            with open(os.path.join(HERE, "classes5e.json"), encoding="utf-8") as f:
                raw = json.load(f)
            _XP_TABLES = {"cr": raw.get("_cr_to_xp", {}) or {}, "level": raw.get("_level_xp", {}) or {}}
        except Exception:
            _XP_TABLES = {"cr": {}, "level": {}}
    return _XP_TABLES

def total_level(build):
    """多职业总等级 = 各职业 level 之和（无职业 → 0）。"""
    return sum(int(c.get("level", 0)) for c in ((build or {}).get("classes") or []))

def char_level(data, name):
    """读该角色 build 算总级；无 build / 无单位 → 1（最低级，免阈值查空）。"""
    ns, k = find_unit(data, name)
    if not k:
        return 1
    b = (data[ns][k] or {}).get("build")
    return max(1, total_level(b)) if b else 1

def level_xp(level):
    """累计 XP 阈值 = 达到该级所需。1..20 查表；<1 → 0；>20 → None（满级·无下一阈值）。"""
    lv = int(level)
    if lv < 1:
        return 0
    return _xp_tables()["level"].get(str(lv))           # 在表 → int；超 20 → None

def xp_to_next(level):
    """到下一级所需的累计阈值（绝对值）= level_xp(level+1)；已满级 → None。"""
    return level_xp(int(level) + 1)

def cr_to_xp(cr):
    """CR（字符串如 '1/4'/'1'、数字、或 None）→ XP。查不到 / None → 0（不掷骰）。"""
    if cr is None:
        return 0
    return int(_xp_tables()["cr"].get(str(cr).strip(), 0) or 0)

def can_level_up(data, name):
    """该角色当前 xp 是否够下一级阈值（已 20 级 → False）。"""
    lvl = char_level(data, name)
    if lvl >= 20:
        return False
    nxt = level_xp(lvl + 1)
    if nxt is None:
        return False
    xp = int((data.get("inventory", {}).get("xp", {}) or {}).get(name, 0))
    return xp >= int(nxt)

def award_xp(data, amount):
    """战后共享给入：每个 party 成员 inventory.xp[名] += amount（共享·不÷人数·Ada 定）。返回 {名:新xp}。"""
    amount = int(amount)
    xp = data.setdefault("inventory", {}).setdefault("xp", {})
    for name in data.get("party", {}):
        xp[name] = int(xp.get(name, 0)) + amount
    return {name: xp[name] for name in data.get("party", {})}


# ── 升级落地（T-035 阶段2 + Y 棒兼职）：纯结构化建卡——改 build 等级/职业列表 + 落选择 → apply_build 重推派生。
#   引擎只动机制(等级/属性/法术/专精)，features 字符串列表=叙述给 GM；剧情/关系层一概不碰。
FEAT_POOL = _feat_pool_from(feat_lib())   # 优先由 feats5e.json 生成（缺失/损坏→回退 FEAT_POOL_FALLBACK 硬编码列表，零回归）

def _class_at(build):
    cs = (build or {}).get("classes") or []
    return cs[0] if cs else None

def _resolve_class(build, cls):
    """按 cls 解析 levelup_options/apply_levelup 要处理的职业条目（Y 棒）：
    cls 给定且在 build.classes 里 → 那一条 entry（现有职业视角）；
    cls 给定但不在 build.classes 里 → None（调用方按"兼职拿全新职业"分支另处理，本函数不构造虚拟条目）；
    cls 缺省 + 单职业 → cs[0]（现行为·零回归）；cls 缺省 + 多职业 → None（调用方须报错要求指定 cls）。"""
    cs = (build or {}).get("classes") or []
    if cls:
        for c in cs:
            if c.get("class") == cls:
                return c
        return None
    return cs[0] if len(cs) == 1 else None

def levelup_options(data, name, cls=None):
    """纯查表算「下一级给什么」→ 面板渲染要选什么（可选法术列表由桥按 spells5e 补）。不改 state。
    cls=None：单职业沿用现有职业（零回归）；多职业须显式指定 cls，否则报错。
    cls=现有职业名：按该职业视角算（该职业自己的下一级）。cls=尚未持有的新职业名：先过双向前置门槛
   （现所有职业 + 新职业各自 multiclass_req 都要满足），过了→按"该新职业首级"视角算（纯预览·不改 state）。
    返回新增 eligible_classes：[{class, current_level, new(bool), 满足前置(bool), 缺什么}]——
    现有职业永远列出（满足前置视为恒真，逐级不重查门槛）；未持有的职业按当前 scores 逐个判是否可兼职进。"""
    ns, k = find_unit(data, name)
    if not k:
        return {"ok": False, "error": f"找不到角色：{name}"}
    u = data[ns][k]; build = u.get("build")
    if not build or not build.get("classes"):
        return {"ok": False, "error": f"{k} 无结构化 build/职业（老存档·先建卡）"}
    classes = build["classes"]
    cur_total = total_level(build)
    out = {"ok": True, "name": k, "from_level": cur_total, "to_level": cur_total + 1, "can": can_level_up(data, k)}
    if not out["can"]:
        if cur_total >= 20:
            out["reason"] = "已满级(20)"
        else:
            nxt = level_xp(cur_total + 1); xp = int((data.get("inventory", {}).get("xp", {}) or {}).get(k, 0))
            out["reason"] = f"还差 {int(nxt) - xp} XP（{xp}/{nxt}）"
        return out

    lib = class_lib()
    existing_names = {c.get("class") for c in classes}
    elig = [{"class": c.get("class"), "current_level": int(c.get("level", 0)), "new": False,
             "满足前置": True, "缺什么": []} for c in classes]
    for cname in lib:                                          # class_lib() 遍历序=classes5e.json 插入序，稳定
        if cname in existing_names:
            continue
        ok_new, missing_new = _multiclass_gate(build, cname)
        elig.append({"class": cname, "current_level": 0, "new": True, "满足前置": ok_new, "缺什么": missing_new})
    out["eligible_classes"] = elig

    c = _resolve_class(build, cls)
    is_new_class = False
    if c is None:
        if not cls:
            return {"ok": False, "error": f"{k} 多职业，需指定 cls（要升哪个职业）"}
        if cls not in lib:
            return {"ok": False, "error": f"未知职业：{cls}"}
        ok_new, missing_new = _multiclass_gate(build, cls)
        if not ok_new:
            return {"ok": False, "error": f"前置不满足，无法兼职 {cls}：" + "；".join(missing_new)}
        c = {"class": cls, "subclass": None, "level": 0, "hit_die": int(lib.get(cls, {}).get("hit_die", 8))}
        is_new_class = True

    cd = lib.get(c.get("class"), {}) or {}
    c_lv = int(c.get("level", 0)); c_nl = c_lv + 1               # 本函数起 nl/cur 一律是"该职业"自己的等级，不是总级
    hd = int(c.get("hit_die") or cd.get("hit_die", 8))
    con = _amod((build.get("scores") or {}).get("体质", 10))
    out["hp_gain"] = (hd // 2 + 1) + con                      # 非首级平均 + 体质（新职业首级同此公式：只有 classes[0] 的第0级吃满骰，见 derive_character）
    out["asi"] = {"need": c_nl in (cd.get("asi_levels") or []), "scores": dict(build.get("scores") or {}), "cap": 20}
    def _delta(tbl):
        return max(0, int((tbl or {}).get(str(c_nl), 0)) - int((tbl or {}).get(str(c_lv), 0))) if isinstance(tbl, dict) else 0
    out["spells"] = {"pick": _delta(cd.get("spells_known"))}
    out["cantrips"] = {"pick": _delta(cd.get("cantrips_known"))}
    el = cd.get("expertise_levels"); exn = int(el.get(str(c_nl), 0)) if isinstance(el, dict) else 0
    prof = set(build.get("skill_prof") or []); exp = set(build.get("skill_expertise") or [])
    out["expertise"] = {"pick": exn, "candidates": sorted(prof - exp)}
    if cd.get("caster") in ("full", "half"):
        out["slots_new"] = (cd.get("spell_slots") or {}).get(str(c_nl))
    base_feats = (cd.get("features") or {}).get(str(c_nl), [])
    sub_name = c.get("subclass")                                  # T-047：子职文本层——匹配不上（无 subclass/子职不在表里/该级无条目）原样不追加，不崩
    sub_feats = ((cd.get("subclasses") or {}).get(sub_name) or {}).get("features", {}).get(str(c_nl)) if sub_name else None
    out["features"] = list(base_feats) + list(sub_feats) if sub_feats else base_feats
    out["feat_pool"] = list(FEAT_POOL); out["caster"] = cd.get("caster", "none")
    fl = feat_lib()
    info = {}
    for n in FEAT_POOL:
        fd = fl.get(n)
        if not fd:
            continue
        entry = {"desc": fd.get("desc", "")}
        if "mech" in fd:
            entry["mech"] = fd["mech"]
        info[n] = entry
    out["feat_info"] = info                                    # 供未来面板；feat_pool 仍是 list[str] 向后兼容
    out["class"] = c.get("class")                              # 本次视角是哪个职业（新增字段·不影响既有读取）
    out["is_new_class"] = is_new_class
    if is_new_class:
        out["multiclass_prof"] = list(cd.get("multiclass_prof") or [])
    return out

def apply_levelup(data, name, choices=None):
    """落升级（T-035 阶段2 + Y 棒兼职）：校验 → （现有职业 level+1 或 兼职新职业 append 首级）→ 落 choices → apply_build 重推 → hp+=增量。
    choices={class:职业名(可选)，缺省且单职业=现行为(零回归)；多职业须给；给一个不在 build.classes 里的合法职业名=兼职开新职业，
             asi:{属性:+量,…} 或 feat:名（无 mech 专长）或 {name,choice:{属性:+1}}（half_asi 专长·choice 必填）,
             spells:[名], cantrips:[名], expertise:[技能]}。服务端重算选项校验·不信前端。
    兼职拿全新职业：先双向前置门槛（现所有职业 + 新职业各自 multiclass_req 都要满足现 scores）——任一不过，明确报错、build 零改动。
    u.spells 落账：≥2 个施法职业（含 pact）→ {name,cls} 双形；恰 1 个 → 照旧存 str（零回归，见 spell_name() helper）。"""
    assert_graph_write_ready(data)
    choices = choices or {}
    ns, k = find_unit(data, name)
    if not k:
        return {"ok": False, "error": f"找不到角色：{name}"}
    if not can_level_up(data, k):
        return {"ok": False, "error": f"{k} 还不够级升（XP 不足或已满级）"}
    u = data[ns][k]; build = u.get("build")
    if not build or not build.get("classes"):
        return {"ok": False, "error": f"{k} 无结构化 build/职业"}
    lib = class_lib(); classes = build["classes"]; was_single = len(classes) == 1
    target_cls = choices.get("class")
    c = _resolve_class(build, target_cls)
    is_new_class = False
    if c is None:
        if not target_cls:
            return {"ok": False, "error": f"{k} 多职业，需在 choices.class 指定要升的职业"}
        if target_cls not in lib:
            return {"ok": False, "error": f"未知职业：{target_cls}"}
        ok_new, missing_new = _multiclass_gate(build, target_cls)
        if not ok_new:
            return {"ok": False, "error": f"前置不满足，无法兼职 {target_cls}：" + "；".join(missing_new)}
        c = {"class": target_cls, "subclass": None, "level": 0, "hit_die": int(lib.get(target_cls, {}).get("hit_die", 8))}
        is_new_class = True
    opt = levelup_options(data, k, cls=target_cls)            # 复用同一套解析+校验（可再拒·build 此时仍零改动）
    if not opt.get("ok"):
        return opt
    cd = lib.get(c.get("class"), {}) or {}
    c_lv = int(c.get("level", 0)); c_nl = c_lv + 1
    cur_total = total_level(build)
    hp_before = int(u.get("hp", 0)); max_before = int(u.get("max", 0)); notes = []
    if opt["asi"]["need"]:                                    # ASI 或 专长（二选一）
        feat_choice = choices.get("feat"); asi = choices.get("asi")
        if feat_choice:                                       # feat_choice：str（老形）或 {name, choice:{属性:+1}}（新形）
            if isinstance(feat_choice, dict):
                fname = (feat_choice.get("name") or "").strip(); fchoice = feat_choice.get("choice") or {}
            else:
                fname = (feat_choice or "").strip(); fchoice = {}
            if not fname:
                return {"ok": False, "error": "专长名不能为空"}
            fmech = ((feat_lib().get(fname) or {}).get("mech") or {})
            half_asi_opts = fmech.get("half_asi")
            feats_list = build.setdefault("feats", [])
            if half_asi_opts:                                 # 选择型：必须带 choice，属性须在候选内
                if not (isinstance(fchoice, dict) and fchoice):
                    return {"ok": False, "error": f"专长「{fname}」需选属性（choice），候选：" + "、".join(half_asi_opts)}
                bad = [ab for ab in fchoice if ab not in half_asi_opts]
                if bad:
                    return {"ok": False, "error": f"「{fname}」属性须在候选 {half_asi_opts} 内，收到未在候选内：{bad}"}
                if len(fchoice) != 1:                         # 半 ASI 规则=恰好一项属性、恰好 +1（服务端重算·不信前端）
                    return {"ok": False, "error": f"「{fname}」只能选一项属性"}
                if any(int(v) != 1 for v in fchoice.values()):
                    return {"ok": False, "error": f"「{fname}」属性只能 +1"}
                sc = build.setdefault("scores", {})
                applied = []
                for ab, v in fchoice.items():
                    if ab not in ABILITIES_6:
                        return {"ok": False, "error": f"未知属性：{ab}"}
                    sc[ab] = min(20, int(sc.get(ab, 10)) + int(v))
                    applied.append(f"{ab}+{v}")
                if fmech.get("save_prof_choice"):             # 同属性额外获豁免熟练（去重）
                    svpb = build.setdefault("save_prof", [])
                    for ab in fchoice:
                        if ab not in svpb: svpb.append(ab)
                    applied.append("豁免熟练：" + "、".join(fchoice))
                if not any(feat_name(x) == fname for x in feats_list):
                    feats_list.append({"name": fname, "choice": dict(fchoice)})
                notes.append(f"专长：{fname}（" + "、".join(applied) + "）")
            else:                                              # 无 mech / 无 half_asi：照旧存 str
                if not any(feat_name(x) == fname for x in feats_list):
                    feats_list.append(fname)
                notes.append(f"专长：{fname}")
        elif isinstance(asi, dict) and asi:
            if sum(int(v) for v in asi.values()) != 2 or any(int(v) < 0 for v in asi.values()):
                return {"ok": False, "error": "ASI 必须总 +2（+2 单属性 或 +1+1 两属性）"}
            sc = build.setdefault("scores", {})
            for ab, v in asi.items():
                if ab not in ABILITIES_6:
                    return {"ok": False, "error": f"未知属性：{ab}"}
                sc[ab] = min(20, int(sc.get(ab, 10)) + int(v))
            notes.append("属性：" + "、".join(f"{ab}+{v}" for ab, v in asi.items()))
        else:
            return {"ok": False, "error": "这是 ASI 等级：需选 ASI(+2) 或 专长"}
    # 多施法职业（含 pact，兼职新职业一并计入）≥2 → u.spells 落 {name,cls} 双形；恰 1 个 → 照旧存 str（零回归）。
    caster_count = sum(1 for cc in (classes + ([c] if is_new_class else []))
                       if (lib.get(cc.get("class"), {}) or {}).get("caster", "none") != "none")
    multi_caster = caster_count >= 2
    for key, lab in (("spells", "法术"), ("cantrips", "戏法")):
        pick = int(opt[key]["pick"]); chosen = [s for s in (choices.get(key) or []) if s]
        if len(set(chosen)) > pick:                           # 可少选（库薄时无未学的·扩库后补）·不可超
            return {"ok": False, "error": f"最多选 {pick} 个{lab}（收到 {len(set(chosen))}）"}
        if chosen:
            sl = u.setdefault("spells", [])
            known_names = {spell_name(x) for x in sl}         # 双形兼容判重：按名字比对，不因存储形态漏判
            for s in chosen:
                if s not in known_names:
                    sl.append({"name": s, "cls": c.get("class")} if multi_caster else s)
                    known_names.add(s)
            notes.append(f"学{lab}：" + "、".join(chosen))
    exn = int(opt["expertise"]["pick"]); exch = [s for s in (choices.get("expertise") or []) if s]
    if exn:
        if len(set(exch)) > exn:
            return {"ok": False, "error": f"最多选 {exn} 个技能专精（收到 {len(set(exch))}）"}
        bad = [s for s in exch if s not in set(opt["expertise"]["candidates"])]
        if bad:
            return {"ok": False, "error": "专精只能选已熟练未专精技能：" + "、".join(bad)}
        ex = build.setdefault("skill_expertise", [])
        for s in exch:
            if s not in ex: ex.append(s)
        notes.append("专精：" + "、".join(exch))
    c["level"] = c_nl                                         # 该职业等级 +1（新职业：0→1 首级；既有：level+1）
    if is_new_class:                                          # 兼职新职业：append 首级 entry（RAW：新职业永远从1级开始）
        classes.append(c)
        if cd.get("multiclass_prof"):
            notes.append(f"获得（{c['class']}）：" + "、".join(cd["multiclass_prof"]))
    derived = apply_build(data, k)
    max_after = int(u.get("max", max_before))
    u["hp"] = hp_before + max(0, max_after - max_before)      # 升级即时给血（增量；超上限不会·max 已升）
    auto = cd.get("features", {}).get(str(c_nl), [])
    if auto: notes.append("自动：" + "、".join(auto))
    role = (derived or {}).get("role") or u.get("role")
    total_after = total_level(build)
    if was_single and not is_new_class:                       # 单职业·无兼职：叙述格式逐字节零回归
        narration = f"{k} 升至 {role}（Lv{cur_total}→{total_after}）：" + "；".join(notes) + f"。HP {hp_before}→{u['hp']}（上限 {max_before}→{max_after}）。"
    else:                                                      # 多职业/兼职新职业：叙述带上"哪个职业"（该形态之前不存在，无零回归包袱）
        narration = f"{k} 的 {c['class']} 升至 Lv{c_nl}（角色总Lv{cur_total}→{total_after}）：" + "；".join(notes) + f"。HP {hp_before}→{u['hp']}（上限 {max_before}→{max_after}）。"
    return {"ok": True, "name": k, "from_level": cur_total, "to_level": total_after, "class": c.get("class"),
            "role": role, "hp_before": hp_before, "hp_after": u["hp"], "max_before": max_before, "max_after": max_after,
            "notes": notes, "narration": narration}


# ── dot-path ──
def get_path(data, path):
    cur = data
    for k in path.split("."):
        if isinstance(cur, dict) and k in cur:
            cur = cur[k]
        else:
            return None
    return cur

def set_path(data, path, value):
    keys = path.split(".")
    cur = data
    for k in keys[:-1]:
        cur = cur.setdefault(k, {})
    if isinstance(value, str):
        for cast in (int, float):
            try:
                value = cast(value); break
            except ValueError:
                pass
        if value in ("true", "false"):
            value = value == "true"
    cur[keys[-1]] = value


# ── 找单位(party/foes 通用)：精确优先 → 唯一前缀 → 多匹配则报歧义(不再静默取第一个) ──
def find_unit(data, name):
    for ns in ("party", "foes"):
        if name in data.get(ns, {}):
            return ns, name
    matches = [(ns, k) for ns in ("party", "foes") for k in data.get(ns, {}) if k.startswith(name)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise KeyError(f"目标不明确：'{name}' 可指 {', '.join(k for _, k in matches)}——请写全名")
    return None, None


# ── 单位状态查询 ──
def is_dead(u):
    return bool(u.get("dead")) or (u.get("down") and u.get("death", {}).get("f", 0) >= 3)

def is_down(u):
    return bool(u.get("down")) and not u.get("dead")

def combat_tags(u):
    """汇总此单位身上所有 condition 的机械标签。"""
    tags = set()
    for cond in (u.get("conditions") or {}):
        tags |= CONDITION_EFFECTS.get(cond, set())
    if u.get("down") or u.get("dead"):
        tags |= {"atk_vs_adv", "melee_autocrit", "cant_act"}
    return tags

def can_act(u):
    hp = u.get("hp")
    if hp is not None and int(hp) <= 0:            # T-038：0血（濒死/稳定昏迷）一律不能当行动方；缺 hp 键不门（向后兼容）
        return False
    return not is_dead(u) and not is_down(u) and "cant_act" not in combat_tags(u)


# ── 空间档 / 移动经济（T-015-C2 / T-054A）─────────────────────────────────
# 一维抽象轴：active combat 的权威位置在 data.spatial.positions[entity_id]；unit.pos 只做过渡镜像。
# 1 index ≈ POS_STEP_FT 尺。
# 距离=|pos差|→档：0 贴身 / 1-3 近 / ≥4 远。档是面板读数；阈值在细 pos 上定（保 speed20<30 风筝成立：
#   speed÷10=步/轮 → 僵尸20=2步 净追不上 你30=3步，每轮净拉开1）。
# 武器/法术标【触及档】（attack.reach / 法术 reach；缺省近战=0 贴身、法术=2 远）；攻/施前查 距离档≤触及。
# ★无 pos 向后兼容（§4）：任一单位缺 pos → 距离=None → 全员够得到（现状），不参与触及门、不炸。
POS_STEP_FT   = SPATIAL_STEP_FT       # 1 pos ≈ 10 尺（细到能让 20<30 有差）
DEFAULT_SPEED = 30                    # 缺省移速（尺/轮）→ 3 步
SPAWN_NEAR    = 2                     # foe 默认起「近」：PC@0 外 2 pos（一动接战）
SPAWN_FAR     = 5                     # 远程/伏击 foe 起「远」
BAND_NAME     = {0: "贴身", 1: "近", 2: "远"}

def unit_pos(u, data=None):
    """读位置：active spatial 权威；否则 fallback 旧 pos（兼容旧调用/无 pos=可触及）。"""
    u = u or {}
    spatial = (data or {}).get("spatial") if isinstance(data, dict) else None
    if isinstance(spatial, dict) and spatial.get("active") and _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
        eid = u.get("entity_id")
        rec = (spatial.get("positions") or {}).get(eid) if eid else None
        if spatial.get("model") == "graph":
            u.pop("pos", None)
            return None
        idx = rec.get("index") if isinstance(rec, dict) else None
        if isinstance(idx, (int, float)):
            idx = int(idx)
            u["pos"] = idx  # compat mirror only；不算 spatial mutation，不增 revision
            return idx
        u.pop("pos", None)  # spatial 缺位胜过 stale mirror
        return None
    p = u.get("pos")
    return int(p) if isinstance(p, (int, float)) else None


def unit_locator(u, data=None):
    """Return the exact internal locator for the current model, or None."""
    u = u or {}
    spatial = (data or {}).get("spatial") if isinstance(data, dict) else None
    if isinstance(spatial, dict) and spatial.get("active") and _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
        rec = (spatial.get("positions") or {}).get(u.get("entity_id"))
        if spatial.get("model") == "graph":
            node_id = rec.get("node_id") if isinstance(rec, dict) else None
            return {"model": "graph", "node_id": node_id} if isinstance(node_id, str) else None
        idx = rec.get("index") if isinstance(rec, dict) else None
        return {"model": "lane", "index": idx} if isinstance(idx, int) and not isinstance(idx, bool) else None
    pos = unit_pos(u, data)
    return {"model": "lane", "index": pos} if pos is not None else None


def public_locator(data, locator):
    if not isinstance(locator, dict):
        return None
    if locator.get("model") == "lane":
        idx = locator.get("index")
        return {"model": "lane", "index": idx, "label": str(idx)}
    if locator.get("model") == "graph":
        node_id = locator.get("node_id")
        snapshot = (data.get("spatial") or {}).get("scene_snapshot")
        label = spatial_graph.locator_label(snapshot, node_id)
        node = spatial_graph.graph_nodes(snapshot).get(node_id) or {}
        # Compiler-internal IDs are topology implementation details.  Public actual
        # locators keep the exact graph union shape but use the stable transit label as
        # their public identifier; authored node IDs remain safe to expose.
        public_id = node_id if node.get("kind") == "authored" else label
        return {"model": "graph", "node_id": public_id, "label": label}
    return None


def graph_occupancy(data, *, exclude_entity_id=None):
    spatial = data.get("spatial") or {}
    counts = {}
    for eid, rec in (spatial.get("positions") or {}).items():
        if eid == exclude_entity_id or not isinstance(rec, dict):
            continue
        unit = unit_by_entity_id(data, eid)[2]
        if unit is not None and not is_dead(unit):
            node_id = rec.get("node_id")
            counts[node_id] = counts.get(node_id, 0) + 1
    return counts


def graph_blocked_nodes(data, *, mover_id=None):
    spatial = data.get("spatial") or {}
    snapshot = spatial.get("scene_snapshot") or {}
    occupancy = graph_occupancy(data, exclude_entity_id=mover_id)
    return {node_id for node_id, rec in spatial_graph.graph_nodes(snapshot).items()
            if occupancy.get(node_id, 0) >= rec.get("capacity", 0)}


def distance_packet(data, actor_id, target_id):
    actor = unit_by_entity_id(data, actor_id)[2]
    target = unit_by_entity_id(data, target_id)[2]
    start, goal = unit_locator(actor, data), unit_locator(target, data)
    if start is None or goal is None or start.get("model") != goal.get("model"):
        return {"status": "unknown", "distance_ft": None, "precision": "unknown", "band": None}
    if start["model"] == "lane":
        gap = abs(start["index"] - goal["index"])
        return {"status": "known_reachable", "distance_ft": gap * SPATIAL_STEP_FT,
                "precision": "coarse", "band": dist_band(gap)}
    snapshot = (data.get("spatial") or {}).get("scene_snapshot")
    packet = spatial_graph.shortest_path(snapshot, start["node_id"], goal["node_id"])
    if packet["status"] != "known_reachable":
        return {"status": packet["status"], "distance_ft": None,
                "precision": "topological" if packet["status"] == "unreachable" else "unknown",
                "band": None}
    ft = packet["steps"] * GRAPH_STEP_FT
    band = 0 if ft <= 5 else (1 if ft <= 30 else 2)
    return {"status": "known_reachable", "distance_ft": ft,
            "precision": "topological", "band": band}

def pos_gap(a, b, data=None):
    """两单位 pos 距离（pos 单位）。任一缺 pos → None（向后兼容·不参与触及门）。"""
    pa, pb = unit_pos(a, data), unit_pos(b, data)
    if pa is None or pb is None:
        return None
    return abs(pa - pb)

def dist_band(gap):
    """pos 距离 → 档：0 贴身 / 1 近 / 2 远。gap=None → None。"""
    if gap is None:
        return None
    if gap <= 0:
        return 0
    if gap <= 3:
        return 1
    return 2

def band_name(gap):
    b = dist_band(gap)
    return BAND_NAME.get(b, "") if b is not None else ""

def speed_steps(u, dash=False):
    """移速折算步/轮（speed÷10）；疾跑翻倍。缺 speed → 缺省 30=3 步。"""
    n = int((u or {}).get("speed", DEFAULT_SPEED)) // POS_STEP_FT
    return n * 2 if dash else n


def current_combat_actor(data):
    """Return (name, side, key, unit) for the exact current initiative entry."""
    cb = data.get("combat") or {}
    order = cb.get("order") if isinstance(cb.get("order"), list) else []
    turn = cb.get("turn", 0)
    if isinstance(turn, bool) or not isinstance(turn, int) or not order or turn < 0 or turn >= len(order):
        return None, None, None, None
    entry = order[turn]
    name = entry.get("name") if isinstance(entry, dict) else None
    if not isinstance(entry, dict) or not isinstance(name, str):
        return None, None, None, None
    recorded_id = entry.get("entity_id")
    if recorded_id is not None:
        side, key, unit = unit_by_entity_id(data, recorded_id)
        preferred = entry.get("side")
        if (unit is None or (preferred in ("party", "foes") and side != preferred)):
            return name, None, None, None
        # The stable ID is authoritative.  The current dict key may have been renamed;
        # order.name remains display/history only and cannot redirect the turn.
        return key, side, key, unit
    side = key = None
    preferred = entry.get("side")
    candidates = (preferred,) if preferred in ("party", "foes") else ("party", "foes")
    for candidate in candidates:
        if name in (data.get(candidate) or {}):
            side, key = candidate, name
            break
    unit = data.get(side, {}).get(key) if side and key else None
    return name, side, key, unit


def clear_turn_runtime(data):
    spatial = data.get("spatial")
    if isinstance(spatial, dict) and _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
        spatial.pop("movement", None)
        spatial.pop("idempotency", None)
        spatial.pop("region_ledger", None)
        spatial.pop("turn_phase", None)


def initialize_turn_runtime(data, start_resolved=False):
    """Create the phase/region ledger for the exact current pointer without dice.

    Movement/idempotency remain lazy and must either both exist or both be absent.
    """
    spatial = data.get("spatial") or {}
    cb = data.get("combat") or {}
    if (not cb.get("active") or not spatial.get("active")
            or _spatial_schema_value(spatial) != SPATIAL_SCHEMA):
        return None
    if not _strict_nonneg_int(cb.get("turn_seq")) or cb.get("turn_seq") < 1:
        raise ValueError("spatial v3 运行态非法：combat.turn_seq 非法，拒绝初始化回合")
    current_name, current_side, current_key, current_unit = current_combat_actor(data)
    token = None
    if current_unit:
        eid = current_unit.get("entity_id")
        if _seq_from_id(eid, _ENTITY_ID_RE) is None:
            raise ValueError("spatial v3 运行态非法：当前 actor entity_id 非法，拒绝初始化回合")
        token = f"{spatial.get('scene_instance_id')}:turn-{cb['turn_seq']}:{eid}"
    spatial["region_ledger"] = {"turn_token": token, "entries": []}
    spatial["turn_phase"] = {"turn_token": token,
                             "start_resolved": bool(start_resolved),
                             "end_resolved": False,
                             "was_down_at_turn_start": False,
                             "newly_downed_by_start": False}
    return token


def ensure_current_movement(data):
    """Lazily build authoritative budget + receipt ledger for the current actor."""
    assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    cb = data.get("combat") or {}
    if (not cb.get("active") or not spatial.get("active")
            or _spatial_schema_value(spatial) != SPATIAL_SCHEMA):
        return None
    if "turn_seq" not in cb:
        cb["turn_seq"] = 1
    if not _strict_nonneg_int(cb.get("turn_seq")) or cb["turn_seq"] < 1:
        raise ValueError("spatial v3 运行态非法：combat.turn_seq 非法，拒绝修改状态")
    explicit_error = spatial_runtime_error(data)
    if explicit_error:
        raise ValueError(f"spatial v3 运行态非法：{explicit_error}，拒绝修改状态")
    name, side, key, unit = current_combat_actor(data)
    if not unit:
        spatial.pop("movement", None); spatial.pop("idempotency", None)
        return None
    eid = unit.get("entity_id")
    if _seq_from_id(eid, _ENTITY_ID_RE) is None:
        raise ValueError("spatial v3 运行态非法：当前 actor entity_id 非法，拒绝修改状态")
    scene_id = spatial.get("scene_instance_id")
    if not isinstance(scene_id, str) or not scene_id:
        raise ValueError("spatial v3 运行态非法：scene_instance_id 非法，拒绝修改状态")
    token = f"{scene_id}:turn-{cb['turn_seq']}:{eid}"
    movement = spatial.get("movement")
    ledger = spatial.get("idempotency")
    if ((isinstance(movement, dict) and movement.get("turn_token") == token)
            or (isinstance(ledger, dict) and ledger.get("turn_token") == token)):
        err = spatial_runtime_error(data)
        if err:
            raise ValueError(f"spatial v3 运行态非法：{err}，拒绝修改状态")
    if not isinstance(movement, dict) or movement.get("turn_token") != token:
        base_speed_ft = max(0, int(unit.get("speed", DEFAULT_SPEED)))
        base = base_speed_ft // int(spatial.get("step_ft", POS_STEP_FT))
        movement = {"turn_token": token, "actor_id": eid,
                    "base_speed_ft": base_speed_ft, "base_steps": base, "spent_steps": 0,
                    "dash_granted": False, "disengage_active": False,
                    "accepted_move": False, "request_count": 0}
        spatial["movement"] = movement
    if not isinstance(ledger, dict) or ledger.get("turn_token") != token:
        ledger = {"turn_token": token, "max_entries": 64, "order": [], "items": {}}
        spatial["idempotency"] = ledger
    err = spatial_runtime_error(data)
    if err:
        raise ValueError(f"spatial v3 运行态非法：{err}，拒绝修改状态")
    return movement


def current_turn_token(data):
    phase = ((data.get("spatial") or {}).get("turn_phase")
             if isinstance(data.get("spatial"), dict) else None)
    return phase.get("turn_token") if isinstance(phase, dict) else None


def advance_combat_pointer(data, n):
    """The sole pointer transition helper; every crossed entry gets a fresh turn identity."""
    assert_graph_write_ready(data)
    cb = data.setdefault("combat", {})
    if not n:
        return False
    cb["turn"] = int(cb.get("turn", 0)) + 1
    wrapped = False
    if cb["turn"] >= n:
        cb["turn"] = 0
        cb["round"] = int(cb.get("round", 1)) + 1
        wrapped = True
    seq = cb.get("turn_seq", 0)
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise ValueError("spatial v3 运行态非法：combat.turn_seq 非法，拒绝推进")
    cb["turn_seq"] = seq + 1
    clear_turn_runtime(data)
    initialize_turn_runtime(data, start_resolved=False)
    return wrapped

def attack_reach(u):
    """单位攻击的触及档（attack.reach；缺省近战=0 贴身）。"""
    return int(((u or {}).get("attack") or {}).get("reach", 0))

def can_reach(attacker, target, data=None):
    """attacker 能否触及 target：距离档 ≤ attacker 触及档。任一缺 pos → True（现状·全员够得到）。"""
    if isinstance(data, dict) and (data.get("spatial") or {}).get("model") == "graph":
        packet = distance_packet(data, attacker.get("entity_id"), target.get("entity_id"))
        if packet["status"] != "known_reachable":
            return False
        reach = attack_reach(attacker)
        if reach >= 2:
            return True
        return packet["distance_ft"] <= (5 if reach == 0 else 30)
    # Current lane reads must stay pure: planners/rankers cannot recreate a removed
    # compat ``unit.pos`` mirror merely by asking a reach question.
    if isinstance(data, dict) and (data.get("spatial") or {}).get("active"):
        a_loc = unit_locator(attacker, data)
        t_loc = unit_locator(target, data)
        gap = (abs(a_loc["index"] - t_loc["index"])
               if a_loc and t_loc and a_loc.get("model") == t_loc.get("model") == "lane"
               else None)
    else:
        gap = pos_gap(attacker, target, data)
    band = dist_band(gap)
    if band is None:
        return True
    return band <= attack_reach(attacker)


def region_occupants(data, region_id):
    """Derive current membership from canonical geometry; never trust a lane cache."""
    spatial = data.get("spatial") or {}
    region = (spatial.get("regions") or {}).get(region_id)
    if not isinstance(region, dict):
        return []
    geometry = region.get("geometry") or {}
    model = geometry.get("model")
    out = []
    if model == "manual":
        candidates = region.get("manual_members") or []
    elif model == "lane":
        cells = set(geometry.get("cells") or [])
        positions = spatial.get("positions") or {}
        candidates = [eid for eid, rec in positions.items()
                      if isinstance(rec, dict) and rec.get("index") in cells]
    elif model == "graph":
        node_ids = set(geometry.get("node_ids") or [])
        positions = spatial.get("positions") or {}
        candidates = [eid for eid, rec in positions.items()
                      if isinstance(rec, dict) and rec.get("node_id") in node_ids]
    else:
        return []
    for eid in candidates:
        side, name, unit = unit_by_entity_id(data, eid)
        if unit is not None and not is_dead(unit):
            out.append(eid)
    return out


def _filter_region_ledger(data, removed_region_ids=None, removed_entity_ids=None):
    spatial = data.get("spatial") or {}
    ledger = spatial.get("region_ledger")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("entries"), list):
        return False
    removed_region_ids = set(removed_region_ids or [])
    removed_entity_ids = set(removed_entity_ids or [])
    old = ledger["entries"]
    new = [entry for entry in old
           if entry.get("region_id") not in removed_region_ids
           and entry.get("entity_id") not in removed_entity_ids]
    if len(new) != len(old):
        ledger["entries"] = new
        return True
    return False


def delete_regions(data, region_ids, owner_entity_id=None, bump_revision=True):
    """Delete exact region instances and filter only the active ledger.

    The owner cross-check prevents a stale concentration reference from deleting an
    unrelated or newly recreated region. Movement receipts are immutable history.
    """
    assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    regions = spatial.get("regions") if isinstance(spatial.get("regions"), dict) else {}
    requested = list(region_ids or [])
    for rid in requested:
        if _seq_from_id(rid, _REGION_ID_RE) is None:
            raise ValueError("concentration.region_ids 含非法 region ID")
        region = regions.get(rid)
        if region is None:
            raise ValueError(f"concentration 引用悬空 region：{rid}")
        if owner_entity_id is not None and region.get("owner_entity_id") != owner_entity_id:
            raise ValueError(f"concentration/region owner 不一致：{rid}")
    removed = []
    for rid in requested:
        if rid in regions:
            regions.pop(rid); removed.append(rid)
    _filter_region_ledger(data, removed_region_ids=removed)
    if removed and bump_revision:
        bump_spatial_revision(data)
    return removed

def set_unit_pos(data, unit, index, bump_revision=True):
    """写 active lane 位置并双写旧 mirror；同值不增 revision。非战斗仅保 legacy fallback。"""
    assert_graph_write_ready(data)
    index = int(index)
    spatial = data.get("spatial") or {}
    if spatial.get("active") and _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
        if spatial.get("model") != "lane":
            raise ValueError("SPATIAL_LOCATOR_INVALID: graph 场景不能写 lane index")
        eid = (unit or {}).get("entity_id")
        if not eid:
            _ensure_entity_ids(data)  # 单位已在 party/foes 时由集中修复器原位补齐
            eid = (unit or {}).get("entity_id")
            if not eid:              # 极端：调用者传了尚未插入集合的临时单位
                unit["entity_id"] = allocate_entity_id(data)
                eid = unit["entity_id"]
        positions = spatial.setdefault("positions", {})
        old = positions.get(eid)
        old_index = old.get("index") if isinstance(old, dict) else None
        positions[eid] = {"index": index}
        unit["pos"] = index  # compat mirror only
        if bump_revision and old_index != index:
            spatial["revision"] = int(spatial.get("revision", 0) or 0) + 1
        return index
    unit["pos"] = index  # legacy/no-combat fallback；normalize(save) 会按 inactive 规则清掉
    return index


def set_unit_locator(data, unit, locator, bump_revision=True, check_capacity=True):
    """Write one exact-model locator; graph writes never expose an internal route API."""
    assert_graph_write_ready(data)
    spatial = data.get("spatial") or {}
    if spatial.get("model") == "lane":
        if not isinstance(locator, dict) or set(locator) != {"model", "index"} or locator.get("model") != "lane":
            raise ValueError("SPATIAL_LOCATOR_INVALID: lane locator 非法")
        return set_unit_pos(data, unit, locator["index"], bump_revision=bump_revision)
    if spatial.get("model") != "graph" or not isinstance(locator, dict) or set(locator) != {"model", "node_id"} or locator.get("model") != "graph":
        raise ValueError("SPATIAL_LOCATOR_INVALID: graph locator 非法")
    node_id = locator.get("node_id")
    nodes = spatial_graph.graph_nodes(spatial.get("scene_snapshot") or {})
    if node_id not in nodes:
        raise ValueError("SPATIAL_LOCATOR_INVALID: graph node 不存在")
    eid = (unit or {}).get("entity_id")
    if not eid:
        raise ValueError("SPATIAL_LOCATOR_MISSING: 单位没有 entity_id")
    if check_capacity and not is_dead(unit):
        occupancy = graph_occupancy(data, exclude_entity_id=eid)
        if occupancy.get(node_id, 0) >= nodes[node_id]["capacity"]:
            raise ValueError("SPATIAL_CAPACITY_BLOCKED: 目标节点已满")
    positions = spatial.setdefault("positions", {})
    old = positions.get(eid)
    positions[eid] = {"node_id": node_id}
    unit.pop("pos", None)
    if bump_revision and old != positions[eid]:
        spatial["revision"] = int(spatial.get("revision", 0)) + 1
    return node_id


def remove_unit_positions(data, units, bump_revision=True):
    """批量移除 position；一次 prune/remove 逻辑操作最多增一次 revision。"""
    assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    removed = False
    positions = spatial.get("positions") if isinstance(spatial.get("positions"), dict) else {}
    removed_ids = {(unit or {}).get("entity_id") for unit in units if isinstance(unit, dict)}
    movement = spatial.get("movement") if isinstance(spatial.get("movement"), dict) else None
    removing_current = bool(movement and movement.get("actor_id") in removed_ids)
    for unit in units:
        eid = (unit or {}).get("entity_id")
        if spatial.get("active") and eid in positions:
            positions.pop(eid, None)
            removed = True
        if isinstance(unit, dict):
            unit.pop("pos", None)  # compat mirror cleanup
    runtime = (data.get("combat") or {}).get("ai_runtime")
    if isinstance(runtime, dict) and isinstance(runtime.get("actors"), dict):
        for eid in removed_ids:
            runtime["actors"].pop(eid, None)
    regions = spatial.get("regions") if isinstance(spatial.get("regions"), dict) else {}
    removed_regions = []
    for rid, region in list(regions.items()):
        if not isinstance(region, dict):
            continue
        if region.get("owner_entity_id") in removed_ids:
            regions.pop(rid, None); removed_regions.append(rid); removed = True
            continue
        if (region.get("geometry") or {}).get("model") == "manual":
            members = region.get("manual_members") or []
            kept = [eid for eid in members if eid not in removed_ids]
            if kept != members:
                region["manual_members"] = kept; removed = True
    if _filter_region_ledger(data, removed_region_ids=removed_regions,
                             removed_entity_ids=removed_ids):
        removed = True
    if removed and bump_revision:
        spatial["revision"] = int(spatial.get("revision", 0) or 0) + 1
    if removing_current:
        clear_turn_runtime(data)
        initialize_turn_runtime(data, start_resolved=False)
    return removed


def bump_spatial_revision(data):
    """一次逻辑批量结构 mutation 的 revision 提交点。"""
    assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    if spatial.get("active") and _spatial_schema_value(spatial) == SPATIAL_SCHEMA:
        spatial["revision"] = max(0, int(spatial.get("revision", 0) or 0)) + 1
        return spatial["revision"]
    return None


def clear_spatial(data):
    assert_graph_write_ready(data)
    """战斗结束/重置/挂载/换场：原子停战并清 scene 与全部旧 pos mirror。"""
    assert_spatial_mutable(data)
    old = data.get("spatial") or {}
    revision = int(old.get("revision", 0) or 0) + (1 if old.get("active") or old.get("positions") else 0)
    data.setdefault("combat", {})["active"] = False
    data.setdefault("combat", {}).pop("ai_runtime", None)
    data["spatial"] = _inactive_spatial(revision)
    for _, _, unit in _iter_units(data):
        unit.pop("pos", None)


def preflight_scene_positions(data, scene_selection):
    """Pure graph placement/capacity gate used before the first initiative d20."""
    selection = scene_selection or {"model": "lane"}
    if selection.get("model") != "graph":
        return True
    snapshot = selection.get("snapshot")
    snap_err = spatial_graph.snapshot_error(snapshot)
    if snap_err:
        raise ValueError(f"{snap_err[0]}: {snap_err[1]}")
    starts = {"party": selection.get("party_start"), "foes": selection.get("foe_start")}
    if any(not spatial_graph.authored_node(snapshot, node_id) for node_id in starts.values()):
        raise ValueError("SPATIAL_LOCATOR_INVALID: graph start/spawn 非法")
    counts = {node_id: 0 for node_id in spatial_graph.graph_nodes(snapshot)}
    for side, _, unit in _iter_units(data):
        if not is_dead(unit):
            counts[starts[side]] += 1
    nodes = spatial_graph.graph_nodes(snapshot)
    for node_id, count in counts.items():
        if count > nodes[node_id]["capacity"]:
            raise ValueError("SPATIAL_CAPACITY_BLOCKED: graph 初始 placement 超过节点容量")
    if sum(len(data.get(side) or {}) for side in ("party", "foes")) > 512:
        raise ValueError("SPATIAL_SCENE_TOO_LARGE: active entities 超过 512")
    return True


def set_combat_positions(data, order=None, round_no=None, turn=None, scene_selection=None):
    """Atomically create and activate a fresh lane scene for initiative.

    The old state is validated before any combat/order mutation.  The new positions are
    assembled off to the side, then combat + spatial + turn runtime are published as one
    in-memory transition; no helper observes active combat with inactive/incomplete v3.
    """
    assert_graph_write_ready(data)
    # Build on a detached value.  ID allocation, scene sequence reservation, compat
    # mirrors and the new scene become visible only after every conversion and final
    # runtime validation succeeds.
    working = copy.deepcopy(data)
    _ensure_entity_ids(working)
    cb = working.setdefault("combat", {})
    raw_order = order if order is not None else cb.get("order") or []
    if not isinstance(raw_order, (list, tuple)):
        raise ValueError("combat.order 必须是数组")
    next_order = list(raw_order)
    raw_round = round_no if round_no is not None else cb.get("round", 1) or 1
    raw_turn = turn if turn is not None else cb.get("turn", 0) or 0
    if isinstance(raw_round, bool) or not isinstance(raw_round, int) or raw_round < 1:
        raise ValueError("combat.round 必须是正整数")
    if isinstance(raw_turn, bool) or not isinstance(raw_turn, int) or raw_turn < 0:
        raise ValueError("combat.turn 必须是非负整数")
    if (next_order and raw_turn >= len(next_order)) or (not next_order and raw_turn != 0):
        raise ValueError("combat.turn 超出 initiative order")
    selection = copy.deepcopy(scene_selection or {"model": "lane"})
    positions = {}
    if selection.get("model") == "graph":
        snapshot = selection.get("snapshot")
        snap_err = spatial_graph.snapshot_error(snapshot)
        if snap_err:
            raise ValueError(f"{snap_err[0]}: {snap_err[1]}")
        party_start = selection.get("party_start")
        foe_start = selection.get("foe_start")
        if not spatial_graph.authored_node(snapshot, party_start) or not spatial_graph.authored_node(snapshot, foe_start):
            raise ValueError("SPATIAL_LOCATOR_INVALID: graph start/spawn 非法")
        for side in ("party", "foes"):
            node_id = party_start if side == "party" else foe_start
            for unit in (working.get(side) or {}).values():
                positions[unit["entity_id"]] = {"node_id": node_id}
                unit.pop("pos", None)
        new_spatial = {"schema": SPATIAL_SCHEMA, "active": True, "model": "graph",
                       "scene_instance_id": _allocate_scene_id(working),
                       "scene_def_id": selection.get("scene_def_id"),
                       "scene_snapshot": snapshot, "revision": 0,
                       "step_ft": GRAPH_STEP_FT, "positions": positions, "regions": {}}
    else:
        foe_positions = {}
        book = load_statblocks(working)
        for name, u in working.get("foes", {}).items():
            old = unit_pos(u, working)
            if old is None:
                base = name.rstrip("ABCDEFGHIJKL")
                sb = book.get(name) or book.get(base) or {}
                old = SPAWN_FAR if sb.get("spawn") == "远" else SPAWN_NEAR
            foe_positions[name] = old
        for _, u in working.get("party", {}).items():
            if not is_dead(u):
                positions[u["entity_id"]] = {"index": 0}
                u["pos"] = 0
            else:
                u.pop("pos", None)
        for name, u in working.get("foes", {}).items():
            positions[u["entity_id"]] = {"index": foe_positions[name]}
            u["pos"] = foe_positions[name]
        new_spatial = {"schema": SPATIAL_SCHEMA, "active": True, "model": "lane",
                       "scene_instance_id": _allocate_scene_id(working), "scene_def_id": None,
                       "scene_snapshot": None, "revision": 0, "step_ft": POS_STEP_FT,
                       "positions": positions, "regions": {}}
    cb.update(active=True, round=raw_round, turn=raw_turn,
              turn_seq=1, order=next_order)
    working["spatial"] = new_spatial
    initialize_turn_runtime(working, start_resolved=False)
    sync_ai_runtime(working, preserve_existing=False)
    assert_spatial_mutable(working)
    assert_ai_mutable(working)
    data.clear()
    data.update(working)

# ── 伤害 / 治疗 / 临时HP / 死豁 ──
def damage(data, name, n, crit=False, bump_spatial_revision=True, entity_id=None):
    """扣血：先削临时HP→实血。返回 (ns, k, u, event)。
    event: {dmg, downed(本次刚倒), dead, death_fail, conc_save_dc(还清醒且在专注时需过), conc_broken}"""
    assert_graph_write_ready(data)
    if entity_id is not None:
        ns, k, u = unit_by_entity_id(data, entity_id)
    else:
        ns, k = find_unit(data, name)
        u = data[ns][k] if k else None
    if not k:
        raise KeyError(f"找不到单位: {entity_id or name}")
    was_occupying = not is_dead(u)
    n = int(n)
    ev = {"dmg": n, "downed": False, "dead": False, "death_fail": 0,
          "conc_save_dc": None, "conc_broken": False}

    # 临时HP 先扛
    temp = int(u.get("temp_hp", 0))
    if temp > 0:
        absorb = min(temp, n)
        u["temp_hp"] = temp - absorb
        n -= absorb
    hp = int(u.get("hp", 0))
    mx = int(u.get("max", hp))

    already_down = is_down(u)
    new_hp = hp - n
    u["hp"] = max(0, new_hp)

    if ns == "foes":
        if u["hp"] <= 0:
            u["dead"] = True; ev["dead"] = True
            _on_unconscious(data, k, u, ev, bump_spatial_revision=bump_spatial_revision)
    else:  # 队友：0血进死亡豁免；已倒再挨打=死豁失败；过量伤害=即死
        if already_down:
            fails = 2 if crit else 1
            d = u.setdefault("death", {"s": 0, "f": 0})
            d["f"] = min(3, d.get("f", 0) + fails); ev["death_fail"] = fails
            if d["f"] >= 3:
                u["dead"] = True; ev["dead"] = True
        elif u["hp"] <= 0:
            if n - hp >= mx:                       # 剩余血 + 溢出 ≥ 上限 → massive damage 即死
                u["dead"] = True; ev["dead"] = True
            else:
                u["down"] = True; ev["downed"] = True
                u["death"] = {"s": 0, "f": 0}
            _on_unconscious(data, k, u, ev, bump_spatial_revision=bump_spatial_revision)

    # 专注判定：还清醒且在专注 → 需过专注豁免（dnd5e 掷）；已昏/死 → 已在 _on_unconscious 里破
    if not ev["dead"] and not ev["downed"] and not ev["conc_broken"] and u.get("concentration") and ev["dmg"] > 0:
        ev["conc_save_dc"] = max(10, ev["dmg"] // 2)
    # 状态重豁免(受伤触发·T-049)：塔莎狂笑「失能」类 dmg_save 条件——挨打即可再豁免(优势)。
    # hub 只出 flag 不掷(掷骰全在 dnd5e 层，照 conc_save_dc 模式)；死了不用再豁。
    ev["cond_dmg_saves"] = bool(not ev["dead"] and ev["dmg"] > 0 and any(
        isinstance(m, dict) and m.get("dmg_save") and m.get("save")
        for m in (u.get("conditions") or {}).values()))
    if (bump_spatial_revision and was_occupying and is_dead(u)
            and (data.get("spatial") or {}).get("active")):
        bump_spatial_revision_fn = globals()["bump_spatial_revision"]
        bump_spatial_revision_fn(data)
    return ns, k, u, ev

def _on_unconscious(data, k, u, ev, bump_spatial_revision=True):
    """单位昏迷/死亡：自动破其专注(清其挂的状态)。"""
    if u.get("concentration"):
        break_concentration(data, k, bump_revision=bump_spatial_revision,
                            caster_entity_id=u.get("entity_id"))
        ev["conc_broken"] = True

def heal(data, name, n):
    assert_graph_write_ready(data)
    ns, k = find_unit(data, name)
    if not k:
        raise KeyError(f"找不到单位: {name}")
    u = data[ns][k]
    if is_dead(u):                                 # T-038 RAW：死亡≠濒死，治疗对死者无效（复活走显式手柄 revive）
        raise ValueError(f"{k} 已死亡·治疗无效——复活用 /dnd/revive 或 CLI revive")
    revived = False
    if is_down(u):                                 # 救醒：清倒地+死豁
        u["down"] = False; u.pop("death", None); revived = True
    u["hp"] = min(int(u.get("max", 9999)), max(0, int(u.get("hp", 0))) + int(n))
    return ns, k, u, revived

def revive(data, name, hp=1):
    """显式复活手柄（T-038·默认 RAW-strict：复活必须显式，heal/长休都不救死者）：
    dead→False、清 death/down、HP=clamp(1..max, 传入值)。
    对未死者幂等无害：不改任何状态、revived=False（GM 重试/误点不炸；拉回濒死走 heal 既有路径）。"""
    assert_graph_write_ready(data)
    ns, k = find_unit(data, name)
    if not k:
        raise KeyError(f"找不到单位: {name}")
    u = data[ns][k]
    if not is_dead(u):
        return ns, k, u, False
    spatial = data.get("spatial") or {}
    if spatial.get("active") and spatial.get("model") == "graph":
        rec = (spatial.get("positions") or {}).get(u.get("entity_id"))
        if rec is None:
            raise ValueError("SPATIAL_LOCATOR_MISSING: 尸体缺少 graph locator")
        if not isinstance(rec, dict) or set(rec) != {"node_id"} or rec.get("node_id") not in spatial_graph.graph_nodes(spatial.get("scene_snapshot") or {}):
            raise ValueError("SPATIAL_LOCATOR_INVALID: 尸体 graph locator 非法")
        node_id = rec["node_id"]
        occupancy = graph_occupancy(data, exclude_entity_id=u.get("entity_id"))
        if occupancy.get(node_id, 0) >= spatial_graph.graph_nodes(spatial["scene_snapshot"])[node_id]["capacity"]:
            raise ValueError("SPATIAL_CAPACITY_BLOCKED: 尸体节点已满，不能复活")
    u["dead"] = False
    u.pop("down", None); u.pop("death", None)
    u["hp"] = min(int(u.get("max", 9999)), max(1, int(hp)))
    if spatial.get("active") and spatial.get("model") == "graph":
        bump_spatial_revision(data)
    return ns, k, u, True

def add_temp(data, name, n):
    assert_graph_write_ready(data)
    ns, k = find_unit(data, name)
    if not k:
        raise KeyError(f"找不到单位: {name}")
    u = data[ns][k]
    u["temp_hp"] = max(int(u.get("temp_hp", 0)), int(n))   # 临时HP 取高不叠加
    return ns, k, u


# ── 背包物品（叙事账·非战斗数）：规则单点 helper（桥 /dnd/sync 与 CLI 共用·照 damage/heal）──
#   inventory.items = 名→数 dict。add/remove clamp≥0、归零删键。绝不掷骰、绝不碰战斗/HP/状态。
def _item_count(v):
    """容忍既有值是 int 或 {数量:n} dict（render 也这么兼容）→ 取整数量。"""
    if isinstance(v, dict):
        return int(v.get("数量", v.get("count", 0)) or 0)
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0

def add_item(data, name, n):
    """背包 +物：clamp≥0、归零删键。返回新数量（0=已删/未加）。"""
    name = (name or "").strip()
    items = data.setdefault("inventory", {}).setdefault("items", {})
    if not name:
        return 0
    if int(n) <= 0:                                # R2 二层防御：非正数不入账（add 只加·偷减走 remove_item）→ 返回现量不改
        return _item_count(items.get(name, 0))
    cur = max(0, _item_count(items.get(name, 0)) + int(n))
    if cur <= 0:
        items.pop(name, None); return 0
    items[name] = cur
    return cur

def remove_item(data, name, n):
    """背包 -物：clamp≥0、归零删键。返回剩余数量（0=已删/原本无）。"""
    name = (name or "").strip()
    items = data.setdefault("inventory", {}).setdefault("items", {})
    if not name or name not in items:
        return 0
    if int(n) <= 0:                                # R2 二层防御：非正数不反向加（治 remove_item(名,-2)=count+2）→ 返回现量不改
        return _item_count(items.get(name, 0))
    cur = _item_count(items.get(name, 0)) - int(n)
    if cur <= 0:
        items.pop(name, None); return 0
    items[name] = cur
    return cur

def record_death_save(u, success, crit=False, fumble=False):
    """记一次死亡豁免结果。返回状态串。crit(自然20)=直接救醒1血；fumble(自然1)=记2失败。"""
    d = u.setdefault("death", {"s": 0, "f": 0})
    if crit:                                       # 自然20 → 回1血站起
        u["down"] = False; u.pop("death", None); u["hp"] = 1
        return "自然20！回1血醒来"
    if success:
        d["s"] = min(3, d.get("s", 0) + 1)
        if d["s"] >= 3:
            u["down"] = False; d["stable"] = True
            return "第3次成功 → 稳定(昏迷但不再掷)"
        return f"成功 {d['s']}/3"
    fails = 2 if fumble else 1
    d["f"] = min(3, d.get("f", 0) + fails)
    if d["f"] >= 3:
        u["dead"] = True; u["down"] = False
        return "第3次失败 → 死亡"
    return ("自然1！" if fumble else "") + f"失败 {d['f']}/3"


# ── 状态(condition) + 专注 ──
def set_condition(u, cond, note="", src="", by="", by_entity_id=None,
                  conc=False, once=False, save=None, dmg_save=False):
    conds = u.setdefault("conditions", {})
    conds[cond] = {"note": note, "src": src, "by": by, "by_entity_id": by_entity_id,
                   "conc": bool(conc), "once": bool(once), "save": save,
                   "dmg_save": bool(dmg_save)}

def clear_condition(u, cond):
    (u.get("conditions") or {}).pop(cond, None)

def break_concentration(data, caster_key, bump_revision=True, caster_entity_id=None):
    """放掉某人的专注：清其专注标记 + 清掉全场由其专注挂着的状态。"""
    assert_graph_write_ready(data)
    if caster_entity_id is not None:
        caster_ns, ck, caster = unit_by_entity_id(data, caster_entity_id)
    else:
        caster_ns, ck = find_unit(data, caster_key)
        caster = data[caster_ns][ck] if ck else None
    if not ck:
        return []
    caster_id = caster.get("entity_id")
    cleared = []
    for ns in ("party", "foes"):
        for k, u in data.get(ns, {}).items():
            for cond, meta in list((u.get("conditions") or {}).items()):
                if (isinstance(meta, dict) and meta.get("conc")
                        and ((meta.get("by_entity_id") and meta.get("by_entity_id") == caster_id)
                             or (not meta.get("by_entity_id") and meta.get("by") == ck))):
                    u["conditions"].pop(cond, None); cleared.append(f"{k}:{cond}")
    cc = caster.get("concentration")
    region_ids = cc.get("region_ids") if isinstance(cc, dict) else None
    if region_ids is not None:
        if not isinstance(region_ids, list):
            raise ValueError("concentration.region_ids 非法")
        delete_regions(data, region_ids, owner_entity_id=caster_id,
                       bump_revision=bump_revision)
    caster.pop("concentration", None)
    return cleared

def drop_all_concentration(data):
    """战斗结束/清场：放掉所有人(party+foes)的专注（含其挂在别人身上的状态）。Ada 定：战斗一结束全清。返回被清的施法者名。"""
    assert_graph_write_ready(data)
    dropped = []
    for ns in ("party", "foes"):
        for k in list(data.get(ns, {})):
            if (data[ns][k] or {}).get("concentration"):
                break_concentration(data, k); dropped.append(k)
    return dropped

def set_concentration(data, caster_key, spell, en="", bump_revision=True):
    """开始专注一个新法术：先破旧专注(清旧状态)，再立新。"""
    assert_graph_write_ready(data)
    break_concentration(data, caster_key, bump_revision=bump_revision)
    caster_ns, ck = find_unit(data, caster_key)
    if ck:
        data[caster_ns][ck]["concentration"] = {"spell": spell, "en": en}


# ── 地图 ──
def load_map(data):
    mp = get_path(data, "campaign.map") or ""
    path = mp if os.path.isabs(mp) else os.path.join(HERE, mp)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)

def load_statblocks(data):
    mp = get_path(data, "campaign.map") or ""
    base = mp if os.path.isabs(mp) else os.path.join(HERE, mp)
    path = os.path.join(os.path.dirname(base), "statblocks.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}

def move(data, loc_id):
    assert_graph_write_ready(data)
    mp = load_map(data)
    if mp and loc_id not in mp.get("locations", {}):
        raise KeyError(f"地图里没有地点: {loc_id}（有: {', '.join(mp.get('locations', {}))}）")
    set_path(data, "campaign.location", loc_id)
    vis = data["campaign"].setdefault("visited", [])
    if loc_id not in vis:
        vis.append(loc_id)
    if not (data.get("combat") or {}).get("active"):
        clear_spatial(data)  # 非战斗换场不得携带上一场 scene / pos mirror


def prune_dead_foes(data):
    """清掉已死的敌人（战后/开新战前·治"战斗台死怪不清"）。删 foes 里的死者；
    战斗未进行时连带从 combat.order 摘掉它们（防残留先攻序）。返回被清的名字列表。
    注：战斗进行中只删 foes 字典里的死者、不动 order（推进按位索引 order·别破）。"""
    assert_graph_write_ready(data)
    foes = data.get("foes", {}) or {}
    dead = [k for k, u in foes.items() if is_dead(u)]
    removed_units = [foes[k] for k in dead]
    remove_unit_positions(data, removed_units, bump_revision=bool(dead))
    for k in dead:
        foes.pop(k, None)
    cb = data.get("combat", {}) or {}
    if dead and cb.get("active"):
        # remove_unit_positions ran before the dictionary deletion; rebuild the empty
        # current token after a current foe is truly gone from the encounter.
        current_name, current_side, current_key, current_unit = current_combat_actor(data)
        phase = (data.get("spatial") or {}).get("turn_phase") or {}
        if current_unit is None and phase.get("turn_token") is not None:
            clear_turn_runtime(data)
            initialize_turn_runtime(data, start_resolved=False)
    if dead and not cb.get("active") and isinstance(cb.get("order"), list):
        cb["order"] = [o for o in cb["order"] if o.get("name") not in dead]
    return dead


# ── 场景名册（T-013·supersede T-015-A）：模组按场景声明在场实体 → 潜在敌情 + 社交 cast 派生 ──
#   每实体一条 {name,disposition,count?,mode?,label?,flag?,persona?,secret?,role?}。
#   disposition 分流（理则 1 bit：是不是 foe）：
#     敌对 + 翻脸的可转化 → potential_foes（进战斗/begin）；友善/中立/未翻可转化 → social_cast（只进 GM 注入）。
#   运行时改动存 campaign.dispositions["<地点>#<序>"]（per-loc 黏着·沿 engaged）：[敌对]→敌对、[友好]→友好。
SOCIAL_DISPOSITIONS = {"友善", "中立", "可转化"}    # authored disposition ∈ 此 → 入社交名册（敌对纯怪不入）
ENCOUNTER_MODES = {"可避", "强制"}                  # _normalize_entity 合法 mode 集（T-039·single source·validate_pack import）
ALL_DISPOSITIONS = SOCIAL_DISPOSITIONS | {"敌对"}   # 全量合法 disposition：社交三态 + 敌对（T-039·validate_pack import）

def load_encounters(data):
    """读 pack 的 encounters.json（与 map.json 同目录）。键=地点 id；过滤 _ 前缀注释键。无文件→{}。"""
    mp = get_path(data, "campaign.map") or ""
    base = mp if os.path.isabs(mp) else os.path.join(HERE, mp)
    path = os.path.join(os.path.dirname(base), "encounters.json")
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {k: v for k, v in json.load(f).items() if not k.startswith("_")}

def _normalize_entity(g):
    """规整一个场景名册实体：name/count/disposition/mode/label/flag/persona/secret/role + 派生 foes/mode_defaulted。
    新版扁平 schema（每实体一条·name 在顶层）+ 兼容旧 T-015-A 组 schema（foes:[{name,count}]·无 disposition→默认敌对）。
    foes = 合成 [{name,count}]（给 begin/_add_foes/面板概要复用·社交实体也带、只是从不被 spawn 消费）。
    mode 仅敌对/可转化有意义：缺失或非法→默认 可避(fail-safe)+标 mode_defaulted；友善/中立 mode 留空、不标默认。"""
    legacy = g.get("foes") or g.get("怪")                        # 旧组 schema / 设计稿 怪 键
    if legacy:
        foes = [{"name": f.get("name"), "count": int(f.get("count", 1) or 1)} for f in legacy if f.get("name")]
        name = foes[0]["name"] if foes else g.get("name")
        count = foes[0]["count"] if foes else int(g.get("count", 1) or 1)
    else:
        name = g.get("name")
        count = int(g.get("count", 1) or 1)
        foes = [{"name": name, "count": count}] if name else []
    disposition = g.get("disposition") or "敌对"                 # 缺省→敌对（fail-safe·向后兼容旧组=纯怪）
    foe_capable = disposition in ("敌对", "可转化")
    mode = g.get("mode")
    defaulted = foe_capable and mode not in ("可避", "强制")
    return {
        "name": name,
        "count": count,
        "disposition": disposition,
        "foes": foes,
        "mode": ("可避" if defaulted else mode) if foe_capable else "",
        "label": g.get("label", ""),
        "flag": g.get("flag") or "",
        "persona": g.get("persona") or "",
        "secret": g.get("secret") or "",                        # GM-only：social_cast 不外吐（防提前泄）
        "role": g.get("role") or "",
        "spatial_scene": g.get("spatial_scene"),
        "spawn_node": g.get("spawn_node"),
        "party_spawn_node": g.get("party_spawn_node"),
        "mode_defaulted": defaulted,
    }

def location_encounters(data, loc=None):
    """某地点（默认当前）的场景名册（已规整·含敌对+社交）。子地点/多实体 = 同地点 id 下多条，序即 index。"""
    if loc is None:
        loc = get_path(data, "campaign.location") or ""
    return [_normalize_entity(g) for g in (load_encounters(data).get(loc) or [])]

def effective_disposition(data, loc, idx, authored):
    """实体当前生效关系 = 运行时改动(campaign.dispositions["<loc>#<idx>"]) 覆盖 authored；无改动→authored。"""
    ov = ((data.get("campaign") or {}).get("dispositions") or {}).get(f"{loc}#{idx}")
    return ov or authored

def set_disposition(data, loc, idx, disp):
    """落一条关系改动（per-loc 黏着·重访记得）。[敌对]→"敌对" / [友好]→"友好"。返回键。"""
    assert_graph_write_ready(data)
    d = data.setdefault("campaign", {}).setdefault("dispositions", {})
    key = f"{loc}#{idx}"
    d[key] = disp
    return key

def potential_foes(data, loc=None):
    """当前地点未交战的「潜在敌情」= 生效关系==敌对（authored 敌对 + 翻脸的可转化）。战斗中→空（怪已 spawn 进 foes）。
    排除已 begin 过的组（campaign.engaged 里 <地点>#<序>）——防强制 auto 重触发 / 重复显示。
    友善/中立/未翻可转化 不在此（走 social_cast）。按当前地点派生：离开天然不显、重访套已存改动。"""
    if (data.get("combat") or {}).get("active"):
        return []
    if loc is None:
        loc = get_path(data, "campaign.location") or ""
    eng = set((data.get("campaign") or {}).get("engaged") or [])
    out = []
    for i, g in enumerate(location_encounters(data, loc)):
        if f"{loc}#{i}" in eng:
            continue
        if effective_disposition(data, loc, i, g.get("disposition")) != "敌对":
            continue
        out.append({**g, "index": i})
    return out

def social_cast(data, loc=None):
    """当前地点社交/可转 名册（派生·沿潜在敌情纪律）= authored disposition ∈ 友善/中立/可转化 的实体。
    每条带【生效】disposition（套运行时改动）+ authored + index（给关系钮 begin/convert）。
    ★绝不含 secret（GM-only·防 GM 提前泄）。转场零残留靠"按当前地点派生"，重访套已存改动。"""
    if loc is None:
        loc = get_path(data, "campaign.location") or ""
    out = []
    for i, e in enumerate(location_encounters(data, loc)):
        authored = e.get("disposition")
        if authored not in SOCIAL_DISPOSITIONS:
            continue
        out.append({"name": e.get("name"), "disposition": effective_disposition(data, loc, i, authored),
                    "authored": authored, "persona": e.get("persona", ""),
                    "role": e.get("role", ""), "index": i})
    return out

def mark_engaged(data, loc, idx):
    """记一个遭遇组已开战（begin 调）。返回键。"""
    assert_graph_write_ready(data)
    eng = data.setdefault("campaign", {}).setdefault("engaged", [])
    key = f"{loc}#{idx}"
    if key not in eng:
        eng.append(key)
    return key

def convert_entity(data, loc, idx, to_disp="友好"):
    """关系钮[友好]：把场景名册某实体转非敌对（移出 foe 池 / 标盟友）·per-loc 黏着。
    战斗中已 spawn 的同名怪一并退场；退场后无活怪则收战斗（沿 combat end 形态）。
    返回 {disposition, removed, combat_ended}。预战社交转友善→removed 空、只落 disposition。"""
    assert_graph_write_ready(data)
    working = copy.deepcopy(data)
    groups = location_encounters(working, loc)
    name = groups[idx].get("name") if 0 <= idx < len(groups) else None
    set_disposition(working, loc, idx, to_disp)
    removed = []
    removed_ids = set()
    keys = []
    if name:
        keys = [k for k in (working.get("foes") or {}) if k == name or k.startswith(name)]
        removed_ids = {
            working["foes"][k].get("entity_id")
            for k in keys
            if working["foes"][k].get("entity_id") is not None
        }
        remove_unit_positions(working, [working["foes"][k] for k in keys], bump_revision=bool(keys))
        for k in keys:
            working["foes"].pop(k, None)
            removed.append(k)
    combat_ended = False
    cb = working.get("combat") or {}
    if cb.get("active"):
        old_order = list(cb.get("order") or [])
        old_turn = int(cb.get("turn", 0) or 0)
        removed_before = 0
        current_removed = False
        next_order = []
        for order_idx, entry in enumerate(old_order):
            entry_id = entry.get("entity_id") if isinstance(entry, dict) else None
            entry_removed = entry_id in removed_ids
            if not entry_removed and entry_id is None and isinstance(entry, dict):
                entry_removed = entry.get("side") == "foes" and entry.get("name") in keys
            if entry_removed:
                removed_before += int(order_idx < old_turn)
                current_removed = current_removed or order_idx == old_turn
            else:
                next_order.append(entry)
        cb["order"] = next_order
        if not any(not is_dead(u) for u in (working.get("foes") or {}).values()):
            working["combat"] = {"active": False, "round": 0, "turn": 0, "order": []}
            drop_all_concentration(working)                 # 谈和收战也清专注（同 advance ended）
            clear_spatial(working)
            combat_ended = True
        else:
            next_turn = max(0, old_turn - removed_before)
            if current_removed and next_turn >= len(next_order):
                next_turn = 0
                cb["round"] = max(1, int(cb.get("round", 1) or 1)) + 1
            cb["turn"] = next_turn
            if current_removed:
                cb["turn_seq"] = max(0, int(cb.get("turn_seq", 0) or 0)) + 1
                cb["awaiting"] = None
                clear_turn_runtime(working)
                initialize_turn_runtime(working, start_resolved=False)
            sync_ai_runtime(working, preserve_existing=True)
    assert_spatial_mutable(working)
    assert_ai_mutable(working)
    data.clear()
    data.update(working)
    return {"disposition": to_disp, "removed": removed, "combat_ended": combat_ended}


# ── 模组(pack)挂载：动态发现 + 原子切本（T-039·取代桥硬编码 WORLDS/WORLD_START_ACT） ──
#   一个 pack = packs/<id>/{manifest.json,map.json,encounters.json,statblocks.json,worldbook.json}。
#   manifest.json 是运行时真相源（brainstorms/2026-07-02-模组接入规范与引擎挂载入口.md §1b）；
#   pack 锚点仍是 campaign.map 单字段（load_map/load_statblocks/load_encounters 早就按它的兄弟路径推·
#   本节只是给"改这个字段"一个原子入口，不改那三个 loader）。
def current_pack_dir(data):
    mp = get_path(data, "campaign.map") or ""
    if not mp:
        return None
    path = mp if os.path.isabs(mp) else os.path.join(HERE, mp)
    return os.path.dirname(os.path.abspath(path))


def load_current_spatial_pack(data):
    """Strictly load the mounted pack's optional spatial author file."""
    pack_dir = current_pack_dir(data)
    if not pack_dir:
        return None
    manifest_path = os.path.join(pack_dir, "manifest.json")
    if not os.path.exists(manifest_path):
        return None
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        locations = (load_map(data) or {}).get("locations") or {}
        return spatial_graph.load_pack_spatial(pack_dir, manifest, locations=locations.keys())
    except spatial_graph.SpatialGraphError:
        raise
    except Exception as exc:
        raise spatial_graph.SpatialGraphError("SPATIAL_PACK_INVALID", str(exc))


def resolve_spatial_scene(data, *, explicit_scene_id=None, encounter=None, location=None):
    """Resolve explicit > encounter > location default > lane and compile a pin."""
    loaded = load_current_spatial_pack(data)
    selector = explicit_scene_id
    if selector is None and isinstance(encounter, dict):
        selector = encounter.get("spatial_scene")
    location = location if location is not None else get_path(data, "campaign.location") or ""
    if selector is None and loaded is not None:
        selector = loaded["normalized"]["location_defaults"].get(location)
    if selector == "$lane":
        return {"model": "lane"}
    if selector is None:
        return {"model": "lane"}
    if loaded is None:
        raise spatial_graph.SpatialGraphError("SPATIAL_SCENE_NOT_FOUND", f"pack 没有 spatial descriptor: {selector}")
    scene = loaded["normalized"]["scenes"].get(selector)
    if scene is None:
        raise spatial_graph.SpatialGraphError("SPATIAL_SCENE_NOT_FOUND", f"scene 不存在: {selector}")
    module_id = infer_module_id(data) or os.path.basename(current_pack_dir(data))
    snapshot = spatial_graph.compile_scene(
        scene, module_id=module_id, source_file=loaded["descriptor"]["file"],
        file_sha256=loaded["file_sha256"], scene_def_id=selector)
    spawn_node = encounter.get("spawn_node") if isinstance(encounter, dict) else None
    party_spawn_node = encounter.get("party_spawn_node") if isinstance(encounter, dict) else None
    if spawn_node is not None and not spatial_graph.authored_node(snapshot, spawn_node):
        raise spatial_graph.SpatialGraphError("SPATIAL_LOCATOR_INVALID", f"spawn_node 非法: {spawn_node}")
    if party_spawn_node is not None and not spatial_graph.authored_node(snapshot, party_spawn_node):
        raise spatial_graph.SpatialGraphError(
            "SPATIAL_LOCATOR_INVALID", f"party_spawn_node 非法: {party_spawn_node}")
    return {"model": "graph", "scene_def_id": selector, "snapshot": snapshot,
            "party_start": party_spawn_node or snapshot["mechanics"]["starts"]["party"],
            "foe_start": spawn_node or snapshot["mechanics"]["starts"]["foes"]}


# ── T-054F scene-view read helpers (pure read; never migrate/save/bump anything) ──
def _current_view_context(data):
    """Resolve the controlled pack + verified scene-view entry for the CURRENT graph scene.

    Returns ``(reason, None)`` for any closed-vocabulary unavailable reason, or
    ``(None, context)`` when a player-safe view exists.  The controlled pack_dir comes from
    ``list_modules()`` keyed by the inferred module id — never from the mutable
    ``campaign.map`` absolute path.  The current pack source is recompiled and exact-compared
    to the pinned snapshot; any drift returns ``source_mismatch`` and no view/art.
    """
    spatial = data.get("spatial") or {}
    if _spatial_schema_value(spatial) != SPATIAL_SCHEMA or not spatial.get("active"):
        return ("inactive", None)
    if spatial.get("model") == "lane":
        return ("lane", None)
    if spatial.get("model") != "graph" or not isinstance(spatial.get("scene_snapshot"), dict):
        return ("inactive", None)
    snapshot = spatial["scene_snapshot"]
    scene_def_id = spatial.get("scene_def_id")
    mid = infer_module_id(data)
    pack_dir = next((m["pack_dir"] for m in list_modules()
                     if m.get("id") == mid and m.get("valid")), None) if mid else None
    if not pack_dir or snapshot.get("module_id") != mid:
        return ("source_mismatch", None)
    manifest_path = os.path.join(pack_dir, "manifest.json")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            manifest = json.load(f)
        descriptor = spatial_view.validate_scene_view_descriptor(manifest)
    except spatial_graph.SpatialGraphError:
        return ("not_declared", None)   # scene_view declared-but-broken at runtime → hide safely
    except Exception:
        return ("source_mismatch", None)
    if descriptor is None:
        return ("not_declared", None)
    try:
        loaded = load_current_spatial_pack(data)
        if loaded is None:
            return ("source_mismatch", None)
        scene = loaded["normalized"]["scenes"].get(scene_def_id)
        if scene is None:
            return ("source_mismatch", None)
        recompiled = spatial_graph.compile_scene(
            scene, module_id=mid, source_file=loaded["descriptor"]["file"],
            file_sha256=loaded["file_sha256"], scene_def_id=scene_def_id)
    except spatial_graph.SpatialGraphError:
        return ("source_mismatch", None)
    if (recompiled["compiled_sha256"] != snapshot.get("compiled_sha256")
            or recompiled["mechanics"] != snapshot.get("mechanics")):
        return ("source_mismatch", None)
    try:
        view_path = spatial_graph.resolve_pack_file(pack_dir, descriptor["file"])
        raw = view_path.read_bytes()
        controlled_map = spatial_graph.strict_load_json_bytes(
            spatial_graph.resolve_pack_file(pack_dir, "map.json").read_bytes())
        controlled_locations = ((controlled_map.get("locations") or {}).keys()
                                if isinstance(controlled_map, dict) else ())
        scene_view = spatial_view.normalize_scene_view_document(
            raw, scene_ids=set(loaded["normalized"]["scenes"].keys()),
            location_ids=set(controlled_locations))
    except spatial_graph.SpatialGraphError:
        return ("not_declared", None)
    except OSError:
        return ("not_declared", None)
    entry = scene_view["scenes"].get(scene_def_id)
    if entry is None:
        return ("scene_not_declared", None)
    return (None, {"pack_dir": pack_dir, "scene_entry": entry,
                   "coords": scene["visual"]["node_positions"], "snapshot": snapshot,
                   "scene_def_id": scene_def_id, "title": entry.get("title")})


def _view_tokens(data):
    spatial = data.get("spatial") or {}
    positions = spatial.get("positions") or {}
    current = current_combat_actor(data)[3]
    current_id = current.get("entity_id") if current else None
    awaiting = (data.get("combat") or {}).get("awaiting")
    out = []
    for eid in positions:
        side, name, unit = unit_by_entity_id(data, eid)
        if unit is None:
            continue
        status = "dead" if is_dead(unit) else ("down" if is_down(unit) else "active")
        rec = positions[eid]
        node_id = rec.get("node_id") if isinstance(rec, dict) else None
        is_current = (eid == current_id and current_id is not None)
        is_auto = (side == "foes") or bool(unit.get("auto", name == "Leon"))
        controllable = bool(is_current and awaiting and name == awaiting and side == "party"
                            and not is_auto and status == "active" and can_act(unit))
        out.append({"entity_id": eid, "name": name,
                    "side": "party" if side == "party" else "foe", "status": status,
                    "is_current": is_current, "controllable": controllable, "node_id": node_id})
    out.sort(key=lambda t: t["entity_id"])
    return out


def _view_regions(data):
    spatial = data.get("spatial") or {}
    regions = spatial.get("regions") or {}
    out = []
    for rid in sorted(regions):
        region = regions[rid]
        if not isinstance(region, dict):
            continue
        geometry = region.get("geometry") or {}
        node_ids = geometry.get("node_ids") if geometry.get("model") == "graph" else []
        name = ((region.get("source") or {}).get("name")) or rid
        out.append({"region_id": rid, "name": name, "node_ids": list(node_ids or [])})
    return out


def current_scene_view(data):
    """Public scene-view DTO for the current graph combat (or an unavailable reason)."""
    if spatial_runtime_error(data):
        return spatial_view.unavailable("inactive")   # corrupt runtime → hide map, never project
    reason, ctx = _current_view_context(data)
    if reason:
        return spatial_view.unavailable(reason)
    warnings, background_info = [], None
    entry = ctx["scene_entry"]
    if entry.get("background"):
        try:
            background_info = spatial_view.resolve_background(ctx["pack_dir"], entry["background"]["file"])
        except spatial_graph.SpatialGraphError:
            warnings.append("background_unavailable")   # deleted/broken mid-combat → schematic + warn
            background_info = None
    spatial = data["spatial"]
    return spatial_view.build_view_dto(
        scene_entry=entry, snapshot=ctx["snapshot"], coords=ctx["coords"],
        tokens=_view_tokens(data), regions=_view_regions(data),
        scene_instance_id=spatial.get("scene_instance_id"), revision=spatial.get("revision"),
        scene_def_id=ctx["scene_def_id"], title=ctx.get("title") or ctx["scene_def_id"],
        background_info=background_info,
        warnings=warnings)   # warnings inside build → the 512KiB gate sees the final DTO


def current_background_asset(data, scene_instance_id):
    """Validated background {mime,width,height,bytes} for the current scene, or ``None``.

    Only a scene instance ID is accepted; it must equal the live scene instance.  The
    background is re-derived from the verified scene-view declaration and re-containment /
    header checked every call.  Never accepts a path/pack/scene id or URL.  The returned
    ``bytes`` ARE the validated buffer (single-handle read; no path is returned), so the
    bridge can never re-open the file and race a swap (TOCTOU-safe).
    """
    spatial = data.get("spatial") or {}
    if not isinstance(scene_instance_id, str) or spatial.get("scene_instance_id") != scene_instance_id:
        return None
    if spatial_runtime_error(data):
        return None
    reason, ctx = _current_view_context(data)
    if reason:
        return None
    entry = ctx["scene_entry"]
    if not entry.get("background"):
        return None
    try:
        return spatial_view.resolve_background(ctx["pack_dir"], entry["background"]["file"],
                                               with_bytes=True)
    except spatial_graph.SpatialGraphError:
        return None


# ── T-054H1 persistent read-only map atlas ─────────────────────────────────
def _map_browse_context(data):
    """Resolve the controlled mounted pack and its player-safe browse declarations.

    The world map is allowed to survive a missing/broken optional spatial or scene-view
    document.  Local scene browsing fails closed in that case, but never hides the already
    public ``map.json`` overview.  No value here is written back to ``data``.
    """
    mid = infer_module_id(data)
    mod = next((m for m in list_modules()
                if m.get("id") == mid and m.get("valid")), None) if mid else None
    if mod is None:
        return ("not_mounted", None)
    pack_dir = mod["pack_dir"]
    try:
        map_path = spatial_graph.resolve_pack_file(pack_dir, "map.json")
        map_doc = spatial_graph.strict_load_json_bytes(map_path.read_bytes())
        locations = map_doc.get("locations") if isinstance(map_doc, dict) else None
        if not isinstance(locations, dict) or not locations:
            return ("map_unavailable", None)
        # Reuse the public world projector as the strict cap/id/name/exit validator.
        world_probe = spatial_view.build_world_view_dto(
            map_doc=map_doc, current_location=(data.get("campaign") or {}).get("location"),
            title=(mod.get("name_zh") or mod.get("name") or mid) + " · 世界地图",
            view_key=f"world:{mid}")
        if not world_probe.get("available"):
            return ("map_unavailable", None)
        manifest_path = spatial_graph.resolve_pack_file(pack_dir, "manifest.json")
        manifest = spatial_graph.strict_load_json_bytes(manifest_path.read_bytes())
    except (spatial_graph.SpatialGraphError, OSError, TypeError):
        return ("map_unavailable", None)

    loaded = None
    scene_view = {"schema": 1, "scenes": {}}
    local_warning = None
    try:
        loaded = spatial_graph.load_pack_spatial(
            pack_dir, manifest, locations=locations.keys())
        descriptor = spatial_view.validate_scene_view_descriptor(manifest)
        if descriptor is not None and loaded is not None:
            view_path = spatial_graph.resolve_pack_file(pack_dir, descriptor["file"])
            scene_view = spatial_view.normalize_scene_view_document(
                view_path.read_bytes(),
                scene_ids=set(loaded["normalized"]["scenes"].keys()),
                location_ids=set(locations.keys()))
        elif descriptor is not None:
            local_warning = "local_maps_unavailable"
    except (spatial_graph.SpatialGraphError, OSError):
        loaded = None
        scene_view = {"schema": 1, "scenes": {}}
        local_warning = "local_maps_unavailable"
    return (None, {
        "module_id": mid, "module": mod, "pack_dir": pack_dir,
        "manifest": manifest, "map": map_doc, "locations": locations,
        "spatial": loaded, "scene_view": scene_view, "local_warning": local_warning,
    })


def _map_scene_id(view_id):
    prefix = "scene:"
    if not isinstance(view_id, str) or not view_id.startswith(prefix):
        return None
    scene_id = view_id[len(prefix):]
    if spatial_graph.SCENE_ID_RE.fullmatch(scene_id) is None:
        return None
    return scene_id


def _active_graph_scene_id(data):
    spatial = data.get("spatial") or {}
    if (_spatial_schema_value(spatial) == SPATIAL_SCHEMA and spatial.get("active")
            and spatial.get("model") == "graph"):
        scene_id = spatial.get("scene_def_id")
        if isinstance(scene_id, str) and spatial_graph.SCENE_ID_RE.fullmatch(scene_id):
            return scene_id
    return None


def _browse_scene_authorized(data, ctx, scene_id):
    entry = (ctx["scene_view"].get("scenes") or {}).get(scene_id)
    loaded = ctx.get("spatial")
    if entry is None or loaded is None or scene_id not in loaded["normalized"]["scenes"]:
        return False
    if scene_id == _active_graph_scene_id(data):
        # Current live graph was already visible through T-054F, even for old packs whose
        # scene-view predates H1's optional location association.
        return True
    location = entry.get("location")
    visited = {v for v in ((data.get("campaign") or {}).get("visited") or [])
               if isinstance(v, str)}
    return bool(location and location in visited)


def map_catalog(data):
    """Player-safe list of world overview + browsable visited local scenes (pure read)."""
    reason, ctx = _map_browse_context(data)
    if reason:
        return {"ok": True, "map_schema": 1, "available": False, "reason": reason}
    module_title = ctx["module"].get("name_zh") or ctx["module"].get("name") or ctx["module_id"]
    views = [{"id": "world", "kind": "world",
              "title": module_title + " · 世界地图", "location": None,
              "location_name": None, "live": False}]
    active_scene = _active_graph_scene_id(data)
    visited = {v for v in ((data.get("campaign") or {}).get("visited") or [])
               if isinstance(v, str)}
    for scene_id, entry in sorted(ctx["scene_view"]["scenes"].items()):
        location = entry.get("location")
        live = (scene_id == active_scene)
        if not live and (not location or location not in visited):
            continue
        loc_rec = ctx["locations"].get(location) if location else None
        views.append({
            "id": "scene:" + scene_id, "kind": "local",
            "title": entry.get("title") or scene_id,
            "location": location,
            "location_name": loc_rec.get("name") if isinstance(loc_rec, dict) else None,
            "live": live,
        })
    # Backward-compatible live graph entry: preserve T-054F even if an old scene-view has
    # no H1 location association.  It can never make another non-live scene browsable.
    if active_scene and not any(v["id"] == "scene:" + active_scene for v in views):
        live = current_scene_view(data)
        if live.get("available"):
            views.append({"id": "scene:" + active_scene, "kind": "local",
                          "title": live.get("title") or active_scene,
                          "location": (data.get("campaign") or {}).get("location"),
                          "location_name": None, "live": True})
    current_location = (data.get("campaign") or {}).get("location")
    default_view = next((v["id"] for v in views if v.get("live")), None)
    if default_view is None:
        default_view = next((v["id"] for v in views
                             if v["kind"] == "local" and v.get("location") == current_location),
                            "world")
    warnings = [ctx["local_warning"]] if ctx.get("local_warning") else []
    return {
        "ok": True, "map_schema": 1, "available": True,
        "module_id": ctx["module_id"], "title": module_title,
        "current_location": current_location, "default_view": default_view,
        "views": views, "warnings": warnings,
    }


def map_view(data, view_id):
    """Return a world/static-preview/live-scene DTO without mutating runtime state."""
    reason, ctx = _map_browse_context(data)
    if reason:
        return spatial_view.unavailable("not_declared")
    if view_id == "world":
        title = (ctx["module"].get("name_zh") or ctx["module"].get("name")
                 or ctx["module_id"]) + " · 世界地图"
        return spatial_view.build_world_view_dto(
            map_doc=ctx["map"],
            current_location=(data.get("campaign") or {}).get("location"),
            title=title, view_key=f"world:{ctx['module_id']}")
    scene_id = _map_scene_id(view_id)
    if scene_id is None or not _browse_scene_authorized(data, ctx, scene_id):
        return spatial_view.unavailable("scene_not_declared")
    if scene_id == _active_graph_scene_id(data):
        return current_scene_view(data)  # pinned live truth + tokens/regions/strict destinations

    try:
        loaded = ctx["spatial"]
        scene = loaded["normalized"]["scenes"][scene_id]
        snapshot = spatial_graph.compile_scene(
            scene, module_id=ctx["module_id"], source_file=loaded["descriptor"]["file"],
            file_sha256=loaded["file_sha256"], scene_def_id=scene_id)
        entry = ctx["scene_view"]["scenes"][scene_id]
        warnings, background_info = [], None
        if entry.get("background"):
            try:
                background_info = spatial_view.resolve_background(
                    ctx["pack_dir"], entry["background"]["file"])
            except spatial_graph.SpatialGraphError:
                warnings.append("background_unavailable")
        asset_url = "/dnd/map/asset/background?view_id=" + quote(view_id, safe="")
        return spatial_view.build_view_dto(
            scene_entry=entry, snapshot=snapshot,
            coords=scene["visual"]["node_positions"], tokens=[], regions=[],
            scene_instance_id=f"browse:{ctx['module_id']}:{scene_id}", revision=0,
            scene_def_id=scene_id, title=entry.get("title") or scene_id,
            background_info=background_info, warnings=warnings,
            background_url=asset_url, include_destinations=False)
    except (spatial_graph.SpatialGraphError, KeyError, TypeError):
        return spatial_view.unavailable("source_mismatch")


def map_background_asset(data, view_id):
    """Validated bytes for one authorized atlas scene; never accepts a filesystem path."""
    reason, ctx = _map_browse_context(data)
    scene_id = _map_scene_id(view_id)
    if reason or scene_id is None or not _browse_scene_authorized(data, ctx, scene_id):
        return None
    if scene_id == _active_graph_scene_id(data):
        current_reason, current_ctx = _current_view_context(data)
        if current_reason or current_ctx.get("scene_def_id") != scene_id:
            return None
        entry = current_ctx["scene_entry"]
        pack_dir = current_ctx["pack_dir"]
    else:
        entry = ctx["scene_view"]["scenes"][scene_id]
        pack_dir = ctx["pack_dir"]
    if not entry.get("background"):
        return None
    try:
        return spatial_view.resolve_background(
            pack_dir, entry["background"]["file"], with_bytes=True)
    except spatial_graph.SpatialGraphError:
        return None


def list_modules():
    """扫 packs/*/manifest.json → 每个可挂载 pack 一条记录（per-call 全扫·不缓存）。
    忽略：非目录项、_ 前缀目录（校验器/作者暂存用）、无 manifest.json 的半成品目录。
    JSON 损坏 / 缺关键字段 / id≠目录名 / schema_version 不认 / engine_min 高于本引擎 → valid:False + errors[]
   （不抛不崩——坏 pack 也要能被看见，作者才知道哪里错，不能悄悄从列表消失）。
    深层交叉校验（worldbook 侧 / pack 内一致性）不在这里——那是 validate_pack.py 的活，mount 时才跑
   （list_modules 保持轻量、不 import validate_pack，避免循环依赖，见 Known Risks）。"""
    packs_root = os.path.join(HERE, "packs")
    out = []
    if not os.path.isdir(packs_root):
        return out
    for name in sorted(os.listdir(packs_root)):
        if name.startswith("_"):
            continue
        pack_dir = os.path.join(packs_root, name)
        if not os.path.isdir(pack_dir):
            continue
        manifest_path = os.path.join(pack_dir, "manifest.json")
        if not os.path.exists(manifest_path):
            continue
        rec = {"id": name, "name": "", "name_zh": "", "worldview_value": "", "level_range": "",
               "start": {}, "pack_dir": pack_dir, "worldbook_file": "", "valid": False, "errors": []}
        try:
            with open(manifest_path, encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception as e:                                    # noqa: BLE001 — 坏 JSON 也要能被列出
            rec["errors"].append(f"manifest.json 解析失败: {e}")
            out.append(rec)
            continue
        if not isinstance(manifest, dict):
            rec["errors"].append("manifest.json 顶层不是对象")
            out.append(rec)
            continue

        errors = rec["errors"]
        if manifest.get("id") != name:
            errors.append(f"id({manifest.get('id')!r}) != 目录名({name!r})")
        if manifest.get("schema_version") != 4:
            errors.append(f"schema_version({manifest.get('schema_version')!r}) 不是本引擎认得的 4")
        emin = manifest.get("engine_min")
        cur_schema = DEFAULTS["meta"]["schema"]
        if not isinstance(emin, int):
            errors.append("engine_min 缺失/非整数")
        elif emin > cur_schema:
            errors.append(f"engine_min({emin}) > 本引擎 schema({cur_schema})，需升级引擎")
        for field in ("name", "name_zh", "worldview_value", "level_range"):
            v = manifest.get(field)
            if not (isinstance(v, str) and v.strip()):
                errors.append(f"缺必填字段: {field}")
        start = manifest.get("start")
        if not (isinstance(start, dict) and isinstance(start.get("location"), str) and start.get("location").strip()):
            errors.append("start.location 缺失")
            start = start if isinstance(start, dict) else {}
        wb = manifest.get("worldbook")
        wb_file = wb.get("file") if isinstance(wb, dict) else None
        if "spatial" in manifest:
            try:
                desc = spatial_graph.validate_descriptor(manifest)
                spatial_graph.resolve_pack_file(pack_dir, desc["file"])
            except spatial_graph.SpatialGraphError as exc:
                errors.append(str(exc))

        rec.update({
            "name": manifest.get("name", "") or "",
            "name_zh": manifest.get("name_zh", "") or "",
            "worldview_value": manifest.get("worldview_value", "") or "",
            "level_range": manifest.get("level_range", "") or "",
            "start": start,
            "worldbook_file": wb_file or "",
            "valid": not errors,
        })
        out.append(rec)
    return out


def infer_module_id(data):
    """推断当前挂载的模组 id（纯读不写）。campaign.module_id 直取；缺 → 按 campaign.map 路径
   （统一斜杠后取父目录名）反查 list_modules() 的 id；再缺/不匹配 → None。
    ★live 保护命门（Handoff R Known Risks #1）：老存档从没调过 mount_module，module_id 天生空——
    必须靠 map 兜底，只查 module_id 会在她的 live 残局上误判"从没挂过"，放行首次 mount 并清光 engaged/visited 进度。"""
    camp = data.get("campaign") or {}
    mid = camp.get("module_id")
    if mid:
        return mid
    mp = camp.get("map") or ""
    if not mp:
        return None
    parts = [p for p in mp.replace("\\", "/").split("/") if p]
    if len(parts) < 2:
        return None
    candidate = parts[-2]
    ids = {m["id"] for m in list_modules()}
    return candidate if candidate in ids else None


def mount_module(data, module_id, keep_character=True, force=False):
    """原子挂载一个 pack（纯状态变更——校验 + 守卫是调用方的职责，本函数故意不含分支判断：
    桥的 POST /dnd/module/mount 编排②validate③combat-active④same-id 三道闸都在调它之前跑完；
    hub CLI 的 mount 子命令自己 lazy-import validate_pack 校验、过才调它）。
    找不到 module_id → KeyError（同 find_unit 等既有 hub 函数的报错风格）。
    落 campaign：module_id / name(=name_zh 优先) / world(=worldview_value) / map(=pack_dir 下 map.json) /
    act·objective(=manifest.start·沙盒本可空) / location（经既有 move()·记 visited)；
    清 foes/combat/engaged/dispositions/visited（清空后 move 重记起始点，非"从不记"）。
    keep_character=False → party/inventory 回 DEFAULTS 深拷贝（新号从头打）；True → 三者原样不动（老角色打新本）。
    force 本函数不消费——纯记入返回摘要供上层（挂载卡/日志）展示；实际"战斗中/同 id 已挂"守卫在调用方。"""
    assert_graph_write_ready(data)
    mod = next((m for m in list_modules() if m["id"] == module_id), None)
    if not mod:
        raise KeyError(f"未知模组: {module_id}")
    start = mod.get("start") or {}
    loc = (start.get("location") or "").strip()

    camp = data.setdefault("campaign", {})
    camp["module_id"] = module_id
    camp["name"] = mod.get("name_zh") or mod.get("name") or module_id
    camp["world"] = mod.get("worldview_value") or camp.get("world", "")
    camp["map"] = os.path.join(mod["pack_dir"], "map.json")
    camp["act"] = start.get("act") or ""
    camp["objective"] = start.get("objective") or ""
    camp["engaged"] = []
    camp["dispositions"] = {}
    camp["visited"] = []
    camp["location"] = ""
    clear_spatial(data)
    data["foes"] = {}
    data["combat"] = {"active": False, "round": 0, "turn": 0, "order": []}
    if loc:
        move(data, loc)                                          # 清后重记起始点（记 visited）

    if not keep_character:
        data["party"] = json.loads(json.dumps(DEFAULTS["party"]))
        data["inventory"] = json.loads(json.dumps(DEFAULTS["inventory"]))

    return {"module_id": module_id, "name": camp["name"], "world": camp["world"],
            "location": camp.get("location", ""), "act": camp["act"], "objective": camp["objective"],
            "keep_character": bool(keep_character), "force": bool(force)}


# ── 渲染(干净) ──
def _slot_dots(slots, smax):
    out = []
    for lv in sorted(slots, key=int):
        have, mx = int(slots[lv]), int((smax or {}).get(lv, slots[lv]))
        out.append(f"{lv}:" + "●" * have + "○" * max(0, mx - have))
    return " ".join(out)

def _cond_str(conds):
    parts = []
    for c, v in conds.items():
        tag = c
        if isinstance(v, dict):
            extra = []
            if v.get("save"):
                extra.append("每回合末豁免")
            if v.get("note"):
                extra.append(v["note"])
            if extra:
                tag += "（" + "·".join(extra) + "）"
        elif v:
            tag += f"（{v}）"
        parts.append(tag)
    return "  ".join(parts)

def _unit_status_tail(u):
    bits = []
    if int(u.get("temp_hp", 0)) > 0:
        bits.append(f"+{u['temp_hp']}临时")
    if u.get("dead"):
        bits.append("☠ 死亡")
    elif u.get("down"):
        d = u.get("death", {})
        bits.append(f"💀倒地 死豁✓{d.get('s',0)}/✗{d.get('f',0)}")
    if u.get("concentration"):
        bits.append(f"⟳专注:{u['concentration'].get('spell','')}")
    return bits

def render(data):
    L = []
    camp = data.get("campaign", {})
    L.append(f"═══ {camp.get('name', 'D&D')} ═══")
    mp = load_map(data)
    loc = camp.get("location") or ""
    if mp and loc in mp.get("locations", {}):
        node = mp["locations"][loc]
        vis = set(camp.get("visited", []))
        exits = []
        for e in node.get("exits", []):
            ename = mp["locations"].get(e, {}).get("name", e)
            exits.append(ename + ("" if e in vis else " ★新"))
        L.append(f"📍 {node.get('name', loc)}")
        if exits:
            L.append("   → " + "  ·  ".join(exits))
    elif loc:
        L.append(f"📍 {loc}")
    # 队伍
    L.append("─ 队伍 ─")
    for name, u in data.get("party", {}).items():
        line = f"{name}（{u.get('role','')}）  HP {u.get('hp',0)}/{u.get('max',0)}  AC {u.get('ac','-')}"
        tail = _unit_status_tail(u)
        if tail:
            line += "  " + "  ".join(tail)
        atk = u.get("attack", {})
        if atk.get("mode") == "jiaobei":
            line += "  命中=茭杯"
            if atk.get("sneak"):
                line += f" 偷袭{atk['sneak']}"
        if u.get("slots"):
            line += "  法位 " + _slot_dots(u["slots"], u.get("slots_max"))
        if u.get("bardic"):
            b = u["bardic"]; line += f"  激励{b['die']}×{b['left']}"
        L.append(line)
        conds = u.get("conditions") or {}
        if conds:
            L.append("   ⚠ " + _cond_str(conds))
    # 背包
    inv = data.get("inventory", {})
    items = inv.get("items") or {}
    itm = "  ".join(f"{k}×{v.get('数量', v) if isinstance(v, dict) else v}" for k, v in items.items())
    L.append(f"─ 背包 ─  金 {inv.get('gold', 0)}" + (f"  ｜ {itm}" if itm else ""))
    # 战斗
    cb = data.get("combat", {})
    if cb.get("active"):
        L.append(f"─ ⚔ 战斗 · 第 {cb.get('round', 0)} 回合 ─")
        order = cb.get("order") or []
        if order:
            turn = cb.get("turn", 0)
            segs = []
            for i, o in enumerate(order):
                nm = o["name"]
                ns2, k2 = (None, None)
                try:
                    ns2, k2 = find_unit(data, nm)
                except KeyError:
                    pass
                dead = bool(k2 and is_dead(data[ns2][k2]))
                tag = ("▶ " if i == turn else "") + f"{nm}({o['total']})" + ("☠" if dead else "")
                segs.append(tag)
            L.append("  先攻: " + "  →  ".join(segs))
        for fn, fu in data.get("foes", {}).items():
            if is_dead(fu):
                L.append(f"  {fn}  ☠ 已倒")
                continue
            note = f" [{fu['note']}]" if fu.get("note") else ""
            line = f"  {fn}  HP {fu.get('hp',0)}/{fu.get('max',0)}  AC {fu.get('ac','-')}{note}"
            tail = _unit_status_tail(fu)
            if tail:
                line += "  " + "  ".join(tail)
            L.append(line)
            fconds = fu.get("conditions") or {}
            if fconds:
                L.append("     ⚠ " + _cond_str(fconds))
    return "\n".join(L)


# ── combat next：跳过 死亡/无法行动 ──
def combat_next(data):
    cb = data["combat"]; order = cb.get("order") or []
    if not order:
        return {"error": "无先攻序，先 dnd5e.py initiative"}
    n = len(order)
    import dnd5e as _dnd5e
    for _ in range(n):
        transition = _dnd5e.transition_turn(data, n)
        if not transition.get("advanced"):
            return {"turn": cb.get("turn"), "round": cb.get("round"),
                    "now": order[cb.get("turn", 0)]["name"],
                    "note": transition.get("reason") or "战斗已结束"}
        nm = order[cb["turn"]]["name"]
        try:
            ns, k = find_unit(data, nm)
        except KeyError:
            ns, k = None, None
        if not k:
            return {"turn": cb["turn"], "round": cb["round"], "now": nm, "note": "单位已不在场"}
        u = data[ns][k]
        if is_dead(u):
            continue
        if not can_act(u) and not is_down(u):     # 麻痹/失能等：跳过（昏迷倒地的队友留着掷死豁，不跳）
            continue
        why = "死亡豁免" if is_down(u) else None
        return {"turn": cb["turn"], "round": cb["round"], "now": nm, **({"note": why} if why else {})}
    return {"turn": cb["turn"], "round": cb["round"], "now": order[cb["turn"]]["name"], "note": "全员无法行动"}


# ── auto 出手目标选择 + 战斗结束判定（turn-stepper 用）──
def pick_target(data, attacker_name):
    """Compatibility wrapper; production advance consumes ranked stable-ID packets."""
    _ensure_entity_ids(data)
    ans, ak = find_unit(data, attacker_name)
    if not ak:
        return None
    actor = data[ans][ak]
    import dnd5e as _dnd5e
    profile = effective_ai_config(data, actor.get("entity_id"))
    ranked = _dnd5e.rank_ai_targets(data, actor.get("entity_id"), profile["target"])
    if not ranked:
        return None
    return unit_by_entity_id(data, ranked[0]["entity_id"])[1]

def party_down(data):
    """全队失能（T-038）：每个队员都满足 dead 或（hp≤0 且不在掷死豁=已稳定昏迷）→ True。
    还有人在掷死豁（is_down）→ False：不收场，advance 继续推死豁直到分出 dead/稳定（收敛有界）。
    稳定态无独立旗子——按隐式组合推导（down=False + hp≤0 + 非 dead），不新造状态旗。
    空队伍=真空真（沿旧 combat_over「无活人→收」语义）。"""
    for u in data.get("party", {}).values():
        if is_dead(u):
            continue
        if is_down(u):                             # 还在掷死豁 → 不收
            return False
        if int(u.get("hp", 0)) > 0:                # 有人能站 → 不收
            return False
    return True

def combat_over(data):
    """战斗是否该收 → 收场原因串 or None（真值语义与旧 bool 兼容·唯一生产调用点在桥 advance）：
    "victory"=无活怪(胜·XP 路径)；"party_down"=全队失能(团灭或全稳定昏迷·T-038·不给XP)。
    还有人在掷死豁→None(不收·死豁自然收敛)。怪先死光优先判胜——「全怪死→胜利」路径不变。"""
    if not any(not is_dead(u) for u in data.get("foes", {}).values()):
        return "victory"
    if party_down(data):
        return "party_down"
    return None


# ── CLI ──
def _pop(args, flag, has_val=True):
    if flag in args:
        i = args.index(flag)
        if has_val:
            v = args[i + 1]; del args[i:i + 2]; return v
        del args[i]; return True
    return None

def main():
    args = sys.argv[1:]
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    note = _pop(args, "--note")
    src = _pop(args, "--src") or ""
    save_spec = _pop(args, "--save")
    once = bool(_pop(args, "--once", has_val=False))
    conc = bool(_pop(args, "--conc", has_val=False))
    crit = bool(_pop(args, "--crit", has_val=False))
    finit = _pop(args, "--init")
    finit = int(finit) if finit is not None else None
    if not args:
        args = ["show"]
    cmd = args[0]
    data = load()
    out = {}

    try:
        if cmd not in {"show", "encounters", "bestiary", "get", "modules"}:
            assert_graph_write_ready(data)
        if cmd == "init":
            if os.path.exists(HUB_PATH) and "--force" not in args:
                print("已存在 dnd_hub.json（加 --force 重置）"); return
            if os.path.exists(HUB_PATH):
                assert_graph_write_ready(data)  # 覆盖式 reset 也须先过 graph/future-schema 硬门
            data = json.loads(json.dumps(DEFAULTS))
            if not data["campaign"].get("location"):
                mp = load_map(data)
                if mp:
                    move(data, mp.get("start") or next(iter(mp.get("locations", {})), ""))
            save(data); out = {"ok": "init", "location": data["campaign"]["location"]}
        elif cmd == "show":
            if as_json:
                out = data
            else:
                print(render(data)); return
        elif cmd == "damage":
            ns, k, u, ev = damage(data, args[1], args[2], crit=crit)
            save(data); out = {"damage": k, "hp": u["hp"], "max": u.get("max"), **ev}
        elif cmd == "heal":
            ns, k, u, revived = heal(data, args[1], args[2])
            save(data); out = {"heal": k, "hp": u["hp"], "max": u.get("max"), "revived": revived}
        elif cmd == "revive":
            hp = int(args[2]) if len(args) > 2 else 1
            ns, k, u, revived = revive(data, args[1], hp)
            save(data); out = {"revive": k, "hp": u["hp"], "max": u.get("max"), "revived": revived}
        elif cmd == "temp":
            ns, k, u = add_temp(data, args[1], args[2])
            save(data); out = {"temp": k, "temp_hp": u["temp_hp"]}
        elif cmd == "slot":
            name, op, lv = args[1], args[2], args[3]
            ns, k = find_unit(data, name)
            sl = data[ns][k].setdefault("slots", {})
            if op == "use":
                if int(sl.get(lv, 0)) <= 0:
                    print(f"{k} 没有 {lv} 环位了"); return
                sl[lv] = int(sl[lv]) - 1
            elif op == "restore":
                sl[lv] = int(sl.get(lv, 0)) + int(args[4])
            save(data); out = {"slot": k, "slots": sl}
        elif cmd == "bardic":
            name, op = args[1], args[2]
            ns, k = find_unit(data, name)
            b = data[ns][k].setdefault("bardic", {"die": "d6", "left": 0, "max": 0})
            if op == "use":
                if int(b.get("left", 0)) <= 0:
                    print(f"{k} 没有激励了"); return
                b["left"] = int(b["left"]) - 1
            elif op == "restore":
                n = int(args[3]) if len(args) > 3 else b.get("max", 0)
                b["left"] = min(int(b.get("max", n)), int(b.get("left", 0)) + int(n))
            save(data); out = {"bardic": k, "left": b["left"], "max": b.get("max")}
        elif cmd == "cond":
            name, op = args[1], args[2]
            ns, k = find_unit(data, name)
            u = data[ns][k]
            if op == "add":
                set_condition(u, args[3], note=note or "", src=src, conc=conc, once=once, save=save_spec)
            elif op == "clear":
                clear_condition(u, args[3])
            save(data); out = {"cond": k, "conditions": list((u.get("conditions") or {}).keys())}
        elif cmd == "conc":
            name, op = args[1], args[2]
            ns, k = find_unit(data, name)
            if op == "drop":
                cleared = break_concentration(data, k); save(data)
                out = {"conc": k, "dropped": True, "cleared": cleared}
            else:
                out = {"conc": k, "concentration": data[ns][k].get("concentration")}
        elif cmd == "death":
            name = args[1]
            ns, k = find_unit(data, name)
            if len(args) > 2 and args[2] == "reset":
                data[ns][k].pop("death", None); data[ns][k]["down"] = False
                save(data); out = {"death": k, "reset": True}
            else:
                out = {"death": k, "saves": data[ns][k].get("death")}
        elif cmd == "move":
            move(data, args[1]); save(data)
            out = {"location": data["campaign"]["location"]}
        elif cmd == "encounters":
            loc = args[1] if len(args) > 1 else None
            out = {"location": loc or get_path(data, "campaign.location"),
                   "potential": potential_foes(data, loc),
                   "social": social_cast(data, loc)}        # T-013：在场社交/可转名册（无 secret）
        elif cmd == "convert":                              # T-013 关系钮[友好]：<地点> <序> [关系=友好]
            loc = args[1]; idx = int(args[2])
            disp = args[3] if len(args) > 3 else "友好"
            res = convert_entity(data, loc, idx, to_disp=disp); save(data)
            out = {"convert": f"{loc}#{idx}", **res}
        elif cmd == "gold":
            data["inventory"]["gold"] = max(0, int(data["inventory"].get("gold", 0)) + int(args[1]))
            save(data); out = {"gold": data["inventory"]["gold"]}
        elif cmd == "item":                                 # 背包手动补：item add/remove <名> <n>（给 Ada fallback）
            op, name = args[1], args[2]
            n = int(args[3]) if len(args) > 3 else 1
            if op == "add":
                left = add_item(data, name, n)
            elif op == "remove":
                left = remove_item(data, name, n)
            else:
                print(f"未知 item 子命令: {op}（add/remove）"); return
            save(data); out = {"item": name, "op": op, "count": left}
        elif cmd == "xp":
            who, n = args[1], int(args[2])
            xp = data["inventory"].setdefault("xp", {})
            targets = list(data["party"]) if who == "all" else [who]
            for t in targets:
                xp[t] = int(xp.get(t, 0)) + n
            save(data); out = {"xp": xp}
        elif cmd == "foe":
            name = args[1]
            existing_foe = (data.get("foes") or {}).get(name) or {}
            existing_entity_id = existing_foe.get("entity_id")
            sb = load_statblocks(data).get(name)
            if sb:
                hp = int(args[2]) if len(args) > 2 else int(sb.get("hp", 1))
                ac = int(args[3]) if len(args) > 3 else int(sb.get("ac", 10))
                ini = finit if finit is not None else int(sb.get("init", 0))
                spawn_pos = SPAWN_FAR if sb.get("spawn") == "远" else SPAWN_NEAR
                spawn_behavior, spawn_ai = statblock_ai_fields(sb)
                data.setdefault("foes", {})[name] = {"hp": hp, "max": hp, "temp_hp": 0, "ac": ac, "init": ini,
                                                     "con_save": int(sb.get("con_save", 0)),
                                                     "cr": sb.get("cr"),                              # T-035：战后给 XP 用
                                                     "attack": sb.get("attack", {}), "conditions": {},
                                                     "speed": int(sb.get("speed", DEFAULT_SPEED)),    # C2
                                                     "behavior": spawn_behavior,
                                                     "ai": copy.deepcopy(spawn_ai),
                                                     "reaction_used": False,
                                                     "note": note or sb.get("note", "")}
            else:
                hp, ac = int(args[2]), int(args[3])
                spawn_pos = SPAWN_NEAR
                # Ad-hoc CLI syntax only supplies HP/AC (plus optional init/note).  A same-name
                # update must not silently replace the rest of a live unit: changing speed here
                # would invalidate the current turn's authoritative movement budget, while
                # resetting conditions/reaction/behavior would grant unrelated combat resources.
                foe = dict(existing_foe) if existing_foe else {}
                foe.update({"hp": hp, "max": hp, "ac": ac})
                foe.setdefault("temp_hp", 0)
                foe.setdefault("init", 0)
                foe.setdefault("con_save", 0)
                foe.setdefault("conditions", {})
                foe.setdefault("speed", DEFAULT_SPEED)                                      # C2
                foe.setdefault("behavior", "战术")
                foe.setdefault("ai", default_ai_profile())
                foe.setdefault("reaction_used", False)
                foe.setdefault("note", "")
                if finit is not None:
                    foe["init"] = finit
                if note is not None:
                    foe["note"] = note
                data.setdefault("foes", {})[name] = foe
            if existing_entity_id:
                data["foes"][name]["entity_id"] = existing_entity_id  # CLI 同名更新保留稳定身份/token 引用
            _ensure_entity_ids(data)
            f = data["foes"][name]
            set_unit_pos(data, f, spawn_pos)
            if (data.get("combat") or {}).get("active"):
                sync_ai_runtime(data, preserve_existing=True)
            save(data)
            out = {"foe": name, "hp": f["hp"], "ac": f["ac"], "init": f["init"], "from_statblock": bool(sb)}
        elif cmd == "foe-clear":
            clear_spatial(data)
            data["foes"] = {}; data["combat"] = {"active": False, "round": 0, "turn": 0, "order": []}
            save(data); out = {"ok": "foes cleared"}
        elif cmd == "bestiary":
            sb = load_statblocks(data)
            out = {"bestiary": [{"name": k, "ac": v.get("ac"), "hp": v.get("hp"), "cr": v.get("cr")} for k, v in sb.items()]}
        elif cmd == "combat":
            sub = args[1]
            if sub == "start":
                cb = data.setdefault("combat", {})
                set_combat_positions(data, order=cb.get("order") or [],
                                     round_no=cb.get("round", 1) or 1,
                                     turn=cb.get("turn", 0) or 0)
                cb = data["combat"]  # working-copy commit replaces nested objects; rebind authoritative value
                save(data); out = {"combat": "start", "round": cb["round"]}
            elif sub == "end":
                clear_spatial(data)
                data["combat"] = {"active": False, "round": 0, "turn": 0, "order": []}; data["foes"] = {}
                save(data); out = {"combat": "end"}
            elif sub == "round":
                data["combat"]["round"] = int(data["combat"].get("round", 0)) + 1
                save(data); out = {"round": data["combat"]["round"]}
            elif sub == "next":
                out = combat_next(data)
                if "error" not in out:
                    save(data)
        elif cmd == "get":
            out = {"value": get_path(data, args[1])}
        elif cmd == "set":
            set_path(data, args[1], args[2]); save(data)
            out = {"set": args[1], "value": get_path(data, args[1])}
        elif cmd == "modules":                              # T-039：列可挂载 pack（含 invalid+errors）
            out = {"modules": list_modules()}
        elif cmd == "mount":                                 # T-039：mount <id> [--fresh] [--force]
            fresh = bool(_pop(args, "--fresh", has_val=False))
            force = bool(_pop(args, "--force", has_val=False))
            module_id = args[1]
            mods_by_id = {m["id"]: m for m in list_modules()}
            mod = mods_by_id.get(module_id)
            if not mod:
                print(f"未知模组: {module_id}（可用: {', '.join(sorted(mods_by_id)) or '无'}）"); return
            if not force:
                if (data.get("combat") or {}).get("active"):
                    print("战斗中不能换本（加 --force 强制）"); return
                if infer_module_id(data) == module_id:
                    print(f"「{module_id}」已挂载·重开本模组用 reset·强制重挂加 --force"); return
            import validate_pack                              # lazy import（防 dnd_hub 顶层反向依赖 validate_pack）
            v_ok, v_errors, v_warnings = validate_pack.validate(mod["pack_dir"])
            if not v_ok:
                print("✗ 校验未过，拒绝挂载：")
                for e in v_errors:
                    print(f"  - {e}")
                return
            summary = mount_module(data, module_id, keep_character=not fresh, force=force)
            save(data)
            out = {"mount": module_id, **summary, "warnings": v_warnings}
        else:
            print(f"未知命令: {cmd}"); return
    except (KeyError, ValueError, IndexError) as e:
        msg = str(e).strip("'")
        if as_json:
            print(json.dumps({"error": msg}, ensure_ascii=False))
        else:
            print(f"✗ {msg}")
        return

    print(json.dumps(out, ensure_ascii=False))


HUB_GRAPH_WRITE_ENTRYPOINTS = (
    "create_character", "apply_levelup", "advance_combat_pointer", "set_unit_pos",
    "set_unit_locator", "clear_spatial", "set_combat_positions", "damage", "heal",
    "revive", "add_temp", "break_concentration", "drop_all_concentration",
    "set_concentration", "move", "prune_dead_foes", "set_disposition", "mark_engaged",
    "convert_entity", "mount_module",
)


def _verify_hub_graph_write_registry():
    for name in HUB_GRAPH_WRITE_ENTRYPOINTS:
        fn = globals().get(name)
        if fn is None or "assert_graph_write_ready" not in fn.__code__.co_names:
            raise RuntimeError(f"hub graph write registry drift: {name}")


_verify_hub_graph_write_registry()


if __name__ == "__main__":
    main()
