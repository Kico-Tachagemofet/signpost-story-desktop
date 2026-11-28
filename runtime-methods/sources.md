# 资源来源与装配索引

这里记录已收入的功能性原文、来源版本与片段去向。片段坐标均指原版本，不是拆分文件的现行行号。研究原作库、原始试写和开发回执不随发行；本页不把这些材料的整理或存在当成模型效果验收。

## literary-positive-v042

正向文学预设 v0.4.2：原 3–22 行为[常驻表达](../service/prompts/toolbox/resident.expression.md)，原 36–40 行为[具体细节与艺术选择](../service/prompts/toolbox/shared.detail-selection.md)。两项按上述顺序常驻；后者在场所包中也保留原有出现位置。

## literary-preset-v05

文学叙述预设 v0.5：原 1–2 行为[标题](../service/prompts/toolbox/place-anomaly.heading.md)，24–37 行为[共用说明](../service/prompts/toolbox/place-anomaly.intro.md)，43–146 行为[全部方法与原例](../service/prompts/toolbox/place-anomaly.methods.md)。场所与异常整包按“标题 → 共用说明 → 具体细节与艺术选择 → 全部方法与原例”装配。七技法与情境例文共同读取。

旧注册库的[恢复资源](../service/prompts/style-fidelity/README.md)保留原方法及成对 guide/examples；[旧模块](../service/prompts/style-module/README.md)保留独立兼容 reader。旧目录自己的选择规则只解释相应旧版本，新工具箱以整包目录为选择单位。

## social-narrative

世情叙事来源版本 `T063-approved`，全文见 [sultan.md](../service/prompts/styles/sultan.md) 和 [toolbox/social.narrative.md](../service/prompts/toolbox/social.narrative.md)。伴随说明见 [sultan_adapter.md](../service/prompts/styles/sultan_adapter.md) 和 [toolbox/social.adapter.md](../service/prompts/toolbox/social.adapter.md)。

整包顺序为伴随说明 → 叙事全文。工具箱伴随说明原已批准移除“实际仍只输出底层规定的 narrator/1 JSON；”和“以设置中冻结的文风选择为准，”两段，其移除清单仍在 manifest。发行副本仅将玩家称谓改为独立演示角色，底层事实、决定权限和原表达方法保持。

## npc-portrayal

NPC 塑造技法 v0.1，原 1–61 行完整保留于[导演方法文件](director/npc/01_NPC塑造技法_v0.1.md)和[工具箱全文](../service/prompts/toolbox/npc.portrayal.md)。情境呈现、潜流爆发及其何时使用、如何建立、爆发后落下的说明共同保留。

## expression-scope

独立技术说明版本 `approved-2026-11-01`，原文在 [system.expression-scope.md](../service/prompts/toolbox/system.expression-scope.md)。它规定文学表达材料与当前 actor JSON 交付的关系，独立装配，不修改文学方法内部原文。

## director-role-scope

独立分工说明版本 `s0-role-scope/1`，批准日期 2026-11-01，原文在 [role-scope.md](../service/prompts/director/role-scope.md)。它在方法之前装入，说明导演给出场面重心、分量、篇幅倾向与必要段落安排，演员完成句子、自然断段和具体节奏；其优先关系保留。

## director-runtime

[导演运行架构 v2](director/architecture/导演层运行架构v2.md)，原定稿日期 2026-10-30；[模组导演](module-director/SKILL.md)及其模板、方法页共同说明方法的使用边界。发行副本迁移资料根与相对引用，剔除私人信息和开发记录，保留方法正文及独立技术说明。

架构中的 DeepSeek Flash 显式 Max 是原 HTTP 推荐配置。实际 CLI 后端沿当前各自能力传参：Codex 显式 Max，Kimi 使用所保存且获广告支持的档位或 CLI 当前配置，Claude 遵循本机 CLI 后端配置。后两者没有传入可证明的 Max 参数时，不显示为已传 Max。探针原提示词保持职责内容，不替代调用配置。

## gm-method-videos

