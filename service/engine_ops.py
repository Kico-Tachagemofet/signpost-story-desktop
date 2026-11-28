"""引擎操作：直接调 `dnd_hub` / `dnd5e`（契约 1 §2 标"沿用 / 改造"的那几条，海滩三僵尸要用的部分）。

每个操作的形状：`op(data, args, ctx) -> result(dict)`，同时往 `ctx.events` 里放引擎事件草稿（契约 2 §3.4
引擎事件族）。`data` 是宿主交来的内存状态（宿主已 deepcopy，操作失败整份丢弃），操作只改它、不落盘；
落盘与事件追加由宿主的写操作管线统一做（契约 5 §5.5 写入顺序）。

`block_text` 原样保留引擎排版块（<DND_SYS>〔…〕</DND_SYS>），叙述服务按块里的数字渲染（契约 2 §3.4）。
"""
import copy
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
if REPO not in sys.path:
    sys.path.insert(0, REPO)

import dnd5e      # noqa: E402
import dnd_hub    # noqa: E402

from .events import draft   # noqa: E402
from . import combat_arbiter, ledger_primitives as ledger, party_contract
from .ledger_primitives import EngineRule, block as blk

# Imported by the legacy combat runtime bridge. Live theater resolves the actor from the party.
PLAYER_NAME = "Ada"


class OpContext:
    """一次操作的上下文：事件草稿收集 + 宿主给的 id 分配器。"""

    def __init__(self, next_id, scene_enter=None, scene_leave=None):
        self.events = []
        self.next_id = next_id          # next_id("ck") -> "ck-0001"
        self.scene_enter = scene_enter  # scene_enter(location_id, cause) -> scene_id（宿主分配并记 scene.entered）
        self.scene_leave = scene_leave  # scene_leave(location_id, cause) -> scene_id（宿主记 scene.left）
        self.combat_intent = None

    def emit(self, type_, payload, source="engine"):
        self.events.append(draft(type_, payload, source=source))

    def combat(self, kind, lines=None, actor=None, target=None, data=None, block_text=None):
        payload = {"kind": kind, "actor": actor, "target": target, "data": data or {},
                   "block_text": block_text if block_text is not None else blk(lines or [])}
        self.emit("engine.combat", payload)


def _hp_tail(res):
    if res.get("_hp_after") is None:
        return None
    hp = res["_hp_after"]
    base = f"{res['target']} → {'毁灭/倒地' if hp <= 0 else str(hp) + 'HP'}"
    ev = res.get("_event") or {}
    if ev.get("dead"):
        base += " ☠"
    elif ev.get("downed"):
        base += " 💀濒死"
    elif ev.get("death_fail"):
        base += f" 💀死豁失败+{ev['death_fail']}"
    return base


def _conc_tail(res):
    cs = res.get("_conc_save")
    if not cs:
        return None
    return (f"{res['target']} 专注豁免 d20={cs['d20']}+{cs['mod']}={cs['total']} vs {cs['dc']} → "
            + ("保持" if cs["success"] else f"打断！{cs.get('spell') or ''}失效"))


def _cond_save_lines(saves):
    lines = []
    for cs in (saves or []):
        trig = "受伤·优势" if cs.get("trigger") == "damage" else "回合末"
        lines.append(f"{cs['name']} 重豁免（{cs['spell']}·{trig}）{cs.get('detail')}+{cs['mod']}={cs['total']} vs DC {cs['dc']} → "
                     + (("解除！" + "·".join(cs.get("cleared") or [])) if cs["success"] else "仍持续"))
        if cs.get("conc_released"):
            lines.append(f"  ⟳ {cs['conc_released']} 的 {cs['spell']} 专注解除（场上已无人受其控）")
    return lines


def _on_hit_lines(entries):
    lines = []
    for e in (entries or []):
        if e.get("exempt"):
            lines.append(f"{e['name']} 对【{e['cond']}】免疫（{e.get('race', '')}）")
            continue
        lines.append(f"{e['name']} {e.get('ability', '')}豁免 {e.get('detail')}+{e['mod']}={e['total']} vs DC {e['dc']} → "
                     + ("抵抗住了" if e["success"] else f"失败·挂【{e['cond']}】"))
    return lines


_REGION_EVENT_ZH = {
    "turn_start": "回合初",
    "turn_end": "回合末",
    "enter": "踏入",
    "exit": "离开",
    "within": "滞留",
}


def _region_turn_lines(events):
    lines = []
    for event in events or []:
        ev_label = _REGION_EVENT_ZH.get(event.get("event"), event.get("event"))
        for effect in event.get("effects") or []:
            if effect.get("suppressed"):
                continue
            result = effect.get("result") or {}
            line = (f"{event.get('spell') or '区域'} · {result.get('target') or '?'} "
                    f"{ev_label} 受 {effect.get('damage')} {effect.get('roll')}")
            if result.get("hp"):
                line += f" → HP {result['hp']}"
            lines.append(line)
            cs = result.get("conc_save")
            if cs:
                lines.append(f"{result.get('target')} 专注豁免 {cs['total']} vs {cs['dc']} → "
                             + ("保持" if cs["success"] else "打断"))
            lines += _cond_save_lines(result.get("cond_saves"))
    return lines


def _atk_lines(res):
    who, tgt = res["attacker"], res["target"]
    lines = [f"{who} 攻击 {tgt}……", f"投掷：{res.get('detail')} +{res.get('bonus')} = {res.get('total')}",
             f"{tgt} AC：{res.get('ac')}"]
    tag = "暴击！" if res.get("crit") else ("大失败" if res.get("fumble") else ("命中！" if res.get("hit") else "未中"))
    adv = ""
    if res.get("adv_src") and not res.get("dis_src"):
        adv = f"（优势:{'/'.join(res['adv_src'])}）"
    elif res.get("dis_src") and not res.get("adv_src"):
        adv = f"（劣势:{'/'.join(res['dis_src'])}）"
    elif res.get("autocrit"):
        adv = "（目标麻痹·必暴）"
    lines.append(f"结果：{res.get('total')} {'≥' if res.get('hit') else '<'} {res.get('ac')} → {tag}{adv}")
    if res.get("hit") and res.get("damage"):
        s = f"伤害：{'+'.join(map(str, res.get('weapon_roll') or []))}"
        if res.get("sneak_roll"):
            s += f" + 偷袭{'+'.join(map(str, res['sneak_roll']))}"
        lines.append(s + f" = {res['damage']}")
        lines.append(_hp_tail(res))
    lines.append(_conc_tail(res))
    lines += _cond_save_lines(res.get("_cond_saves"))
    lines += _on_hit_lines(res.get("_on_hit"))
    return lines


def _strike_lines(res):
    cup = res.get("jiaobei", "")
    lines = [f"{res.get('attacker') or 'Leon'}·偷袭（茭杯命中）……",
             f"命中（茭杯）：{cup}" + ("（目标麻痹·必暴）" if res.get("autocrit") else "")]
    if res.get("hit") and res.get("damage"):
        s = f"伤害：武器{'+'.join(map(str, res.get('weapon_roll') or []))}"
        if res.get("sneak_roll"):
            s += f" + 偷袭{'+'.join(map(str, res['sneak_roll']))}"
        if res.get("scale"):
            s += f" ·{res['scale']}"
        lines.append(s + f" = {res['damage']}")
        lines.append(_hp_tail(res))
    elif not res.get("hit"):
        lines.append("落空")
    lines.append(_conc_tail(res))
    lines += _cond_save_lines(res.get("_cond_saves"))
    lines += _on_hit_lines(res.get("_on_hit"))
    return lines


def _attack_data(res):
    return {"hit": bool(res.get("hit")), "crit": bool(res.get("crit")), "fumble": bool(res.get("fumble")),
            "damage": res.get("damage"), "hp_after": res.get("_hp_after"),
            "d20": res.get("d20"), "detail": res.get("detail"), "bonus": res.get("bonus"),
            "total": res.get("total"), "ac": res.get("ac"), "jiaobei": res.get("jiaobei"),
            "dead": bool((res.get("_event") or {}).get("dead")),
            "downed": bool((res.get("_event") or {}).get("downed"))}


def _emit_attack(ctx, res):
    """攻击结果 → engine.combat(kind=attack)；茭杯路径再加一条 jiaobei.cast（契约 2 §3.3）。"""
    if res.get("mode") == "jiaobei":
        code = next((k for k, v in dnd5e.CUPS.items() if v == res.get("jiaobei")), res.get("jiaobei"))
        ctx.emit("jiaobei.cast", {"context": "attack", "ref": None, "actor": res.get("attacker"),
                                  "code": code, "cup": res.get("jiaobei"),
                                  "success": bool(res.get("hit")), "uncertain": False})
        ctx.combat("attack", _strike_lines(res), actor=res.get("attacker"), target=res.get("target"),
                   data=_attack_data(res))
    else:
        ctx.combat("attack", _atk_lines(res), actor=res.get("attacker"), target=res.get("target"),
                   data=_attack_data(res))


