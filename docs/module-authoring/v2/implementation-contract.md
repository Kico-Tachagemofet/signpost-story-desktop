# 模组制作 v2 · 实现接口合同

本文件把[工作流](workflow.md)、[材料格式](materials.md)、[稀疏机制词表](mechanism-vocabulary.md)和[验收要求](acceptance.md)接到现有四个 `scripts/module_author*.py`。**这是现行合同；命令示意、JSON字段、中性样例与独立真实小样已有实际执行记录，游戏接入另验。** 目标是换一个代理只凭这些入口即可制作、读取、检查和交付选定范围。

## 1. 版本选择与沿用范围

原件快照、raw、`project.json` 可继续使用 `module-authoring/1` 与现有来源记录格式；材料版本单独识别。v2草稿声明 `module-author-materials/2`，独立预期声明 `module-author-acceptance/2`。MA/1候选继续走旧材料和 `module-author-expectations/1` 路径。

一个候选维护一种材料版本；不同候选可以分别使用MA/1和MA/2。正常命令从声明的草稿或最近装配记录识别版本；二者冲突、一次输入混合版本、未知版本均为输入错误，保留旧文件并给出具体位置。原件项目格式仍为 `/1` 不表示材料必须为MA/1。

`schema --version {1,2}` 默认选择2，返回对应材料Schema与规程路径；显式1返回旧格式。`preview --version {1,2}` 可省略，省略时自动识别，显式值作为断言，与候选不符时报错。选择版本只选择合同，迁移留给另行明确的任务。旧命令参数和旧库函数调用继续有效；v2新增参数均有默认值。

## 2. CLI与库函数接线

以下参数通过 `module_author.py` 统一发现，所有 `--project` 都指一个明确候选。原件的 `ingest/read/render` 沿用当前签名、来源与校订语义。

| 命令与参数 | 库函数目标 | 输入与主要输出 |
|---|---|---|
| `assemble --project P --materials PATH [--materials PATH ...]` | `module_author_materials.assemble(project, materials_paths)` | 声明并装配这次完整草稿集合；写材料、canonical单元、索引、结构结果并刷新报告 |
| `preview --project P [--entities IDs] [--bindings IDs] [--units IDs] --view public\|gm\|character [--character-id ID] [--facts JSON_OR_PATH] [--max-chars N] [--version 1\|2]` | `module_author_materials.preview(project, *, entity_ids=(), unit_ids=(), binding_ids=(), view="public", character_id=None, facts=None, max_chars=60000, version=None)` | 从最近且仍适用的成功装配做作者预览；返回唯一正文 `text`、范围与读取回执 |
| `check --project P --expectations PATH` | `module_author_delivery.check(project, expectations_path)` | 校验同版本独立预期，执行其选定清单/预览断言；写 `review/expectations.json`、`review/independent-check.json`、用例结果与可读入口，刷新报告 |
| `report --project P [--materials PATH ...]` | `module_author_delivery.report(project, *, materials_paths=None)` | 可声明尚未装配的草稿集合；否则刷新已登记集合的当前状态；写同一份作者报告、索引与规程副本 |
| `package --project P [--mapping PATH]` | `module_author_delivery.package(project, *, mapping_path=None)` | 只处理明确请求的导出；使用显式五文件映射生成候选或具体缺项，刷新报告 |
| `schema [--version 1\|2]` | CLI分发选择对应文档 | 返回所选Schema及 `workflow/materials/acceptance/implementation_contract` 路径；v2还返回 `mechanism_vocabulary` 路径 |

`--entities/--bindings/--units` 是保留输入顺序的逗号分隔精确ID；库调用传序列。`--facts` 沿用JSON对象或UTF-8文件，形状为 `{shared:[], by_character:{角色ID:[]}}`。MA/2的 `--max-chars` 为正整数，单位见第5节；MA/1保留旧取值范围（含0）。MA/1不支持的绑定参数给出版本相关输入错误；现有MA/1实体/单元读取调用继续按旧语义分派。

`load_units(project)` 与 `validate_materials(project)` 也按装配记录的材料版本分派；校验函数返回结构和来源派生结果，独立原件理解、运行接线与真人验收各自保留证据层。v2词表校验约束字段名，扩展键遵循 `ext.<namespace>.<name>`；字段值沿词表建议和原件真实形状保存，复杂规则仍可保全文及真实未定项。

