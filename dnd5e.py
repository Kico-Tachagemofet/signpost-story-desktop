# dnd5e.py — 通用 D&D 引擎 · 5e 解算（真骰，喂 dnd_hub）
# ─────────────────────────────────────────────────────────────
# 真随机 = .claude/scripts/dice.py（SystemRandom）。茭杯 = jiaobei.py（他的命中）。
# 符号调色 = 雷诺曼(lenormand.py 主调) + 星骰(tarot_astro_draw.py 副调)——**纯调色，不碰机制**。
# 状态机械效果真落地：目标被照亮/麻痹→攻击优势/必暴；自身恐惧/被嘲笑→劣势；专注挨打→专注豁免。
# 解算后自动写 dnd_hub（HP/临时HP/法位/状态/专注/死豁不用手动）。数学+真骰在这；散文交酒馆/CC。
#
# CLI:
#   python dnd5e.py attack <攻方> <目标> [--sneak] [--adv|--dis] [--tone|--no-tone] [--no-apply]
#       他(茭杯)默认带 雷诺曼+星骰 定调；d20 攻击默认不带，加 --tone 才带。
#       条件自动并入：目标被照亮/麻痹→优势/必暴，自身恐惧/致盲/被嘲笑→劣势（优劣同在抵消）。
#   python dnd5e.py initiative                # 全体 d20+先攻 排序 → 写 hub 战斗序（跳过死亡）
#   python dnd5e.py cast <施法者> <法术> [目标|"目标A,目标B"] [--slot N] [--save N] [--no-apply] [--no-slot]
#       --no-slot：区域续伤 tick（匕首之云每回合 4d4），不耗法位、不重立专注。
#   python dnd5e.py save  <修正> <DC> [--adv|--dis] [--bardic <激励者>]
#   python dnd5e.py check <修正> <DC> [--adv|--dis] [--bardic <激励者>]
#   python dnd5e.py death <名>                # 掷一次死亡豁免
#   python dnd5e.py condsave <名> <状态> <修正>   # 状态「每回合末重豁免」，成功则解除
#   python dnd5e.py tone                      # 单独抽一个 调(雷诺曼+星骰)
#   python dnd5e.py roll <2d6+1> [...]
#   均可加 --json
# ─────────────────────────────────────────────────────────────

import sys, os, json, re, subprocess, difflib, math, copy

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
_SCRIPTS_EXT = os.path.join(os.path.dirname(HERE), ".claude", "scripts")
SCRIPTS = _SCRIPTS_EXT if os.path.isdir(_SCRIPTS_EXT) else os.path.join(HERE, "symbols")
# ↑ 符号脚本(jiaobei/雷诺曼/星骰)探测：父级私有目录优先(Ada 本机行为不变)→仓内 symbols/ 兜底(公开克隆)；两处都缺→符号层优雅降级(阴杯/空牌)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import dice            # dice.roll(notation) -> {"rolls","modifier","total"}·已 vendor 进仓(dice.py)·公开克隆开箱可跑
import dnd_hub         # 同目录: load/save/find_unit/damage/heal/conditions/concentration
import spatial_graph

CUPS = {"HOLY_CUP": "圣杯", "LAUGHING_CUP": "笑杯", "YIN_CUP": "阴杯"}

# 法术 → 失败时挂的状态：(状态名, 是否每回合末重豁免, 是否一次性, 是否受伤即重豁免+优势(T-049·仅塔莎狂笑 RAW))
SPELL_CONDS = {
    "妖火":     [("被照亮", False, False, False)],
    "定人术":   [("麻痹",  True,  False, False)],
    "塔莎狂笑": [("失能",  True,  False, True), ("倒地", False, False, False)],
    "暗示":     [("被暗示", False, False, False)],
    "恶意嘲笑": [("嘲笑",  False, True, False)],
}


# ── 真骰 helpers ──
def _d20(adv=False, dis=False):
    a = dice.roll("1d20")["total"]
    if not (adv or dis):
        return a, f"d20={a}"
    b = dice.roll("1d20")["total"]
    pick = max(a, b) if adv else min(a, b)
    return pick, f"{'优势' if adv else '劣势'} d20({a},{b})→{pick}"

def _double_dice(notation):
    m = re.match(r"^\s*(\d*)\s*[dD]\s*(\d+)\s*([+-]\s*\d+)?\s*$", notation)
    if not m:
        return notation
    return f"{int(m.group(1) or 1) * 2}d{m.group(2)}{(m.group(3) or '').replace(' ', '')}"

