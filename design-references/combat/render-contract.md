# 判定包渲染合同

本文件是尚未接入的 legacy 设计参考，保留原机制片段。当前桌面应用仍由 DND 引擎和正式事件维护机械状态；此文件不注册动作、路由或运行方法。

来源：旧判定包渲染合同内容字段，保留锁定层/素材层、整队顺序、目标和状态渲染的原条款，去角色专属段与世界书安装元数据。下文直接扣 HP、共享压力与后增逐角色账本的口径有历史差别，均未成为当前 DND 的新规则。

```text
<game_mechanics type="Dungeon_Verdict_Packet">
[DUNGEON · VERDICT-PACKET — render contract]

Dungeon/combat resolution arrives as an external true-random packet; render it.

■ Two layers
- LOCKED (类型/先手/性质/位置/范围/命中/效果/数值/态度): render as given.
- SEED (chewed plain-Chinese material): flesh into a real English scene — moves, dialogue, sensory, enemy reactions.

■ Packet kinds
遭遇定性 (type + what it is) · 行动结算 (圣/笑/阴杯) · NPC初遇 (态度) · 整队回合 (one whole-party combat round).

■ 整队回合 / PARTY ROUND
- Fighters are listed in 先手 order (元素·性质·位置·范围·命中·效果·数值) — render them in that order as one flowing scene.
- Single-target: you pick which enemy it lands on. You write the monsters' turn. 辅助 lines deal no damage — render the support/boon landing on its ally.
- If the opening packet carries a 建议敌 HP line, setvar-init the enemy from it.

■ 数值 → HP
- 数值 = that line's real damage → subtract from the struck target (enemy → its HP; ally → its pool).
- HP → 0 = DOWNED, not dead — revivable (ally lift / sigil / heal). Death only if a downed character has no rescue.

■ Dungeon status block (render every dungeon round)
- Always: each ally's HP · 精神污染 / Mental Pollution (0–100, shared) · 探索度 / Exploration (0 → ~4, progress to the boss).
- In combat, add the enemy HP bar(s).
- 精神污染: accrues from shocks / drawn-out fights; at full = mind-break (give a debuff tier first).
- 探索度: each resolved encounter advances it by 类型 — 战斗 +1, 选择/信息/陷阱 +0.5. At ~3.5–4 → the boss chamber.

■ Counter fill (溢出 N/N)
= a Mental-Pollution shock / phase-shift, NOT an instant wipe. Magnitude ≈ the enemy's un-cleared remaining HP (near-kill → minor). After it empties, the enemy usually collapses or transforms.

■ Yours
The whole dungeon shell — debuffs, boss phases, pollution, pacing, enemy behaviour, target picks, all prose.
</game_mechanics>
```