## 3. 命令结果与退出码

CLI每次输出一个JSON对象；库函数返回同一结果对象。共同字段为 `ok`、`status`、`exit_code`、`output`、`errors`、`pending`、`withheld`、`missing`、`next_actions`。`output` 为命名路径对象；各列表未使用时为 `[]`。问题条目最少有 `code/path/detail`，读取回执另附绑定、单元或共读组身份。

| 退出码 | 含义与例子 |
|---|---|
| `0` | 该命令职责成功：装配有效材料、返回可解释预览、检查满足所选预期、写出映射齐全的包候选，或如实刷新仍待制作的报告 |
| `2` | 输入/执行错误：坏JSON、版本冲突、重复ID、悬空引用、非法范围/参数、未知直接选择ID，或文件读写执行失败 |
| `3` | 前置缺失或指定职责尚未满足：还没有可用装配、材料变动待重装配、最新装配失败、有效检查输入的指定断言未满足，或明确请求的包仍缺映射/字段 |

MA/2顶层命令 `status` 使用下表稳定值；它与报告的 `authoring_state`、各层 `layers.*.status` 分开。MA/1保留原有status。

| 命令/情形 | `status`与退出码 |
|---|---|
| `assemble` | 有效材料装配：`materials_candidate` / 0；草稿结构或跨引用不成立：`invalid_materials` / 2 |
| `preview` | 有选择且无missing：`author_preview` / 0；有预算等读取missing：`author_preview_with_missing` / 0；空选择导航：`no_selection` / 0。withheld单独列回执，不把正常扣留改成missing |
| `check` | 所选检查满足：`passed_for_declared_scope` / 0；实际断言失败：`failed` / 3；有效预期的所选职责仍待满足：`pending` / 3 |
| `report` | 报告及规程副本刷新成功：`author_candidate_report` / 0；未登记、未装配或旧结果失败由报告字段如实表达 |
| `package` | 显式映射齐全、候选写出：`candidate_not_validated` / 0；请求的映射/包字段缺项：`pending_mapping` / 3 |
| 通用输入/执行错误 | `error` / 2；含未知直接选择ID、非法参数、版本冲突或执行异常。可定位的装配结构错误使用上列 `invalid_materials` |
| 通用前置缺失 | `missing_prerequisite` / 3；含尚无可用装配、当前草稿已变待重装配、最新装配失败，具体前置列入missing |

`ok` 表示该命令职责是否成功，等价于其 `exit_code == 0`，不作为模组全流程完成标记。CLI以结果的明确 `exit_code` 返回进程码，保留异常转换为2的兜底；移除“只要任意pending非空就统一判失败”的推断。

- `pending`：已有职责、问题或证据待完成，如真实 `open_items`、独立复核未做、运行未接线。
- `withheld`：本次视角/事实条件有意扣留的范围，附 `gm_only/other_character/fact_not_known` 等具体原因。
- `missing`：本次要求交付而未返回的材料，如组预算不足；明确前置与包缺项也列具体对象。

有未定机制问题的结构材料可装配、可读：`fields` 非空或 `open_items` 非空至少成立一项。装配成功不把未定能力写成已执行。预览如实返回预算缺失或保密扣留，本身可返回0；`check` 再按独立预期判定这些回执是否满足指定场景。报告如实显示待制作、失败或未装配时也可返回0。

## 4. 草稿集合、装配与新旧判断

用一个小清单 `records/authoring-inputs.json` 保存当前登记：`schema:module-author-inputs/2`、`module_id`、`materials_schema`、`selectors`、`files`、`observed_at`。`selectors` 是明确给出的文件/目录；`files` 是本次展开后的文件、`draft_id`、声明范围及文件状态。文件状态沿用 `{modified_ns, size}`；缺失文件记 `exists:false`。目录仅展开本目录的 `*.json`，沿现有文件名、解析路径排序；重复路径作为输入错误指出。

`assemble --materials` 与 `report --materials` 都以参数替换当前登记集合；追加/移除草稿时重新声明完整集合。省略 `report --materials` 时，只观察已登记选择器；新增到登记目录的JSON、登记文件删改、集合成员变化都能使旧装配过期。工具据此识别变化，候选外其它目录及工作区内未声明文件保持在本次范围之外。