def _jiaobei():
    cp = subprocess.run([sys.executable, os.path.join(SCRIPTS, "jiaobei.py"), "--json"],
                        capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(cp.stdout)["draws"][0]["code"]
    except Exception:
        return "YIN_CUP"


# ── 检定/豁免：actor 感知 + 茭杯(他)/d20(她) + 类型→修正映射（桥与 CLI 共用，规则不散两处）──
ABILITIES = ("力量", "敏捷", "体质", "智力", "感知", "魅力")
CHECK_ALIAS = {"劝降": "游说"}            # 劝降=游说检定（B 契约：劝降不带难度→ DC 缺省、GM 据情节判）

def uses_jiaobei(u):
    """该单位的判定是否走茭杯（与攻击同源：attack.mode == 'jiaobei'）。"""
    return (u.get("attack") or {}).get("mode") == "jiaobei"

def check_mod(u, key):
    """检定修正查表：技能→skills；属性→abilities；劝降→游说(alias)。返回 (mod, 实际key)。查不到→(0, key)。"""
    if not key:
        return 0, key
    skills = u.get("skills") or {}
    if key in skills:
        return int(skills[key]), key
    if key in ABILITIES:
        return int((u.get("abilities") or {}).get(key, 0)), key
    alias = CHECK_ALIAS.get(key)
    if alias and alias in skills:
        return int(skills[alias]), alias
    return 0, key

def jiaobei_check():
    """走一次茭杯检定。Ada 定：圣杯+笑杯=成功、阴杯=失败（二档·DC 不门控）。返回 (cup_cn, success, code)。"""
    code = _jiaobei()
    return CUPS.get(code, code), code != "YIN_CUP", code

def resolve_check(data, actor="", key="", mod=None, dc=None, adv=False, dis=False, kind="check"):
    """统一检定/豁免解算（不含激励——激励由 CLI/桥层后加，免双算）。
    kind='check' 且 actor 判定走茭杯(他) → 茭杯二档(DC 仅显示不门控)；豁免(save)一律 d20。
    mod 缺省按 actor+key 查表(check→skills/abilities/劝降；save→saves)。返回 dict。"""
    dnd_hub.assert_graph_write_ready(data)
    u = {}; aname = actor
    if actor:
        ns, k = dnd_hub.find_unit(data, actor)
        if k:
            u = data[ns][k]; aname = k
    dcv = int(dc) if dc is not None else None
    res = {"actor": aname, "key": key, "kind": kind, "dc": dcv}
    if kind == "check" and u and uses_jiaobei(u):
        cup, ok, _code = jiaobei_check()
        res.update(mode="jiaobei", jiaobei=cup, success=ok)
        return res
    rk = key
    if mod is None:
        if kind == "check":
            mod, rk = check_mod(u, key)
        else:
            mod = (u.get("saves") or {}).get(key)
            mod = 0 if mod is None else mod
    res["key"] = rk
    die, detail = _d20(adv, dis)
    total = die + int(mod)
    res.update(mode="d20", d20=die, detail=detail, mod=int(mod), total=total,
               success=(None if dcv is None else total >= dcv))
    return res


# ── 符号调色（纯 tone，不碰机制）──
def _lenormand(n=1):
    cp = subprocess.run([sys.executable, os.path.join(SCRIPTS, "lenormand.py"), str(n), "--json"],
                        capture_output=True, text=True, encoding="utf-8")
    try:
        return json.loads(cp.stdout)["cards"]
    except Exception:
        return []

def _astro():
    cp = subprocess.run([sys.executable, os.path.join(SCRIPTS, "tarot_astro_draw.py")],
                        capture_output=True, text=True, encoding="utf-8")
    try:
        seg = cp.stdout.split("=== ASTRO DICE ===", 1)[1]
        for line in seg.splitlines():
            if line.strip():
                return line.strip()
    except Exception:
        pass
    return ""

def tone():
    return {"lenormand": _lenormand(1), "astro": _astro()}


# ── 条件 → 优劣势/必暴/无法行动 ──
def _cond_reasons(u, tag):
    out = [c for c in (u.get("conditions") or {}) if tag in dnd_hub.CONDITION_EFFECTS.get(c, set())]
    if tag in ("atk_vs_adv", "melee_autocrit") and (u.get("down") or u.get("dead")):
        out.append("昏迷")
    return out

def _why_cant(u):
    if u.get("dead"):
        return "死亡"
    if u.get("down"):
        return "昏迷倒地"
    bad = [c for c in (u.get("conditions") or {}) if "cant_act" in dnd_hub.CONDITION_EFFECTS.get(c, set())]
    return "/".join(bad) or "无法行动"


# ── 攻击 ──
def attack(data, atk_name, tgt_name, sneak=False, adv=False, dis=False, want_tone="auto",
           attacker_entity_id=None, target_entity_id=None):
    if attacker_entity_id is not None:
        ans, ak, A = dnd_hub.unit_by_entity_id(data, attacker_entity_id)
    else:
        ans, ak = dnd_hub.find_unit(data, atk_name)
        A = data[ans][ak] if ak else None
    if target_entity_id is not None:
        tns, tk, T = dnd_hub.unit_by_entity_id(data, target_entity_id)
    else:
        tns, tk = dnd_hub.find_unit(data, tgt_name)
        T = data[tns][tk] if tk else None
    if not ak:
        raise KeyError(f"找不到攻方: {attacker_entity_id or atk_name}")
    if not tk:
        raise KeyError(f"找不到目标: {target_entity_id or tgt_name}")
    if not dnd_hub.can_act(A):
        raise ValueError(f"{ak} 无法行动（{_why_cant(A)}），这一击作废")
    if not dnd_hub.can_reach(A, T, data):                 # C2 触及门（任一缺 pos→恒真·向后兼容）
        raise ValueError(f"{ak} 够不到 {tk}（{dnd_hub.band_name(dnd_hub.pos_gap(A, T, data))}·先移动靠近）")
    atk = A.get("attack", {})
    weapon = atk.get("weapon", "1d4")
    mode = atk.get("mode", "d20")
    res = {"attacker": ak, "target": tk, "mode": mode}
    if A.get("entity_id") is not None:
        res["attacker_entity_id"] = A.get("entity_id")
    if T.get("entity_id") is not None:
        res["target_entity_id"] = T.get("entity_id")

    # 条件并入优劣势 / 必暴（5e：优劣同在 → 抵消为普通）
    adv_src = (["指定"] if adv else []) + _cond_reasons(T, "atk_vs_adv")
    dis_src = (["指定"] if dis else []) + _cond_reasons(A, "self_atk_dis")
    autocrit = bool(_cond_reasons(T, "melee_autocrit"))
    net_adv = bool(adv_src) and not bool(dis_src)
    net_dis = bool(dis_src) and not bool(adv_src)
    res["adv_src"], res["dis_src"], res["autocrit_src"] = adv_src, dis_src, _cond_reasons(T, "melee_autocrit")
    res["_consume_once"] = [c for c, v in (A.get("conditions") or {}).items()
                            if isinstance(v, dict) and v.get("once")]

    if want_tone is True or (want_tone == "auto" and mode == "jiaobei"):
        res["tone"] = tone()

    if mode == "jiaobei":
        code = _jiaobei()
        res["jiaobei"] = CUPS.get(code, code)
        if code == "YIN_CUP":
            res.update(hit=False, damage=0, crit=False)
        else:
            crit = autocrit                      # 茭杯命中 + 目标麻痹/昏迷 → 视为必暴(翻骰)
            wr = dice.roll(_double_dice(weapon) if crit else weapon)
            dmg = wr["total"]; res["weapon_roll"] = wr["rolls"]
            if sneak and atk.get("sneak"):
                sr = dice.roll(_double_dice(atk["sneak"]) if crit else atk["sneak"])
                dmg += sr["total"]; res["sneak_roll"] = sr["rolls"]
            if code == "LAUGHING_CUP":
                dmg //= 2; res["scale"] = "笑杯·半"
            res.update(hit=True, damage=dmg, crit=crit)
    else:
        die, detail = _d20(net_adv, net_dis)
        bonus = int(atk.get("bonus", 0)); total = die + bonus; ac = int(T.get("ac", 10))
        nat_crit, fumble = die == 20, die == 1
        hit = nat_crit or (not fumble and total >= ac)
        is_crit = nat_crit or (autocrit and hit)
        res.update(d20=die, detail=detail, bonus=bonus, total=total, ac=ac, crit=is_crit, fumble=fumble, hit=hit)
        if autocrit and hit and not nat_crit:
            res["autocrit"] = True
        if hit:
            wr = dice.roll(_double_dice(weapon) if is_crit else weapon)
            dmg = wr["total"]; res["weapon_roll"] = wr["rolls"]
            if sneak and atk.get("sneak"):
                sr = dice.roll(_double_dice(atk["sneak"]) if is_crit else atk["sneak"])
                dmg += sr["total"]; res["sneak_roll"] = sr["rolls"]
            res["damage"] = dmg
        else:
            res["damage"] = 0
    return res


def _conc_save(data, name, dc, bump_spatial_revision=True, entity_id=None):
    if entity_id is not None:
        ns, k, u = dnd_hub.unit_by_entity_id(data, entity_id)
    else:
        ns, k = dnd_hub.find_unit(data, name)
        u = data[ns][k]
    mod = int(u.get("con_save", 0))
    spell = (u.get("concentration") or {}).get("spell")
    die = dice.roll("1d20")["total"]; total = die + mod; ok = total >= dc
    if not ok:
        dnd_hub.break_concentration(data, k, bump_revision=bump_spatial_revision,
                                    caster_entity_id=u.get("entity_id"))
    return {"d20": die, "mod": mod, "total": total, "dc": dc, "success": ok, "spell": spell}


# ── 控场法术重豁免（T-049·RAW 两条解控路）──
SAVE_EN2CN = {"Str": "力量", "Dex": "敏捷", "Con": "体质", "Int": "智力", "Wis": "感知", "Cha": "魅力"}

def repeat_cond_saves(data, name, trigger="turn_end", bump_spatial_revision=True,
                      entity_id=None):
    """控场法术重豁免：trigger="turn_end"=每回合末重豁免（麻痹/失能等，条件里 save 非空即够格）；
    trigger="damage"=受伤即重豁免+优势（仅条件标了 dmg_save 的，目前唯一=塔莎狂笑「失能」）。
    按 src(法术) 分组——同一法术只掷一次；成功=清该单位身上同 src 全部条件（含无 save 的「倒地」等，
    本引擎无「起身」动作模型，留倒地=制造新的永倒地 bug，Prior Decision 已拍）；
    若施法者仍专注该法术、且全场已无人再挂该 src 条件 → 一并释放施法者专注（多目标：各自挣脱各自清，专注只在全无剩余挂靠时才放）。
    找不到单位/无够格条件 → []（不炸）。豁免修正查该单位 saves 表(中文键)，缺省 0（含怪无 saves 表，与施法时口径一致）。"""
    if entity_id is not None:
        ns, k, u = dnd_hub.unit_by_entity_id(data, entity_id)
    else:
        ns, k = dnd_hub.find_unit(data, name)
        u = data[ns][k] if k else None
    if not k:
        return []
    conds = u.get("conditions") or {}
    groups = {}
    for cond_name, meta in conds.items():
        if not isinstance(meta, dict) or not meta.get("save"):
            continue
        src = meta.get("src") or cond_name
        groups.setdefault(src, []).append((cond_name, meta))

    out = []
    for src, entries in groups.items():
        if trigger == "damage":
            entries = [(c, m) for c, m in entries if m.get("dmg_save")]
            if not entries:
                continue
        cond_name, meta = entries[0]
        ability_en, _, dc_s = str(meta["save"]).partition(":")
        dc = int(dc_s or 0)
        ability_cn = SAVE_EN2CN.get(ability_en, ability_en)
        mod = int((u.get("saves") or {}).get(ability_cn, 0))
        adv = (trigger == "damage")
        die, detail = _d20(adv=adv)
        total = die + mod
        success = total >= dc
        cleared, conc_released = [], None
        if success:
            for cn, cm in list(conds.items()):
                if isinstance(cm, dict) and cm.get("src") == src:
                    dnd_hub.clear_condition(u, cn)
                    cleared.append(cn)
            by_id = meta.get("by_entity_id")
            by_key = meta.get("by")
            if by_id:
                cns, ck, _ = dnd_hub.unit_by_entity_id(data, by_id)
            elif by_key:
                cns, ck = dnd_hub.find_unit(data, by_key)
            else:
                cns, ck = None, None
            if ck:
                cc = (data[cns][ck] or {}).get("concentration")
                if cc and cc.get("spell") == src:
                    still = any(isinstance(cm2, dict) and cm2.get("src") == src
                               for ns2 in ("party", "foes")
                               for u2 in data.get(ns2, {}).values()
                               for cm2 in (u2.get("conditions") or {}).values())
                    if not still:
                        dnd_hub.break_concentration(
                            data, ck, bump_revision=bump_spatial_revision,
                            caster_entity_id=(by_id if by_id else None))
                        conc_released = ck
        out.append({"name": k, "spell": src, "ability": ability_cn, "trigger": trigger, "adv": adv,
                    "d20": die, "detail": detail, "mod": mod, "total": total, "dc": dc,
                    "success": success, "cleared": cleared, "conc_released": conc_released})
    return out


# ── 怪 on_hit 骑乘条件（T-051①·数据驱动·可选字段·旧 pack 零改动兼容）──
def _on_hit_saves(data, attacker_key, ability_label, on_hit, tgt_name,
                  attacker_entity_id=None, target_entity_id=None):
    """statblock 可选键 on_hit（单对象或列表），命中且伤害落地后触发：每条
    {"cond":状态名,"save":"Con:10"(缺省),"save_ends":bool,"dmg_save":bool,"exempt_race":[...],"note":...}
    豁免修正查目标 saves 表(中文键·SAVE_EN2CN 转)，缺省 0（含怪无 saves 表）；exempt_race 命中目标 build.race
    → 判免疫，不掷骰、不挂条件。失败 → set_condition(src=攻方能力标识=ability_label，供 T-049 repeat_cond_saves
    分组/回合末重豁免自然衔接——save_ends 条目零额外代码即被吃住)。找不到目标/无 on_hit → []（不炸）。"""
    if not on_hit:
        return []
    specs = on_hit if isinstance(on_hit, list) else [on_hit]
    if target_entity_id is not None:
        ns, k, u = dnd_hub.unit_by_entity_id(data, target_entity_id)
    else:
        ns, k = dnd_hub.find_unit(data, tgt_name)
        u = data[ns][k] if k else None
    if not k:
        return []
    out = []
    for spec in specs:
        if not isinstance(spec, dict) or not spec.get("cond"):
            continue
        cond = spec["cond"]
        exempt_races = spec.get("exempt_race") or []
        race = ((u.get("build") or {}).get("race") or "")
        if exempt_races and race and race in exempt_races:      # 怪打怪(无 build)→判空即跳过豁免、视为不免疫
            out.append({"name": k, "cond": cond, "exempt": True, "race": race})
            continue
        save_str = spec.get("save") or "Con:10"
        ability_en, _, dc_s = str(save_str).partition(":")
        dc = int(dc_s or 10)
        ability_cn = SAVE_EN2CN.get(ability_en, ability_en)
        mod = int((u.get("saves") or {}).get(ability_cn, 0))
        die, detail = _d20()
        total = die + mod
        success = total >= dc
        if not success:
            save_ends = bool(spec.get("save_ends"))
            dnd_hub.set_condition(u, cond, note=spec.get("note", ""), src=ability_label, by=attacker_key,
                                  by_entity_id=(attacker_entity_id or
                                                dnd_hub.exact_entity_id(data, attacker_key)),
                                  conc=False, once=False, save=(save_str if save_ends else None),
                                  dmg_save=bool(spec.get("dmg_save")))
        out.append({"name": k, "cond": cond, "ability": ability_cn, "d20": die, "detail": detail,
                    "mod": mod, "total": total, "dc": dc, "success": success, "exempt": False})
    return out


def apply_damage_with_followup(data, target, amount, crit=False,
                               bump_spatial_revision=True, target_entity_id=None):
    """Apply damage and every mandatory damage follow-up in canonical order."""
    ns, k, u, ev = dnd_hub.damage(data, target, amount, crit=crit,
                                  bump_spatial_revision=bump_spatial_revision,
                                  entity_id=target_entity_id)
    out = {"target": k, "hp": f"{u['hp']}/{u.get('max')}", "event": ev}
    if ev.get("conc_save_dc") and not dnd_hub.is_dead(u) and not dnd_hub.is_down(u):
        out["conc_save"] = _conc_save(data, k, ev["conc_save_dc"],
                                      bump_spatial_revision=bump_spatial_revision,
                                      entity_id=u.get("entity_id"))
    if ev.get("cond_dmg_saves") and not dnd_hub.is_dead(u):
        out["cond_saves"] = repeat_cond_saves(
            data, k, trigger="damage", bump_spatial_revision=bump_spatial_revision,
            entity_id=u.get("entity_id"))
    return out


def resolve_and_apply_attack(data, atk_name, tgt_name, sneak=False, adv=False, dis=False,
                             want_tone="auto", apply=True, bump_spatial_revision=True,
                             attacker_entity_id=None, target_entity_id=None):
    """解算 + 落地（伤害写账 + 专注豁免 + 消耗一次性状态 + on_hit 骑乘条件）。桥与 CLI 共用，规则不散两处。
    返回 (res, applied_str)。res 含 _event/_hp_after/_hp_max/_conc_save/_cond_saves/_on_hit（落地时）。"""
    dnd_hub.assert_graph_write_ready(data)
    res = attack(data, atk_name, tgt_name, sneak=sneak, adv=adv, dis=dis,
                 want_tone=want_tone, attacker_entity_id=attacker_entity_id,
                 target_entity_id=target_entity_id)
    applied = None
    if apply:
        if res.get("damage"):
            dmg = apply_damage_with_followup(data, res["target"], res["damage"],
                                             crit=res.get("crit", False),
                                             bump_spatial_revision=bump_spatial_revision,
                                             target_entity_id=res.get("target_entity_id"))
            if res.get("target_entity_id") is not None:
                ns, k, u = dnd_hub.unit_by_entity_id(data, res.get("target_entity_id"))
            else:
                ns, k = dnd_hub.find_unit(data, dmg["target"])
                u = data[ns][k]
            ev = dmg["event"]
            applied = dmg["hp"]
            res["_event"] = ev; res["_hp_after"] = u["hp"]; res["_hp_max"] = u.get("max")
            if dmg.get("conc_save"):
                res["_conc_save"] = dmg["conc_save"]
            if dmg.get("cond_saves"):
                res["_cond_saves"] = dmg["cond_saves"]
            if res.get("attacker_entity_id") is not None:
                ans, ak, attacker = dnd_hub.unit_by_entity_id(data, res.get("attacker_entity_id"))
            else:
                ans, ak = dnd_hub.find_unit(data, res["attacker"])
                attacker = data[ans][ak] if ak else None
            if ak:
                on_hit = (attacker or {}).get("on_hit")
                if on_hit:                                        # T-051①：可选字段，不带 on_hit 的攻方零影响
                    ability_label = ((attacker.get("attack") or {}).get("name")) or ak
                    res["_on_hit"] = _on_hit_saves(
                        data, ak, ability_label, on_hit, res["target"],
                        attacker_entity_id=res.get("attacker_entity_id"),
                        target_entity_id=res.get("target_entity_id"))
        for c in res.get("_consume_once", []):
            if res.get("attacker_entity_id") is not None:
                ans, ak, attacker = dnd_hub.unit_by_entity_id(data, res.get("attacker_entity_id"))
            else:
                ans, ak = dnd_hub.find_unit(data, res["attacker"])
                attacker = data[ans][ak] if ak else None
            if ak:
                dnd_hub.clear_condition(attacker, c)
    return res, applied


# ── 移动经济（C2）：pos mini-step + 借机攻击（OA）·与 C1 flushBeat 合拍 ────────────
def _enemy_ns(mover_ns):
    return "foes" if mover_ns == "party" else "party"

def _living_enemies(data, mover_ns):
    ens = _enemy_ns(mover_ns)
    return [(k, u) for k, u in data.get(ens, {}).items()
            if not dnd_hub.is_dead(u) and not (ens == "party" and dnd_hub.is_down(u))]

def _nearest_enemy(data, mover_ns, M):
    """最近活敌 (key, pos)；无（或皆缺 pos）→ None。"""
    mp = dnd_hub.unit_pos(M, data); best = None
    for k, u in _living_enemies(data, mover_ns):
        ep = dnd_hub.unit_pos(u, data)
        if ep is None:
            continue
        g = abs(ep - mp) if mp is not None else 0
        if best is None or g < best[2]:
            best = (k, ep, g)
    return (best[0], best[1]) if best else None

def _enemy_pos(data, mover_ns, target):
    ens = _enemy_ns(mover_ns)
    _, tk = dnd_hub.find_unit(data, target)
    if tk and tk in data.get(ens, {}):
        return (tk, dnd_hub.unit_pos(data[ens][tk], data))
    return None

def _nearest_gap(data, M, enemies):
    mp = dnd_hub.unit_pos(M, data)
    if mp is None:
        return None
    gaps = [abs(dnd_hub.unit_pos(u, data) - mp) for _, u in enemies if dnd_hub.unit_pos(u, data) is not None]
    return min(gaps) if gaps else None

_MOVEMENT_BASES = {"speed", "action", "bonus_action", "reaction", "external"}
_MOVEMENT_STOP_CONDITIONS = {"麻痹", "昏迷", "震慑", "擒抱", "被擒抱", "石化"}


def can_continue_movement(unit):
    """Movement stops on actual mobility blockers, not Incapacitated alone."""
    if dnd_hub.is_dead(unit) or dnd_hub.is_down(unit) or int(unit.get("hp", 1)) <= 0:
        return False
    if int(unit.get("speed", dnd_hub.DEFAULT_SPEED)) <= 0:
        return False
    return not any(cond in _MOVEMENT_STOP_CONDITIONS for cond in (unit.get("conditions") or {}))


def _target_by_id(data, entity_id, enemy_side=None):
    side, name, unit = dnd_hub.unit_by_entity_id(data, entity_id)
    if unit is None or (enemy_side is not None and side != enemy_side):
        return None
    return name, unit


def _plan_graph_move(data, actor_id, intent, target_id=None, max_steps=None,
                     movement_basis="speed", traversal="continuous", dash=False,
                     disengage=False, movement_id=None, destination=None):
    side, name, unit = dnd_hub.unit_by_entity_id(data, actor_id)
    if unit is None:
        raise KeyError(f"找不到移动实体 ID: {actor_id}")
    old = _position_value(data, actor_id)
    if old is None:
        raise ValueError("SPATIAL_LOCATOR_MISSING: graph actor 缺 locator")
    spatial = data.get("spatial") or {}
    snapshot = spatial.get("scene_snapshot")
    nodes = spatial_graph.graph_nodes(snapshot)
    budget = (max(0, int(unit.get("speed", dnd_hub.DEFAULT_SPEED))) // dnd_hub.GRAPH_STEP_FT
              * (2 if dash else 1))
    if max_steps is not None:
        budget = max(0, int(max_steps))
    chosen = None
    if target_id:
        resolved = _target_by_id(data, target_id, enemy_side=_enemy_ns(side))
        if not resolved:
            raise KeyError(f"找不到敌对目标实体 ID: {target_id}")
        chosen = (target_id, resolved[0], _position_value(data, target_id))
    else:
        rows = []
        for enemy_name, enemy in _living_enemies(data, side):
            eid = enemy.get("entity_id"); node = _position_value(data, eid)
            if node is None:
                continue
            packet = _graph_path(data, old, node)
            if packet["status"] == "known_reachable":
                rows.append((packet["steps"], eid, enemy_name, node))
        if rows:
            rows.sort(key=lambda row: (row[0], row[1]))
            _, eid, enemy_name, node = rows[0]
            chosen = (eid, enemy_name, node)
    route_packet = None
    requested_destination = destination
    if destination is not None:
        if destination not in nodes:
            raise ValueError("SPATIAL_LOCATOR_INVALID: destination node 不存在")
        route_packet = _graph_path(data, old, destination, mover_id=actor_id, capacity_aware=True)
        if route_packet["status"] != "known_reachable":
            raise ValueError("SPATIAL_PATH_UNREACHABLE: destination 不可达或容量阻挡")
    elif intent == "approach" and chosen and chosen[2] is not None:
        target_node = chosen[2]
        reach = dnd_hub.attack_reach(unit)
        reach_ft = None if reach >= 2 else (5 if reach == 0 else 30)
        goals = []
        for node_id in nodes:
            to_target = _graph_path(data, node_id, target_node)
            if to_target["status"] != "known_reachable":
                continue
            gap_ft = to_target["steps"] * dnd_hub.GRAPH_STEP_FT
            if reach_ft is not None and gap_ft > reach_ft:
                continue
            path = _graph_path(data, old, node_id, mover_id=actor_id, capacity_aware=True)
            if path["status"] == "known_reachable":
                goals.append((path["steps"], gap_ft, tuple(path["route"]), node_id, path))
        if goals:
            goals.sort(key=lambda row: row[:4])
            route_packet = goals[0][4]
        else:
            return {"movement_id": movement_id, "scene_instance_id": spatial.get("scene_instance_id"),
                    "turn_token": dnd_hub.current_turn_token(data), "expected_revision": spatial.get("revision"),
                    "actor_id": actor_id, "actor_name": name, "intent": intent,
                    "target_entity_id": chosen[0], "target_name": chosen[1],
                    "movement_basis": movement_basis, "traversal": traversal, "dash": bool(dash),
                    "disengage": bool(disengage), "requested_destination": old,
                    "route": [old], "segments": [], "max_steps": budget}
    elif intent == "pull":
        threats = []
        for _, enemy in _living_enemies(data, side):
            node = _position_value(data, enemy.get("entity_id"))
            if node is not None and _graph_path(data, old, node)["status"] == "known_reachable":
                threats.append(node)
        candidates = []
        for node_id in nodes:
            path = _graph_path(data, old, node_id, mover_id=actor_id, capacity_aware=True)
            if path["status"] != "known_reachable" or path["steps"] > budget:
                continue
            distances = [_graph_path(data, node_id, threat)["steps"] for threat in threats
                         if _graph_path(data, node_id, threat)["status"] == "known_reachable"]
            minimum = min(distances) if distances else 0
            candidates.append((-minimum, -path["steps"], tuple(path["route"]), node_id, path))
        if candidates:
            candidates.sort(key=lambda row: row[:4]); route_packet = candidates[0][4]
    if route_packet is None:
        route_packet = {"status": "known_reachable", "steps": 0, "route": [old]}
    full_route = list(route_packet["route"])
    if traversal == "continuous":
        route = full_route[:min(len(full_route), budget + 1, dnd_hub.MAX_MOVE_SEGMENTS + 1)]
        segments = [{"seq": i, "from": a, "to": b, "cost_steps": 1}
                    for i, (a, b) in enumerate(zip(route, route[1:]))]
    else:
        cost = max(0, len(full_route) - 1)
        route = [old] if cost == 0 else [old, full_route[-1]]
        segments = ([] if cost == 0 else
                    [{"seq": 0, "from": old, "to": full_route[-1], "cost_steps": cost}])
    return {"movement_id": movement_id, "scene_instance_id": spatial.get("scene_instance_id"),
            "turn_token": dnd_hub.current_turn_token(data), "expected_revision": spatial.get("revision"),
            "actor_id": actor_id, "actor_name": name, "intent": intent,
            "target_entity_id": chosen[0] if chosen else None,
            "target_name": chosen[1] if chosen else None,
            "movement_basis": movement_basis, "traversal": traversal, "dash": bool(dash),
            "disengage": bool(disengage), "requested_destination": requested_destination or route[-1],
            "route": route, "segments": segments, "max_steps": budget}


def plan_move(data, actor_id, intent, target_id=None, max_steps=None,
              movement_basis="speed", traversal="continuous", dash=False,
              disengage=False, movement_id=None, destination=None):
    """Pure lane planner: it never rolls, damages or mutates state."""
    if movement_basis not in _MOVEMENT_BASES:
        raise ValueError("未知 movement_basis")
    if traversal not in ("continuous", "teleport"):
        raise ValueError("traversal 只能是 continuous 或 teleport")
    if intent not in ("pull", "approach"):
        raise ValueError("intent 只能是 pull 或 approach")
    if (data.get("spatial") or {}).get("model") == "graph":
        return _plan_graph_move(data, actor_id, intent, target_id=target_id,
                                max_steps=max_steps, movement_basis=movement_basis,
                                traversal=traversal, dash=dash, disengage=disengage,
                                movement_id=movement_id, destination=destination)
    side, name, unit = dnd_hub.unit_by_entity_id(data, actor_id)
    if unit is None:
        raise KeyError(f"找不到移动实体 ID: {actor_id}")
    old = dnd_hub.unit_pos(unit, data)
    budget = dnd_hub.speed_steps(unit, dash=dash) if max_steps is None else max(0, int(max_steps))
    enemy_side = _enemy_ns(side)
    candidates = []
    for enemy_name, enemy in _living_enemies(data, side):
        ep = dnd_hub.unit_pos(enemy, data)
        if old is not None and ep is not None:
            candidates.append((abs(ep - old), enemy.get("entity_id"), enemy_name, ep))
    candidates.sort(key=lambda x: (x[0], x[1] or ""))
    chosen = None
    if target_id:
        resolved = _target_by_id(data, target_id, enemy_side=enemy_side)
        if resolved:
            chosen = (target_id, resolved[0], dnd_hub.unit_pos(resolved[1], data))
        else:
            raise KeyError(f"找不到敌对目标实体 ID: {target_id}")
    elif candidates:
        _, eid, enemy_name, ep = candidates[0]
        chosen = (eid, enemy_name, ep)
    planned_destination = old
    if destination is not None:
        planned_destination = destination
    elif old is not None and chosen and chosen[2] is not None:
        target_pos = chosen[2]
        if intent == "approach":
            direction = 1 if target_pos > old else (-1 if target_pos < old else 0)
            planned_destination = old + direction * min(budget, abs(target_pos - old))
        else:
            direction = 1 if old > target_pos else -1
            planned_destination = old + direction * budget
    route = [] if old is None else [old]
    if old is not None and planned_destination != old:
        if traversal == "continuous":
            direction = 1 if planned_destination > old else -1
            allowed_destination = old + direction * min(budget, abs(planned_destination - old))
            route += list(range(old + direction, allowed_destination + direction, direction))
        else:
            route.append(planned_destination)
    if max(0, len(route) - 1) > dnd_hub.MAX_MOVE_SEGMENTS:
        raise ValueError("movement plan segments 超过 128")
    segments = []
    for i, (a, b) in enumerate(zip(route, route[1:])):
        segments.append({"seq": i, "from": a, "to": b,
                         "cost_steps": abs(b - a) if traversal == "teleport" else 1})
    spatial = data.get("spatial") or {}
    return {"movement_id": movement_id, "scene_instance_id": spatial.get("scene_instance_id"),
            "turn_token": dnd_hub.current_turn_token(data),
            "expected_revision": spatial.get("revision"), "actor_id": actor_id,
            "actor_name": name, "intent": intent,
            "target_entity_id": chosen[0] if chosen else None,
            "target_name": chosen[1] if chosen else None,
            "movement_basis": movement_basis, "traversal": traversal,
            "dash": bool(dash), "disengage": bool(disengage),
            "requested_destination": destination if destination is not None else planned_destination,
            "route": route, "segments": segments,
            "max_steps": budget}


def _lane_index(data, entity_id):
    spatial = data.get("spatial") or {}
    if spatial.get("active"):
        rec = ((spatial.get("positions") or {}).get(entity_id))
        idx = rec.get("index") if isinstance(rec, dict) else None
    else:
        unit = dnd_hub.unit_by_entity_id(data, entity_id)[2]
        idx = unit.get("pos") if isinstance(unit, dict) else None
    return idx if isinstance(idx, int) and not isinstance(idx, bool) else None


def _position_value(data, entity_id):
    unit = dnd_hub.unit_by_entity_id(data, entity_id)[2]
    locator = dnd_hub.unit_locator(unit, data)
    if not locator:
        return None
    return locator["node_id"] if locator["model"] == "graph" else locator["index"]


def _internal_locator(data, value):
    model = (data.get("spatial") or {}).get("model", "lane")
    return {"model": "graph", "node_id": value} if model == "graph" else {"model": "lane", "index": value}


def _set_position_value(data, unit, value, *, bump_revision=False, check_capacity=True):
    return dnd_hub.set_unit_locator(data, unit, _internal_locator(data, value),
                                    bump_revision=bump_revision, check_capacity=check_capacity)


def _graph_path(data, start, goal, *, mover_id=None, capacity_aware=False):
    spatial = data.get("spatial") or {}
    blocked = dnd_hub.graph_blocked_nodes(data, mover_id=mover_id) if capacity_aware else None
    return spatial_graph.shortest_path(spatial["scene_snapshot"], start, goal, blocked=blocked)


def _distance_values(data, start, goal):
    if (data.get("spatial") or {}).get("model") == "graph":
        packet = _graph_path(data, start, goal)
        return packet["steps"] * dnd_hub.GRAPH_STEP_FT if packet["status"] == "known_reachable" else None
    return abs(start - goal) * dnd_hub.SPATIAL_STEP_FT


def _initiative_ranks(data):
    return {entry.get("entity_id"): i for i, entry in enumerate((data.get("combat") or {}).get("order") or [])
            if isinstance(entry, dict) and isinstance(entry.get("entity_id"), str)}


def rank_ai_targets(data, actor_id, policy):
    """Pure stable-ID target ranking; unknown spatial distance never means attackable."""
    if policy not in dnd_hub.AI_TARGETS:
        raise ValueError("AI_PROFILE_INVALID: target policy 非法")
    side, name, actor = dnd_hub.unit_by_entity_id(data, actor_id)
    if actor is None:
        raise ValueError("AI_TARGET_MISSING: actor 不存在")
    enemy_side = _enemy_ns(side)
    actor_pos = _position_value(data, actor_id)
    step_ft = int((data.get("spatial") or {}).get("step_ft", dnd_hub.SPATIAL_STEP_FT))
    ranks = _initiative_ranks(data)
    rows = []
    for target_name, target in (data.get(enemy_side) or {}).items():
        if dnd_hub.is_dead(target) or int(target.get("hp", 0)) <= 0:
            continue
        if enemy_side == "party" and dnd_hub.is_down(target):
            continue
        eid = target.get("entity_id")
        target_pos = _position_value(data, eid)
        if actor_pos is None or target_pos is None:
            packet = {"status": "unknown", "distance_ft": None, "precision": "unknown", "band": None}
        else:
            packet = dnd_hub.distance_packet(data, actor_id, eid)
        known = packet["status"] == "known_reachable"
        attackable = bool(known and dnd_hub.can_reach(actor, target, data))
        rows.append({"entity_id": eid, "name": target_name,
                     "distance_ft": packet["distance_ft"],
                     "distance_precision": packet["precision"],
                     "attackable_now": attackable,
                     "path_status": packet["status"],
                     "hp": int(target.get("hp", 0)),
                     "initiative_rank": ranks.get(eid)})
    def common(row):
        reachable = row["path_status"] == "known_reachable"
        distance = row["distance_ft"] if row["distance_ft"] is not None else 10**12
        irank = row["initiative_rank"] if row["initiative_rank"] is not None else 10**12
        return reachable, distance, irank
    if policy == "nearest":
        rows.sort(key=lambda r: (not r["attackable_now"], not common(r)[0], common(r)[1],
                                 r["hp"], common(r)[2], r["entity_id"]))
    else:
        rows.sort(key=lambda r: (not r["attackable_now"], r["hp"], not common(r)[0],
                                 common(r)[1], common(r)[2], r["entity_id"]))
    return rows


def _preferred_steps(profile, step_ft):
    preferred = profile["preferred_range_ft"]
    lo = int(math.ceil(preferred["min"] / step_ft))
    hi = int(math.floor(preferred["max"] / step_ft))
    if lo <= hi:
        return lo, hi, "coarse"
    midpoint = (preferred["min"] + preferred["max"]) / (2 * step_ft)
    lower = math.floor(midpoint); upper = math.ceil(midpoint)
    chosen = lower if abs(lower - midpoint) <= abs(upper - midpoint) else upper
    return chosen, chosen, "coarse"


def _destination_for_window(actor_pos, target_pos, min_gap, max_gap, budget):
    gap = abs(actor_pos - target_pos)
    if min_gap <= gap <= max_gap:
        return actor_pos, "hold"
    if gap > max_gap:
        wanted = max_gap
        direction = 1 if target_pos > actor_pos else -1
        distance = gap - wanted
        return actor_pos + direction * min(budget, distance), "approach"
    # Too close: stable same-cell tie goes toward negative lane.
    direction = -1 if actor_pos <= target_pos else 1
    distance = min_gap - gap
    return actor_pos + direction * min(budget, distance), "pull"


def _guard_anchor(data, actor_id):
    runtime = (data.get("combat") or {}).get("ai_runtime") or {}
    rec = (runtime.get("actors") or {}).get(actor_id)
    anchor = rec.get("guard_anchor") if isinstance(rec, dict) else None
    if (not isinstance(anchor, dict) or anchor.get("model") != "lane"
            or isinstance(anchor.get("index"), bool) or not isinstance(anchor.get("index"), int)):
        raise ValueError("AI_GUARD_ANCHOR_MISSING: guard anchor 缺失")
    return anchor["index"]


def _graph_guard_anchor(data, actor_id):
    runtime = (data.get("combat") or {}).get("ai_runtime") or {}
    rec = (runtime.get("actors") or {}).get(actor_id)
    anchor = rec.get("guard_anchor") if isinstance(rec, dict) else None
    nodes = spatial_graph.graph_nodes((data.get("spatial") or {}).get("scene_snapshot") or {})
    if (not isinstance(anchor, dict) or set(anchor) != {"model", "node_id"}
            or anchor.get("model") != "graph" or anchor.get("node_id") not in nodes):
        raise ValueError("AI_GUARD_ANCHOR_MISSING: guard graph anchor 缺失")
    return anchor["node_id"]


def _plan_graph_ai_turn(data, actor_id, ranked_targets, allowance):
    profile = dnd_hub.effective_ai_config(data, actor_id)
    actor_node = _position_value(data, actor_id)
    budget = max(0, int(allowance.get("remaining_steps", 0)))
    nodes = spatial_graph.graph_nodes((data.get("spatial") or {})["scene_snapshot"])
    min_gap, max_gap, precision = _preferred_steps(profile, dnd_hub.GRAPH_STEP_FT)
    policy = profile["move"]
    selected = None
    destination = actor_node
    skip = None
    intent = "hold"
    candidates = [row for row in ranked_targets if row.get("path_status") == "known_reachable"]
    if actor_node is None:
        skip = "SPATIAL_ABSTRACT"
    elif policy == "flee":
        threats = [_position_value(data, row["entity_id"]) for row in candidates]
        threats = [node for node in threats if node is not None]
        reachable = []
        for exit_rec in (data["spatial"]["scene_snapshot"]["environment"]["exits"]):
            path = _graph_path(data, actor_node, exit_rec["node"], mover_id=actor_id, capacity_aware=True)
            if path["status"] != "known_reachable":
                continue
            distances = [_graph_path(data, exit_rec["node"], threat)["steps"] for threat in threats]
            reachable.append((exit_rec["priority"], -(min(distances) if distances else 0),
                              path["steps"], exit_rec["id"], path))
        if reachable:
            reachable.sort(key=lambda row: row[:4]); path = reachable[0][4]
            destination = path["route"][-1]; skip = "FLEE_EXIT_REACHED" if path["steps"] <= budget else None
        else:
            retreats = []
            for node_id in nodes:
                path = _graph_path(data, actor_node, node_id, mover_id=actor_id, capacity_aware=True)
                if path["status"] != "known_reachable" or path["steps"] > budget:
                    continue
                distances = [_graph_path(data, node_id, threat)["steps"] for threat in threats]
                retreats.append((-(min(distances) if distances else 0), -path["steps"],
                                 tuple(path["route"]), node_id))
            if retreats:
                retreats.sort(); destination = retreats[0][3]
            skip = "NO_REACHABLE_EXIT" if data["spatial"]["scene_snapshot"]["environment"]["exits"] else "NO_EXIT_RETREAT_ONLY"
        intent = "pull" if destination != actor_node else "hold"
    else:
        anchor = _graph_guard_anchor(data, actor_id) if policy == "guard" else None
        leash_nodes = set(nodes)
        if anchor is not None:
            leash_nodes = {node for node in nodes
                           if (_graph_path(data, anchor, node)["status"] == "known_reachable"
                               and _graph_path(data, anchor, node)["steps"] * dnd_hub.GRAPH_STEP_FT <= profile["guard_radius_ft"])}
            if actor_node not in leash_nodes:
                path = _graph_path(data, actor_node, anchor, mover_id=actor_id, capacity_aware=True)
                if path["status"] == "known_reachable":
                    destination = next((node for node in reversed(path["route"]) if node in leash_nodes), actor_node)
                    intent = "approach"; skip = "RETURN_TO_LEASH"
        if skip is None:
            goals = []
            for row in candidates:
                target_node = _position_value(data, row["entity_id"])
                if target_node is None:
                    continue
                per_target = []
                for node_id in leash_nodes:
                    gap = _graph_path(data, node_id, target_node)
                    path = _graph_path(data, actor_node, node_id, mover_id=actor_id, capacity_aware=True)
                    if gap["status"] != "known_reachable" or path["status"] != "known_reachable":
                        continue
                    g = gap["steps"]
                    in_window = min_gap <= g <= max_gap
                    deviation = 0 if in_window else min(abs(g - min_gap), abs(g - max_gap))
                    per_target.append((deviation, path["steps"], abs(2 * g - (min_gap + max_gap)), g,
                                       node_id, path))
                if per_target:
                    per_target.sort(key=lambda item: item[:5])
                    goals.append((row, per_target[0]))
            if goals:
                selected, goal = goals[0]
                destination = goal[4]
                intent = "hold" if destination == actor_node else ("pull" if policy == "kite" else "approach")
            else:
                skip = "NO_GUARD_TARGET" if policy == "guard" else "NO_TARGET"
                if policy == "guard" and anchor is not None:
                    destination = anchor; intent = "approach" if anchor != actor_node else "hold"
    target_id = selected.get("entity_id") if selected else None
    return {"actor_entity_id": actor_id, "target_entity_id": target_id,
            "target_policy": profile["target"], "move_policy": policy,
            "preferred_range_ft": copy.deepcopy(profile["preferred_range_ft"]),
            "goal": {"kind": "graph_node", "node_id": destination} if destination is not None else None,
            "mechanical_intent": intent, "attack_after_move": policy != "flee" and target_id is not None,
            "precision": precision, "skip_reason": skip,
            "disengage": bool(allowance.get("disengage"))}


def plan_ai_turn(data, actor_id, ranked_targets, allowance):
    """Pure lane AI planner: decision only, no budget/runtime/position mutation."""
    if (data.get("spatial") or {}).get("model") == "graph":
        return _plan_graph_ai_turn(data, actor_id, ranked_targets, allowance)
    profile = dnd_hub.effective_ai_config(data, actor_id)
    actor_pos = _lane_index(data, actor_id)
    step_ft = int((data.get("spatial") or {}).get("step_ft", dnd_hub.SPATIAL_STEP_FT))
    budget = max(0, int(allowance.get("remaining_steps", 0)))
    min_gap, max_gap, precision = _preferred_steps(profile, step_ft)
    move_policy = profile["move"]
    selected = ranked_targets[0] if ranked_targets else None
    destination = actor_pos
    intent = "hold"
    skip_reason = None

    if actor_pos is None:
        selected = None
        skip_reason = "SPATIAL_ABSTRACT"
    elif move_policy == "guard":
        anchor = _guard_anchor(data, actor_id)
        radius = profile["guard_radius_ft"] // step_ft
        leash_lo, leash_hi = anchor - radius, anchor + radius
        if actor_pos < leash_lo or actor_pos > leash_hi:
            boundary = min(max(actor_pos, leash_lo), leash_hi)
            direction = 1 if boundary > actor_pos else -1
            destination = actor_pos + direction * min(budget, abs(boundary - actor_pos))
            intent = "approach"
            selected = None
            skip_reason = "RETURN_TO_LEASH"
        else:
            feasible = []
            for row in ranked_targets:
                tp = _lane_index(data, row["entity_id"])
                if tp is None or row.get("path_status") != "known_reachable":
                    continue
                if any(dnd_hub.dist_band(abs(cell - tp)) <= dnd_hub.attack_reach(
                        dnd_hub.unit_by_entity_id(data, actor_id)[2]) for cell in range(leash_lo, leash_hi + 1)):
                    feasible.append(row)
            selected = feasible[0] if feasible else None
            if selected is None:
                direction = 1 if anchor > actor_pos else -1
                destination = actor_pos + direction * min(budget, abs(anchor - actor_pos)) if anchor != actor_pos else actor_pos
                intent = "approach" if destination != actor_pos else "hold"
                skip_reason = "NO_GUARD_TARGET"
            elif selected.get("attackable_now"):
                destination = actor_pos; intent = "hold"
            else:
                tp = _lane_index(data, selected["entity_id"])
                destination, intent = _destination_for_window(actor_pos, tp, min_gap, max_gap, budget)
                destination = min(max(destination, leash_lo), leash_hi)
    elif selected is None:
        skip_reason = "NO_TARGET"
    else:
        target_pos = _lane_index(data, selected["entity_id"])
        if target_pos is None or selected.get("path_status") != "known_reachable":
            skip_reason = "SPATIAL_ABSTRACT"
        elif move_policy == "flee":
            direction = -1 if actor_pos <= target_pos else 1
            destination = actor_pos + direction * budget
            intent = "pull"
            skip_reason = "NO_EXIT_RETREAT_ONLY"
        elif move_policy == "engage" and selected.get("attackable_now"):
            destination = actor_pos; intent = "hold"
        else:
            destination, intent = _destination_for_window(actor_pos, target_pos, min_gap, max_gap, budget)

    target_id = selected.get("entity_id") if selected else None
    attack_after = move_policy != "flee" and target_id is not None
    return {"actor_entity_id": actor_id, "target_entity_id": target_id,
            "target_policy": profile["target"], "move_policy": move_policy,
            "preferred_range_ft": copy.deepcopy(profile["preferred_range_ft"]),
            "goal": ({"kind": "lane_position", "index": destination}
                     if destination is not None else None),
            "mechanical_intent": intent, "attack_after_move": attack_after,
            "precision": precision, "skip_reason": skip_reason,
            "disengage": bool(allowance.get("disengage"))}


def ai_decision_move_plan(data, decision, allowance):
    """Convert a pure explicit goal into the canonical C path plan, still without writes."""
    actor_id = decision["actor_entity_id"]
    if (data.get("spatial") or {}).get("model") == "graph":
        goal = decision.get("goal") or {}
        destination = goal.get("node_id") if goal.get("kind") == "graph_node" else _position_value(data, actor_id)
        return plan_move(data, actor_id,
                         "pull" if decision.get("mechanical_intent") == "pull" else "approach",
                         target_id=decision.get("target_entity_id"),
                         max_steps=max(0, int(allowance.get("remaining_steps", 0))),
                         disengage=bool(allowance.get("disengage")), destination=destination)
    old = _lane_index(data, actor_id)
    goal = decision.get("goal") or {}
    destination = goal.get("index") if goal.get("kind") == "lane_position" else old
    if old is None or destination is None:
        raise ValueError("AI_SPATIAL_UNSUPPORTED: lane position 缺失")
    budget = max(0, int(allowance.get("remaining_steps", 0)))
    distance = abs(destination - old)
    if distance > budget:
        destination = old + (1 if destination > old else -1) * budget
    route = [old]
    if destination != old:
        direction = 1 if destination > old else -1
        route += list(range(old + direction, destination + direction, direction))
    intent = "pull" if decision.get("mechanical_intent") == "pull" else "approach"
    side, actor_name, actor = dnd_hub.unit_by_entity_id(data, actor_id)
    target_name = dnd_hub.unit_by_entity_id(data, decision.get("target_entity_id"))[1]
    spatial = data.get("spatial") or {}
    return {"movement_id": None, "scene_instance_id": spatial.get("scene_instance_id"),
            "turn_token": dnd_hub.current_turn_token(data),
            "expected_revision": spatial.get("revision"), "actor_id": actor_id,
            "actor_name": actor_name, "intent": intent,
            "target_entity_id": decision.get("target_entity_id"), "target_name": target_name,
            "movement_basis": "speed", "traversal": "continuous", "dash": False,
            "disengage": bool(allowance.get("disengage")),
            "requested_destination": destination, "route": route,
            "segments": [{"seq": i, "from": a, "to": b, "cost_steps": 1}
                         for i, (a, b) in enumerate(zip(route, route[1:]))],
            "max_steps": budget}


def _oa_candidates(data, mover_side, mover, old, new):
    rank = {}
    for i, entry in enumerate((data.get("combat") or {}).get("order") or []):
        if isinstance(entry, dict) and isinstance(entry.get("entity_id"), str):
            rank[entry["entity_id"]] = i
    out = []
    for name, enemy in _living_enemies(data, mover_side):
        eid = enemy.get("entity_id")
        ep = _position_value(data, eid)
        if ep is None or enemy.get("reaction_used") or not dnd_hub.can_act(enemy):
            continue
        if "致盲" in (enemy.get("conditions") or {}) or "隐形" in (mover.get("conditions") or {}):
            continue
        reach = dnd_hub.attack_reach(enemy)
        before_ft = _distance_values(data, ep, old)
        after_ft = _distance_values(data, ep, new)
        if reach >= 2:
            before_ok, after_ok = before_ft is not None, after_ft is not None
        else:
            limit = 5 if reach == 0 and (data.get("spatial") or {}).get("model") == "graph" else (
                30 if reach == 1 and (data.get("spatial") or {}).get("model") == "graph" else None)
            if limit is None:
                before_ok = dnd_hub.dist_band(abs(ep - old)) <= reach
                after_ok = dnd_hub.dist_band(abs(ep - new)) <= reach
            else:
                before_ok = before_ft is not None and before_ft <= limit
                after_ok = after_ft is not None and after_ft <= limit
        if before_ok and not after_ok:
            out.append((rank.get(eid, 10**9), eid or "", name, enemy))
    out.sort(key=lambda x: (x[0], x[1]))
    return out


def _lane_memberships(data, index):
    out = set()
    for rid, region in sorted(((data.get("spatial") or {}).get("regions") or {}).items()):
        geometry = region.get("geometry") if isinstance(region, dict) else None
        if isinstance(geometry, dict) and geometry.get("model") == "lane" and index in (geometry.get("cells") or []):
            out.add(rid)
    return out


def _position_memberships(data, value):
    if (data.get("spatial") or {}).get("model") == "lane":
        return _lane_memberships(data, value)
    out = set()
    for rid, region in sorted(((data.get("spatial") or {}).get("regions") or {}).items()):
        geometry = region.get("geometry") if isinstance(region, dict) else None
        if isinstance(geometry, dict) and geometry.get("model") == "graph" and value in (geometry.get("node_ids") or []):
            out.add(rid)
    return out


def _ledger_has(data, rid, effect_id, entity_id, group):
    entries = (((data.get("spatial") or {}).get("region_ledger") or {}).get("entries") or [])
    return any((x.get("region_id"), x.get("effect_id"), x.get("entity_id"), x.get("group"))
               == (rid, effect_id, entity_id, group) for x in entries)


def _ledger_add(data, rid, effect_id, entity_id, group):
    ledger = (data.get("spatial") or {}).get("region_ledger")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("entries"), list):
        raise ValueError("region ledger 缺失")
    if len(ledger["entries"]) >= dnd_hub.MAX_REGION_LEDGER_ENTRIES:
        raise ValueError("region ledger 已达 1024 条上限")
    ledger["entries"].append({"region_id": rid, "effect_id": effect_id,
                              "entity_id": entity_id, "group": group})