# ── AI 移动额度（照桥 _ai_allowance / _consume_ai_plan）──
def _ai_allowance(data, unit, movement):
    if not isinstance(movement, dict):
        raise EngineRule("AI_RUNTIME_INVALID", "当前 actor 缺 movement runtime")
    spatial = data.get("spatial") or {}
    current_base = max(0, int(unit.get("speed", dnd_hub.DEFAULT_SPEED))) // int(spatial.get("step_ft", dnd_hub.POS_STEP_FT))
    effective_cap = min(int(movement["base_steps"]), current_base)
    remaining = max(0, effective_cap - int(movement["spent_steps"]))
    return {"actor_id": unit.get("entity_id"), "scene_instance_id": spatial.get("scene_instance_id"),
            "turn_token": movement.get("turn_token"), "expected_revision": spatial.get("revision"),
            "remaining_steps": remaining, "effective_cap_steps": effective_cap,
            "disengage": bool(movement.get("disengage_active")) or bool(unit.get("cunning_action"))}


def _consume_ai_plan(data, decision, allowance):
    spatial = data.get("spatial") or {}
    movement = spatial.get("movement")
    if not isinstance(movement, dict):
        raise EngineRule("AI_RUNTIME_INVALID", "AI allowance 对应 movement 已消失")
    actor_id = decision.get("actor_entity_id")
    _side, _name, unit = dnd_hub.unit_by_entity_id(data, actor_id)
    if unit is None or actor_id != allowance.get("actor_id") or movement.get("actor_id") != actor_id:
        raise EngineRule("AI_RUNTIME_INVALID", "AI allowance actor 已变化")
    if (spatial.get("scene_instance_id") != allowance.get("scene_instance_id")
            or movement.get("turn_token") != allowance.get("turn_token")
            or spatial.get("revision") != allowance.get("expected_revision")):
        raise EngineRule("AI_RUNTIME_INVALID", "AI allowance scene/turn/revision 已变化")
    fresh = _ai_allowance(data, unit, movement)
    for key in ("remaining_steps", "effective_cap_steps", "disengage"):
        if fresh.get(key) != allowance.get(key):
            raise EngineRule("AI_RUNTIME_INVALID", f"AI allowance {key} 已变化")
    plan = dnd5e.ai_decision_move_plan(data, decision, allowance)
    if not plan.get("segments"):
        return None
    mv = dnd5e.execute_move_plan(data, plan)
    actual = max(0, int(mv.get("spent_steps", 0)))
    if actual:
        movement["spent_steps"] += actual
        movement["accepted_move"] = True
        movement["request_count"] += 1
        if allowance.get("disengage"):
            movement["disengage_active"] = True
    current_base_after = min(int(movement["base_steps"]), max(
        0, int(unit.get("speed", dnd_hub.DEFAULT_SPEED))) // int(spatial.get("step_ft", dnd_hub.POS_STEP_FT)))
    mv["remaining_steps"] = max(0, current_base_after - int(movement["spent_steps"]))
    mv["dash_granted"] = False
    mv["disengage_active"] = bool(movement.get("disengage_active"))
    return mv


def _public_move(data, mv):
    def loc(value):
        return dnd_hub.public_locator(data, dnd5e._internal_locator(data, value))
    actual = [{"seq": s["seq"], "from": loc(s["from"]), "to": loc(s["to"]), "cost_steps": s["cost_steps"]}
              for s in (mv.get("actual_segments") or [])]
    oa_labels = [f"{oa.get('attacker', '')} 借机攻击 {oa.get('target', '')}：{'命中' if oa.get('hit') else '未中'}"
                 for oa in (mv.get("oa") or [])]
    event_labels = [f"区域 {e.get('region_id')} · {_REGION_EVENT_ZH.get(e.get('event'), e.get('event'))}"
                    for e in (mv.get("ordered_events") or [])
                    if e.get("event") in ("enter", "exit", "within")]
    public = {"schema": 1, "actor_entity_id": mv.get("actor_entity_id"), "actor_name": mv.get("name", ""),
              "request_mode": "intent", "intent": mv.get("intent"),
              "target_entity_id": mv.get("target_entity_id"), "target_name": mv.get("target"),
              "from": loc(mv.get("from")), "to": loc(mv.get("to")),
              "actual_segments": actual, "spent_steps": int(mv.get("spent_steps", 0)),
              "remaining_steps": int(mv.get("remaining_steps", 0)),
              "traversed": bool(mv.get("traversed")), "position_changed": bool(mv.get("position_changed")),
              "spatial_changed": bool(mv.get("spatial_changed", mv.get("traversed"))),
              "stopped_reason": mv.get("stopped_reason"), "before": mv.get("before", ""),
              "after": mv.get("after", ""), "dash_granted": bool(mv.get("dash_granted")),
              "disengage_active": bool(mv.get("disengage_active")),
              "oa_labels": oa_labels, "event_labels": event_labels}
    err = dnd_hub.public_move_error(public)
    if err:
        raise EngineRule("SPATIAL_STATE_INVALID", err)
    return public


def _award_combat_xp(data):
    cb = data.get("combat") or {}
    if cb.get("xp_awarded"):
        return 0
    book = None
    total_xp = 0
    for fn, fu in (data.get("foes") or {}).items():
        if not dnd_hub.is_dead(fu):
            continue
        cr = fu.get("cr")
        if cr is None:
            book = book if book is not None else dnd_hub.load_statblocks(data)
            sb = book.get(fn) or next((book[k] for k in book if fn and (fn in k or k in fn)), None)
            cr = sb.get("cr") if sb else None
        total_xp += dnd_hub.cr_to_xp(cr)
    if total_xp > 0:
        dnd_hub.award_xp(data, total_xp)
    cb["xp_awarded"] = True
    return total_xp


# ══ 操作 ══
def combat_advance(data, args, ctx):
    """逐人推进：怪物和自动角色结算，轮到能行动的手动角色即停（combat.awaiting）。
    每个机械结果一条 engine.combat；轮到谁一条 kind=turn_segment；回合翻页一条 turn_segment(boundary=round)。"""
    cb = data.get("combat", {})
    if not cb.get("active") or not cb.get("order"):
        raise EngineRule("NOT_IN_COMBAT", "不在战斗中（先 combat/begin 或 init）")
    dnd_hub.assert_spatial_mutable(data)
    dnd_hub.preflight_ai_combat(data)
    order = cb["order"]; n = len(order)
    paused_for = None; ended = False; capped = False; end_reason = None
    current_start = dnd5e.settle_turn_start(data)

    def _adv():
        nonlocal current_start
        cb.pop("theater_bonus_action", None)
        cb.pop("theater_turn", None)
        transition = dnd5e.transition_turn(data, n)
        end_hook = transition.get("turn_end") or {}
        end_lines = _cond_save_lines(end_hook.get("condition_saves")) + _region_turn_lines(end_hook.get("events"))
        if end_lines:
            ctx.combat("condition", end_lines, data={"phase": "turn_end"})
        if transition.get("wrapped"):
            ctx.combat("turn_segment", [f"第 {int(cb.get('round', 1))} 回合"], data={"boundary": "round", "round": int(cb.get("round", 1))})
        current_start = transition.get("turn_start") or {"applied": False, "events": []}
        start_lines = _region_turn_lines(current_start.get("events"))
        if start_lines:
            ctx.combat("damage", start_lines, data={"phase": "turn_start"})
        return transition

    if cb.get("awaiting"):
        cb["awaiting"] = None
        _adv()
    cap = n * 3 + 12; steps = 0
    while True:
        if steps >= cap:
            capped = True; break
        steps += 1
        end_reason = dnd_hub.combat_over(data)
        if end_reason:
            ended = True; cb["active"] = False; break
        _cur, ns, k, u = dnd_hub.current_combat_actor(data)
        if not k or dnd_hub.is_dead(u):
            _adv(); continue
        if dnd_hub.is_down(u):
            if not current_start.get("newly_downed_by_start"):
                die = dnd5e.dice.roll("1d20")["total"]
                status = dnd_hub.record_death_save(u, die >= 10, crit=die == 20, fumble=die == 1)
                ctx.combat("death_save", [f"{k} 死亡豁免……", f"d20={die} → {status}"], actor=k,
                           data={"d20": die, "status": status})
            else:
                ctx.combat("death_save", [f"{k} 在本回合开始时刚被区域伤害击倒·本回合不追加死亡豁免"], actor=k,
                           data={"skipped": True})
            _adv(); continue
        if int(u.get("hp", 0)) <= 0:
            ctx.combat("condition", [f"{k} 昏迷(稳定)·跳过"], actor=k, data={"skipped": "stable_unconscious"})
            _adv(); continue
        if not dnd_hub.can_act(u):
            ctx.combat("condition", [f"{k} 被控无法行动，跳过"], actor=k, data={"skipped": "cant_act"})
            _adv(); continue
        is_auto = ns == "foes" or party_contract.is_autonomous(data, k)
        if not is_auto:
            paused_for = k; break
        ctx.combat("turn_segment", [f"轮到 {k}"], actor=k, data={"round": int(cb.get("round", 1)), "side": ns})
        profile = dnd_hub.effective_ai_config(data, u.get("entity_id"))
        ranked = dnd5e.rank_ai_targets(data, u.get("entity_id"), profile["target"])
        movement = dnd_hub.ensure_current_movement(data)
        allowance = _ai_allowance(data, u, movement)
        decision = dnd5e.plan_ai_turn(data, u.get("entity_id"), ranked, allowance)
        mv = _consume_ai_plan(data, decision, allowance)
        if mv is not None:
            public = _public_move(data, mv)
            ctx.combat("move", actor=k, block_text=dnd_hub.receipt3_public_block(public),
                       data={"from": public.get("from"), "to": public.get("to"),
                             "spent_steps": public.get("spent_steps"), "before": public.get("before"),
                             "after": public.get("after"), "oa": public.get("oa_labels")})
        target_id = decision.get("target_entity_id")
        tns2, tgt, target_unit = dnd_hub.unit_by_entity_id(data, target_id)
        actor_side, actor_name, actor_unit = dnd_hub.unit_by_entity_id(data, u.get("entity_id"))
        legal_target = (target_unit is not None and actor_unit is not None
                        and tns2 == ("foes" if actor_side == "party" else "party")
                        and not dnd_hub.is_dead(target_unit) and int(target_unit.get("hp", 0)) > 0
                        and not (tns2 == "party" and dnd_hub.is_down(target_unit)))
        actor_locator = dnd_hub.unit_locator(actor_unit, data)
        target_locator = dnd_hub.unit_locator(target_unit, data)
        known_locator = bool(actor_locator and target_locator and actor_locator.get("model") == target_locator.get("model"))
        if (decision.get("attack_after_move") and legal_target and known_locator
                and (not cb.get("theater") or actor_unit.get("attack"))
                and dnd_hub.can_reach(actor_unit, target_unit, data) and dnd_hub.can_act(actor_unit)):
            sneak = bool((actor_unit.get("attack") or {}).get("sneak"))
            res, _ = dnd5e.resolve_and_apply_attack(data, actor_name, tgt, sneak=sneak, want_tone=False,
                                                    attacker_entity_id=actor_unit.get("entity_id"),
                                                    target_entity_id=target_id)
            _emit_attack(ctx, res)
        _adv()
    if paused_for:
        cb["awaiting"] = paused_for
    if ended:
        if end_reason == "party_down":
            cb["xp_awarded"] = True
        else:
            xp = _award_combat_xp(data)
            if xp > 0:
                ctx.combat("xp_awarded", [f"获得经验：{xp}（每人）"], data={"xp": xp})
        dropped = dnd_hub.drop_all_concentration(data)
        if dropped:
            ctx.combat("condition", ["战斗结束 · 专注解除：" + "、".join(dropped)], data={"concentration_dropped": dropped})
        dnd_hub.clear_spatial(data)
        reason_zh = {"victory": "战斗胜利", "party_down": "队伍已倒下", "abandoned": "脱离战斗"}.get(end_reason, end_reason)
        ctx.combat("combat_ended", [f"战斗结束（{reason_zh}）"], data={"reason": end_reason})
    ledger.sync_distance_bands(data)
    return {"paused_for": paused_for, "ended": ended, "reason": end_reason,
            "round": cb.get("round"), "capped": capped}


def combat_begin(data, args, ctx):
    """Begin on the shared ledger and stop at the first manual turn."""
    result = ledger.propose_encounter(data, args, ctx)
    if result.get("replayed"):
        return result
    combat = data["combat"]
    if combat.get("awaiting") is not None:
        advance = {"paused_for": combat["awaiting"], "ended": False, "reason": None,
                   "round": combat["round"], "capped": False}
    else:
        advance = combat_advance(data, {}, ctx)
    return {**result, **advance, "distance_bands": copy.deepcopy(combat.get("distance_bands") or {})}


def combat_init(data, args, ctx):
    """掷先攻开战（战斗中 fail-closed，照桥 /dnd/init 的收紧语义；不做遭遇自动匹配）。"""
    if (data.get("combat") or {}).get("active"):
        raise EngineRule("ALREADY_IN_COMBAT", "已在战斗中（先攻已排）")
    dnd_hub.prune_dead_foes(data)
    if not any(not dnd_hub.is_dead(u) for u in (data.get("foes") or {}).values()):
        raise EngineRule("NO_FOES", "场上没有活着的敌人（先 combat/begin）")
    order = dnd5e.initiative(data)
    data["combat"]["awaiting"] = None
    data["combat"]["xp_awarded"] = False
    ctx.combat("initiative", ["先攻 roll……", "  →  ".join(f"{o['name']}({o['total']})" for o in order)],
               data={"order": order, "spatial_model": (data.get("spatial") or {}).get("model")})
    return {"order": order}


def combat_end(data, args, ctx):
    """显式放弃当前战斗：只清敌人、先攻、空间 runtime，保留 HP / 资源 / 背包 / 地点 / 剧情。"""
    if args.get("confirm") != "clear_current_combat":
        raise EngineRule("CONFIRM_REQUIRED", 'confirm 必须是 "clear_current_combat"')
    combat = data.get("combat") or {}
    spatial = data.get("spatial") or {}
    removed = list((data.get("foes") or {}).keys())
    changed = bool(combat.get("active") or combat.get("order") or removed
                   or spatial.get("active") or spatial.get("positions") or spatial.get("regions"))
    dropped = []
    if changed:
        dropped = dnd_hub.drop_all_concentration(data)
        dnd_hub.clear_spatial(data)
        data["foes"] = {}
        data["combat"] = {"active": False, "round": 0, "turn": 0, "turn_seq": 0, "order": []}
        ledger.sync_distance_bands(data)
        ctx.combat("combat_ended", ["战斗清场（脱离战斗）"], data={"reason": "abandoned", "removed": removed,
                                                                        "concentration_dropped": dropped})
    return {"changed": changed, "removed": removed, "concentration_dropped": dropped}


def check(data, args, ctx, kind="check"):
    """Legacy check and save endpoints use the same ledger settlement."""
    return ledger.propose_check(data, {**args, "kind": args.get("kind", kind)}, ctx, allow_raw=True)


def save_roll(data, args, ctx):
    return check(data, {**args, "kind": "save"}, ctx, kind="save")


def attack(data, args, ctx):
    """世俗攻击 / 茭杯一刀：引擎 d20 vs AC（或茭杯）+ 条件优劣 + 落地。"""
    attacker = (args.get("attacker") or "").strip()
    target = (args.get("target") or "").strip()
    if not attacker or not target:
        raise EngineRule("ARGS", "attack 需要 attacker 与 target")
    cb = data.get("combat") or {}
    in_turn = bool(cb.get("active") and attacker == cb.get("awaiting") and attacker in (data.get("party") or {}))
    ts = _turn_state(data, attacker, create=True) if in_turn else None
    if ts is not None and ts["action_used"]:
        raise EngineRule("ACTION_ALREADY_USED", "本回合的标准动作已用，可使用附赠动作、移动或结束回合")
    try:
        res, _ = dnd5e.resolve_and_apply_attack(data, attacker, target, sneak=bool(args.get("sneak")),
                                                adv=bool(args.get("adv")), dis=bool(args.get("dis")), want_tone=False)
    except (KeyError, ValueError) as exc:
        raise EngineRule("ATTACK_REJECTED", str(exc)) from exc
    _emit_attack(ctx, res)
    out = {"attacker": res.get("attacker"), "target": res.get("target"), **_attack_data(res)}
    if ts is not None:
        ts["action_used"] = True
        unit = (data.get("party") or {}).get(attacker) or {}
        if _turn_has_remaining_economy(data, attacker, unit, None, ts):
            out["retains_turn"] = True
    return out


def move_location(data, args, ctx):
    """作者级传送：直接改当前地点（契约 1 §2 保留为作者入口；旅行 / 跳到由契约 1 §3.3 另定）。
    非战斗时可用；离开旧场景、进入新场景各一条事件（scene_id 由宿主 ctx 分配）。"""
    loc = (args.get("loc") or "").strip()
    if not loc:
        raise EngineRule("ARGS", "move 需要 loc")
    if (data.get("combat") or {}).get("active"):
        raise EngineRule("IN_COMBAT", "战斗中换地点走 combat/move（本棒未接）")
    prev = dnd_hub.get_path(data, "campaign.location") or ""
    try:
        dnd_hub.move(data, loc)
    except KeyError as exc:
        raise EngineRule("LOCATION_UNKNOWN", str(exc).strip("'")) from exc
    prev_scene = ctx.scene_leave(prev, cause="author") if prev else None
    new_scene = ctx.scene_enter(loc, cause="author")
    return {"from": prev, "to": loc, "scene_left": prev_scene, "scene_entered": new_scene}


# ══ 棒 BN · 她的回合动作（决策 §13.1）══
def _require_turn(data, name, what):
    """当前轮到 name、name 是手动角色、能行动；返回 (side, key, unit)。不满足 → EngineRule（原因可读）。"""
    cb = data.get("combat") or {}
    if not cb.get("active"):
        raise EngineRule("NOT_IN_COMBAT", "不在战斗中")
    awaiting = cb.get("awaiting")
    if not awaiting:
        raise EngineRule("NOT_YOUR_TURN", f"现在没有等人行动（引擎还在推进或战斗刚结束），不能{what}")
    if name != awaiting:
        raise EngineRule("NOT_YOUR_TURN", f"现在轮到 {awaiting}，不是 {name} 的回合，不能{what}")
    side, key = dnd_hub.find_unit(data, name)
    if not key:
        raise EngineRule("ARGS", f"找不到单位：{name}")
    unit = data[side][key]
    if side == "foes" or party_contract.is_autonomous(data, key):
        raise EngineRule("ACTOR_NOT_MANUAL", f"{key} 由引擎自动行动")
    if not dnd_hub.can_act(unit):
        raise EngineRule("ACTOR_CANNOT_ACT", f"{key} 现在无法行动")
    return side, key, unit


def _nearest_foe_id(data, mover):
    best = None
    for fname, fu in (data.get("foes") or {}).items():
        if dnd_hub.is_dead(fu) or int(fu.get("hp", 0)) <= 0:
            continue
        pk = dnd_hub.distance_packet(data, mover.get("entity_id"), fu.get("entity_id"))
        d = pk.get("distance_ft")
        rank = (0 if d is not None else 1, d if d is not None else 0, fname)
        if best is None or rank < best[0]:
            best = (rank, fu.get("entity_id"))
    return best[1] if best else None


def combat_move(data, args, ctx):
    """她的回合 · 移动（intent 模式）：approach 靠近 / pull 拉开，target 缺省最近的活敌。
    复用引擎路径规划与结算，按本回合的移动额度和灵巧动作执行。
    事件 engine.combat kind=move，块用 dnd_hub.receipt3_public_block（与桥同一渲染）。"""
    name = (args.get("name") or (data.get("combat") or {}).get("awaiting") or "").strip()
    _side, key, unit = _require_turn(data, name, "移动")
    intent = args.get("intent") or "approach"
    if intent not in ("approach", "pull"):
        raise EngineRule("INVALID_MOVE_INTENT", "intent 只能是 approach（靠近）或 pull（拉开）")
    try:
        movement = dnd_hub.ensure_current_movement(data)
    except ValueError as exc:
        raise EngineRule("SPATIAL_STATE_INVALID", str(exc)) from exc
    if not movement:
        raise EngineRule("NO_SPATIAL", "这场战斗没有空间运行态（没有距离档），不能移动")
    if unit.get("entity_id") != movement.get("actor_id"):
        raise EngineRule("NOT_YOUR_TURN", "移动者不是当前先攻 actor")
    remaining = _remaining_steps(data, unit, movement)
    if remaining <= 0:
        raise EngineRule("NO_MOVEMENT_LEFT", "本回合没有剩余移动额度")
    target = (args.get("target") or "").strip()
    if target:
        target_id = dnd_hub.exact_entity_id(data, target)
        if target_id is None:
            raise EngineRule("AMBIGUOUS_ENTITY", f"目标名不唯一或不存在：{target}")
    else:
        target_id = _nearest_foe_id(data, unit)
    try:
        plan = dnd5e.plan_move(data, unit["entity_id"], intent, target_id=target_id, max_steps=remaining,
                               dash=movement["dash_granted"], disengage=movement["disengage_active"])
        mv = dnd5e.execute_move_plan(data, plan)
    except (KeyError, ValueError) as exc:
        raise EngineRule("MOVE_REJECTED", str(exc).strip("'")) from exc
    actual = max(0, int(mv.get("spent_steps", 0) or 0))
    if actual:
        movement["spent_steps"] += actual
    movement["accepted_move"] = True
    movement["request_count"] += 1
    mv["remaining_steps"] = _remaining_steps(data, unit, movement)
    mv["dash_granted"] = movement["dash_granted"]
    mv["disengage_active"] = movement["disengage_active"]
    mv.setdefault("stopped_reason", None)
    public = _public_move(data, mv)
    ledger.sync_distance_bands(data)
    ctx.combat("move", actor=key, target=public.get("target_name"), block_text=dnd_hub.receipt3_public_block(public),
               data={"intent": intent, "from": public.get("from"), "to": public.get("to"),
                     "spent_steps": public.get("spent_steps"), "remaining_steps": public.get("remaining_steps"),
                     "before": public.get("before"), "after": public.get("after"), "oa": public.get("oa_labels")})
    ts = _turn_state(data, key, create=True)
    ts["moved"] = True
    retains = _turn_has_remaining_economy(data, key, unit, movement, ts)
    return {"actor": key, "intent": intent, "target": public.get("target_name"), "spent_steps": public.get("spent_steps"),
            "remaining_steps": public.get("remaining_steps"), "before": public.get("before"), "after": public.get("after"),
            **({"retains_turn": True} if retains else {})}


def combat_wait(data, args, ctx):
    """她的回合 · 等待 / 结束回合：仅余移动/放弃剩余动作时记一条 turn_segment，之后由宿主 combat/advance。"""
    name = (args.get("name") or (data.get("combat") or {}).get("awaiting") or "").strip()
    _side, key, _unit = _require_turn(data, name, "等待")
    rnd = int((data.get("combat") or {}).get("round", 1))
    ts = _turn_state(data, key, create=False)
    if ts["action_used"] or ts["bonus_used"] or ts["moved"]:
        ctx.combat("turn_segment", [f"{key} 结束回合"], actor=key, data={"note": "结束回合", "round": rnd, "side": "party"})
        return {"actor": key, "note": "结束回合", "round": rnd}
    ctx.combat("turn_segment", [f"{key} 等待（这一回合不行动）"], actor=key, data={"note": "等待", "round": rnd, "side": "party"})
    return {"actor": key, "note": "等待", "round": rnd}


_ABILITY_LABELS = {
    "second_wind": "回气", "action_surge": "动作如潮", "rages": "狂暴",
    "rage": "狂暴", "ki": "气", "ki_points": "气", "channel_divinity": "引导神力",
    "lay_on_hands": "圣疗", "wild_shape": "荒野形态",
}
_CUNNING = {
    "cunning_action:dash": ("灵巧动作：疾走", "本回合移动额度翻倍"),
    "cunning_action:disengage": ("灵巧动作：撤离", "本回合移动免于借机攻击"),
    "cunning_action:hide": ("灵巧动作：躲藏", "掷隐匿检定"),
}
_BUILTIN_BONUS_ABILITIES = {"bardic", "second_wind", *_CUNNING}
_BONUS_ABILITIES = {*_BUILTIN_BONUS_ABILITIES, "rage", "rages"}


def _is_bonus_spell(spec):
    if not isinstance(spec, dict):
        return False
    if spec.get("action") == "附赠" or "附赠" in str(spec.get("cast") or ""):
        return True
    return "bonus" in (str(spec.get("cast") or "") + " " + str(spec.get("action") or "")).casefold()


def _turn_state(data, actor, *, create=False):
    cb = data.get("combat")
    if not isinstance(cb, dict):
        cb = {}
    rnd = int(cb.get("round", 1) or 1)
    cur = cb.get("theater_turn")
    bonus_legacy = (cb.get("theater_bonus_action") or {}).get("actor") == actor
    valid = isinstance(cur, dict) and cur.get("actor") == actor and int(cur.get("round", 1) or 1) == rnd
    if not valid:
        cur = {
            "actor": actor,
            "round": rnd,
            "action_used": False,
            "bonus_used": bonus_legacy,
            "bonus_spell_cast": False,
            "action_leveled_spell": False,
            "moved": False,
        }
        if create and isinstance(data.get("combat"), dict):
            data["combat"]["theater_turn"] = cur
    elif bonus_legacy:
        cur["bonus_used"] = True
    return cur


def _current_movement_ro(data):
    sp = data.get("spatial") or {}
    if not ((data.get("combat") or {}).get("active") and sp.get("active")):
        return None
    try:
        return dnd_hub.ensure_current_movement(copy.deepcopy(data))
    except Exception:
        return None


def _has_usable_bonus(data, actor, unit, movement=None, turn_state=None):
    ts = turn_state if turn_state is not None else _turn_state(data, actor, create=False)
    if ts["bonus_used"]:
        return False
    for row, _, _ in _spell_choices(unit, ts).values():
        if row.get("action_cost") == "bonus" and row.get("usable"):
            if row.get("target_mode") == "foe" and dnd_hub.combat_over(data):
                continue
            return True
    mv = movement if movement is not None else _current_movement_ro(data)
    for row in _ability_choices(data, actor, unit, mv, ts).values():
        if row.get("action_cost") == "bonus" and row.get("usable"):
            return True
    return False


def _has_remaining_steps_after(data, unit, movement=None):
    mv = movement if movement is not None else _current_movement_ro(data)
    return bool(mv and _remaining_steps(data, unit, mv) > 0)


def _turn_has_remaining_economy(data, actor, unit, movement=None, turn_state=None):
    if dnd_hub.combat_over(data):
        return False
    ts = turn_state if turn_state is not None else _turn_state(data, actor, create=False)
    if not ts["action_used"]:
        return True
    if _has_usable_bonus(data, actor, unit, movement, ts):
        return True
    return _has_remaining_steps_after(data, unit, movement)
_THROWN_CONSUMABLES = {"强酸（小瓶）", "炽火胶（扁瓶）", "圣水（扁瓶）"}
_POTION_DICE = {
    name.casefold(): dice for names, dice in (
        (("治疗药水", "Potion of Healing", "healing_potion", "potion_of_healing"), "2d4+2"),
        (("高级治疗药水", "强效治疗药水", "Potion of Greater Healing", "greater_healing_potion",
          "potion_of_greater_healing"), "4d4+4"),
        (("特级治疗药水", "优质治疗药水", "Potion of Superior Healing", "superior_healing_potion",
          "potion_of_superior_healing"), "8d4+8"),
        (("至尊治疗药水", "顶级治疗药水", "Potion of Supreme Healing", "supreme_healing_potion",
          "potion_of_supreme_healing"), "10d4+20"),
    ) for name in names
}


def _remaining_steps(data, unit, movement):
    step_ft = int((data.get("spatial") or {}).get("step_ft", dnd_hub.POS_STEP_FT))
    base = min(movement["base_steps"], max(0, int(unit.get("speed", dnd_hub.DEFAULT_SPEED))) // step_ft)
    return max(0, base * (2 if movement["dash_granted"] else 1) - movement["spent_steps"])


def _action_actor(data, args, field, verb):
    name = ledger._text(args.get(field), field)
    _, key, unit = _require_turn(data, name, verb)
    return key, unit


def _theater_target_mode(mode, default):
    return mode if mode in ("foe", "ally", "any", "self", "none") else default


def _action_target(data, name, target, mode, *, other_ally=False, optional=False):
    if target is not None:
        target = ledger._text(target, "target")
    if mode in ("self", "none"):
        if target and (target != name or mode == "none"):
            raise EngineRule("TARGET_INVALID", "此动作只作用于自身" if mode == "self" else "此动作无需选择目标")
        return name if mode == "self" else None
    if target is None and mode == "ally" and not other_ally:
        return name
    if target is None and (mode == "any" or optional):
        return None
    if target is None or (other_ally and target == name):
        raise EngineRule("TARGET_INVALID", "请选择另一位队友" if other_ally else "请选择在场目标")
    sides = ("party", "foes") if mode == "any" else ("party",) if mode == "ally" else ("foes",)
    for side in sides:
        unit = (data.get(side) or {}).get(target)
        if unit is not None and not dnd_hub.is_dead(unit) and (side == "party" or unit.get("hp", 0) > 0):
            return target
    raise EngineRule("TARGET_INVALID", f"{target} 不在这个动作的目标范围内")


def _slot_sources(unit, minimum):
    sources = {int(level): "slots" for level, left in (unit.get("slots") or {}).items()
               if str(level).isdigit() and minimum <= int(level) <= 9 and int(left or 0) > 0}
    pact = unit.get("pact") or {}
    level = pact.get("level")
    if type(level) is int and minimum <= level <= 9 and pact.get("left", 0) > 0:
        sources.setdefault(level, "pact")
    return sources


def _spell_choices(unit, turn_state=None):
    library = dnd_hub.spell_lib()
    aliases = {meta["en"].casefold(): name for name, meta in library.items() if meta.get("en")}
    spells = {}
    for entry in unit.get("spells") or []:
        label = dnd_hub.spell_name(entry)
        if not isinstance(label, str) or not label.strip():
            continue
        name = aliases.get(label.casefold(), label)
        meta = library.get(name)
        declared = entry if isinstance(entry, dict) else {}
        spec = meta or declared
        level = spec.get("level")
        level = level if type(level) is int and 0 <= level <= 9 else None
        is_bonus = _is_bonus_spell(spec)
        mode = spec.get("target_mode")
        if mode not in ("foe", "ally", "any", "self"):
            kind = spec.get("type")
            if str(spec.get("range") or "").lower().startswith(("自身", "自我", "self")):
                mode = "self"
            elif kind in ("heal", "buff"):
                mode = "ally"
            elif kind in ("save", "attack") or spec.get("dice"):
                mode = "foe"
            else:
                mode = "any"
        sources = _slot_sources(unit, level or 1) if level != 0 else {}
        slots = sorted(sources)
        usable = level in (0, None) or bool(slots)
        reason = None if usable else "法术位已用完"
        if turn_state is not None and usable:
            if is_bonus and turn_state.get("bonus_used"):
                usable = False
                reason = "本回合的附赠动作已用"
            elif not is_bonus and turn_state.get("action_used"):
                usable = False
                reason = "本回合的标准动作已用"
            elif turn_state.get("bonus_spell_cast") and (level or 0) > 0:
                usable = False
                reason = "本回合已施放附赠法术（仅可再施放戏法）"
            elif turn_state.get("action_leveled_spell") and is_bonus:
                usable = False
                reason = "本回合已施放环位法术"
        row = {"name": name, "level": level, "usable": usable, "reason": reason,
               "action_cost": "bonus" if is_bonus else "action",
               "slot_levels": slots, "target_mode": mode,
               "target_optional": spec.get("target_mode") in ("zone", "all"),
               "pact_level": next((level for level, source in sources.items() if source == "pact"), None)}
        spells.setdefault(name, (row, spec, meta is not None and (
            spec.get("type") in ("heal", "save") or name == "英雄气概"
            or bool(spec.get("dice") and spec.get("type") != "attack"))))
    return spells


def _cast_choice(data, args, turn_state=None):
    actor, unit = _action_actor(data, args, "caster", "施法")
    name = ledger._text(args.get("spell"), "spell")
    ts = turn_state if turn_state is not None else _turn_state(data, actor, create=False)
    choices = _spell_choices(unit, ts)
    choice = choices.get(name)
    if choice is None:
        choice = next((entry for entry in choices.values()
                       if (entry[1].get("en") or entry[0]["name"]).casefold() == name.casefold()), None)
    if choice is None:
        raise EngineRule("SPELL_UNKNOWN", f"{actor} 的法表里没有 {name}")
    row, spec, native = choice
    name = row["name"]
    level, slot = row["level"], args.get("slot_level")
    if slot is not None and (type(slot) is not int or (slot not in row["slot_levels"] and not (slot == 0 and level in (0, None)))):
        if not row["usable"] and row.get("reason"):
            raise EngineRule("ACTION_ALREADY_USED", row["reason"])
        raise EngineRule("SLOT_UNAVAILABLE", f"{name} 无法使用 {slot} 环法术位")
    if not row["usable"]:
        code = "ACTION_ALREADY_USED" if row.get("reason") and row["reason"].startswith("本回合") else "SLOT_UNAVAILABLE"
        raise EngineRule(code, row.get("reason") or f"{actor} 没有可施放 {name} 的法术位")
    if slot is None and level is not None:
        slot = 0 if level == 0 else row["slot_levels"][0]
    target = _action_target(data, actor, args.get("target"), row["target_mode"], optional=row["target_optional"])
    return actor, unit, name, target, slot, spec, native, row["action_cost"]


def _ability_choices(data, actor, unit, movement, turn_state=None):
    rows = {}
    bonus_used = (turn_state["bonus_used"] if turn_state is not None
                  else (data["combat"].get("theater_bonus_action") or {}).get("actor") == actor)
    action_used = bool(turn_state and turn_state.get("action_used"))
    has_other_ally = any(n != actor and not dnd_hub.is_dead(u) for n, u in (data.get("party") or {}).items())

    def add(id_, name, summary, mode, *, uses=None, maximum=None, pool=None, reason=None, action_cost=None):
        is_bonus = id_ in _BONUS_ABILITIES or str(action_cost or "").lower() in ("bonus", "附赠")
        cost = "bonus" if is_bonus else "action"
        if reason is None:
            if is_bonus and bonus_used:
                reason = "本回合的附赠动作已用"
            elif not is_bonus and action_used:
                reason = "本回合的标准动作已用"
        if uses is not None and uses <= 0:
            reason = "次数已用完"
        rows[id_] = {"id": id_, "name": name, "summary": summary, "target_mode": mode,
                     "action_cost": cost,
                     "remaining": uses, "max": maximum, "pool": pool, "usable": reason is None, "reason": reason,
                     "accepts_text": id_ not in _BUILTIN_BONUS_ABILITIES}

    bardic = unit.get("bardic") or {}
    if bardic:
        add("bardic", "诗人激励", f"给予一颗 {bardic.get('die', 'd6')} 激励骰", "ally",
            uses=bardic.get("left", 0), maximum=bardic.get("max"),
            reason=None if has_other_ally else "没有其他队友可使用")
    if unit.get("cunning_action") is True:
        for id_, (name, summary) in _CUNNING.items():
            reason = "本场没有距离档" if movement is None and id_ != "cunning_action:hide" else None
            add(id_, name, summary, "none", reason=reason)
    pools = unit.get("pools") or {}
    for id_, pool in pools.items():
        if not isinstance(pool, dict) or id_ in rows:
            continue
        name = pool.get("name") or _ABILITY_LABELS.get(id_) or id_
        summary = "以 1d10 + 等级恢复生命" if id_ == "second_wind" else pool.get("summary") or ""
        default = "self" if id_ in ("second_wind", "rages", "rage", "wild_shape") else "none"
        mode = default if id_ == "second_wind" else _theater_target_mode(pool.get("target_mode"), default)
        add(id_, name, summary, mode, uses=pool.get("left", 0), maximum=pool.get("max"), pool=id_,
            action_cost=pool.get("action_cost"))
    card = unit.get("combat_card") or {}
    features = card.get("active_features") or card.get("features") or []
    if isinstance(features, dict):
        features = [dict(row, id=key) if isinstance(row, dict) else {"id": key, "name": row}
                    for key, row in features.items()]
    for feature in features:
        if isinstance(feature, str):
            feature = {"id": feature, "name": feature}
        if not isinstance(feature, dict) or feature.get("active") is False:
            continue
        if "active_features" not in card and not feature.get("active"):
            continue
        id_ = feature.get("id") or feature.get("name")
        if not id_ or id_ in rows:
            continue
        pool = feature.get("pool")
        uses = (pools.get(pool) or {}).get("left", 0) if pool else None
        add(id_, feature.get("name") or id_, feature.get("summary") or "", _theater_target_mode(feature.get("target_mode"), "none"),
            uses=uses, maximum=(pools.get(pool) or {}).get("max"), pool=pool,
            action_cost=feature.get("action_cost"))
    return rows


def _ordinary_slots(unit):
    """Engine writes use JSON's string slot keys."""
    slots = unit.get("slots")
    if isinstance(slots, dict) and any(type(level) is int for level in slots):
        unit["slots"] = {str(level): left for level, left in slots.items()}


def _ability_choice(data, args, turn_state=None, *, mutate_movement=False):
    actor, unit = _action_actor(data, args, "actor", "使用技能")
    id_ = ledger._text(args.get("ability_id"), "ability_id")
    ts = turn_state if turn_state is not None else _turn_state(data, actor, create=False)
    try:
        movement = (dnd_hub.ensure_current_movement(data)
                    if mutate_movement and id_ in _CUNNING and id_ != "cunning_action:hide"
                    else _current_movement_ro(data))
    except ValueError as exc:
        raise EngineRule("SPATIAL_STATE_INVALID", str(exc)) from exc
    row = _ability_choices(data, actor, unit, movement, ts).get(id_)
    if row is None or not row["usable"]:
        raise EngineRule("ABILITY_UNAVAILABLE", row["reason"] if row else f"{actor} 没有这个技能")
    target = _action_target(data, actor, args.get("target"), row["target_mode"], other_ally=id_ == "bardic")
    return actor, unit, row, target, movement


def _inventory_choices(data, unit, turn_state=None):
    gear = dnd_hub.equipment_lib()
    action_used = bool(turn_state and turn_state.get("action_used"))
    for inventory in (unit.get("owned_items") or (), (data.get("inventory") or {}).get("items") or {}):
        entries = inventory.items() if isinstance(inventory, dict) else enumerate(inventory)
        for key, value in entries:
            info = value if isinstance(value, dict) else {}
            name = info.get("label") or info.get("name") or (key if isinstance(key, str) else None)
            count_key = next((k for k in ("quantity", "数量", "count", "qty") if k in info), None)
            count = info[count_key] if count_key else value
            if not isinstance(name, str) or not name or type(count) is not int or count <= 0:
                continue
            potion = _POTION_DICE.get(name.casefold()) or _POTION_DICE.get(str(info.get("key", "")).casefold())
            kind = info.get("kind")
            reusable = kind in ("tool", "weapon", "armor", "equipment") or any(
                name in (gear.get(category) or {}) for category in ("weapons", "armor", "tools"))
            usable = (bool(potion) or not reusable) and not action_used
            reason = "本回合的标准动作已用" if (bool(potion) or not reusable) and action_used else ("这是可重复使用的装备" if not (bool(potion) or not reusable) else None)
            consumable = (gear.get("gear") or {}).get(name) or {}
            default = "ally" if potion else "foe" if name in _THROWN_CONSUMABLES else "self"
            mode = default if potion else _theater_target_mode(info.get("target_mode"), default)
            row = {"name": name, "quantity": count, "usable": usable, "target_mode": mode,
                   "action_cost": "action", "reason": reason}
            detail = info.get("description") or info.get("summary") or consumable.get("desc") or ""
            yield row, (info, count_key) if count_key else (inventory, key), potion, detail


def _item_choice(data, args, turn_state=None):
    actor, unit = _action_actor(data, args, "actor", "使用物品")
    item = ledger._text(args.get("item"), "item")
    ts = turn_state if turn_state is not None else _turn_state(data, actor, create=False)
    matching = [entry for entry in _inventory_choices(data, unit, ts) if entry[0]["name"] == item]
    choice = next((entry for entry in matching if entry[0]["usable"]), None)
    if choice is None:
        reason = matching[0][0]["reason"] if matching and matching[0][0].get("reason") else None
        raise EngineRule("ITEM_UNAVAILABLE", reason or f"没有可用的 {item}")
    row, holder, potion, detail = choice
    target = _action_target(data, actor, args.get("target"), row["target_mode"])
    return actor, row, target, holder, potion, detail


def theater_action_prompt(data, op, args):
    """Describe an unsupported selected action using the arbiter's existing input contract."""
    if op == "combat/freeform":
        text = ledger._text(args.get("action_text"), "action_text")
        target = _action_target(data, args.get("actor"), args.get("target"), "any")
        if target:
            args = {**args, "action_text": f"{text}\n指定目标：{target}"}
        return combat_arbiter.request_input(data, args)
    if op == "combat/cast":
        actor, unit, name, target, slot, spec, native, _ = _cast_choice(data, args)
        if native:
            return None
        text = f"施放 {name}。{spec.get('desc') or spec.get('effect') or ''}"
        text += (f" 本次已选择 {slot} 环，由引擎结算法术位。" if slot is not None else
                 f" 法术环位未登记。请在 effect.slot_level_cost 写明此次施法环位，戏法填 0。契约法术位：{unit.get('pact') or {}}。")
    elif op == "combat/ability":
        # Movement may initialize its turn ledger, so leave preparation read-only.
        id_ = args.get("ability_id")
        actor, _ = _action_actor(data, args, "actor", "使用技能")
        if isinstance(id_, str) and id_ in _BUILTIN_BONUS_ABILITIES:
            _ability_choice(data, args)
            return None
        actor, _, row, target, _ = _ability_choice(data, args)
        text = f"使用 {row['name']}。{row['summary']} {args.get('text') or ''}"
        if row["pool"]:
            text += f" 使用角色资源池 {row['pool']}。"
    elif op == "combat/use_item":
        actor, row, target, _, potion, detail = _item_choice(data, args)
        if potion:
            return None
        text = f"消耗 {row['name']} ×1。{detail}"
    else:
        return None
    if target:
        text += f" 作用目标：{target}。"
    return combat_arbiter.request_input(data, {"actor": actor, "action_text": text})


def combat_freeform(data, args, ctx):
    actor = args.get("actor")
    if ctx.combat_intent is not None and (target := args.get("target")):
        target = _action_target(data, actor, target, "any")
        intent = ctx.combat_intent
        if intent["intent_kind"] == "combat_effect":
            ctx.combat_intent = {**intent, "effect": {**intent["effect"], "targets": [target]}}
    replay = combat_arbiter.replay(data, args)
    if replay is not None:
        return replay
    cb = data.get("combat") or {}
    in_turn = bool(cb.get("active") and actor and actor == cb.get("awaiting") and actor in (data.get("party") or {}))
    intent_kind = "combat_effect" if "effect" in args else (ctx.combat_intent or {}).get("intent_kind")
    ts = _turn_state(data, actor, create=True) if (in_turn and intent_kind != "narrative_only") else None
    if ts is not None and ts["action_used"]:
        raise EngineRule("ACTION_ALREADY_USED", "本回合的标准动作已用，可使用附赠动作、移动或结束回合")
    result = dict(combat_arbiter.execute(data, args, ctx))
    if ts is not None:
        result.pop("retains_turn", None)
        ts["action_used"] = True
        unit = (data.get("party") or {}).get(actor) or {}
        if _turn_has_remaining_economy(data, actor, unit, None, ts):
            result["retains_turn"] = True
    return result


def _settle_selected(data, ctx, actor, label, target, *, slot=None, pool=None):
    intent = ctx.combat_intent
    if intent is None:
        raise EngineRule("ARBITER_INTENT", f"{label} 需要宿主裁定")
    effect = {**intent.get("effect", {}), "actor": actor, "label": label}
    effect.pop("slot_level_cost", None)
    effect.pop("resource_cost", None)
    unit = data["party"][actor]
    if slot:
        source = _slot_sources(unit, slot).get(slot)
        if not source:
            raise EngineRule("SLOT_UNAVAILABLE", f"{actor} 没有 {slot} 环法术位")
        if source == "slots":
            _ordinary_slots(unit)
            effect["slot_level_cost"] = slot
        else:
            pool = "pact"
    if pool:
        requested = intent.get("effect", {}).get("resource_cost")
        amount = requested.get("amount", 1) if isinstance(requested, dict) and requested.get("name") == pool and pool != "pact" else 1
        effect["resource_cost"] = {"name": pool, "amount": amount}
    if intent["intent_kind"] == "combat_effect":
        if target:
            effect["targets"] = [target]
        result = ledger.apply_combat_effect(data, effect, ctx)
        if slot and pool == "pact":
            result["pact_level"] = slot
        if pool:
            result["resource_label"] = _ABILITY_LABELS.get(pool, pool)
    else:
        result = dict(combat_arbiter.execute(data, {"actor": actor}, ctx))
        result.pop("retains_turn", None)
        base_line = f"{actor} · {label}" + (f" → {target}" if target else "")
        if intent["intent_kind"] == "narrative_only":
            ctx.combat("action_applied", [f"{base_line}（仅叙事表现，未消耗法术位或资源）"],
                       actor=actor, target=target, data={"label": label, "narrative_only": True})
            result["narrative_only"] = True
            return result
        # An intelligible action can use a resource even when it changes no HP or condition.
        spent = {}
        if effect.get("slot_level_cost"):
            unit["slots"][str(slot)] -= 1
            spent["slot_level_cost"] = slot
        if pool:
            holder, key, charge = ledger._resource_charge(unit, effect["resource_cost"])
            holder[key] = charge["remaining"]
            spent["resource_cost"] = charge
            spent["resource_label"] = _ABILITY_LABELS.get(pool, pool)
            if slot and pool == "pact":
                spent["pact_level"] = slot
        lines = [base_line]
        if spent.get("slot_level_cost"):
            lines.append(f"消耗 {slot} 环法术位 ×1")
        if pool:
            lines.append(f"消耗 {f'{slot} 环契约位' if pool == 'pact' else pool} ×1")
        ctx.combat("action_applied", lines, actor=actor, target=target, data={"label": label, **spent})
        result.update(spent)
    return result


def combat_cast(data, args, ctx):
    actor, _, _name, _, _, _, _, _ = _cast_choice(data, args)
    ts = _turn_state(data, actor, create=True)
    actor, unit, name, target, slot, spec, native, action_cost = _cast_choice(data, args, ts)
    if not native:
        if slot is None:
            slot = (ctx.combat_intent or {}).get("effect", {}).get("slot_level_cost")
            if type(slot) is not int or not 0 <= slot <= 9:
                raise EngineRule("SPELL_LEVEL_UNKNOWN", f"{name} 的环位未能确定，请在法术选择中指定")
        result = _settle_selected(data, ctx, actor, f"施放 {name}", target, slot=slot)
    else:
        pact = bool(slot and _slot_sources(unit, slot).get(slot) == "pact")
        slots_present, slots = "slots" in unit, unit.get("slots")
        if pact:
            unit["slots"] = {str(slot): unit["pact"]["left"]}
        elif slot:
            _ordinary_slots(unit)
        before = (data["party"].get(target) or {}).get("hp")
        targets = [target] if target else ["ALL_FOES"] if spec.get("target_mode") == "all" else []
        try:
            result, applied = dnd5e.cast(data, actor, name, targets, slot=slot)
        except (KeyError, ValueError) as exc:
            raise EngineRule("SPELL_REJECTED", str(exc).strip("'")) from exc
        finally:
            if pact:
                if slots_present:
                    unit["slots"] = slots
                else:
                    unit.pop("slots", None)
        if pact:
            unit["pact"]["left"] -= 1
            result["slot_source"] = "pact"
        if before is not None and result.get("heal") is not None:
            result["healed"] = data["party"][target]["hp"] - before
        lines = dnd5e.fmt_cast(result, applied).split("  ｜ ")
        if pact:
            lines[0] = lines[0].replace(f"耗{slot}环", f"耗{slot}环契约位")
        ctx.combat("cast", lines, actor=actor, target=target, data=result)
    result = dict(result)
    result.pop("retains_turn", None)
    if action_cost == "bonus":
        ts["bonus_used"] = True
        ts["bonus_spell_cast"] = True
        data["combat"]["theater_bonus_action"] = {"actor": actor, "spell": name}
    else:
        ts["action_used"] = True
        ts["action_leveled_spell"] = bool(slot and slot > 0)
    if _turn_has_remaining_economy(data, actor, unit, None, ts):
        result["retains_turn"] = True
    return result


def combat_ability(data, args, ctx):
    actor_name, _ = _action_actor(data, args, "actor", "使用技能")
    ts = _turn_state(data, actor_name, create=True)
    actor, unit, row, target, movement = _ability_choice(data, args, ts, mutate_movement=True)
    id_, label = row["id"], row["name"]
    is_bonus = row.get("action_cost") == "bonus"
    if id_ not in _BUILTIN_BONUS_ABILITIES:
        result = dict(_settle_selected(data, ctx, actor, label, target, pool=row["pool"]))
        result.pop("retains_turn", None)
        if is_bonus:
            ts["bonus_used"] = True
            data["combat"]["theater_bonus_action"] = {"actor": actor, "ability_id": id_}
        else:
            ts["action_used"] = True
        if _turn_has_remaining_economy(data, actor, unit, movement, ts):
            result["retains_turn"] = True
        return result
    turn = {"actor": actor, "ability_id": id_}
    result = {"actor": actor, "label": label, "target": target}
    lines = [f"{actor} · {label}" + (f" → {target}" if target else "")]
    if id_ == "second_wind":
        fighter_level = next((entry.get("level") for entry in (unit.get("build") or {}).get("classes") or []
                              if entry.get("class") == "Fighter"), None)
        level = fighter_level or dnd_hub.char_level(data, actor)
        result = dict(ledger.apply_combat_effect(data, {"actor": actor, "label": label, "targets": [actor],
            "heal_dice": f"1d10+{level}", "resource_cost": {"name": id_, "amount": 1}}, ctx))
        result["resource_label"] = label
    elif id_ == "bardic":
        holder, key, cost = ledger._resource_charge(unit, {"name": "bardic", "amount": 1})
        holder[key] = cost["remaining"]
        die = unit["bardic"].get("die") or "d6"
        data["party"][target]["inspiration"] = {"die": die, "source": actor}
        result.update(die=die, resource_cost=cost)
        lines.append(f"{target} 获得 {die} 激励骰，{actor} 剩余 {cost['remaining']} 次")
    elif id_ == "cunning_action:dash":
        movement["dash_granted"] = True
        result["remaining_steps"] = _remaining_steps(data, unit, movement)
        lines.append(f"本回合还可移动 {result['remaining_steps']} 步")
    elif id_ == "cunning_action:disengage":
        movement["disengage_active"] = True
        lines.append("本回合移动免于借机攻击")
    else:
        die = dnd5e.dice.roll("1d20")["total"]
        mod = int((unit.get("skills") or {}).get("隐匿", (unit.get("abilities") or {}).get("敏捷", 0)))
        result.update(d20=die, mod=mod, total=die + mod)
        turn["stealth"] = result["total"]
        lines.append(f"隐匿 d20={die} {mod:+d} = {result['total']}")
    data["combat"]["theater_bonus_action"] = turn
    ts["bonus_used"] = True
    if id_ != "second_wind":
        ctx.combat("ability", lines, actor=actor, target=target, data=result)
    result.pop("retains_turn", None)
    if _turn_has_remaining_economy(data, actor, unit, movement, ts):
        result["retains_turn"] = True
    return result


def combat_use_item(data, args, ctx):
    actor_name, _ = _action_actor(data, args, "actor", "使用物品")
    ts = _turn_state(data, actor_name, create=True)
    actor, row, target, (holder, key), potion, _ = _item_choice(data, args, ts)
    name = row["name"]
    label = f"使用 {name}"
    if potion:
        result = ledger.apply_combat_effect(data, {"actor": actor, "label": label, "targets": [target],
                                                 "heal_dice": potion}, ctx)
    else:
        result = _settle_selected(data, ctx, actor, label, target)
    result = dict(result)
    result.pop("retains_turn", None)
    if potion or not result.get("narrative_only"):
        left = row["quantity"] - 1
        holder[key] = left
        spent = {"name": name, "amount": 1, "remaining": left}
        ctx.combat("item_spent", [f"{actor} 消耗 {name} ×1，余 {left}"], actor=actor, data=spent)
        result["item_spent"] = spent
    ts["action_used"] = True
    unit = (data.get("party") or {}).get(actor) or {}
    if _turn_has_remaining_economy(data, actor, unit, None, ts):
        result["retains_turn"] = True
    return result


OPS = {
    "combat/begin": combat_begin,
    "combat/advance": combat_advance,
    "combat/end": combat_end,
    "combat/move": combat_move,
    "combat/wait": combat_wait,
    "combat/cast": combat_cast,
    "combat/ability": combat_ability,
    "combat/use_item": combat_use_item,
    "init": combat_init,
    "check": check,
    "save": save_roll,
    "attack": attack,
    "move": move_location,
    "primitive/propose_check": ledger.propose_check,
    "primitive/propose_encounter": ledger.propose_encounter,
    "primitive/apply_combat_effect": ledger.apply_combat_effect,
    "primitive/record_fact": ledger.record_fact,
    "combat/freeform": combat_freeform,
}
OP_NAMES = tuple(OPS)

# 宿主内部操作：run_engine_op 可执行，不进 OPS，因而不能从 /dnd/<op> 调用。
INTERNAL_OPS = {}


# ══ 只读切片（契约 1 §3.9）══
def _current(data):
    """`{round, actor}`：先攻指针当前那位；不在战斗中为 null。"""
    cb = data.get("combat") or {}
    if not cb.get("active"):
        return None
    try:
        name = dnd_hub.current_combat_actor(data)[0]
    except Exception:
        name = None
    return {"round": int(cb.get("round", 0) or 0), "actor": name or cb.get("awaiting")}


def distance_from(data, frm, to):
    """引擎给的距离档（dnd_hub.distance_packet）：`{band, band_name, distance_ft, status}`；没有空间运行态为 null。"""
    sp = data.get("spatial") or {}
    if not ((data.get("combat") or {}).get("active") and sp.get("active")):
        return None
    try:
        a = dnd_hub.exact_entity_id(data, frm)
        b = dnd_hub.exact_entity_id(data, to)
        if a is None or b is None:
            return None
        pk = dnd_hub.distance_packet(data, a, b)
    except Exception:
        return None
    band = pk.get("band")
    result = {"band": band, "band_name": dnd_hub.BAND_NAME.get(band) if band is not None else None,
              "distance_ft": pk.get("distance_ft"), "status": pk.get("status")}
    if (data.get("combat") or {}).get("theater") and band is not None:
        result.update(distance_band=ledger.BANDS[band], dist_band=band,
                      band_name=ledger.BAND_LABELS[ledger.BANDS[band]])
    return result


def distances_from(data, frm):
    """以 frm（她）为准，到场上每个单位的距离档；`{name: {...} | null}`。没有空间运行态时整个为 null。"""
    sp = data.get("spatial") or {}
    if not ((data.get("combat") or {}).get("active") and sp.get("active")):
        return None
    out = {}
    for side in ("party", "foes"):
        for n in (data.get(side) or {}):
            if n != frm:
                out[n] = distance_from(data, frm, n)
    return out


def combat_view(data, *, revision, actor=None):
    """`GET /view/combat` 的一包（决策 §13.2）：先攻顺序（当前高亮）、回合、等谁、双方数字条、距离档、她能做的动作与候选。
    候选全部从引擎状态推：攻击目标 = 活着的敌人（`in_reach` 用 dnd_hub.can_reach）；移动 = approach / pull + 活敌 +
    本回合剩余步数（在状态副本上算 movement，不改真状态）；等待恒可用。只读。"""
    cb = data.get("combat") or {}
    awaiting = cb.get("awaiting")
    actor = actor or (awaiting if awaiting in (data.get("party") or {}) else party_contract.primary_actor(data))
    active = bool(cb.get("active"))
    cur = _current(data)
    dists = distances_from(data, actor) or {}
    order = []
    for i, o in enumerate(cb.get("order") or []):
        nm = o.get("name")
        side, key = dnd_hub.find_unit(data, nm) if nm else (None, None)
        u = data[side][key] if key else {}
        order.append({"name": nm, "total": o.get("total"), "side": o.get("side"), "current": bool(active and i == cb.get("turn")),
                      "down": bool(dnd_hub.is_down(u)) if u else False, "dead": bool(dnd_hub.is_dead(u)) if u else False})
    party = [dict(_unit_view(n, u, data, "party"), distance=dists.get(n)) for n, u in (data.get("party") or {}).items()]
    foes = [dict(_unit_view(n, u, data, "foes"), distance=dists.get(n)) for n, u in (data.get("foes") or {}).items()]
    her_turn = bool(active and actor and awaiting == actor and actor in (data.get("party") or {})
                    and not party_contract.is_autonomous(data, actor) and dnd_hub.can_act(data["party"][actor]))
    actions = {"available": her_turn, "actor": actor, "attack": {"targets": []},
               "move": {"intents": ["approach", "pull"], "targets": [], "remaining_steps": None}, "wait": {"available": her_turn}}
    if her_turn:
        me = data["party"][actor]
        ts = _turn_state(data, actor, create=False)
        action_reason = "本回合的标准动作已用" if ts["action_used"] else None
        actions["attack"]["available"] = not ts["action_used"]
        actions["attack"]["reason"] = action_reason
        for fname, fu in (data.get("foes") or {}).items():
            if dnd_hub.is_dead(fu) or int(fu.get("hp", 0)) <= 0:
                continue
            try:
                reach = bool(dnd_hub.can_reach(me, fu, data))
            except Exception:
                reach = None
            cand = {"name": fname, "hp": fu.get("hp"), "max": fu.get("max"),
                    "distance": dists.get(fname), "in_reach": reach,
                    "usable": not ts["action_used"], "reason": action_reason}
            actions["attack"]["targets"].append(cand)
            actions["move"]["targets"].append({"name": fname, "distance": dists.get(fname)})
        try:
            work = copy.deepcopy(data)
            mv = dnd_hub.ensure_current_movement(work)
        except Exception:
            mv = None
        if mv:
            actions["move"]["remaining_steps"] = _remaining_steps(data, me, mv)
        else:
            actions["move"]["intents"] = []
        spells = [row for row, _, _ in _spell_choices(me, ts).values()]
        abilities = list(_ability_choices(data, actor, me, mv, ts).values())
        items = {}
        for row, _, _, _ in _inventory_choices(data, me, ts):
            entry = items.setdefault(row["name"], dict(row, quantity=0))
            entry["quantity"] += row["quantity"]
            if row["usable"] and not entry["usable"]:
                entry.update(usable=True, target_mode=row["target_mode"], reason=None)
        actions.update(cast={"available": any(spell["usable"] for spell in spells),
                             "slots": me.get("slots") or {}, "pact": me.get("pact"), "spells": spells},
                       ability={"available": any(row["usable"] for row in abilities), "items": abilities},
                       item={"available": any(row["usable"] for row in items.values()), "items": list(items.values())},
                       turn_economy={
                           "action_used": ts["action_used"],
                           "bonus_used": ts["bonus_used"],
                           "moved": ts["moved"],
                           "action_available": not ts["action_used"],
                           "bonus_available": _has_usable_bonus(data, actor, me, mv, ts),
                           "has_bonus_options": (any(row.get("action_cost") == "bonus" for row in spells)
                                                 or any(row.get("action_cost") == "bonus" for row in abilities)),
                       })
    return {"revision": revision, "active": active, "round": cb.get("round", 0), "awaiting": cb.get("awaiting"),
            "current": cur, "order": order, "party": party, "foes": foes, "actions": actions,
            "spatial_model": (data.get("spatial") or {}).get("model") if (data.get("spatial") or {}).get("active") else None}

def _unit_view(name, u, data, side):
    conc = u.get("concentration") or {}
    out = {"name": name, "entity_id": u.get("entity_id"), "hp": u.get("hp"), "max": u.get("max"),
           "temp_hp": u.get("temp_hp", 0), "ac": u.get("ac"),
           "conditions": sorted((u.get("conditions") or {}).keys()),
           "down": bool(dnd_hub.is_down(u)), "dead": bool(dnd_hub.is_dead(u))}
    if side == "party":
        out.update({"role": u.get("role"), "level": dnd_hub.char_level(data, name),
                    "concentration": conc.get("spell") or None,
                    "attack_mode": (u.get("attack") or {}).get("mode"),
                    "auto": party_contract.is_autonomous(data, name),
                    **{field: u.get(field) for field in ("slots", "slots_max", "pact", "bardic", "spells", "pools", "cunning_action")}})
    if (data.get("combat") or {}).get("active") and u.get("distance_band"):
        out.update(distance_band=u["distance_band"], dist_band=u["dist_band"])
    return out


def state_slice(data, scopes, *, revision, scene):
    """结构化英文键的状态切片。clock 为占位（引擎尚无时钟，契约 1 §3.4 落地后替换）。"""
    out = {"revision": revision}
    camp = data.get("campaign") or {}
    loc = camp.get("location") or ""
    if "clock" in scopes:
        out["clock"] = {"day": 0, "minute": 0, "tracked": False}
    if "presence" in scopes:
        out["presence"] = {"location_id": loc or None, "spot_id": None, "party_split": None,
                           "since_clock": None, "scene_id": (scene or {}).get("scene_id")}
    if "party" in scopes:
        out["party"] = [_unit_view(n, u, data, "party") for n, u in (data.get("party") or {}).items()]
    if "inventory" in scopes:
        inv = data.get("inventory") or {}
        out["inventory"] = {"gold": inv.get("gold", 0),
                            "items": [{"item": k, "qty": (v.get("数量", v) if isinstance(v, dict) else v)}
                                      for k, v in (inv.get("items") or {}).items()],
                            "xp": dict(inv.get("xp") or {})}
    if "combat" in scopes:
        cb = data.get("combat") or {}
        out["combat"] = {"active": bool(cb.get("active")), "round": cb.get("round", 0), "turn": cb.get("turn", 0),
                         "awaiting": cb.get("awaiting"), "current": _current(data),
                          "distances": distances_from(data, party_contract.primary_actor(data)),
                         "order": [{"name": o.get("name"), "total": o.get("total"), "side": o.get("side")} for o in (cb.get("order") or [])],
                         "foes": [_unit_view(n, u, data, "foes") for n, u in (data.get("foes") or {}).items()],
                         "spatial_model": (data.get("spatial") or {}).get("model") if (data.get("spatial") or {}).get("active") else None}
    if "cast" in scopes:
        out["cast"] = {"social": dnd_hub.social_cast(data),
                       "potential_foes": [{"index": g.get("index"), "name": g.get("name"), "count": g.get("count"),
                                            "label": g.get("label"), "mode": g.get("mode"),
                                            "encounter_id": g.get("encounter_id")}
                                           for g in ledger.potential_encounters(data)]}
    if "plot" in scopes:
        out["plot"] = {"act": camp.get("act") or "", "objective": camp.get("objective") or "",
                       "module_id": camp.get("module_id"), "nodes": [], "current_node_ids": []}
    if "quest" in scopes:
        out["quest"] = {"lines": []}
    return out


SLICE_SCOPES = ("presence", "clock", "party", "inventory", "combat", "cast", "plot", "quest")