登记先核文件可解析、模组身份及材料版本。登记不能成立时保上一登记，并记录本次输入错误；可识别集合的结构装配失败则保留该集合及失败记录。所有草稿须同 `module_id`、同 `scope.mode`，`draft_id` 唯一。各类型ID在整个集合内唯一，包括 `coverage.item_id` 和 `knowledge.fact_id`；重号带双方草稿/位置报输入错误。省略可选列表按本稿未登记处理。

成功装配的 `records/materials.json` 使用 `schema: module-author-assembled/2`、`materials_schema: module-author-materials/2`，包含合并列表、`drafts:[{draft_id,path,scope}]` 以及整体 `scope:{mode,source_refs}`。整体范围按来源块区间取并集；各草稿完整 `scope` 和 `purpose` 原样保在 `drafts`，不合成新故事目的。该文件是装配记录，和要求 `draft_id` 的单草稿Schema分开识别。

`records/units.json`、实体及读取索引与 `canonical-units/` 保存成功装配的版本身份和正文路径。单元由refs及明确校订派生；视图和绑定引用同一单元，装配不复制正文。`review/structure.json` 记录最近装配尝试及具体错误；成功装配有独立 `id`、`assembled_at`、输入集合快照及产物路径。沿用原子保存和简单备份，失败后上一版仍可恢复，报告指明其身份与过期原因；成功标记在这一批产物齐全后发布。

`authoring_state` 至少固定以下五值：

| 值 | 判定与可读说明 |
|---|---|
| `not_registered` | 尚无登记草稿且无装配；“来源已保存，尚未登记本次草稿” |
| `drafts_unassembled` | 已登记草稿、无成功装配且尚无装配失败；“草稿已有，待装配” |
| `assembled` | 成功装配仍对应当前集合和来源状态；“已装配，后续证据分层查看” |
| `drafts_changed` | 有成功装配，但当前登记集合/相关输入已变；“草稿变动，待重装配” |
| `assembly_failed` | 最近一次明确装配失败，尚未有更新的成功装配；“本次装配失败；上一版身份另列” |

`assembly_failed` 保留至后续装配成功，报告同时展示当前草稿状态；其它状态按是否登记、是否成功装配、输入是否变化推导。`report --materials` 只登记和观察，不能把旧产物变成新装配。无登记但有旧装配时可从其中保留的明确草稿清单补回登记；无法定位的输入如实列缺口，不遍历寻找替代稿。

证据按自己的输入判断新旧：装配依赖登记集合及相关来源；独立检查另含独立预期、所用装配与本次所选资产；包另含显式映射及其所用材料。仅映射文件变化只使包证据过期；正文、引用、视图或预期变化使相关检查待更新。报告生成时间不作为检查通过依据。版本信息用于追溯，新旧判断沿用文件状态与集合，无需增加内容哈希或运行时pin。

## 5. 预览、定向共读与正文预算

MA/2预览结果声明 `schema:module-author-preview/2`，正文、预算与回执使用以下统一语义。

v2直接选择的固定顺序为：依 `entity_ids` 顺序展开各实体 `reads` 原顺序，再处理 `binding_ids`，最后处理GM `unit_ids`。精确同类ID首遇去重。裸unit只供GM查原文；public/character通过绑定，character须给精确角色ID。空选择只返回导航和 `text:""`，不扩成全模组读取。

一个直接绑定激活所有包含它的 `trigger_bindings` 组。将这些组的全部 `trigger_bindings + required_bindings` 合为一个原子必要集合，含该直接绑定；组内按材料声明顺序、成员列表顺序首遇去重。附带绑定只参与这次必要集合，不反向激活其它组。一个直接请求激活多个组时先合并再尝试，不能先返回一组就宣称本次请求完整。

按 `view/character_id/facts` 投影每个绑定。public只用shared，character用shared加本人facts，GM读取完整源文。条件仅匹配精确fact ID；条件文字仍是原件/作者说明，不引入自然语言表达式执行器。作者输入facts保留 `identity:author_preview`、`facts_status:supplied_for_preview_not_gameplay_evidence`，不写游戏事实。

对候选正文按unit合并canonical区间，交叠及相邻区间取并集；同unit只出现一次，按首次有正文返回的顺序排列。每unit内按canonical起点排列，离散区间之间用单个 `\n`，unit之间用 `\n\n`，空正文不增加分隔符。`text` 是整个响应唯一正文；`units` 仅保 `id/ranges`、来源/视图等元数据，`ranges` 给canonical `start/end` 及指向顶层text的 `output_start/output_end`。

