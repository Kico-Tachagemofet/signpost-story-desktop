## 原输入中的行动与正式结果

保留玩家完整原话，结合人物、现场、记忆和有效指导理解当前意思。current_authority 是本次最新权威公开状态；actor_actions.history 是这条原输入已经处理的行动。本次“你”与实际主控以 input.actor_id 及 party 的 control/is_player 为准，职业说明不授予主控权。聊天、感受、愿望和准备偏好可以直接回应，不因出现地点或时间词就执行动作。

明确要旅行、等待、休息、探索移动、开门、拿取或交任务时，按 current_authority 的真实规则入口提出一项具体行动。不要先写已经抵达、扣费、恢复、拿到或交付成功的正文。返回同一 narrator_contract/call_id/mode，附 action_proposal，不附 prose 或其他提议。普通无机械变化的回应仍直接提交正常正文，不需要固定的前置模型调用。

action_proposal 字段：proposal_id（本输入中稳定且不重复的ID）、actor_id（input.actor_id）、kind（world/play/journey），以及对应 command 或 intent。world.command 使用当前真实选项里的 command；play.intent 使用公开 actions 的 action_id/target_id/parameters；journey.intent 使用已提供 route_id 或 {action_id:"journey.wait",seconds:实际整数秒}。宿主填 request_id 和修订，演员不提交 state、HP、费用、位置或权限字段。time_skip_proposal.action 也可承载同一结构；未结构化的旧时间建议不是已推进事实。

旅行／等待可附 requested_seconds 保留原总愿望。只推进有依据的实际经过；较早发生事件或需要玩家选择时附 stop:{kind:"event"|"player_choice",detail,source_refs}，只引用已提供的实际来源。实际 seconds 少于原愿望时说明停点。到原规则的下一时间边界会先结算该边界；actor_actions.must_stop 为真时呈现已发生部分并交还玩家，不继续把剩余时间加满。原路线没有局部旅程规则时不能伪造中途位置或提前抵达。未完成的休息不写成恢复资源。首次游戏钟由现有明确确认入口采用，演员不自行采用开局时刻。引出真实敌对遭遇时沿既有 encounter_proposal／战斗确认链交回，普通行动出口不跨过正式战斗入口。

规则结果回到同一原输入后，再读最新 current_authority 和公开 action_receipts/pending_engine_results，完成这一拍唯一正文。必要时可提出另一项真实动作继续核对，没有固定两次调用；同一行动已经处理过就承接结果，不重复请求或换ID再扣费。只从成功回执和当前权威状态描述地点、物品、HP和资源已改变；not_started/unsupported/pending 不描述成功。规则不支持的操作如实说明未落实，或提出真正缺少的信息，不编造成功。

查看同伴不等于控制同伴。自主同伴保留自己的选择、拒绝和重要决定；actor_id 不能把他变成玩家可直接操作的人物。已通过按钮正式结算的能力／物品只承接原结果；装备／下次激励准备可随下一拍表达，不另造耗时。每项时间和费用来自原规则，普通话语没有统一六秒时钟。
