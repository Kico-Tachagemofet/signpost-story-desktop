# Stormwreck 能力与待接项

这张表依据发行基线 `4dd3a04` 的资料与实际消费者静态核对，供作者判断“有原文”之后还缺什么。**自动**表示存在指定消费者；本批执行结果看候选报告，实际 Host、模型遵守和真人游戏均需各自证据。来源、自动化和验证状态分别记录。

## 值从哪里来

| 身份 | 如何记录 |
|---|---|
| 原书事实 `source` | 带 `stormwreck.pdf.2022`、物理页、连续原文单元和具体段范围；数值／条件回原段核对 |
| 作者采用 `authored` | 明示采用理由及消费者，例如每次强门／部分检查六秒、固定双人抽象摆位、协助登记六秒；与原书数值分列 |
| 开放项 `open` | 原文未给或产品未接的部分，如采集库存／再生、制药耗时、完整地图坐标；原文缺项与工程缺项分别说明 |
| 推断 `inferred` | 另记推断及依据；本入口沿用资料，不把推断补进原文 |

来源版本和既有 revision 字段用于追溯。当前读取器仍有单元正文 fingerprint 核对，这是既有行为；本批沿用读取器，并以本次源正文／切分对应检查决定候选是否可继续装配。

## 能力清单

下列代码路径以发行仓根为基准，函数或 source key 用于找实际消费者。列中的“资料”指材料已经保存；“人工”指当前由 GM 判断；“待接”指产品路径仍缺环节。表内没有本轮执行通过的含义。

| 对象／来源物理页 | 当前材料与消费者 | 能力／未接项 |
|---|---|---|
| A4／43 | `room.A4` → 来源单元；`service/stormwreck_play/service.py:view` 与 `module_materials.py` | **资料**：生活细节随来源材料可读；没有新增机械 |
| Tarak／42 | `npc.tarak`；可见性 gate `knowledge.Tarak.guild_mark` | **人工／待接**：History 检定、背景自动成功和态度阶梯仍由 GM 裁决；该 gate 没有自动 producer |
| B2／52 | `object.B2.heart_caps`；`check.stormwreck.B2.heart_caps.{nature,survival}` → `world_operation_consequences.py:_apply_check` | **自动检定＋待实际数量骰**：搜索耗时／DC 来自原书；成功记 `B2.heart_caps_found` 与 `B2.heart_caps_quantity_pending`，后者为 `actual_dice_required`。一次成功锁定是作者采用；库存、重复采集／再生和制药时间仍开放 |
| B6／53–54 | `object.B6.orange_crystal`、`stormwreck.B6.guards`；`service.py` 的 `object.strike` → `consequences.py` | **已有消费者＋资料**：碎晶／排气有消费者；二级增援数量是来源数据，本批未证明实际等级变体生成 |
| C3／57 | `check.stormwreck.C3.wheel` → `world_operation_consequences.py:_apply_check` | **人工豁免＋自动记事实**：按已有结果记 `ship.wheel_caught` 或 `ship.wheel_dropped`／`ship.c4_alerted(alert_source=wheel_drop)`；自动 Dexterity save 合同待接；船轮事实尚未进入下列 C4 摆位 |
| C4／57 | `check.stormwreck.C4.force_door`、`object.C4.desk`、`stormwreck.shipwreck.captain`；`world_operation_consequences.py`、`service.py`、`combat_common_v3/world_encounters.py:derive` | **已有自动消费者**：强门、门态、开桌及固定两僵尸链已有路径。`derive` 实际统计同场已完成的强门机械回执，多于一次选 `door_alerted`；它限定固定双人／两僵尸的抽象摆位。通用 `door_multiple` 警觉事实 producer、船轮警觉接该布局及二级第三只僵尸的此路径仍待接；精确距离是作者采用 |
| C9／59 | `object.C9.chest/journal`；`service.py` 的 open／read 与 `module_materials.py` | **已有自动消费者＋资料**：开箱与阅读事实有路径；完整日志来源文本按实际阅读 gate 开放，拿到对象不等于读过 |
| D4／65 | 日志五步和隐藏壁龛共六个 check；`module_operations.py`、`world_operation_consequences.py` | **已有自动消费者**：检定与知识／开锁后果有路径；日志、谜语和藏宝段依 gate 读取。每次六秒是作者采用；原文保留连续段 |
| D6／66–67 | `object.clear`／`object.assist_clear` → `observatory.py:_apply`；宝藏搜索 → `world_operation_consequences.py` | **单人／明确双人登记消费者＋待接前提**：当前人数分支为单人 30 分钟、双人 15 分钟；五人六分钟仅资料。静音模式依赖 `observatory_safe_interaction`，DC14 world check producer 仍缺；普通工作可能留下待实际睡眠／惊醒结果的 noise，清理结果也不等于已进密室。协助登记六秒属作者采用 |
| Spore Servant Octopus／79 | `service/combat_content/source_recipes/templates/stormwreck/stormwreck_spore_servant_octopus.json` | **仅作者模板／未安装机械**：stage 为 `SOURCE_BACKED_AUTHOR_TEMPLATE_NOT_MECHANICALLY_INSTALLED`；完整数值在资料中不等于执行器可运行 |
| Runara 身份／43 | A1 来源单元中的 GM 段 → 来源投影 | **GM 资料／人工揭示**：没有自动揭示事件；公开房间描述与内部身份分别读取 |
| Myla／Sparkrender／40–41、62–63 | `npc.myla` 及跨章 dependencies → 实体索引 | **资料／人工**：跨章关联可追溯；索引链接不等于已自动注入当拍或完成剧情 |

