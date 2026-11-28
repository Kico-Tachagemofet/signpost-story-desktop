"""把一条事件翻成一句人话。演示脚本 `demo_beach.py` 和 README 的眼验步骤用它；叙述输入包的 recent_beats 事件摘要也用它。"""
import json


def _strip_block(text):
    """引擎块原文 <DND_SYS>〔…〕</DND_SYS> → 只取各行内容，用 " / " 连起来。"""
    if not text:
        return ""
    lines = []
    for raw in str(text).splitlines():
        s = raw.strip()
        if not s or s.startswith("<DND_SYS") or s.startswith("</DND_SYS"):
            continue
        lines.append(s.strip("〔〕"))
    return " / ".join(lines)


def describe(ev):
    """返回形如 "#12 [engine] 检定：Ada 察觉 d20=14+3=17 ≥ 12 成功" 的一句话。"""
    p = ev.get("payload") or {}
    t = ev.get("type")
    src = ev.get("source")
    head = f"#{ev.get('seq')} [{src}]"
    if t == "player.action":
        if p.get("kind") == "confirm" and p.get("confirms"):
            return f"{head} 你的确认：{json.dumps(p.get('confirms'), ensure_ascii=False)}"
        if p.get("kind") == "combat_action":
            ca = p.get("combat_action") or {}
            return f"{head} 你的战斗动作：{ca.get('action')}" + (f" {ca.get('intent')}" if ca.get("intent") else "") + (f" → {ca.get('target')}" if ca.get("target") else "")
        return f"{head} 你的输入（{p.get('kind')}）：{p.get('text')}"
    if t == "check.resolved":
        if p.get("mode") == "jiaobei":
            body = f"{p.get('actor')} {p.get('key')} 茭杯={p.get('jiaobei')} → {'成功' if p.get('success') else '失败'}"
        else:
            dc = p.get("dc")
            verdict = "" if dc is None else (f" vs DC {dc} → {'成功' if p.get('success') else '失败'}")
            body = f"{p.get('actor')} {p.get('key')} d20={p.get('d20')}{p.get('mod', 0):+d}={p.get('total')}{verdict}"
        return f"{head} 检定：{body}"
    if t == "jiaobei.cast":
        return f"{head} 茭杯：{p.get('actor')} {p.get('cup')}（{p.get('context')}）"
    if t == "engine.combat":
        kind = p.get("kind")
        data = p.get("data") or {}
        if kind == "encounter_started":
            how = {"encounter_proposal": "，由叙述提议开", "auto_forced": "，进场即战（副路）"}.get(p.get("cause"), "")
            return f"{head} 遭遇开始：{data.get('label') or ''} 上怪 {', '.join(data.get('foes_added') or [])}{how}"
        if kind == "initiative":
            order = " → ".join(f"{o.get('name')}({o.get('total')})" for o in data.get("order") or [])
            return f"{head} 先攻：{order}"
        if kind == "turn_segment":
            if data.get("note"):
                return f"{head} {p.get('actor')} {data.get('note')}（第 {data.get('round')} 回合）"
            if data.get("boundary") == "round":
                return f"{head} 第 {data.get('round')} 回合开始"
            return f"{head} 轮到 {p.get('actor')}（第 {data.get('round')} 回合）"
        if kind == "attack":
            tail = f" → 伤害 {data.get('damage')}，{p.get('target')} HP {data.get('hp_after')}" if data.get("hit") else " → 未中"
            via = f"茭杯={data.get('jiaobei')}" if data.get("jiaobei") else f"d20 总值 {data.get('total')} vs AC {data.get('ac')}"
            return f"{head} 攻击：{p.get('actor')} → {p.get('target')} {via}{tail}"
        if kind == "combat_ended":
            return f"{head} 战斗结束（{data.get('reason')}）"
        if kind == "xp_awarded":
            return f"{head} 经验：每人 +{data.get('xp')}"
        return f"{head} 引擎（{kind}）：{_strip_block(p.get('block_text'))}"
    if t == "scene.entered":
        return f"{head} 进入场景 {p.get('scene_id')}：地点 {p.get('location_id')}（{p.get('cause')}）"
    if t == "scene.left":
        return f"{head} 离开场景 {p.get('scene_id')}：地点 {p.get('location_id')}（{p.get('cause')}）"
    if t == "branch.forked":
        return f"{head} 开分支 {p.get('new_branch')}：从 {p.get('from_branch')}@{p.get('at_seq')}（快照 {p.get('snapshot_id')}）"
    if t == "beat.failed":
        return f"{head} 失败记录：{p.get('error_kind')} {p.get('detail') or ''}"
    if t == "await.input":
        slot = f"，他的大决定：{(p.get('slot') or {}).get('summary')}" if p.get("slot") else ""
        if p.get("awaiting") == "encounter":
            slot += f"，开战？{p.get('label') or ''}（{p.get('mode') or ''}，{p.get('proposal_id') or ''}）"
        return f"{head} 等你的输入（{p.get('reason')} · {p.get('awaiting')}{slot}）"
    # ── 棒 2：叙述服务产生的事件 ──
    if t == "model.call_recorded":
        u = p.get("usage") or {}
        input_tokens = "未报告" if u.get("input_tokens") is None else u["input_tokens"]
        output_tokens = "未报告" if u.get("output_tokens") is None else u["output_tokens"]
        what = "记忆提取调用" if p.get("purpose") == "memory" else "模型调用"
        return (f"{head} {what} {p.get('call_id')} 第 {p.get('attempt')} 次：{p.get('status')}（{p.get('provider')} / {p.get('model')}，"
                f"{input_tokens}→{output_tokens} tokens，{p.get('latency_ms', 0)} ms）")
    # ── 棒 BS：记忆页 ──
    if t == "memory.page_written":
        rng = p.get("seq_range") or [None, None]
        return (f"{head} 记忆：第 {p.get('segment_n')} 页 {p.get('page_id')} · 来源第 {rng[0]}–{rng[1]} 条 · "
                f"{len(p.get('facts') or [])} 条要点（{p.get('source')}）：{str(p.get('summary', ''))[:40]}…")
    if t == "narration.rendered":
        reg = p.get("register") or {}; nxt = p.get("next_register") or {}
        return (f"{head} 叙述 {p.get('call_id')}（{reg.get('occasion')}/{reg.get('length')} by {reg.get('decided_by')} → "
                f"下一拍 {nxt.get('occasion')}/{nxt.get('length')}）：{str(p.get('prose', ''))[:40]}…")
    if t == "npc.line":
        return f"{head} 台词 {p.get('npc_ref')}：{p.get('text')}"
    if t == "env.changed":
        return f"{head} 环境：{p.get('description')}"
    if t == "check.proposed":
        return f"{head} 提议检定 {p.get('proposal_id')}：{p.get('actor')} {p.get('key')} DC {p.get('dc')}"
    if t == "check.proposal_voided":
        return f"{head} 提议作废 {p.get('proposal_id')}：{p.get('reason')}" + (f"（按{p.get('treated_as')}）" if p.get("treated_as") else "")
    if t == "encounter.proposed":
        j = p.get("justification") or {}
        return f"{head} 提议开战 {p.get('proposal_id')}：{p.get('label') or ''}（第 {p.get('foe_index')} 组）· {j.get('noticed') or ''}；{j.get('no_escape') or ''}"
    if t == "encounter.proposal_voided":
        return f"{head} 开战提议作废 {p.get('proposal_id')}：{p.get('reason')}" + (f"（{p.get('detail')}）" if p.get("detail") else "")
    if t == "check.waived":
        return f"{head} 直接过 {p.get('proposal_id')}（按 {p.get('treated_as')}）"
    if t == "time.skip_proposed":
        return f"{head} 提议跳时间 {p.get('proposal_id')}：{p.get('say') or p.get('kind')}"
    if t == "record.voided":
        return f"{head} 作废 {len(p.get('target_ids') or [])} 条（{p.get('reason')}），连带 {len(p.get('cascade') or [])} 条"
    if t == "register.pinned":
        return f"{head} 开关：场合 {p.get('occasion')} / 长度 {p.get('length')}（lock={p.get('lock')}）"
    if t == "symbol.imported":
        return f"{head} 符号带入：{p.get('subject')} {p.get('purpose')} → {p.get('into')} {p.get('constraint_id') or ''}"
    if t == "constraint.activated":
        c = p.get("content") or {}
        return f"{head} 约束生效 {p.get('constraint_id')}：{c.get('attitude') or c.get('note') or ''}；{c.get('wants') or ''}"
    if t == "constraint.expired":
        return f"{head} 约束过期 {p.get('constraint_id')}（{p.get('reason')}）"
    if t == "sidequest.line_generated":
        return f"{head} 支线候选已备（底牌盖住）：{p.get('title') or p.get('line_id')}"
    if t == "sidequest.confirmed":
        return f"{head} 确认进入支线：{p.get('title') or p.get('line_id')}"
    if t == "sidequest.dismissed":
        return f"{head} 暂不进入支线：{p.get('title') or p.get('line_id')}（{p.get('reason')}）"
    if t == "sidequest.resolved":
        return f"{head} 支线收束翻牌：{p.get('title') or p.get('line_id')}（{p.get('resolution_kind')}）"
    return f"{head} {t}"