def _resolve_region_event(data, rid, event_name, entity_id):
    region = ((data.get("spatial") or {}).get("regions") or {}).get(rid)
    if not isinstance(region, dict):
        return []
    side, target_name, target = dnd_hub.unit_by_entity_id(data, entity_id)
    if target is None:
        return []
    results = []
    for effect in sorted(region.get("effects") or [], key=lambda e: e.get("id", "")):
        current = ((data.get("spatial") or {}).get("regions") or {}).get(rid)
        if current is None:
            break
        effect_id = effect.get("id")
        triggers = [x for x in effect.get("triggers") or [] if x.get("event") == event_name]
        for trigger in triggers:
            if ((data.get("spatial") or {}).get("regions") or {}).get(rid) is None:
                break
            group = trigger.get("group")
            if _ledger_has(data, rid, effect_id, entity_id, group):
                results.append({"effect_id": effect_id, "group": group,
                                "applied": False, "suppressed": "already_triggered"})
                continue
            _ledger_add(data, rid, effect_id, entity_id, group)
            if effect.get("resolver") != "spell_damage":
                raise ValueError(f"未知 region resolver: {effect.get('resolver')}")
            dr = dice.roll(effect["dice"]); amount = dr["total"]
            damage_result = apply_damage_with_followup(
                data, target_name, amount, bump_spatial_revision=False,
                target_entity_id=entity_id)
            results.append({"effect_id": effect_id, "group": group, "applied": True,
                            "dice": effect["dice"], "roll": dr["rolls"],
                            "damage": amount, "damage_type": effect.get("damage_type"),
                            "result": damage_result})
    return results


