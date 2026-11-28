# BP-A · 共用契约候选 1.2.0

这是一份可运行检查的接口地基，供 BP-B 规则、BQ 空间和后续执行器共用。
没有接入正式宿主、存档或应用，也没有完成战斗效果与地图算法。

在项目根运行：

```powershell
python -B -m service.combat_rules --help
python -B -m service.combat_rules check
python -B -m service.combat_rules fixtures
python -B -m service.combat_rules fingerprint
python -B -m service.combat_rules cost-cases
python -B -m service.combat_rules path-cost-cases --offset-u 5000
python -B -m unittest service.combat_rules.tests.test_contracts service.combat_rules.tests.test_costs service.combat_rules.tests.test_path_costs -v
```

`check` 检查序列化 schema、规则身份、规范样例及锁定指纹；成功返回 0。
`validate <文件>` 检查一个 DTO，错误返回 2；输出只列稳定错误码与字段位置。
没有服务启动、模型调用、随机骰、保存写入或安装动作。所有命令默认只读。

- [规范](SPEC.md)：字段含义、版本兼容、权威边界与后续责任。
- `contracts/v1_2/schema.json`：当前 JSON Schema Draft 2020-12；`v1/`、`v1_1/` 保留旧版原件。
- `validator.py`：`validate_document`、`validate_bundle`、`require_compatible_pin`、`replay_decision`、`validate_shared_selection`。
- `data/ruleset-v1.json`：固定普通 BG3 方向与已批准家规的示范身份；不能作为正式新局完整机制 pin。
- `fixtures/`：合法／非法文件、跨文件红队样例和阶段眼验卡。
- `evidence/`：执行记录；最终状态与指纹在独立验收后由主 session 登板。

schema 检查与 Python 语义／跨对象检查必须一起使用。只验 JSON 形状，不能证明
剩余资源、pending 继续权、隐藏信息或事件成本一致。真实事务与 live 门仍在后续棒。

导入方式：`from service.combat_rules.validator import validate_document, validate_bundle`。
传入普通 JSON 值，返回带 `code/path/message` 的错误列表；不修改输入。
一个文件只验形状及自身约束；bundle 同时提供场景、定义、原意图、pending 回执／窗口、
先前已提交的骰与成本事件，才能核准跨对象约束。示例按独立快照分组，不能把全部
`valid.json` 当成同一时刻的一局。

`rules_pin()` 只返回 contract/demo 身份。正式内容由 BP-B 验证不可变 ContentManifest 的
所有定义、效果、解释器和数据摘要后，提供闭合 ContentInstallation；先调
`require_mechanical_content(installation)`，再用
`pin_from_content_manifest(installation['active'])` 取得完整机制身份。调用校验／重发函数
时显式传 `installed_content=installation`；默认 demo 上下文会拒绝正式 pack pin。
同 ID／同版本的定义体被换掉，也会因 manifest 摘要不一致而拒绝。

`query_identity(scene, observer_id)` 绑定已知投影；
路径的 `input_fingerprint` 是原查询 input 的指纹，`path_fingerprint` 是去掉自身指纹字段后
整条路径的指纹。BQ 读取 `contracts/v1_2/schema.json` 和规范，输出相同 DTO，先跑
`validate_document` 再用完整上下文跑 `validate_bundle`。恢复只能消费原路径与记录结果。

用 `examples --kind SceneQuery` 发现样例名，用 `example query.navigation` 查看规范输入。
`validate <文件> --bundle` 对相干快照作跨对象校验。日常入口均只读。
正式 pack 可用 `validate <文件> --bundle --content-installation <安装上下文.json>`；
安装上下文必须由可信加载器取得，不能从行动请求正文接受。BQ 的隔离样例可以继续
使用标记为 demo 的夹具；接正式局时由 BP-B/K3 传入该局的精确安装上下文。

K6 的临时裁定可以通过同局／分支内的不可变扩展 manifest，组合白名单已有效果；
必须绑定真人确认事件，不能覆盖基础定义或添任意状态补丁。基础包与旧回执保留旧 pin。
本棒只交表达和校验边界，裁定器、加载器和实际执行仍在后续棒。

