# 功能设计参考

本目录保存从旧本地设计中择取的纯机制与必要代码片段，**尚未接入本版桌面应用**。文件仅作为设计参考，不注册 skill、HTTP 路由、按钮或可执行脚本。

- [遭遇与单击判定包](encounters/verdict-packets.md)：锁定层、内容层与独立符号存档。
- [进度与压力双时钟](encounters/progress-and-pressure-clocks.md)：进度、分桶、增减和打断；迁入意向默认 OFF。
- [整队回合](combat/party-round.md)：牌芯、属性证据、先手、行动模式与整队输出。
- [渲染合同](combat/render-contract.md)：旧包的渲染、目标和状态展示语义。
- [圣化效果卡](items/consecration-effect-card.md)：筊杯＋星骰简版。
- [完整施作设计](items/ritual-effects.md)：圣化/加护、六位证据和结果字段。
- [物品复核与采用](items/review-and-apply.md)：提案、待审、可编辑采用、拒绝与反馈。
- [旧机制代码选段](legacy-code-excerpts.md)：机械定义、包字段与物品差异原语。

简版效果卡与完整施作是两个保留入口。当前 DND 引擎仍掌握机械状态；旧合同中的 GM 扣 HP、神谕命中/先手、旧账本及压力钟尚未与它统一，不能当成已上线的第二套状态系统。

来源版本：判定包协议/双时钟 2026-06-11；旧包与桥的读取版本 2026-07-18；旧物品层 2026-06-13；整队方法原 v0.2 及后续通用支援条款。来源角色、剧情、祷文、实际字卡、专属物品和本机路径均从发行选段中排除。

这些方法曾依赖额外牌意、属性层、抽取和账本接口；本目录没有为它们新装运行依赖。实际首版运行资源另见 [runtime-methods](../runtime-methods/README.md)。