def execute_move_plan(data, plan):
    """Execute ordered segment events synchronously; caller owns the outer save/lock."""
    dnd_hub.assert_graph_write_ready(data)
    spatial = data.get("spatial") or {}
    side, name, mover = dnd_hub.unit_by_entity_id(data, plan.get("actor_id"))
    if mover is None:
        raise KeyError("移动 actor 已不存在")
    initial = _position_value(data, mover.get("entity_id"))
    if initial is None or not plan.get("route") or plan["route"][0] != initial:
        raise ValueError("movement plan 起点已失效")
    initially_occupying = not dnd_hub.is_dead(mover)
    revision_before = int(spatial.get("revision", 0))
    regions_before = json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False)
    ordered = []
    oa_all = []
    actual_segments = []
    stopped_reason = None
    seq = 0
    eligible_oa = (plan.get("traversal") == "continuous"
                   and plan.get("movement_basis") != "external"
                   and not plan.get("disengage")
                   and not mover.get("immune_opportunity_attacks"))
    for segment in plan.get("segments") or []:
        current = _position_value(data, mover.get("entity_id"))
        if current != segment["from"]:
            stopped_reason = "POSITION_CHANGED_BY_EFFECT"; break
        if spatial.get("model") == "graph":
            nodes = spatial_graph.graph_nodes(spatial.get("scene_snapshot") or {})
            destination = segment["to"]
            occupancy = dnd_hub.graph_occupancy(data, exclude_entity_id=mover.get("entity_id"))
            if destination not in nodes:
                stopped_reason = "SPATIAL_LOCATOR_INVALID"; break
            if occupancy.get(destination, 0) >= nodes[destination]["capacity"]:
                stopped_reason = "SPATIAL_CAPACITY_BLOCKED"; break
        dynamic_cap = max(0, int(mover.get("speed", dnd_hub.DEFAULT_SPEED))) // int(spatial.get("step_ft", dnd_hub.POS_STEP_FT))
        if plan.get("dash"):
            dynamic_cap *= 2
        if (plan.get("movement_basis") != "external"
                and sum(x["cost_steps"] for x in actual_segments) + segment["cost_steps"] > dynamic_cap):
            stopped_reason = "SPEED_REDUCED"; break
        if eligible_oa:
            candidates = _oa_candidates(data, side, mover, segment["from"], segment["to"])
            if candidates:
                ordered.append({"seq": seq, "event": "oa_window", "entity_id": mover.get("entity_id"),
                                "segment_seq": segment["seq"], "visibility": "abstract"}); seq += 1
            for _, reactor_id, reactor_name, reactor in candidates:
                # A previous OA may have invalidated this reactor or reach.
                fresh = _oa_candidates(data, side, mover, segment["from"], segment["to"])
                if reactor_id not in [x[1] for x in fresh]:
                    continue
                res, _ = resolve_and_apply_attack(data, reactor_name, name, want_tone=False,
                                                  bump_spatial_revision=False,
                                                  attacker_entity_id=reactor_id,
                                                  target_entity_id=mover.get("entity_id"))
                res["_oa"] = True; res["visibility"] = "abstract"
                reactor["reaction_used"] = True
                oa_all.append(res)
                ordered.append({"seq": seq, "event": "oa", "entity_id": mover.get("entity_id"),
                                "reactor_entity_id": reactor.get("entity_id"),
                                "segment_seq": segment["seq"], "result": res}); seq += 1
                if not can_continue_movement(mover):
                    stopped_reason = "oa_incapacitated"; break
            if stopped_reason:
                break
        # OA may have removed concentration-linked regions. Re-read membership now.
        before_membership = _position_memberships(data, segment["from"])
        _set_position_value(data, mover, segment["to"], bump_revision=False,
                            check_capacity=True)
        actual_segments.append({"seq": len(actual_segments), "from": segment["from"],
                                "to": segment["to"], "cost_steps": segment["cost_steps"]})
        after_membership = _position_memberships(data, segment["to"])
        transitions = []
        for rid in sorted(before_membership | after_membership):
            if rid not in before_membership:
                event_name = "enter"
            elif rid not in after_membership:
                event_name = "exit"
            else:
                event_name = "within"
            transitions.append((rid, event_name))
        for rid, event_name in transitions:
            effects = _resolve_region_event(data, rid, event_name, mover.get("entity_id"))
            ordered.append({"seq": seq, "event": event_name, "region_id": rid,
                            "entity_id": mover.get("entity_id"),
                            "segment_seq": segment["seq"], "effects": effects}); seq += 1
            if len(ordered) > dnd_hub.MAX_MOVE_EVENTS:
                raise ValueError("move ordered events 超过 1024")
            actual_pos = _position_value(data, mover.get("entity_id"))
            if actual_pos != segment["to"]:
                stopped_reason = "POSITION_CHANGED_BY_EFFECT"; break
            if not can_continue_movement(mover):
                stopped_reason = "REGION_MOVEMENT_STOPPED"; break
        if stopped_reason:
            break
    final = _position_value(data, mover.get("entity_id"))
    traversed = bool(actual_segments)
    position_changed = final != initial
    regions_after = json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False)
    region_dirty = regions_before != regions_after
    occupancy_changed = initially_occupying != (not dnd_hub.is_dead(mover))
    if traversed or region_dirty or occupancy_changed:
        dnd_hub.bump_spatial_revision(data)
    enemies = _living_enemies(data, side)
    if spatial.get("model") == "graph":
        initial_fts = [_distance_values(data, _position_value(data, enemy.get("entity_id")), initial)
                       for _, enemy in enemies if _position_value(data, enemy.get("entity_id")) is not None]
        initial_fts = [ft for ft in initial_fts if ft is not None]
        final_fts = [_distance_values(data, _position_value(data, enemy.get("entity_id")), final)
                     for _, enemy in enemies if _position_value(data, enemy.get("entity_id")) is not None]
        final_fts = [ft for ft in final_fts if ft is not None]
        to_band = lambda ft: ("贴身" if ft is not None and ft <= 5 else
                              ("近" if ft is not None and ft <= 30 else ("远" if ft is not None else "")))
        before_band = to_band(min(initial_fts) if initial_fts else None)
        after_band = to_band(min(final_fts) if final_fts else None)
    else:
        initial_gaps = [abs(enemy_pos - initial) for _, enemy in enemies
                        for enemy_pos in [dnd_hub.unit_pos(enemy, data)] if enemy_pos is not None]
        before_band = dnd_hub.band_name(min(initial_gaps) if initial_gaps else None)
        after_band = dnd_hub.band_name(_nearest_gap(data, mover, _living_enemies(data, side)))
    spent = sum(x["cost_steps"] for x in actual_segments)
    return {"name": name, "actor_entity_id": mover.get("entity_id"),
            "intent": plan.get("intent"), "dash": bool(plan.get("dash")),
            "disengage": bool(plan.get("disengage")),
            "movement_basis": plan.get("movement_basis"), "traversal": plan.get("traversal"),
            "target": plan.get("target_name"), "target_entity_id": plan.get("target_entity_id"),
            "from": initial, "to": final, "route": list(plan.get("route") or []),
            "planned_segments": list(plan.get("segments") or []),
            "actual_segments": actual_segments, "spent_steps": spent, "steps": spent,
            "ordered_events": ordered, "before": before_band, "after": after_band,
            "oa": oa_all, "traversed": traversed, "position_changed": position_changed,
            "spatial_changed": bool(traversed or region_dirty or occupancy_changed),
            "moved": position_changed, "stopped_reason": stopped_reason,
            "revision_before": revision_before,
            "revision_after": int(spatial.get("revision", revision_before))}