预算用Unicode字符数：`coverage.returned_chars == len(text)`，同时返回 `coverage.max_chars`。元数据不计入本项正文预算。每个原子请求先计算加入后的完整去重正文与真实分隔符，按实际新增正文计费；共享部分已经返回时不重复收费。足够才提交这一请求的新增正文；不足则本次新增部分全部不返回，保此前成功正文，并给组/绑定的 `missing`、`needed_chars` 和 `remaining_chars`。

`receipts` 依直接选择顺序保每次请求的 `{kind,id,group_ids,required_binding_ids,fulfilled,withheld,missing}`。`fulfilled` 明列实际返回的绑定/单元及canonical区间；重用已返回正文也能有自己的绑定回执。扣留范围与预算缺失各自记录，顶层 `withheld/missing` 提供汇总。缺失请求不会因只返回其中一组或共享片段而被标成功；同一正文在多份元数据回执中出现身份，不重复附正文。

直接绑定回执使用`kind:"binding"`、`id:<绑定ID>`；其fulfilled条目给`binding_id/unit_id/ranges`。顶层预算missing条目给`binding_ids/unit_ids/group_ids`及所需/剩余字符数，身份反映该请求处理时的未满足要求。与已有正文重合也必须生成本绑定的满足回执，不能只给首个入口记成功。

## 6. 独立检查与可选包

`check` 先核独立预期的格式、模组、范围、`basis:original_source` 和 `prepared_by`，再调用同版本 `validate_materials/preview`。v2结果声明 `schema:module-author-check/2`，用 `coverage.item_id` 对独立inventory，覆盖以所选范围内原件区间并集计算。只核本次实际存在和明确指定的现象，空白清单不足以证明已完成，也不把原书其它范围、未选资产、尚未请求的导出计入缺项。用例结果保存实际 `text`、回执及断言结果，可读报告链接到这些记录。

预期比较规则：`contains/absent`逐项检查顶层text；`exact_text`与text完全相等；`returned_chars`与coverage.returned_chars相等；included/excluded_unit_ids分别为返回units.id的子集/不相交集合；`missing_binding_ids`与顶层missing中binding_ids的去重集合完全相等。`missing_count`精确等于顶层missing条目数；`fulfilled_binding_ids`中的每项都须有同ID的直接binding回执，missing为空且fulfilled含该binding_id。前者为0与后者列两个ID，共同排除“正文看似对，但第二入口重复扣预算后缺失”的误通过。至少存在一个实际比较条件，空的contains等列表不单独构成有效用例。

输入格式错误返回2；缺可用装配/已变待重装配返回3；有效预期的指定检查失败或待满足返回3，给具体清单/用例。所选检查满足返回0，并声明覆盖范围及未覆盖项。真实未定问题若妨碍本次指定能力则明确待补；与本次检查无关的后续接线不会自动使原文/视角检查失败。检查证据的新旧只按其输入判断。

v2 `package --mapping` 输入一个显式对象，复用现五键 `manifest/map/encounters/statblocks/worldbook` 与已有缺项检查；它属于能力/模块适配层，独立于稀疏机制草稿。MA/1省略参数仍回退到旧 `materials.pack`。MA/2未提供映射返回3并列 `mapping_required`；已有映射缺字段返回3并给字段位置与下一步，保旧包可恢复且标旧。

有效映射写 `pack-candidate/<module_id>/` 及 `review/package.json`、`review/pack-mapping.json`、`pack-gaps.json`，v2结果声明 `schema:module-author-package/2`，输出仍明确 `candidate_not_validated`、`installed:false`、`production_connected:false`。导出成功只证明这个候选写出，独立包校验、运行、真人层各有证据。未请求package时报告包层为 `not_selected`，不影响材料/工作流的选定范围通过。最近有效映射路径及文件状态进入包层输入，映射变动使该层为 `pending_repackage`。

## 7. 机器报告的稳定字段

`author-report.json` 的 `schema` 为 `module-author-report/2`；以下字段名和含义稳定，其余计数与证据可增补：

