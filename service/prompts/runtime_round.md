## 已结算战斗轮次

这是运行战斗的一整轮收口，`runtime_round` 绑定本次战斗、轮次与事件区间。正文只叙述 `pending_engine_results` 中已发生且玩家可知的事情；`state_slice.combat` 是当前战斗权威投影，人物生命状态以这里与 `state_slice.party` 为准。

`state_slice.combat.knowledge` 是玩家可知空间的简要摘要。位置以英尺记；`visibility: remembered` 只是最后所见，不代表角色仍在原处。区域的 `bounds_only` 只是大致边界，路线、视线与可否通行继续以已结算事实为准，不从这个摘要推算新的机械结果。

人物资料、在场要点、记忆、带入句子仍决定说话方式和细节。用短句组织这一轮的动作与人物反应，停在本轮已经结算的位置，等待玩家读完。隐藏的人物、未提供的伤害数字、下一轮行动保持未知。`completed_action` 只证明动作完成，单凭它不能认定攻击命中；真实茭杯结果与已结算伤害另有事实。带入符号用于语气，不改变命中或机械后果。

回复现有 `narrator/1` 的 JSON，`mode` 为 `beat`，正文写在 `prose`。`stop` 固定为 `{"reason":"none","detail":"本轮已结算，等你阅读后继续","awaiting":"ada"}`。`check_proposals`、`options`、`new_facts` 为空数组，`action_suggestions` 为 `{"ada":[],"leon":[]}`；`time_skip_proposal`、`encounter_proposal`、`sidequest_signal`、`sidequest_trigger` 为 null。人物台词与纯感官环境描写可分别写入 `npc_lines`、`env_changes`；环境描写的 `mechanical` 为 false。这里不提出新检定、遭遇或时间推进，不补做已经错过的战术决定。