def _move_to(data, mover_key, new_pos, disengage=False):
    """Deprecated endpoint shim; active combat must use the C plan/execute path."""
    if (data.get("combat") or {}).get("active") or (data.get("spatial") or {}).get("active"):
        raise ValueError("DEPRECATED_MOVE_ENDPOINT: active combat must use plan_move/execute_move_plan")
    side, key = dnd_hub.find_unit(data, mover_key)
    if not key:
        raise KeyError(f"找不到移动单位: {mover_key}")
    unit = data[side][key]; old = dnd_hub.unit_pos(unit, data)
    distance = abs(new_pos - old) if old is not None else 0
    intent = "approach" if distance and new_pos > old else "pull"
    plan = plan_move(data, unit.get("entity_id"), intent, max_steps=distance,
                     disengage=disengage)
    # Override only the pure compatibility destination with a canonical route.
    if old is not None:
        direction = 1 if new_pos > old else -1
        route = [old] + (list(range(old + direction, new_pos + direction, direction)) if new_pos != old else [])
        plan["route"] = route
        plan["segments"] = [{"seq": i, "from": a, "to": b, "cost_steps": 1}
                            for i, (a, b) in enumerate(zip(route, route[1:]))]
    return execute_move_plan(data, plan)["oa"]


def combat_move(data, name, intent="pull", target=None, dash=False, disengage=False,
                steps=None, movement_basis="speed", traversal="continuous",
                target_entity_id=None, destination=None):
    """Plan and execute authoritative lane/graph movement with ordered events."""
    dnd_hub.assert_graph_write_ready(data)
    dnd_hub._ensure_entity_ids(data)
    side, key = dnd_hub.find_unit(data, name)
    if not key:
        raise KeyError(f"找不到单位: {name}")
    mover = data[side][key]
    if dnd_hub.unit_locator(mover, data) is None:
        spatial = data.get("spatial") or {}
        if ((data.get("combat") or {}).get("active") and spatial.get("active")
                and dnd_hub._spatial_schema_value(spatial) == dnd_hub.SPATIAL_SCHEMA):
            raise ValueError("spatial v3 运行态非法：移动 actor 缺少 position，拒绝补默认位置")
        if spatial.get("model") == "graph":
            raise ValueError("SPATIAL_LOCATOR_MISSING: graph actor 缺 position")
        dnd_hub.set_unit_pos(data, mover, 0, bump_revision=False)
    if target_entity_id is None and target:
        target_entity_id = dnd_hub.exact_entity_id(data, target)
        if target_entity_id is None:
            raise KeyError(f"目标显示名不是跨阵营 exact unique：{target}")
    if steps is None and (data.get("spatial") or {}).get("model") == "graph":
        budget = max(0, int(mover.get("speed", dnd_hub.DEFAULT_SPEED))) // dnd_hub.GRAPH_STEP_FT
        if dash:
            budget *= 2
    else:
        budget = dnd_hub.speed_steps(mover, dash=dash) if steps is None else max(0, int(steps))
    effective_disengage = bool(disengage) or bool(mover.get("cunning_action"))
    plan = plan_move(data, mover.get("entity_id"), intent, target_id=target_entity_id,
                     max_steps=budget, movement_basis=movement_basis,
                     traversal=traversal, dash=bool(dash),
                     disengage=effective_disengage, destination=destination)
    return execute_move_plan(data, plan)