BP-A 锁住 `contracts/`、`fixtures/bp_a/` 及 `baseline.py` 列出的精确文件。
BP-B 可以新增 `data/bp_b/`、纯模块、独立测试与报告；不能改冻结文件后自行重封来绕过独验。
开发者命令 `python -B -m service.combat_rules.baseline seal-candidate` 只生成待审候选指纹，
不代表APPROVED。基线变更必须按规范重新审核受影响消费者。
消费方应从已批准交接取得精确指纹，传入
`verify_baseline(expected_fingerprint=approved)` 或 `fingerprint --expected-baseline <已批准指纹>`；
只相信目录内自带的锁，不能识别被另行重封的一整套契约。

Ada 可直接打开 阶段眼验卡。这些固定样例不等同于应用或 live 验收。

1.1 增加受限成本模板、可信输入投影 BudgetContext 和实际重算的 BudgetQuote。
固定 Cost 未改；合法预览显示已绑定的真实资源和数量。单独 DTO 的指纹校验不能证明
计算正确，动态成本 bundle 必须显式提供 `cost_contexts=[由引擎投影取得的上下文]`。
捏造报价再重签指纹仍会被实际重算拒绝；客户端传来的上下文不能升格成可信事实。
有路径时还必须给闭合 path_request：原意图、可信起点，以及原导航查询或 selected_jump
来源。空路径不能换目的地继续报零费；成功回执须按自身 request 完整支付 gross 成本。
`costs.make_budget_quote` 和 `costs.bound_costs` 是 BP-B 的纯报价入口，不扣资源。
运行 `cost-cases` 可看每条正反例的实际错误码；`cost-cases --case move_actual_path`
可展开完整合成输入。CLI `validate --bundle --trusted-cost-contexts <数组.json>` 使用
同一计算器；该参数只给可信引擎投影或隔离夹具，不能连接行动请求的自由输入。

跳跃路径还需每个连接一次的明确动作授权，单有跳跃能力不会免费跳跃。完整 Position
相同的零移动不付款也不提交机械事件；xyz 相同但换了 surface 的零费用接缝仍会改变位置。
当前 contract / spatial 接口为 1.2.0；ruleset / definition / general interpreter 语义仍为 1.0.0，cost interpreter 为 1.1.0。
原批准 1.0.0 的精确快照在 `evidence/approved_1_0_0/`，可从该目录独立运行旧 check 和
49 项测试，原批准不会自动转给新版。新版候选须重新独验后才能供 BP-B/BQ 接线。
Jump 固定付 10ft 移动加一次附赠，路径内 jump 段仅保留真实距离、不再按距离重复收费。
显式跳跃来源引用原 ActionIntent，普通导航仍引用原 SceneQuery 输入。Surface 现在必填
traversal_modes 与 floor_blocks，水面可游泳但不能当平地走，也不会自动成为遮光楼板。

1.2 给每个 PathSegment 增加必填 `cost_spans`：有序距离区间和精确有理费率，不再拿整段总价均摊前缀。`path_costs.segment_prefix_cost` / `path_prefix_cost` 是 BP/BQ/K3 共用的纯计算器；游标、报价和 movement 事件支付核验都用同一计算器。20ft连接只有中间6ft困难：总价26ft，但前5ft只付5ft。`path-cost-cases` 显示所有停点；`--offset-u 5000` 可直接核该反例。

每个原几何段内先精确合计各 span 再半远离零取整一次；不逐 span 取整，也不重做路径。按原 cursor 多次扣费只扣累计差额。零seam用空 spans，Jump 非零弧线用完整0/1费率，固定10ft+附赠保持不变。真实几何段之间仍保留既定1u量化，不能宣称任意重新几何分段都零误差。

历史获批1.1/1dad + BP-Bf91e/4d2b的独立可运行回退在 `evidence/approved_1_1_0_f91e/`，包括原完整包与十源；ZIP和逐文件manifest同目录相邻保存。新1.2候选不继承历史批准，也不会覆写旧包。