世界操作表现用 policy 为 `stormwreck.world-operations.20261103.1`（44 行），旧 `20261029.2`（41 行）仍服务旧档。B2／C3 操作表使用 pack UID 18／25，旧后果来源保持 legacy UID 24／31；C4 room 则是 `legacy_uid=32`、`pack_uid=26`。这些属于不同身份空间，按字段读取。

旧私有 `review/mechanism-capability.*` 是上一批记录。其“多次破门未接线”需按上表区分：固定 C4 抽象摆位已有按回执次数分支，通用警觉事实仍缺；旧表不足以单独证明当前运行能力。本批新说明只纠正能力描述，保持既有源和机械代码。

## C4：从完整原文追到可见范围

在本次候选根按此顺序核对；分享说明只保留 ID 和字段，原书正文及切分锚点留在私有文件。

1. `private/stormwreck-source/source-manifest.json` 确认输入身份；物理 **57** 页对应 API 索引 **56**。`raw-pages/page-057.txt` 保留整页原提取；`canonical-units/SW-SRC-057-02-c4-captain-s-quarters.md` 保留 C4 连续正文与页信息。现有单元的印刷页元数据为 24，仍以物理页为定位基准。
2. `records/entity-index.json` 的 `room.C4`／`object.C4.desk` 指向该单元。`records/visibility.seed.json` 保留沿用切分：开头公开，警觉／布置段为 GM，桌内物段以 `captain_desk_open` 为 gate，等级变体继续为 GM。段落以私有 anchor 分开，输出回执的 `ranges`／`withheld` 给出实际 Unicode code point 起止，可回原单元逐段对照。
3. 对应关系通过后，检查读取候选 `records/visibility.json`。`review/offline-cases.json` 里的 **`C4 public before desk`** 与 **`C4 public after desk`** 两例仅改变该 gate：之前应保留公开段并扣住桌内物，之后应带出相同来源单元的桌内物段；查看本次 `review/offline-assembly.json` 的逐例结果与 receipt。两例不操作真实书桌或存档。
4. 运行消费者的接线是 `service.py` 实际 open 产生 `captain_desk_open` → `module_materials.py` 输出 `fact.captain_desk_open` → `stormwreck_source.py:assemble_for_packet` 按共享／个人事实投影 → `attach_to_packet` 写演员 `module_play.source_units` 与各人物 `source_units`。导演由 `attach_to_director_packet` 取得 `materials.module_source` 的当前 GM 全文；全书通过导演 `module_source` 读材根按需读取。

每个视角的装配预算分别为 60,000 字符；超限整单元列 `missing: budget`、覆盖标 `partial`。个人发现只在相应人物视角开放，共享视角取共同事实。离线装配证明材料进入请求构造这一层；真实模型收到、遵守及长期游戏表现另验。

## 历史与本次分别记录

原基线的 23 页目检／37 单元、115 单元待目检，及 23 个来源／接线测试、21 个装配用例的旧结果均是历史证据。本次重新提取的目检为 0 页，单元保持待目检；本次装配、投影与隔离数目读取 `author-report.md`。空事实公开投影审计覆盖该输入状态；全书 gate-satisfied 审计、全书目检、真实模型与真人游戏均未由本入口完成。

C4 完整登船→破门→战斗→胜利→恢复链有主项目历史技术证据，当前材料流程沿用其参考意义，本批只检查上面的原文／可见性样本。软件通用化、另一模组、地图制作与能力补齐各自立项。