def fmt_tone(t):
    lc = t.get("lenormand") or []
    lstr = " ".join(f"{c['en']}/{c['cn']}" for c in lc)
    return f"   调：主调[{lstr}]  副调[{t.get('astro','')}]  （物是信号·断在行动/关系，不直摆）"

def fmt_attack(res, applied=None):
    L = []
    head = f"{res['attacker']} → {res['target']}"
    if res.get("mode") == "jiaobei":
        line = f"{head}  命中=茭杯：{res.get('jiaobei')}"
        if res.get("autocrit"):
            line += "（目标麻痹·必暴翻骰）"
    else:
        line = f"{head}  {res.get('detail')} +{res.get('bonus')} = {res.get('total')} vs AC {res.get('ac')}"
        if res.get("adv_src") and not res.get("dis_src"):
            line += f" [优势:{'/'.join(res['adv_src'])}]"
        elif res.get("dis_src") and not res.get("adv_src"):
            line += f" [劣势:{'/'.join(res['dis_src'])}]"
        elif res.get("adv_src") and res.get("dis_src"):
            line += " [优劣抵消]"
        line += "  暴击！" if res.get("crit") else ("  大失败" if res.get("fumble") else (
            "  命中" if res.get("hit") else "  未中"))
        if res.get("autocrit"):
            line += "（目标麻痹·必暴）"
    if res.get("hit"):
        extra = f"（武器{res.get('weapon_roll')}" + (f" + 偷袭{res.get('sneak_roll')}" if res.get("sneak_roll") else "")
        extra += ("·" + res["scale"] if res.get("scale") else "") + "）"
        line += f"  → 伤害 {res['damage']} {extra}"
    if applied is not None:
        line += f"  ｜ {res['target']} HP → {applied}"
    ev = res.get("_event") or {}
    if ev.get("dead"):
        line += "  ☠ 目标死亡"
    elif ev.get("downed"):
        line += "  💀 目标倒地(濒死)"
    elif ev.get("death_fail"):
        line += f"  💀 死豁失败 +{ev['death_fail']}"
    L.append(line)
    cs = res.get("_conc_save")
    if cs:
        L.append(f"   ⟳ 专注豁免 d20={cs['d20']}+{cs['mod']}={cs['total']} vs DC {cs['dc']} → "
                 + ("保持专注" if cs["success"] else f"专注被打断！{cs.get('spell','')} 失效"))
    if res.get("tone"):
        L.append(fmt_tone(res["tone"]))
    return "\n".join(L)


# ── 先攻（跳过死亡单位）──
def initiative(data, *, scene_selection=None, explicit_scene_id=None,
               encounter=None, location=None):
    # Entire roster must be canonical before the first d20.  A bad later actor may
    # never invalidate already-observed initiative dice.
    # Validate the existing document before even ID maintenance: a future/bad spatial
    # runtime must not gain repair side effects merely because initiative was attempted.
    dnd_hub.assert_graph_write_ready(data)
    dnd_hub.assert_ai_mutable(data)
    if scene_selection is None:
        scene_selection = dnd_hub.resolve_spatial_scene(
            data, explicit_scene_id=explicit_scene_id,
            encounter=encounter, location=location)
    dnd_hub.preflight_scene_positions(data, scene_selection)
    dnd_hub._ensure_entity_ids(data)
    order = []
    for side in ("party", "foes"):
        for name, u in data.get(side, {}).items():
            if dnd_hub.is_dead(u):
                continue
            mod = int(u.get("init", 0)); die = dice.roll("1d20")["total"]
            order.append({"name": name, "entity_id": u.get("entity_id"),
                          "roll": die, "mod": mod, "total": die + mod, "side": side})
    order.sort(key=lambda x: (x["total"], x["mod"]), reverse=True)
    dnd_hub.set_combat_positions(data, order=order, round_no=1, turn=0,
                                 scene_selection=scene_selection)
    initialize_current_turn(data)                        # T-054C：首 actor 无 pointer transition，显式结算 start
    return order


# ── 法术 ──
def _load_spells():
    with open(os.path.join(HERE, "spells5e.json"), encoding="utf-8") as f:
        return json.load(f)

def _apply_spell_condition(data, tgt, spell, spell_name, caster_key, dc):
    specs = SPELL_CONDS.get(spell_name)
    if not specs or not tgt:
        return []
    ns, k = dnd_hub.find_unit(data, tgt)
    if not k:
        return []
    u = data[ns][k]; conc = bool(spell.get("conc")); applied = []
    for cond, save_ends, once, dmg_save in specs:
        save_spec = f"{spell.get('save')}:{dc}" if save_ends else None
        dnd_hub.set_condition(u, cond, src=spell_name, by=caster_key, conc=conc, once=once, save=save_spec,
                              by_entity_id=dnd_hub.exact_entity_id(data, caster_key),
                              dmg_save=bool(dmg_save and save_ends))
        applied.append(cond)
    return applied

_ALL_FOES = {"ALL_FOES", "全部敌", "所有敌", "全部敌人", "所有敌人"}
_ALL_PARTY = {"ALL_PARTY", "全部友", "所有友", "全队"}

def _expand_targets(data, targets):
    """把 AoE 目标令牌展开成具体单位名（Bug3b：不靠客户端从散文抠名字）。
    ALL_FOES→所有活怪；ALL_PARTY→所有站着的队友；其余原样。去重保序。"""
    out = []
    for t in targets:
        if t in _ALL_FOES:
            out += [k for k, u in data.get("foes", {}).items() if not dnd_hub.is_dead(u)]
        elif t in _ALL_PARTY:
            out += [k for k, u in data.get("party", {}).items()
                    if not dnd_hub.is_dead(u) and not dnd_hub.is_down(u)]
        else:
            out.append(t)
    seen = set(); ded = []
    for t in out:
        if t not in seen:
            seen.add(t); ded.append(t)
    return ded

def _first_sentence(text):
    """desc 效果全文 → 首句（第一行·到第一个中文句号为止），给「无机械字段」法术的降级叙述块兜底用。
    无标点/无换行 → 整段（不截断，叙述层文本一般不长）。"""
    if not text:
        return ""
    line = str(text).strip().split("\n", 1)[0]
    idx = line.find("。")
    return line[:idx + 1] if idx != -1 else line

def _target_save_mod(data, tgt, ability_en):
    """T-051③：save_mod=None 哨兵时按目标查 saves 表（SAVE_EN2CN·缺省 0，含怪无 saves 表——与旧缺省 0 逐字节同款结果）。"""
    if not tgt:
        return 0
    ns, k = dnd_hub.find_unit(data, tgt)
    if not k:
        return 0
    ability_cn = SAVE_EN2CN.get(ability_en, ability_en)
    return int((data[ns][k].get("saves") or {}).get(ability_cn, 0))


def _region_spell_spec(spell_name, spell):
    """Validate a data-driven region spell before any slot/concentration mutation."""
    meta = spell.get("region")
    if not isinstance(meta, dict):
        raise ValueError(f"{spell_name} 缺少合法 region 元数据")
    if (not isinstance(meta.get("source_key"), str) or not meta.get("source_key")
            or meta.get("resolver") != "spell_damage"
            or not isinstance(meta.get("damage_type"), str) or not meta.get("damage_type")
            or meta.get("precision_ft") != 5):
        raise ValueError(f"{spell_name} region 元数据非法或解析器未支持")
    triggers = meta.get("triggers")
    if not isinstance(triggers, list) or not triggers or len(triggers) > 16:
        raise ValueError(f"{spell_name} region triggers 非法")
    seen = set()
    for trigger in triggers:
        if (not isinstance(trigger, dict)
                or trigger.get("event") not in ("enter", "exit", "within", "turn_start", "turn_end")
                or trigger.get("scope") != "turn"
                or not isinstance(trigger.get("group"), str) or not trigger.get("group")):
            raise ValueError(f"{spell_name} region trigger 非法")
        key = (trigger["event"], trigger["group"])
        if key in seen:
            raise ValueError(f"{spell_name} region trigger 重复")
        seen.add(key)
    return meta