| 字段 | 约定 |
|---|---|
| `module_id / materials_schema / generated_at` | 模组、当前材料版本（未登记时可为null）及本次快照时间 |
| `authoring_state` | 第4节五值之一；独立于整套流程是否完成 |
| `draft_set` | 当前登记的 `selectors/files/observed_at`，草稿分别保 `draft_id/scope` |
| `assembly` | `status/id/assembled_at/inputs/output`；status为 `not_assembled/current/retained_previous`，分别表示尚无成功装配、当前装配、保留的旧装配；无成功装配时身份、时间、输入与输出为null。id为候选内唯一记录号，另附 `latest_attempt:{attempted_at,ok,inputs,errors}`；尚未尝试时为null |
| `counts.draft_units` | 当前已登记集合可读取的草稿unit总数；未登记或无法完整统计用null；有真实空集合才为0 |
| `counts.assembled_units` | 最近成功装配单元数；从未装配为null。旧装配计数仍可显示，但由authoring_state与assembly标明旧版 |
| `layers` | 以下各层的 `status/current/evidence/detail`；current表示证据适用当前输入，不代表该层已通过 |
| `pending / errors / missing / next_actions` | 实际未定项、输入/执行问题、具体缺项及有范围的下一步；前述职责语义适用 |
| `output` | `report_json/report_markdown/readme/source_index/materials_index/coverage/guide` 等实际已写路径 |

保留层名 `source_ingested/materials_candidate/source_review/visibility_adoption/independent_checks/pack_structure/runtime_reading/human_acceptance`。`source_ingested.status` 为 `complete/incomplete`，`materials_candidate.status` 对应 `authoring_state`；独立检查区分 `not_run/passed_for_declared_scope/failed/pending/pending_recheck`，包层区分 `not_selected/pending_mapping/candidate_not_validated/passed/failed/pending_repackage`。check有效尝试返回pending/3时，该层记pending并保具体未满足项；尚未尝试或被前置条件阻止时保not_run（有旧证据则pending_recheck），不能把已尝试的pending混成没运行。原件复核、知情采用、运行和真人沿现有各层证据登记 `pending/pending_evidence/partial/passed/adopted/connected/not_connected/not_applicable` 等适用状态；无当前证据时current为false。报告只核外部证据文件及署名存在，不代签其中的事实。

例如先登记本套中性例有6个unit的草稿、尚未assemble时，报告应有 `authoring_state:"drafts_unassembled"`、`counts:{draft_units:6, assembled_units:null}`、`assembly.id:null`，下一步是装配现有草稿。可读页显示“草稿6；已装配：尚无”，不把尚未装配显示成“原文0，重新生产”。该片段只是预期断言。

## 8. 报告刷新与规程副本收尾

`assemble/check/package` 每次成功、职责未满足或失败后，由命令协调层尝试刷新同一个报告；报告失败独立列 `report_refresh_error` 及上一报告时间，命令不冒称收尾完成。避免让刷新再次触发装配/检查/导出，`report()`只读证据、登记明确集合、写报告与规程副本。若报告写入本身失败，退出2并保先前产物身份；已写好的装配/检查结果仍按实际说明。

v2 `_copy_guide` 复制 `workflow.md/information-processing.md/materials.md/mechanism-vocabulary.md/acceptance.md/implementation-contract.md/materials-format.schema.json` 及本套完整中性 `examples/` 目录（包括behavior-cases.md和split/part-a.json、split/part-b.json），保持候选内 `docs/module-authoring/v2/` 相对层级。复制范围是这套随程序提供的文档与例子，不沿外部链接寻找其它文件。报告、README及下一步链接均指对应版本副本。MA/1仍复制原两份规程/格式文件；v2入口不指回旧MA/1默认流程。规程缺失/复制失败明确报错，保旧报告及其版本身份。

交付入口继续提供 `author-report.md/json`、`README.md`、来源与材料索引、独立清单/实际用例和按需资产索引/接线交接；只给真实已写文件链接。无装配时材料索引列已登记草稿、范围及草稿数量；有旧版时分列草稿和旧装配。刷新不改写正文、不提升外部采用/运行/真人状态。

实现后的眼验交给Ada：打开候选README→作者报告，查看草稿/装配数量及快照→打开同源两个入口的实际预览→查看独立检查与真实未定项。应看到同源正文一次、不同入口/条件有各自回执、当前与旧产物身份清楚；不应看到未装配被判零产出、旧通过覆盖新草稿、未请求导出阻塞材料完成。此清单是待执行入口，不是本轮已做的真人验收。