已有来源为 How to be a Great GM 的 Guy：[《PC 背景故事的 7 大常见误区》](https://www.bilibili.com/video/BV1TB421673q/)及[英文原片](https://www.youtube.com/watch?v=5FczZry-_Ac)；跑团玩家贾克斯：[《一个视频教会你跑团主持人怎么使用模组》](https://www.bilibili.com/video/BV1KNoMB3EVn/)。方法页保留原观点与项目适配的区别，本地学习笔记不随发行。

Justin Alexander 的准备局势、节奏、场景框定、揭示列表与暗示文章，原作者与直接链接保留在[方法来源](module-director/references/methods.md)。

## course-00

老白《厕所奇遇》：支线五问与具体关切的原课参考。已整理的方法在[支线创作基准](module-director/references/sidequest-design.md)；原课程校对稿不随发行。

## course-01

老白《故事能否成立的五个问题》：具体关切、追问来因、活动空间、提前建立设定与篇幅取舍。方法见[支线创作基准](module-director/references/sidequest-design.md)。

## course-03

老白《创作跟谁学？向生活学》，已有来源标识 `BV1Mf421i7Fi`：从生活行为、具体所求与阻碍理解故事，归[主动故事讨论方法](story-craft/references/methods.md)。

## course-04

老白《用变化产生含义》：观察含义如何由变化、选择与后果形成，归[主动故事讨论方法](story-craft/references/methods.md)。

## course-05

老白《让观众关心故事》：当前重心、目标行动结果、信息参与、揭示与重读。轻指导、支线准备及玩家主动讨论保留各自用途，见[方法来源](module-director/references/methods.md)与[故事创作方法](story-craft/references/methods.md)。

## course-06

老白《许诺期待与高潮兑现》：主动创作中的期待、关键解法与收尾参考，仅归[明确求助的讨论方法](story-craft/references/methods.md)。

## course-07

老白《故事与情境的区别》：故事与情境的分辨，情境呈现及经用户界定的潜流爆发；演出侧方法在[NPC 塑造技法](director/npc/01_NPC塑造技法_v0.1.md)。

## course-09

老白《用高潮让整个故事回响》：解决办法承载主题、从结尾倒推、主动发现、铺垫回收、两难取舍及核心场。保留为[玩家主动高潮讨论](story-craft/references/methods.md)中的强作者方法。

## course-10

老白《侍卫救小姐与观众关心》：新增设定与既有主要关切的联系、呼应和可接触作用，归[设定效用审核](story-craft/references/methods.md#设定效用审核)。原例讨论与普通导演方法的用途边界保持。

## sidequest-method-adaptation

[支线创作基准](module-director/references/sidequest-design.md)保存原课方法、用户定位和项目适配的区别；方法来源并不证明自动生成链已实现。

## sidequest-contract

历史支线契约中的机会信号、后台准备、结构核对、一条待用和进入前确认已在[支线基准](module-director/references/sidequest-design.md)及[导演交接](module-director/references/sidequest-flow.md)保留必要含义。原开发契约整体不随发行。

## sidequest-flow

[支线生成准入与导演交接](module-director/references/sidequest-flow.md)保留新方向与内容缺口、锚点/关切/回扣、导演任务书、缺口返回和叙事验收。这里是方法与设计参考，不增加首版支线工作者运行入口。

## positive-expression-adaptation

正向表达 v0.3.4 修订与 v0.4.2 成品提供“先给可执行动作，再保留必要边界”的适配方向，已装入旧模块的[模型适配资料](../service/prompts/style-module/README.md)。本地修订说明及开发回执不随发行。

## actor-guidance-scope

演员指导与导演说明分层、自然机会及主动停留的来源说明，实际方法见[导演调整单](module-director/assets/scene-handoff-template.md)和[独立分工说明](../service/prompts/director/role-scope.md)。不收入开发评审文本或调用回执。

## anomaly-observation

异常辨认的既有方法区分陌生经验、局部偏差、新层面与已认识对象。成品保留在旧场景资料及当前场所与异常整包；研究原作未整库收入。

## cognitive-change-v02

认知变化技法 v0.2：熟悉经验、初判检验、局部偏差改变整体、用途与秩序、节奏、幽默和人物处境。已恢复的六项完整方法见旧注册库 [anomaly_recognition.md](../service/prompts/style-fidelity/scene/anomaly_recognition.md)。

## literary-examples

既有成品例文的来源归属：E01/E06 为用户提供的 Fable 试写摘录，E02 为用户提供的 Gemini 试写摘录；E03 为 Joseph Conrad 原作节译，E04 为 Sunless Sea 官方短句自译，E05/E07 为 Katherine Mansfield 原作节译。沿用原包译文和节录，不新增原作研究库内容。例文在[场所与异常全文](../service/prompts/toolbox/place-anomaly.methods.md)和旧成对 examples 文件保留原适用情境。

## research-literary-references

研究参考涉及《无光之海》、Conrad、Mansfield 等原作，用于具体细节、观看位置、误认、当场修正和表达方法的整理。发行仅收入已形成的方法及原成品中的必要例文；原作摘抄研究卡、完整研究库及临时试写不随包。作品与作者归属保持原来源，不把这些内容统称为软件代码许可。

## fable-expression-reference

北极甜虾的 Fable 通用博弈与反陈词滥调资料 v1.1，为“关系不是交易”、替代动作、抗机械化和关系动态的原则参考。原配置 JSON 不随发行；未采用的标签思考链、逐轮自审、随机修辞和输出分析不随这条来源加入演员合同。