def cast(data, caster, spell_name, targets=None, slot=None, save_mod=None, apply=True, no_slot=False):
    dnd_hub.assert_graph_write_ready(data)
    if no_slot:
        raise ValueError("--no-slot 区域续伤入口已停用；区域效果只由路径事件/回合 phase 结算")
    SP = _load_spells()
    spell = SP.get(spell_name)
    if not spell:
        names = [k for k in SP if not k.startswith("_")]
        near = difflib.get_close_matches(spell_name, names, n=3, cutoff=0.4)
        hint = f"，你是不是想输入：{'/'.join(near)}" if near else ""
        raise KeyError(f"法术库里没有: {spell_name}（法术库共 {len(names)} 条{hint}）")
    cns, ck = dnd_hub.find_unit(data, caster)
    if not ck:
        raise KeyError(f"找不到施法者: {caster}")
    C = data[cns][ck]
    lvl = int(spell.get("level", 0))
    typ = spell.get("type")
    res = {"caster": ck, "spell": spell_name, "en": spell.get("en"), "level": lvl, "type": typ,
           "conc": bool(spell.get("conc")), "targets": []}
    raw_targets = [t for t in (targets or []) if t]
    is_zone = spell.get("target_mode") == "zone"
    zone_target_ids = []
    if is_zone and any(t in _ALL_FOES or t in _ALL_PARTY for t in raw_targets):
        raise ValueError(f"{spell_name} 是固定区域法术，不能用‘全体’；请指定当前占位者或留空")
    targets = _expand_targets(data, raw_targets)
    if is_zone and targets:
        canon = []
        for target in targets:
            eid = dnd_hub.exact_entity_id(data, target)
            zns, zk, zu = dnd_hub.unit_by_entity_id(data, eid) if eid else (None, None, None)
            if not zk or zu is None:
                raise KeyError(f"找不到区域占位者: {target}")
            if int(data[zns][zk].get("hp", 0)) <= 0:
                raise ValueError(f"{zk} 已不在场，不能作为区域占位者")
            if zk not in canon:
                canon.append(zk)
                zone_target_ids.append(eid)
        targets = canon

    region_meta = None
    if is_zone:
        region_meta = _region_spell_spec(spell_name, spell)
    if is_zone and apply and not no_slot:
        spatial = data.get("spatial") or {}
        if (not (data.get("combat") or {}).get("active") or not spatial.get("active")
                or dnd_hub._spatial_schema_value(spatial) != dnd_hub.SPATIAL_SCHEMA):
            raise ValueError(f"{spell_name} 只能在 active spatial combat 中创建区域")
        dnd_hub.assert_spatial_mutable(data)
        old_cc = C.get("concentration") if isinstance(C.get("concentration"), dict) else {}
        old_owned = {
            rid for rid in (old_cc.get("region_ids") or [])
            if isinstance((spatial.get("regions") or {}).get(rid), dict)
            and spatial["regions"][rid].get("owner_entity_id") == C.get("entity_id")
        }
        if len(spatial.get("regions") or {}) - len(old_owned) + 1 > dnd_hub.MAX_ACTIVE_REGIONS:
            raise ValueError("active regions 已达 64 个上限")

    # C2 触及门（法术·缺省 reach=2 远 → 常规射程不拦；仅单·敌目标且超触及才拒，AoE 多目标=指定区域不门控）。
    # 放在耗位前：够不到不烧法位。任一缺 pos→band=None→不拦（向后兼容）。
    if len(targets) == 1 and not is_zone:
        _tns, _tk = dnd_hub.find_unit(data, targets[0])
        if _tk and _tns == "foes":
            _band = dnd_hub.dist_band(dnd_hub.pos_gap(C, data[_tns][_tk], data))
            if _band is not None and _band > int(spell.get("reach", 2)):
                raise ValueError(f"{ck} 的 {spell_name} 够不到 {_tk}（{dnd_hub.band_name(dnd_hub.pos_gap(C, data[_tns][_tk], data))}·先移动靠近）")

    # 耗法位（仅 apply 时真扣；--no-apply 是预览，不烧位）。
    if lvl > 0 and not no_slot:
        spend = str(slot or lvl)
        sl = C.get("slots", {})
        if int(sl.get(spend, 0)) <= 0:
            raise ValueError(f"{ck} 没有 {spend} 环位了")
        res["slot_used"] = spend
        if apply:
            C.setdefault("slots", {})[spend] = int(sl[spend]) - 1

    dc = int(C.get("spell_dc", 13)); smod = int(C.get("spell_mod", 0))
    res["dc"] = dc
    # 专注：开新专注前先破旧（清旧状态）。仅 apply 落地。
    if spell.get("conc") and apply and not no_slot:
        dnd_hub.set_concentration(data, ck, spell_name, spell.get("en", ""),
                                  bump_revision=not is_zone)

    applied_str = None

    if typ == "heal":
        hr = dice.roll(spell["dice"]); amt = hr["total"] + (smod if spell.get("add_mod") else 0)
        res.update(heal=amt, roll=hr["rolls"])
        tgt = targets[0] if targets else None
        if tgt and apply:
            ns, k, u, revived = dnd_hub.heal(data, tgt, amt)
            applied_str = f"{u['hp']}/{u.get('max')}"
            res["targets"].append({"name": k, "hp": applied_str, "revived": revived})
        elif tgt:
            res["targets"].append({"name": tgt})

    elif typ == "save":
        res["save_ability"] = spell.get("save")
        for tgt in (targets or [None]):
            entry = {"name": tgt}
            mod = int(save_mod) if save_mod is not None else _target_save_mod(data, tgt, spell.get("save"))
            sdie = dice.roll("1d20")["total"]; stotal = sdie + mod; success = stotal >= dc
            entry["save"] = {"d20": sdie, "mod": mod, "total": stotal, "success": success}
            if spell.get("dice"):                # 伤害型（含 rider，如恶意嘲笑）
                dr = dice.roll(spell["dice"]); dmg = dr["total"]; entry["roll"] = dr["rolls"]
                if success:
                    dmg = dmg // 2 if spell.get("half_on_save") else 0
                entry["damage"] = dmg
                if tgt and dmg and apply:
                    ns, k, u, ev = dnd_hub.damage(data, tgt, dmg)
                    entry["name"] = k; entry["hp"] = f"{u['hp']}/{u.get('max')}"; entry["event"] = ev
                    if ev.get("cond_dmg_saves"):
                        entry["cond_saves"] = repeat_cond_saves(data, k, trigger="damage")
                if not success and apply:
                    entry["conds"] = _apply_spell_condition(data, tgt, spell, spell_name, ck, dc)
            else:                                # 控制型
                entry["effect"] = spell.get("effect", "")
                if not success and apply:
                    entry["conds"] = _apply_spell_condition(data, tgt, spell, spell_name, ck, dc)
            res["targets"].append(entry)
        single = res["targets"][0] if len(res["targets"]) == 1 else None
        if single and single.get("hp"):
            applied_str = single["hp"]

    elif spell.get("dice"):  # utility·无豁免自动伤害区
        res["effect"] = spell.get("effect", "")
        if is_zone:
            locators = []
            for eid in zone_target_ids:
                _, _, target_unit = dnd_hub.unit_by_entity_id(data, eid)
                locators.append(dnd_hub.unit_locator(target_unit, data) if target_unit else None)
            model = (data.get("spatial") or {}).get("model")
            if model == "graph":
                node_ids = [loc.get("node_id") if isinstance(loc, dict) and loc.get("model") == "graph" else None
                            for loc in locators]
                node_id = (node_ids[0] if node_ids and all(node is not None and node == node_ids[0]
                                                           for node in node_ids) else None)
                geometry = ({"model": "graph", "node_ids": [node_id], "precision": "topological"}
                            if node_id is not None else {"model": "manual"})
            else:
                positions = [loc.get("index") if isinstance(loc, dict) and loc.get("model") == "lane" else None
                             for loc in locators]
                lane_cell = (positions[0] if positions and all(p is not None and p == positions[0]
                                                               for p in positions) else None)
                geometry = ({"model": "lane", "cells": [lane_cell], "scale_ft": dnd_hub.SPATIAL_STEP_FT,
                             "precision": "coarse"}
                            if lane_cell is not None else {"model": "manual"})
            zone = {"mode": "auto" if geometry["model"] in ("lane", "graph") else "manual",
                    "anchor": "固定区域", "occupants": list(targets), "dice": spell["dice"],
                    "geometry": geometry}
            res["zone"] = dict(zone, occupants=list(zone["occupants"]))
            if apply:
                cc = data[cns][ck].get("concentration")
                if cc and cc.get("spell") == spell_name:
                    spatial = data.get("spatial") or {}
                    rid = dnd_hub.allocate_region_id(data)
                    region = {"id": rid, "kind": "spell_zone",
                              "owner_entity_id": C.get("entity_id"),
                              "source": {"key": region_meta["source_key"],
                                         "name": spell_name, "concentration": True},
                              "geometry": geometry,
                              "effects": [{"id": "damage", "type": "damage",
                                           "resolver": region_meta["resolver"],
                                           "source_spell_key": "cloud_of_daggers_2014",
                                           "source_tags": ["spell", "magical", "conjuration"],
                                           "dice": spell["dice"],
                                           "damage_type": region_meta["damage_type"],
                                           "triggers": json.loads(json.dumps(region_meta["triggers"]))}]}
                    if geometry["model"] == "manual":
                        region["manual_members"] = list(zone_target_ids)
                    spatial.setdefault("regions", {})[rid] = region
                    cc["region_ids"] = [rid]
                    res["zone"]["region_id"] = rid
                    dnd_hub.bump_spatial_revision(data)
        else:
            tgt = targets[0] if targets else None
            dr = dice.roll(spell["dice"]); dmg = dr["total"]
            res["auto_dmg"] = dmg; res["roll"] = dr["rolls"]
            if tgt and apply:
                ns, k, u, ev = dnd_hub.damage(data, tgt, dmg)
                tentry = {"name": k, "hp": f"{u['hp']}/{u.get('max')}", "damage": dmg, "event": ev}
                if ev.get("cond_dmg_saves"):
                    tentry["cond_saves"] = repeat_cond_saves(data, k, trigger="damage")
                res["targets"].append(tentry)
                applied_str = tentry["hp"]
            elif tgt:
                res["targets"].append({"name": tgt, "damage": dmg})

    elif typ is None:  # 叙述层法术（T-042·无机械 type/dice 字段的 SCC 新条目）：绝不崩，扣位/专注已在前面处理完。
        first = _first_sentence(spell.get("desc") or spell.get("effect") or "")
        res["effect"] = "效果由 GM 叙述" + (f"：{first}" if first else "")
        res["narrated"] = True
        tgt = targets[0] if targets else None
        if tgt and apply:
            ns, k = dnd_hub.find_unit(data, tgt)
            res["targets"].append({"name": k or tgt})
        elif tgt:
            res["targets"].append({"name": tgt})

    else:  # buff / utility（既有机械层：type 已声明为 buff/utility 但无 dice）
        res["effect"] = spell.get("effect", "")
        tgt = targets[0] if targets else None
        if tgt and apply:
            ns, k = dnd_hub.find_unit(data, tgt)
            if not k:
                res["targets"].append({"name": tgt})
            elif spell_name == "英雄气概":
                _, _, u = dnd_hub.add_temp(data, tgt, smod)
                dnd_hub.set_condition(u, "英雄气概", note="免疫恐惧", src=spell_name, by=ck,
                                      by_entity_id=dnd_hub.exact_entity_id(data, ck), conc=True)
                res["targets"].append({"name": k, "temp_hp": u["temp_hp"]})
            else:
                res["targets"].append({"name": k})
        elif tgt:
            res["targets"].append({"name": tgt})

    return res, applied_str

def fmt_cast(res, applied=None):
    head = f"{res['caster']} 施放 {res['spell']}" + (f"（{res['en']}）" if res.get("en") else "")
    if res.get("slot_used"):
        head += f" [耗{res['slot_used']}环]"
    parts = [head]
    if res["type"] == "heal":
        tg = res["targets"][0] if res.get("targets") else {}
        seg = f"治疗 {res['heal']} {res.get('roll')}"
        if tg.get("hp"):
            seg += f" → {tg['name']} HP {tg['hp']}" + ("（救醒）" if tg.get("revived") else "")
        parts.append(seg)
    elif res["type"] == "save":
        for e in res.get("targets", []):
            sv = e.get("save", {})
            seg = f"{e.get('name','?')} {res.get('save_ability','')}豁免 d20={sv.get('d20')}+{sv.get('mod')}={sv.get('total')} vs DC {res['dc']} → {'成功' if sv.get('success') else '失败'}"
            if e.get("damage") is not None:
                seg += f"；伤害 {e['damage']} {e.get('roll','')}"
                if e.get("hp"):
                    seg += f" → HP {e['hp']}"
                ev = e.get("event") or {}
                if ev.get("dead"):
                    seg += " ☠"
                elif ev.get("downed"):
                    seg += " 💀濒死"
            if e.get("conds"):
                seg += f"；挂状态【{'·'.join(e['conds'])}】"
            elif e.get("effect") and not sv.get("success"):
                seg += f"；{e['effect']}"
            parts.append(seg)
    elif res.get("zone"):
        occs = zone_occupants(res["zone"])
        parts.append(res.get("effect", "") + (f"；区域占位：{'、'.join(occs)}" if occs else "；区域当前无人"))
        for tg in res.get("targets", []):
            seg = f"{tg.get('name','?')} 受 {tg.get('damage')} {tg.get('roll','')}"
            if tg.get("hp"):
                seg += f" → HP {tg['hp']}"
            ev = tg.get("event") or {}
            if ev.get("dead"):
                seg += " ☠"
            elif ev.get("downed"):
                seg += " 💀濒死"
            parts.append(seg)
    else:
        tg = res["targets"][0] if res.get("targets") else {}
        seg = res.get("effect", "")
        if res.get("auto_dmg") is not None and tg.get("damage") is not None:
            seg += f"；{tg.get('name','?')} 受 {tg['damage']} {res.get('roll','')}"
            if tg.get("hp"):
                seg += f" → HP {tg['hp']}"
            ev = tg.get("event") or {}
            if ev.get("dead"):
                seg += " ☠"
            elif ev.get("downed"):
                seg += " 💀濒死"
        elif tg.get("temp_hp") is not None:
            seg += f" → {tg['name']} 临时HP {tg['temp_hp']}"
        parts.append(seg)
    if res.get("conc"):
        parts.append("⟳专注")
    return "  ｜ ".join(p for p in parts if p)


def zone_occupants(zone):
    """区域当前占位集合。兼容旧 zone.target / 单选版 zone.occupant；新 schema 用 zone.occupants。"""
    if not isinstance(zone, dict):
        return []
    if isinstance(zone.get("occupants"), list):
        raw = zone["occupants"]
    else:
        one = zone.get("occupant") if "occupant" in zone else zone.get("target")
        raw = [one] if one else []
    out = []
    for name in raw:
        if name and name not in out:
            out.append(name)
    return out


def zone_occupant(zone):
    """旧调用方兼容：返回占位集合首项；无占位返回 None。"""
    occupants = zone_occupants(zone)
    return occupants[0] if occupants else None


def set_zone_occupants(data, caster, occupants=None):
    """Legacy display-name wrapper for the actor's single manual region."""
    caster_id = dnd_hub.exact_entity_id(data, caster)
    cns, ck, caster_unit = dnd_hub.unit_by_entity_id(data, caster_id) if caster_id else (None, None, None)
    if caster_unit is None:
        raise KeyError(f"施法者名字缺失或歧义: {caster}")
    cc = caster_unit.get("concentration") or {}
    region_ids = cc.get("region_ids")
    if not isinstance(region_ids, list) or len(region_ids) != 1:
        raise ValueError(f"{ck} 当前没有可管理的常驻区域")
    rid = region_ids[0]
    entity_ids = []
    for occupant in (occupants or []):
        eid = dnd_hub.exact_entity_id(data, occupant)
        if eid is None:
            raise KeyError(f"区域占位者缺失或歧义: {occupant}")
        if eid not in entity_ids:
            entity_ids.append(eid)
    result = set_zone_members(data, rid, entity_ids)
    old_names = [dnd_hub.unit_by_entity_id(data, eid)[1] for eid in result["old_entity_ids"]]
    new_names = [dnd_hub.unit_by_entity_id(data, eid)[1] for eid in result["entity_ids"]]
    return {"caster": ck, "spell": cc.get("spell"), "region_id": rid,
            "old": old_names, "occupants": new_names, "entity_ids": result["entity_ids"],
            "anchor": "固定区域", "dice": result.get("dice"), "changed": result["changed"]}


def set_zone_members(data, region_id, entity_ids=None):
    """Replace a manual region membership set. Correction never emits enter damage."""
    dnd_hub.assert_spatial_mutable(data)
    spatial = data.get("spatial") or {}
    region = (spatial.get("regions") or {}).get(region_id)
    if not isinstance(region, dict):
        raise KeyError(f"找不到区域: {region_id}")
    if (region.get("geometry") or {}).get("model") != "manual":
        raise ValueError("ZONE_GEOMETRY_AUTHORITATIVE")
    entity_ids = list(entity_ids or [])
    if len(entity_ids) > dnd_hub.MAX_MANUAL_MEMBERS or len(entity_ids) != len(set(entity_ids)):
        raise ValueError("manual members 非法或超过 256")
    for eid in entity_ids:
        side, name, unit = dnd_hub.unit_by_entity_id(data, eid)
        if unit is None:
            raise KeyError(f"找不到区域 entity_id: {eid}")
        if dnd_hub.is_dead(unit):
            raise ValueError(f"{name} 已不在场，不能作为区域占位者")
    old = list(region.get("manual_members") or [])
    changed = old != entity_ids
    if changed:
        region["manual_members"] = list(entity_ids)
        dnd_hub.bump_spatial_revision(data)
    effect = (region.get("effects") or [{}])[0]
    return {"region_id": region_id, "old_entity_ids": old, "entity_ids": list(entity_ids),
            "changed": changed, "dice": effect.get("dice")}


