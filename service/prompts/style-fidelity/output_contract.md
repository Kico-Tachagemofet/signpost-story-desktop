# 原文恢复版表达装配合同

目录版本为 `0.2.0-fidelity`，新请求使用统一场景化注册库。文学方法与范例保存原文；事实来源、人物决定权、引擎裁定及 narrator/1 JSON、npc_lines/prose_span 仍由现有宿主核心合同负责。

`actor-presentation/1` 的字段形状保持：

```json
{
  "schema": "actor-presentation/1",
  "blocks": ["technique.free_indirect"],
  "scale": "scene",
  "length": "expanded",
  "narrative_stop": "本场已经成立的经验与实际决定点"
}
```

- `blocks`：冻结目录中的零至两个不同 ID，按导演给定顺序装配。六个旧场景 ID 保留；十个跨场景方法由同一目录提供。`place_arrival` 与 `place_revisit` 继续互斥。
- `scale`：沿用 moment / exchange / scene / sequence，说明本轮覆盖的事情。
- `length`：保留 brief / standard / expanded 兼容标签。新版 length_bands 只包含原稿文字说明，不提供汉字数、段落数范围或输出裁切。
- `narrative_stop`：沿用本场安排与现有机械停点合同。

每个内置条目的 `guide` 与 `examples` 是完整字段；目录摘要不包含这两个字段。编辑器详情直接显示全文。导演提交 ID 后，程序冻结所选版本、指导与例文；演员使用该快照，普通与 runtime 调用同一个 actor_parts。

新增的 `examples_source` 仅记录示例文件路径，`source_unit` 记录来源单元；这两个附加元数据不改变编辑器的可编辑字段、保存载荷或 HTTP 接口。个人副本继续保存独立 guide/examples 与版本；内置更新不回写个人包。

旧冻结选择保留原全文及原装配策略。无注册库快照的旧 modular reader 仍读取未修改的 `prompts/style-module`；缺少可靠来源的旧记录沿现有明确错误或降级说明处理。此目录不承担旧版本的替换读取。
