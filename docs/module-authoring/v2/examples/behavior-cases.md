# 四个关键行为例 · v2实施后执行

这些是明确预期；中性例已由v2工具执行，见`scripts/module_author_v2_test.py`。使用本目录的中性[source.txt](source.txt)，不需要真实模组或旧案例。材料与预期见[单稿](materials.json)、[预期文件](acceptance.json)；拆稿版本见[part-a](split/part-a.json)和[part-b](split/part-b.json)。单稿和拆稿是两种替代输入集合，不同时装配。

测试执行者用现有来源工具在全新候选保存source.txt，使其身份为s001.p0001；把本例JSON复制进该候选明确的drafts目录。每例记录自己的前置状态。项目目录以下记作P；命令参数与回执以[实现合同](../implementation-contract.md)为准。

## 1. 两入口、一个原文与一次预算

前置：单稿已成功装配。以public请求`binding_ids:["read.room","read.lila"]`，max_chars等于source.txt第一行的Unicode长度。对应机器用例是acceptance.json的`two-entrances-one-source`。

应有：

- `text`逐字等于第一行；`coverage.returned_chars`等于该行长度，missing为空。
- 返回元数据中unit.room只有一份正文范围；两个直接绑定均有自己的已满足回执。
- 角色名的范围被较大的房间范围包含，不能再附一遍名字或把预算重复扣掉。

机器预期同时给`missing_count:0`和`fulfilled_binding_ids:["read.room","read.lila"]`。后者逐项检查对应直接绑定回执的missing为空、fulfilled包含本绑定；只返回正确正文而把第二请求标缺失仍应失败。

这个例子同时核同源区间合并、入口回执与预算，单看contains或存在两个绑定不能证明去重成立。

## 2. 只有真实未定项的源规则

单稿中的mechanism.seal有原件位置、规则身份和open_items，没有fields。它引用的附录没有随本次资料提供，所以实际开启条件仍未定。

应有：

- Schema和结构装配接受该记录，装配命令exit_code为0；pending仍报告这项真实问题，不补null字段。
- GM读取read.seal能看到原件对附录的引用；材料能保存和查阅。
- 报告保未定影响，不出现“启封已能自动执行”或猜出的开启代价。它不是把任意项目待办伪装成机制。

## 3. 草稿已有、尚未装配

前置：全新来源候选，已把materials.json放入P/drafts，尚未assemble。执行`report --project P --materials P/drafts/materials.json`。

报告稳定断言：

```json
{
  "authoring_state": "drafts_unassembled",
  "counts": {"draft_units": 6, "assembled_units": null},
  "assembly": {"status": "not_assembled", "id": null}
}
```

这里只展示需要断言的字段，不是完整响应。报告应指向现有草稿及下一步装配；不得用“已装配0”推断没有制作。`report`本身成功返回0，也不因此推进独立检查/运行/真人状态。

## 4. 多稿合并保身份与范围

前置：把两个拆稿JSON放入P/drafts/split，声明集合只包含这个目录。执行`assemble --project P --materials P/drafts/split`，再刷新报告。

应有：

- `records/materials.json.schema`为`module-author-assembled/2`，`materials_schema`为`module-author-materials/2`。
- `drafts`保sample-a、sample-b的身份、路径、各自scope和原purpose；顶层scope只给同mode的来源范围并集，不另写一个合成purpose。
- 原文单元共6个，没有靠复制共读通则增加数量；报告draft_units与assembled_units均为6，authoring_state为assembled。
- 两个稿一起才能构成所声明集合；按全局ID解析绑定。字段缺省的列表视为本稿未登记，不能要求加空数组才能合并。

后续若加入相同draft_id或同类型重复ID，合同要求明确指出双方位置并退出2，不能静默覆盖；这一错误规则可在实现时用最小变体核，不扩展为所有排列。