def set_zone_occupant(data, caster, occupant=None):
    """旧单选调用方兼容 wrapper。"""
    return set_zone_occupants(data, caster, [occupant] if occupant else [])


def zone_ticks(data, apply=True):
    """Compatibility hook: resolve only the current actor's idempotent turn start."""
    if not apply:
        return []
    result = settle_turn_start(data)
    out = []
    for event in result.get("events") or []:
        for effect in event.get("effects") or []:
            if not effect.get("applied"):
                continue
            damage = effect.get("result") or {}
            out.append({"caster": event.get("owner_name"), "spell": event.get("spell"),
                        "target": damage.get("target"), "dice": effect.get("dice"),
                        "damage": effect.get("damage"), "roll": effect.get("roll"),
                        "hp": damage.get("hp"), "event": damage.get("event"),
                        "conc_save": damage.get("conc_save"),
                        "cond_saves": damage.get("cond_saves")})
    return out


def _turn_actor_eligible(data):
    name, side, key, unit = dnd_hub.current_combat_actor(data)
    if unit is None or dnd_hub.is_dead(unit) or dnd_hub.unit_locator(unit, data) is None:
        return name, side, key, unit, False
    return name, side, key, unit, True


def _settle_region_turn_event(data, event_name, entity_id):
    events = []
    spatial = data.get("spatial") or {}
    for rid in sorted((spatial.get("regions") or {})):
        region = (spatial.get("regions") or {}).get(rid)
        if not region or entity_id not in dnd_hub.region_occupants(data, rid):
            continue
        effects = _resolve_region_event(data, rid, event_name, entity_id)
        if effects:
            owner_side, owner_name, _ = dnd_hub.unit_by_entity_id(data, region.get("owner_entity_id"))
            events.append({"event": event_name, "region_id": rid, "entity_id": entity_id,
                           "owner_name": owner_name, "spell": (region.get("source") or {}).get("name"),
                           "effects": effects})
    return events


def settle_turn_start(data):
    """Idempotently refresh this actor's reaction and resolve start-of-turn regions."""
    dnd_hub.assert_graph_write_ready(data)
    spatial = data.get("spatial") or {}
    phase = spatial.get("turn_phase")
    if not isinstance(phase, dict):
        raise ValueError("turn_phase 缺失")
    if phase.get("start_resolved"):
        return {"applied": False, "events": [], "already_resolved": True,
                "turn_token": phase.get("turn_token"),
                "was_down_at_turn_start": phase.get("was_down_at_turn_start", False),
                "newly_downed_by_start": phase.get("newly_downed_by_start", False)}
    regions_before = json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False)
    name, side, key, unit, eligible = _turn_actor_eligible(data)
    was_down = bool(unit and (dnd_hub.is_down(unit) or int(unit.get("hp", 1)) <= 0))
    events = []
    if eligible:
        unit["reaction_used"] = False
        events = _settle_region_turn_event(data, "turn_start", unit.get("entity_id"))
    phase["start_resolved"] = True
    if regions_before != json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False):
        dnd_hub.bump_spatial_revision(data)
    now_down = bool(unit and (dnd_hub.is_down(unit) or int(unit.get("hp", 1)) <= 0))
    phase["was_down_at_turn_start"] = was_down
    phase["newly_downed_by_start"] = bool(not was_down and now_down)
    return {"applied": True, "eligible": eligible, "actor": name,
            "actor_entity_id": unit.get("entity_id") if unit else None,
            "turn_token": phase.get("turn_token"), "events": events,
            "was_down_at_turn_start": phase["was_down_at_turn_start"],
            "newly_downed_by_start": phase["newly_downed_by_start"]}


def initialize_current_turn(data):
    """Initiative's first actor has no pointer transition, so resolve it explicitly."""
    spatial = data.get("spatial") or {}
    if not isinstance(spatial.get("turn_phase"), dict):
        dnd_hub.initialize_turn_runtime(data, start_resolved=False)
    return settle_turn_start(data)


def settle_turn_end(data):
    """Idempotent deterministic end order: condition saves, then region turn_end."""
    dnd_hub.assert_graph_write_ready(data)
    spatial = data.get("spatial") or {}
    phase = spatial.get("turn_phase")
    if not isinstance(phase, dict):
        raise ValueError("turn_phase 缺失")
    if phase.get("end_resolved"):
        return {"applied": False, "condition_saves": [], "events": [],
                "already_resolved": True, "turn_token": phase.get("turn_token")}
    regions_before = json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False)
    name, side, key, unit, eligible = _turn_actor_eligible(data)
    condition_saves = (repeat_cond_saves(data, key, trigger="turn_end",
                                         bump_spatial_revision=False)
                       if eligible else [])
    events = (_settle_region_turn_event(data, "turn_end", unit.get("entity_id"))
              if eligible and unit is not None else [])
    phase["end_resolved"] = True
    if regions_before != json.dumps(spatial.get("regions") or {}, sort_keys=True, ensure_ascii=False):
        dnd_hub.bump_spatial_revision(data)
    return {"applied": True, "eligible": eligible, "actor": name,
            "turn_token": phase.get("turn_token"),
            "condition_saves": condition_saves, "events": events}


def transition_turn(data, n, before_start=None):
    """Sole mechanical turn transition shared by bridge and CLI.

    ``before_start`` is an optional read-only observation hook after the pointer/runtime
    transition and before start-of-turn mechanics.  It exists so renderers can freeze an
    exact round-closing snapshot without splitting or bypassing the mechanical pipeline.
    """
    end = settle_turn_end(data)
    combat_over = dnd_hub.combat_over(data)
    if combat_over:
        return {"advanced": False, "ended": True, "reason": combat_over,
                "turn_end": end, "turn_start": None, "wrapped": False}
    wrapped = dnd_hub.advance_combat_pointer(data, n)
    if before_start is not None:
        before_start(wrapped)
    start = settle_turn_start(data)
    combat_over_after = dnd_hub.combat_over(data)
    return {"advanced": True, "ended": bool(combat_over_after),
            "reason": combat_over_after, "turn_end": end,
            "turn_start": start, "wrapped": wrapped}


# ── CLI ──
def _pop_val(args, flag):
    if flag in args:
        i = args.index(flag); v = args[i + 1]; del args[i:i + 2]; return v
    return None

def _bardic_add(data, bard_name, total):
    """掷激励者的激励骰加进 total，扣一颗。返回 (新total, info|None)。"""
    ns, k = dnd_hub.find_unit(data, bard_name)
    if not k:
        return total, {"error": f"找不到激励者 {bard_name}"}
    b = data[ns][k].get("bardic") or {}
    if int(b.get("left", 0)) <= 0:
        return total, {"error": f"{k} 没有激励了"}
    bd = dice.roll("1" + b.get("die", "d6"))["total"]
    b["left"] = int(b["left"]) - 1
    return total + bd, {"bard": k, "die": b.get("die"), "roll": bd, "left": b["left"]}

def main():
    args = sys.argv[1:]
    as_json = "--json" in args; args = [a for a in args if a != "--json"]
    adv = "--adv" in args; dis = "--dis" in args
    sneak = "--sneak" in args; no_apply = "--no-apply" in args; no_slot = "--no-slot" in args
    want_tone = True if "--tone" in args else (False if "--no-tone" in args else "auto")
    slot = _pop_val(args, "--slot"); save_mod = _pop_val(args, "--save"); bardic = _pop_val(args, "--bardic")
    pos = [a for a in args if not a.startswith("--")]
    if not pos:
        print("用法: attack | initiative | cast | save | check | death | condsave | tone | roll （见文件头）"); return
    cmd = pos[0]
    data = dnd_hub.load()

    try:
        if cmd in {"attack", "initiative", "cast", "save", "check", "death", "condsave"}:
            dnd_hub.assert_graph_write_ready(data)
        if cmd == "attack":
            res, applied = resolve_and_apply_attack(data, pos[1], pos[2], sneak=sneak, adv=adv, dis=dis,
                                                    want_tone=want_tone, apply=not no_apply)
            dnd_hub.save(data)
            print(json.dumps(res, ensure_ascii=False) if as_json else fmt_attack(res, applied))

        elif cmd == "initiative":
            order = initiative(data); dnd_hub.save(data)
            if as_json:
                print(json.dumps({"order": order}, ensure_ascii=False))
            else:
                print("先攻序：" + "  →  ".join(f"{o['name']}({o['total']})" for o in order))

        elif cmd == "cast":
            tlist = [t.strip() for t in pos[3].split(",")] if len(pos) > 3 else None
            res, applied = cast(data, pos[1], pos[2], targets=tlist,
                                slot=slot, save_mod=(int(save_mod) if save_mod is not None else None),
                                apply=not no_apply, no_slot=no_slot)
            dnd_hub.save(data)
            print(json.dumps(res, ensure_ascii=False) if as_json else fmt_cast(res, applied))

        elif cmd in ("save", "check"):
            # 形① <修正> <DC>（数值·老式·向后兼容）｜形② <actor> <类型> [DC]（actor 感知·查表/茭杯）
            def _isint(s):
                try:
                    int(s); return True
                except (TypeError, ValueError):
                    return False
            if _isint(pos[1]):
                res = resolve_check(data, mod=int(pos[1]), dc=int(pos[2]), adv=adv, dis=dis, kind=cmd)
            else:
                dcv = int(pos[3]) if len(pos) > 3 else None
                res = resolve_check(data, actor=pos[1], key=pos[2], dc=dcv, adv=adv, dis=dis, kind=cmd)
            binfo = None
            if res.get("mode") == "d20" and bardic:                 # 激励只加 d20（茭杯无骰可加）
                nt, binfo = _bardic_add(data, bardic, res["total"]); dnd_hub.save(data)
                res["total"] = nt
                if res.get("dc") is not None:
                    res["success"] = nt >= res["dc"]
            if binfo:
                res["bardic"] = binfo
            if as_json:
                print(json.dumps(res, ensure_ascii=False))
            elif res.get("mode") == "jiaobei":
                kk = (res.get("key") or "") + ("豁免" if cmd == "save" else "检定")
                dctxt = f"（难度{res['dc']}·参考·茭杯不门控）" if res.get("dc") is not None else ""
                print(f"{res['actor']} {kk}（茭杯）：{res['jiaobei']} → {'成功' if res['success'] else '失败'}{dctxt}")
            else:
                btxt = f" +激励{binfo['die']}({binfo['roll']})" if binfo and "roll" in binfo else ""
                who = (res['actor'] + ' ') if res.get('actor') else ''
                dctxt = (f" vs DC {res['dc']} → {'成功' if res['success'] else '失败'}"
                         if res.get('dc') is not None else "（难度由 GM 据情节判）")
                print(f"{who}{res['detail']} +{res['mod']}{btxt} = {res['total']}{dctxt}")

        elif cmd == "death":
            ns, k = dnd_hub.find_unit(data, pos[1])
            if not k:
                raise KeyError(f"找不到单位: {pos[1]}")
            u = data[ns][k]
            if not dnd_hub.is_down(u):
                print(f"{k} 不在濒死状态"); return
            die = dice.roll("1d20")["total"]
            crit, fumble, success = die == 20, die == 1, die >= 10
            status = dnd_hub.record_death_save(u, success, crit=crit, fumble=fumble)
            dnd_hub.save(data)
            out = {"name": k, "d20": die, "success": success, "status": status, "death": u.get("death")}
            print(json.dumps(out, ensure_ascii=False) if as_json
                  else f"{k} 死亡豁免 d20={die} → {status}")

        elif cmd == "condsave":
            ns, k = dnd_hub.find_unit(data, pos[1])
            if not k:
                raise KeyError(f"找不到单位: {pos[1]}")
            u = data[ns][k]; cond = pos[2]; mod = int(pos[3]) if len(pos) > 3 else 0
            meta = (u.get("conditions") or {}).get(cond)
            if not isinstance(meta, dict) or not meta.get("save"):
                print(f"{k} 的「{cond}」没有可重豁免设定"); return
            dc = int(str(meta["save"]).split(":")[-1])
            die = dice.roll("1d20")["total"]; total = die + mod; ok = total >= dc
            if ok:
                dnd_hub.clear_condition(u, cond)
            dnd_hub.save(data)
            out = {"name": k, "cond": cond, "d20": die, "total": total, "dc": dc, "success": ok}
            print(json.dumps(out, ensure_ascii=False) if as_json
                  else f"{k} 「{cond}」重豁免 d20={die}+{mod}={total} vs DC {dc} → {'解除' if ok else '仍持续'}")

        elif cmd == "tone":
            t = tone()
            print(json.dumps(t, ensure_ascii=False) if as_json else fmt_tone(t))

        elif cmd == "roll":
            out = [dice.roll(s) for s in pos[1:]]
            print(json.dumps({"draws": out}, ensure_ascii=False) if as_json
                  else "  ".join(f"{r['notation']}={r['total']} {r['rolls']}" for r in out))
        else:
            print(f"未知命令: {cmd}")
    except (KeyError, ValueError, IndexError) as e:
        msg = str(e).strip("'")
        print(json.dumps({"error": msg}, ensure_ascii=False) if as_json else f"✗ {msg}")


ENGINE_GRAPH_WRITE_ENTRYPOINTS = (
    "resolve_check", "resolve_and_apply_attack", "execute_move_plan", "combat_move",
    "initiative", "cast", "settle_turn_start", "settle_turn_end",
)


def _verify_engine_graph_write_registry():
    for name in ENGINE_GRAPH_WRITE_ENTRYPOINTS:
        fn = globals().get(name)
        if fn is None or "assert_graph_write_ready" not in fn.__code__.co_names:
            raise RuntimeError(f"engine graph write registry drift: {name}")


_verify_engine_graph_write_registry()


if __name__ == "__main__":
    main()
