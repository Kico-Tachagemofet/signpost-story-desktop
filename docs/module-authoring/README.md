# 模组作者材料入口

当前前向标准：从[信息处理方法](v2/information-processing.md)进入[工作流v2](v2/workflow.md)，用[材料格式](v2/materials.md)/[Schema](v2/materials-format.schema.json)、[机制词表](v2/mechanism-vocabulary.md)、[实现合同](v2/implementation-contract.md)和[验收要求](v2/acceptance.md)对齐结果。执行者使用明确范围的小样验证可复现性；原件可以换，完整模组生产由另行范围决定。

现有`module_author.py`支持 MA/1 兼容与 v2 材料/预览/检查/报告路径；`schema` 默认返回 v2，显式 `--version 1` 返回旧兼容格式。中性例与独立真实小样已实际执行（私有范围）；游戏接入另列。

## 既有Stormwreck专用入口（按需参考）

以下保留该书原有工具说明，不是通用v2的必读流程或验收配额。

---

# Stormwreck 作者材料入口

本入口把本机 PDF 整理成独立的作者材料候选：逐页原文、连续正文单元、来源索引、可见性草稿、能力说明与本轮检查报告。先生成候选，再审定内容和切分；正式来源的采用、游戏接入与实际游玩各自记录。

## 打开与生成

在发行仓根双击 **`author-stormwreck.cmd`**，在文件选择窗口选取本机持有的 PDF。选定后由 `scripts/stormwreck-author.ps1` 调用同一个 Python 入口；取消选择即结束。完成或停止时，终端会给出可打开的报告位置。

需要命令入口时，在发行仓根使用自己的 Python：

```powershell
python -X utf8 scripts/stormwreck_author.py --pdf "<本机 PDF 文件>"
```

`--pdf` 必填；`--run-id` 可指定本次名称，默认是 `stormwreck-日期-时间-随机后缀`；`--seed-source` 默认读取发行根 `private/stormwreck-source`。每次写入全新目录 `private/module-authoring-candidates/<run-id>`。重名时保留原候选，另建带 `-stopped-` 后缀的停止报告目录。

## 适配对象与输入

| 项目 | 身份与用途 |
|---|---|
| 原书 | *Dragons of Stormwreck Isle*，D&D Starter Set，Wizards of the Coast，2022，英文；当前适配的是 94 页合订 PDF 的文字层 |
| 来源层 | `source_id=stormwreck.pdf.2022`；`stormwreck-source/1`，提取器 `stormwreck-source-build/2` |
| 模组包 | `packs/stormwreck/manifest.json`：`id=stormwreck`、版本 `4.0`、schema `4`、`srd_basis=5.1`、等级 `1–3`；与来源层版本分别追踪 |
| 作者种子 | `manual-corrections.json`、既有 `visibility.json`、规则与禁泄漏词表、21 个既有装配用例及私有隔离标记；实际条数在本次报告中列出 |
| 内容输入 | 发行树的地点／物件目录、通行表、世界操作表、worldbook 与 manifest；它们提供已有稳定 ID、来源映射与作者采用值 |

工具按本书的页段、标题与既有种子工作。换版、换语言或换书时，先重新审定这些对应关系。出版来源、软件作者采用和待定信息分开记录；模组包的 SRD 标记不替原书或其它外部材料授予分发许可。外部内容边界沿用发行根 `THIRD_PARTY.md`。原书、页图、切分短语和含绝对输入路径的日志保留在本机 `private/`。

定位优先使用 **PDF 物理页（1 起始）**，API 的 `pdf_page_index` 为 **0 起始**。现有 manifest 记规则册物理 2–33、冒险册 34–81、角色卡 82–91、地图 92–94，印刷页映射按已有元数据：规则册 `physical-1`、冒险册 `physical-33`。本批未逐页复核印刷页，以物理页定位并保留原元数据供追溯。

## 打开候选看什么

以下路径均相对于本次候选根；本文件与[能力表](stormwreck-capabilities.md)会复制到候选 `docs/module-authoring/`。代码路径以发行仓根为基准，候选副本中的代码引用需回发行树打开。

| 位置 | 内容／状态 |
|---|---|
| `README.md`、`author-report.md`／`.json` | 本次输入、输出、计数、逐步状态、失败位置与待办；从这里判断本次结果 |
| `private/stormwreck-source/raw-pages/` | 逐页未改写文字及 extraction／layout 记录；地图等无文字页仍保留页面记录 |
| `private/stormwreck-source/canonical-units/` | 完整原文区块，仅经有记录的字形／排版修复；新提取全部待目检 |
| 同源根的 `coverage.jsonl`、`corrections.jsonl`、`manual-unapplied.json` | 每页／单元去向、每条修正与未应用的手工规则 |
| 同源根的 `records/` | units、实体索引、目录覆盖、索引缺口；`visibility.seed.json` 留沿用种子，`visibility.draft.json` 留新草稿 |
| `inputs/source-seed/` | 旧 manifest、units 与正文，供沿用追溯和本次逐字比较；历史状态与新输出分开 |
| `logs/` 与同源根的 `review/` | 本次步骤日志及装配／公开投影／隔离报告；失败时也保留 |

正文和分段对应核对通过后，沿用种子才写成候选 `records/visibility.json`，供本次既有装配与公开投影检查读取，随后生成独立草稿。正文变化使旧切分失去依据时，报告标待人工审定，保留已生成材料和种子；此时草稿尚未生成，依赖旧切分的后续检查也尚未执行。

## 怎样读结果

| 层次 | 本入口的说明 |
|---|---|
| 材料生成 | build → index → visibility 草稿；实际页数、单元、目录覆盖、索引缺口和未应用规则以本次报告为准 |
| 自动检查 | 在有效切分下执行既有离线装配和空事实公开投影审计，分别报告候选与实际发行根的私有隔离；`app/dist` 缺失标未存在／未覆盖 |
| 独立代码检查 | 23 个来源／接线测试和 pack validator 由独立检查窗口另行执行；封装报告标 `not_run_by_wrapper` |
| 历史记录 | 基线曾有 94 页／152 单元、23 页目检覆盖 37 单元；旧测试与 21 用例的旧成功记录只属于原批次 |
| 人工审定 | 本次目检从 0 页开始；整书正文、可见性取舍与真人入口验收保持待完成，自动成功不等于可玩 |

成功提示是“候选材料已生成；自动检查完成，原文目检／真人验收待完成。”停止提示会给原因及 `author-report.md`。先看失败／跳过项，再决定修输入、审定切分或重开全新候选。候选保持独立，工具结束后原正式源与游戏存档应保持原状。

## 本机依赖

作者工具使用现有 Python 环境和 `scripts/requirements-source-build.txt` 中的 **PyMuPDF**，Windows 双击入口使用 PowerShell 与原生文件选择窗口；隔离检查需要 **Git**。依赖缺失时按入口说明准备环境后重开，入口不会代装软件。提取及本批离线材料检查使用本地文件，不调用模型、embedding、网络 OCR 或收费服务。

独立测试还使用 pytest 及发行工程已有测试依赖。游戏的 Python 服务、Node.js／Electron、模型连接与账号属于另一套运行准备，见发行根 `README.md`；作者工具产出的私有文件可由现有来源读取器读取，游戏运行本身不依赖 PyMuPDF。
