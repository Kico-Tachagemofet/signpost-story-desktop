# 材料来源与取舍

本包把已有研究和测试稿整理为可装配候选，不重新发明一套互不相干的文风规则。以下来源用于追溯，不应被程序当作运行时提示词整包加载。

## 常驻基底与正向表达

- `handoffs/style-tool-tests/2026-10-26-bhaal-positive-v0.4.2/01_文学叙述预设_v0.4.2_正向版.md`：观看位置、中文句子、语境与类比、人物对白、内容承接、表达权限、抗机械化及篇幅随任务的基础。
- `handoffs/style-tool-tests/2026-10-25-craft-bhaal-v3.4/00_修订说明.md` 与同目录 v0.3.4 正文：先给可执行动作，再保留必要边界；不是简单删除边界。
- `handoffs/t059/20261030-detector-replay/scene-guidance-test/guidance-writing-review.md`：G01 的防御写作问题与正向修订方向。
- `handoffs/t059/20261030-guidance-contract-repair/actor-guidance.md`：演员指导与导演说明分开、允许自然机会和主动停留的修订候选。

模型适配块从上述正向表达原则提炼。它不是“抗拟合”原块的别名，也不声称已在所有 GPT 模型上验证效果。

## 《无光之海》与异常环境

- `service/prompts/styles/private-source/game-texts/03-sunless-sea/excerpts.md`：SS-01 至 SS-06 六段研究卡，涵盖感官定地点、连续观察、规则与例外、反差、社会运转的物证、误认与当场修正。
- `handoffs/style-tool-tests/2026-10-25-anomaly-no-fewshot/01_异常辨认_工具正文.md`：陌生、局部偏差、新层面与已认识对象的知识状态区分。
- `handoffs/style-tool-tests/2026-10-25-cognitive-change-lore-v2/01_认知变化技法_v0.2_无示范.md`：熟悉经验、初判检验、局部偏差改变整体、用途与秩序、节奏、幽默和人物处境。
- `handoffs/style-tool-tests/2026-10-26-craft-fewshot-v0.5/01_文学叙述预设_v0.5_含手法短例.md`：高异常重点、延迟解码、陌生化、自由间接文体、细节复现、描写性停顿与概述。

这些成果已回收入 `place_arrival`、`place_revisit`、`anomaly_recognition` 与 `investigation`。本包不把它命名为“苏丹风”，也不要求实际输出模仿某一部作品；异常环境只在导演选中时加载。

## 人物与关系

- `service/prompts/base.md`：人物关系不是账本、现实能力检查、具体动作替代万能交易隐喻、人物口气与既有事实约束。
- `docs/sillytavern/北极甜虾_Fable通用_v1.1_博弈反陈词滥调.json`：选择“关系不是交易”“禁词与替代法”“抗拟合／抗机械化”“关系动态增强”等素材的有效原则，没有继承其中的标签思考链、逐轮自我审查、随机修辞、输出分析或互相矛盾的要求。
- `handoffs/style-tool-tests/2026-10-27-npc-shaping-v0.1/01_NPC塑造技法_v0.1.md`：情境的核心感受、观看位置与画面，潜流必须经前文建立、爆发后落下的原则。具体“潜流爆发”仍由导演按需另行指导，不在本包设为常驻高光模板。

## 验证状态

来源目录中既有工具和测试包的“文件已做”不等于真实模型效果已通过。v0.5 的使用说明与来源页明确记录实际生成待试写；异常首轮测试交接也保留外部模型生成前置条件。

本次只做新文件整理和静态核对，没有运行旧测试、生成示范正文或调用模型。场景迁移、长度手感、GPT／Astra 的正向适配效果以及真人游玩体验都留给后续独立验收。
