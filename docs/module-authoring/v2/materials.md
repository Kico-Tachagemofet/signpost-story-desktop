# 通用模组材料格式 v2

状态：现行格式合同；v2 材料/预览/检查/报告路径已实现，中性例与独立真实小样已实际执行（私有范围），游戏接入另列。先按[信息处理方法](information-processing.md)确定要保住的职责；机器形状见[Schema](materials-format.schema.json)，命令与机器回执见[实现合同](implementation-contract.md)。中性样例见[原件](examples/source.txt)、[材料](examples/materials.json)、[预期](examples/acceptance.json)及[四个关键行为](examples/behavior-cases.md)。样例用于说明格式，不是已执行的通过证据。

格式服务三个问题：原文是什么、这次从何处读取、哪些结果有依据。源单元只存一份；视图与绑定不保存正文，也不冒充新增原书内容。

## 1. 包与来源

一个草稿声明`schema: module-author-materials/2`、`module_id`、`draft_id`、`scope`和`units`。`scope.mode`为`sample`或`module`，`source_refs`限定本次范围，`purpose`说明制作/验证目的。多草稿共享模组身份；合并时保草稿来源和范围。

其余列表按需出现：`views`、`read_bindings`、`entities`、`relations`、`mechanisms`、`knowledge`、`co_reads`、`coverage`、`assets`、`open_items`。省略表示本稿没有登记该类材料，不能据此把某个规则字段解释为零、免费或永久。空列表本身不改变完成状态。

引用沿用`{block_id,start,end}`：Unicode字符区间，end不含，省略边界表示整个块；图中观察另记bbox/来源说明。源单元为`{id,title,refs,corrections?}`，按refs顺序用换行拼接。校订`{start,end,old,new,reason}`以校订前拼接体为坐标，old匹配来源，区间不重叠。作者摘要或自己编写的正文放在派生说明，源单元没有text覆盖入口。

## 2. 实体与稀疏机制

实体最少记录`id/kind/label/source_refs`；`reads`只列本实体直接读取的绑定ID。别名、普通关系和派生summary按实际用途补充。普通关系不会触发自动读材；关系的来源说明它为何存在。

机制至少记录`id/label/source_refs`，并有非空fields或非空open_items。`fields`按实际规则填写，例如只给check、dc和success三项也成立。[机制词表](mechanism-vocabulary.md)规定常用键的含义；扩展使用`ext.<namespace>.<name>`并说明语义，Schema约束键名但不要求全填。

每个有值字段给`value/origin`。`origin`为`source/adopted/inferred`：source默认继承该机制source_refs，必要时给更精确refs；adopted给reason及decided_by；inferred给reason和依据。保留明确的0、false及原件确实给出的限制。未定问题只在确实影响本次理解/执行时进`open_items:{question,impact,source_refs?}`。不适用字段直接省略。

源文明确指向具体机制而必要规则暂缺时，可以只有open_items并省略fields；这允许保存和继续查阅，不表示能结算。一般项目问题留在草稿顶层open_items。多草稿的身份、范围合并、重号错误和装配结果身份按实现合同，不把多个purpose拼成新的故事目标。

能力适配作为后续独立报告：模块总体是否已接线、哪些能力有实际映射、哪些需要选择。v2不要求每个机制附一套相同的consumer=pending、verification和免责声明。已发生的规则采用仍留在对应字段或决定记录中。

## 3. 同源、多入口读取

`read_bindings`定义`{id,unit_id,view_id?}`。实体`reads`引用绑定；直接按绑定读取时，其ID也是可发现的入口。绑定的view_id选择同源视图；省略时为GM全文视图。裸unit读取供GM查原文，公开/个人消费通过绑定进行，避免工具猜测其用途。

`views`定义`{id,unit_id,default,segments?}`。default为gm或public；segments覆盖其中明确区间，包含start/end、audience（public/gm/character）、可选gate_fact；character段需要精确character_id。同一视图内区间不重叠，间隙沿default。一个unit可有多个视图，所有视图坐标都指向同一份校订后正文。

绑定与视图的unit_id必须相同。public使用shared事实；character使用shared加本人事实；GM看完整源文。可见性由角色、精确事实和所选入口共同决定，不执行自然语言条件。

**例：** 房间入口使用“进入时可见描述＋发现后线索”视图；人物入口使用该人物资料的范围，仍指同一个unit。第二个视图增加的是配置，不复制源单元，不新增正文或原书覆盖。

`knowledge`只记录有来源的取得条件、fact_id与接收范围（shared或personal；personal给接收角色ID）。角色ID可以是明确标识的作者预览角色，游戏绑定后再替换。事实的实际产生和存档属于游戏适配层。

## 4. 定向共读与预算

共读为`{id,trigger_bindings,required_bindings,reason}`。trigger_bindings中的任意绑定被本次**直接选择**时，激活这一组；组内所有触发项与required项共同成为本次必要集合。附带进来的绑定不继续触发其它组。多触发项意味着它们确实应共同读取；独立结果各建自己的触发组，可引用同一通则绑定。

所需的例外/附录直接列入该组required项。若附带通则还需要另一个例外，把那个绑定也列入本组，不依靠隐式连锁展开。一般关系保持索引用途。

各激活组是预算下的完整单元，按直接选择顺序处理；多个组可共享同一绑定/正文。先按本次视角投影，再对**实际返回的正文**去重和计量：同一unit相同canonical区间只输出一次；已返回部分不重复计费。预算不足则整组缺失，回执列组及所需绑定；已因先前组返回的共享正文仍保留。单独请求与组请求重合时也去重。保每个请求的fulfilled/withheld/missing回执，区分保密扣留与预算不足。

当前预算单位是Unicode正文字符（包括实际拼接分隔符），不是模型token或整条消息预算。派生视图不增加源单元数；实际输出文字仍占预算。

## 5. 覆盖、资产和报告

覆盖按所选范围中的原件区间并集核算，同源不同视图不会增加覆盖。`coverage`关联独立item_id与unit_ids，状态为handled/reference/open；后两者说明处理去向或具体缺口。结构覆盖、读序/内容校订、视角行为分别报告，任何计数都不能单独证明语义完整。

三类美术仍独立默认未选。选中时每资产有真实文件/来源位置、实体对应、展示范围、提取方式及实际尺寸。图中必要信息沿来源/机制记录；其观察摘要注明图源，不冒充文字层原文。资产文件存在、完成加工、已进游戏是不同状态。

报告的数据源是声明的草稿集合、最近装配结果及各检查证据。至少能区分：来源已保存、草稿已有待装配、已装配、草稿变动待重装配、所选检查通过/待修、可选导出状态；运行接线与真人状态单列。未装配时显示“已装配数量：尚无”，可以另列草稿数量，不能显示0后要求重新生产已有材料。

assemble/check/可选package完成或失败后更新同一报告；候选入口提供当前状态读取/刷新入口，并显示快照时间。利用已有文件状态/清单即可，范围内变动使旧证据待更新；原件版本用于追溯，不另加内容哈希运行锁。

## 6. 格式与实现检查边界

Schema检查形状；工具检查跨引用、范围、校订、视图所属unit、个人接收者及共读行为。独立读者检查切分/事实/条件是否忠于原件。原子保存、简单备份和失败保留上一版继续沿用。

旧MA/1字段只作兼容输入参考。v2实现者更新schema命令、读取调用方、装配/检查/报告及必要文档，确保同一流程使用同一版本。本轮不迁移归档案例；若未来显式迁移，只转真实有值字段、真实未定项及同源引用关系，保旧文件供恢复。
