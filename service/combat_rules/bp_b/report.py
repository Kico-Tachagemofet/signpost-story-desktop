"""Readable stage evidence; never labels pure-budget or serialization tests live."""
from pathlib import Path

from ..validator import ROOT, read_json


def write_report(pack, coverage, matrix, cards, directory):
    lines = ["# T-057 BP-B 规则、预算与内容覆盖报告", "",
        "状态：纯模块候选，等待主审独立验收。没有接正式应用、正式局或模型；不是完整战斗已完成。", "",
        f"规则：BG3 普通模式，规则语义 1.0.0；契约/空间接口 {pack.pin['contract_version']}。内容版本 `{pack.pin['content_fingerprint']}`。", "",
        "## 先看覆盖数字", "",
        f"- 来源库存：{coverage['counts']['occurrences']} 个独立位置，包含全部 515 法术、70 专长、12 职业、12 子职、45 种族、76 亚种族、57 背景、234 件装备/物品，以及怪物和现有环境资料。", 
        "- 504 个法术没有旧机械 type，全部保留；它们需要效果配方与结算器，不能据此当作没有效果。装备中的“名称”表头单列数据问题，不算物品。", 
        f"- 动作定义 {coverage['counts']['definitions']} 份：51 份基础矩阵/判定变体，515 份法术待适配定义。", 
        "- 实际实现并开放的纯预算动作只有 3 个：主动作疾跑、灵巧动作疾跑、动作如潮。其余动作的预算可测试；伤害、治疗、状态与空间实体变化仍没有整项动作入口。", 
        "- 来源库存的效果入口均为待适配；基础矩阵的纯预算入口另外计数，不把资料数量涂成可玩数量。", "",
        "## 已固定的规则选择", "",
        "主动作、附赠、反应和移动独立；额外攻击只是击数。Thief 的 Fast Hands 与旧额外附赠使用同一来源。加速采用普通模式，可使用正常额外攻击；动作如潮另有来源和短休次数。同回合可付主动作与附赠分别施放有环法术。", "",
        "跳跃始终付 1 附赠与固定 10ft 移动，和实际跳距、弧长分开。锋锐言辞保留削攻击、属性检定和伤害的旧规则，不削豁免；不谐低语采用恐慌且不能移动的版本，不触发旧版反应逃离。战后清全部专注，场景与其他状态按各自规则保留；实际效果处理交 K3。", "",
        "Bard5 激励短休回复与 Barbarian20 无限狂暴按 SRD5.1 修正；旧 long-only 注释和 99 哨兵不是新家规。高等级 Thief17 的首轮额外个人回合是明确的 5e 扩展：未惊讶、一次授权、第二次先攻减10；不是切换人物刷新。", "",
        "[官方 2014 规则：Thief’s Reflexes](https://www.dndbeyond.com/sources/dnd/basic-rules-2014/classes#ThiefsReflexes)；[SRD5.1](https://media.wizards.com/2023/downloads/dnd/SRD_CC_v5.1.pdf)。", "",
        "## 实际组合卡", ""]
    for card in cards:
        lines.extend(["### " + card["title"], ""])
        if "steps" in card:
            lines.extend(["| 步骤 | 主动作 | 附赠 | 移动ft | 反应 | 剩余攻击 |", "|---|---:|---:|---:|---:|---:|"])
            for step in card["steps"]:
                lines.append(f"| {step['step']} | {step['main']} | {step['bonus']} | {step['movement_u']/1000:g} | {step['reaction']} | {step['remaining_attacks']} |")
            lines.append("")
        if card["case_id"] == "thief_two_not_three":
            lines.extend(["第三次被拒，额外消耗为 0。", ""])
        elif card["case_id"] == "haste_surge_attack":
            lines.extend(["三份主动作各保留来源；本例每份建立 2 次攻击，首击后各剩 1 次。剩余击数不能改成施法。", ""])
        elif card["case_id"] == "two_leveled_spells":
            lines.extend([f"主动作与附赠各扣 1，1 环普通法位从 4 剩 {card['ordinary_level1_slots_remaining']}。两项法术的整项执行仍不可用。", ""])
        elif card["case_id"] == "source_pools":
            lines.extend(["牧师与圣武士各有一份引导神力，使用一份不会覆盖另一职业的池。", ""])
        elif card["case_id"] == "fixed_jump":
            lines.extend(["5ft 与 20ft 落点、7ft 与 35ft 弧线，路线按距费用均为0；动作报价均为10ft＋1附赠。即使只剩10ft移动，20ft跳跃的预算也能通过。中断不按弧长比例退费。", ""])
        elif card["case_id"] == "cutting_words":
            lines.extend([f"反应剩 0，激励从 3 剩 {card['bardic_remaining']}。本卡只结算两份预算，尚未修改骰子或HP。", ""])
        elif card["case_id"] == "source_extra_turn":
            lines.extend(["本例首轮先攻17，第二次授权位置为7；第二次有自己的 token 与开始 hook，不能再申请第三次，也不能用于被惊讶者。实际先攻调度仍待 K3 接线。", ""])
        if card.get("stage"):
            lines.extend([card["stage"], ""])
    bundles = read_json(ROOT / "fixtures/bp_a/bundles.json")
    bundle = next(c["documents"] for c in bundles if c["case_id"] == "completed.damage_modification_before_hp")
    event_types = [d["payload"]["type"] for d in sorted((x for x in bundle if x["kind"] == "CombatEvent"), key=lambda e: e["seq"])]
    lines.extend(["## 恢复与反应的边界", "",
        "纯预算已实跑：移动支付前缀→序列化→恢复原报价继续→中断保留已付→重复请求零新增扣费。同人父施法→本人子反应扣反应/法位→恢复父动作，也使用独立 request 并记录子支付链。外来插单、错窗口/来源、预算被改写、未结束子请求与被伪造报价均拒绝。", "",
        "原 intent、可信成本依据、报价与支付记录一同留在返回的引擎投影中；这份历史依据不是第二套当前资源权威。真正持久化、随机结果恢复、窗口事件与同笔提交仍由 K3 验。", "",
        "获批 BP-A 序列化契约例的事件顺序：", "", " → ".join(event_types), "",
        "上行是已有契约夹具，表示削伤害必须先于扣HP。它没有被当作本次规则包已实际施法、减伤或重启恢复的证明。", "",
        "## 检查证据与后续入口", "",
        f"本次矩阵实跑 {len(matrix['cases'])} 项；每项列正例、资源/前提不足、中断与重复请求。结束个人回合的预算变换是原子步骤，实际结束 hook 中断由 K3 事务接管。完整机器结果在 matrix-results.json，组合数据在 scenario-cards.json；单元检查原始输出在 validation-results.json。", "",
        "- K3：读实际不可变包，保存全 RulesPin；取得可信 actor/scene/path 投影后报价，再在同一引擎事务中使用预算变换和事件。接伤害、治疗、状态、回合/读文门、并发与恢复。", 
        "- BQ：继续使用获批 1.1 DTO；实际导航/Jump路径加原始请求和可信起点给 make_context。空间算法只读，本棒未改。", 
        "- K4：用 source_path＋pointer＋value_fingerprint 匹配唯一 occurrence；精确效果家族目前仍待配方，资料和四轴覆盖账不另建。", 
        "- K5：available_actions 只展示真实实现且预算可行的3类纯动作；其他项目显示缺 resolver，不能被一个假注册表解锁。全菜单、地图反馈和 live 冒烟待接。", 
        "- K6/K7：临时裁定要走获批的 scoped manifest/approval 协议；本 loader 拒绝未鉴权扩展。自主角色使用同一预算守卫与明确杯定义。", "",
        "## Ada 阶段眼验", "",
        "1. 打开这份报告，先看覆盖数字：应看到515法术保留且待适配；不应出现515法术全部可用。", 
        "2. 看第一张组合卡：移动依次剩20ft、再剩5ft；攻击后仍是本人回合，附赠与主动作分开，剩余攻击仍显示。", 
        "3. 看盗贼与额外动作卡：附赠总数为2，第三次拒绝；加速/动作如潮分别有来源；不能把额外击数拿去施法。", 
        "4. 看跳跃与锋锐言辞卡：长短跳费用相同；反应和激励各扣1。减伤在扣HP前的顺序只标为契约例。", 
        "5. 看恢复说明：应清楚写纯预算序列化已验、正式应用/持久化未验；不应要求现在开正式局或声称真人冒烟已通过。", ""])
    path = Path(directory) / "coverage.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
