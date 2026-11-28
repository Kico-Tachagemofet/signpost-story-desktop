# BQ · 连续二维空间与高度

本包提供场景几何编译、导航、真实距离、视线、效果线、体积范围，以及可恢复的路径前缀。
它消费 `service.combat_rules` 的唯一共享契约，不加载引擎、桥、Host、模型、正式局或地图包。
本包尚未接入正式应用；代码候选、独立审查与 Ada live 是三个状态。

当前通行／真实区域边界及共享1.2费用区间增量已自验，等待BQ独验。
历史批准5397/70文件已完整备份；下列原阶段数据不冒充本增量结果。
已实际核主审批准BP-A1.2指纹`sha256:7687cc1cec85c19b337dec38af10e027263008a7723825fcb9e30d958906ddfa`，
107项完整公共测试通过。共享契约后续修订仍须新外部批准门；BP-B最终安装与正式四图另验。

## 启动和复现

在项目根使用 CPython 3.13 x64 Windows。系统包不需要被修改。

```powershell
python -B -m pip download --require-hashes --only-binary=:all: -r service/combat_space/requirements.lock.txt -d service/combat_space/wheels
python -B service/combat_space/bootstrap.py
python -B -m service.combat_space environment
python -B -m unittest discover -s service/combat_space/tests -v
python -B -m service.combat_space benchmark --repetitions 12
```

`bootstrap.py` 先校验八个轮子的 SHA-256，再仅解包到本目录 `.deps/`；没有下载或全局安装副作用。
`--target .deps-rebuild` 可独立重建；`--verify-only` 只检查。锁是 CPython 3.13 / win_amd64 专用。
下载失败不代表算法失败。原实验的网络／临时目录权限失败及局部重试留在证据记录中。

查询前会以包内**外部批准指纹**核验 `combat_rules`；契约正处于修订时返回
`CONTRACT_BASELINE_GATE`，不能拿目录内自封的锁替代批准。
数学版本和获批契约身份以 `environment` 与交付证据为准。

原阶段消费获批 BP-A1.1.0指纹`sha256:1dad491c438b63571fa46e832e8c9abe8fe7acea445dbffd6606de66fb54de64`。
原62项及离线依赖验证记录见`evidence/verification.json`，5397历史结果另封`evidence/before-traversal-results.zip`；
原代表输入12次完整查询
中位数 165.442ms、95%/最大 424.637ms、首次 424.637ms、暖几何 95% 179.313ms、禁用缓存 817.578ms。
这是本机有界合成样本；原先 3349.169ms 尾延迟和优化前后 profile 同目录保留，不能外推为正式应用保证。
`python -B -m service.combat_space.verify` 生成完整自验；`--post-performance` 只重验受影响项并保留已过的依赖／CLI 原始证据。
`python -B -m service.combat_space.probes.implementation_manifest --verify` 核对源码、锁和关键夹具摘要，供 K3/K4 记录实际消费版本。

生成的阶段报告是 `evidence/report.html`。可在浏览器直接打开，无外部字体、服务或模型依赖。
它使用真实查询的 JSON 和已知投影绘图，包含五组基准、性能分布和 Ada 眼验步骤。
它不是正式战斗界面，也不证明 K3 的事务、反应或实际付款已完成。

## K4：场景作者入口

```powershell
python -B -m service.combat_space validate-scene service/combat_space/fixtures/generated/demo.scene.json --demo --observer hero
python -B -m service.combat_space query --scene service/combat_space/fixtures/generated/demo.scene.json --query service/combat_space/fixtures/generated/demo.query.json --demo --observer hero
```

正式消费必须传 `--content-installation <BP-B/K3可信加载得到的文件>`，不能从行动请求正文
接受一份自签安装上下文。`--demo` 只用于本包明确标记的合成案例。正式几何与感知策略由 K4
提供绑定到该内容版本的 `Policies` 适配器；demo 的策略 ID 不会自动成为正式规则。

作者必须使用共享 `SceneState`；本包没有另一份 schema。先验共享序列化与语义，再验几何：

- 坐标是 1/1000ft 整数，无五尺格约束；拒绝浮点、NaN、超界和重复 ID。
- ring 不重复尾点作为闭合；至少三个不同顶点。外圈／洞可使用任一绕序，建议外逆时针、洞顺时针。
  自交、退化、洞越界、洞碰外圈或互相重叠均报具体对象位置；不使用 `make_valid`、`buffer(0)` 或 `set_precision` 修图。
- surface 带独立 layer、有理 `height_plane`、明确 `traversal_modes` 与 `floor_blocks`；`walkable` 只是“包含 walk”的严格兼容标。
  grounded position 的 surface/layer 必须匹配；生成地面点时 z 半远离零取整一次，检查量化点时按点到平面的**法向距离** ≤1u，
  不用陡坡放大的竖直差拒绝合法前缀。出生点及圆柱占位须落在合法面的联合支撑上，不能跨洞。
- `floor_blocks` 决定 surface 的零厚楼板阻挡通道；水面 `traversal_modes=['swim'], floor_blocks=[]`，普通陆地为 walk 加三通道。
  不支持缺字段猜材料，也不把游泳当飞行。陆→水用真实 shore 连接及显式 move.swim 能力；不会游／未选游泳模式者不能按步行过水。
  相邻兼容面共享支撑、只侵蚀联合外边界，圆柱可走过同高或坡面的真实接缝；恰好等宽的5ft通道保留闭边合法中心线。
  洞必须是真实 `holes`。楼梯、梯子和跳跃不是图上的箭头，必须有真实连接或显式选定轨迹。
- 墙是带 z 区间与 movement/vision/effect 通道的 Obstacle。门是 Obstacle 加 Door；open 移除该门的阻挡。
  箱子是带真实圆柱、高度和阻挡通道的 SceneObject。开门／推箱后显式增加场景 revision，并按实际发现更新知识快照。
- 普通面内段无需连接。连接绑定 from/to 面与端点；仅真正同 xyz、改变 surface/layer 的显式连接允许零距离／零空间费。
  每次需要动作的连接都列 `required_action_ids`，并按本次已选动作逐一绑定独立授权。

`MapTransform` 是独立显示校准工具：可逆仿射变换的像素只在作者／UI 边界存在，反变换后按世界精度取整。
像素、底图比例和 token 图片尺寸不会进入空间判定。

## K3：查询、费用和恢复

```python
from service.combat_space.engine import query, query_with_diagnostics
from service.combat_space.scene import compile_scene
from service.combat_space.paths import prefix_at, next_boundaries, Threat
from service.combat_space.trajectories import plan_selected_jump, first_collision
```

`query(scene, SceneQuery, installed_content=installation, policies=adapters)` 返回共享
`SceneQueryResult`；输入和输出都先 `validate_document`，再携带场景／原查询跑 `validate_bundle`。
`query_with_diagnostics` 另外返回已按观察者过滤的 Reasons 和合法落点建议，供 K3 组合 ActionPreview。
建议不会自动替换原意图，也不会替玩家花疾跑、跳跃或附赠。空间 route 只说明空间可行，不能替代 K1 预算和 K3 行动时点守卫。

五类查询各自独立：

| 查询 | 明确含义 |
|---|---|
| navigation | 世界任意端点与途经点；真实圆柱、地形、面／层／高度、连接和本次能力／动作授权；长度和费用分开 |
| range | `footprint_edge_3d` 是圆柱边界最小三维距；`origin_aim_3d` 使用双方体积中高；`horizontal_with_height_limit` 使用水平圆柱边距并独立核高度差 |
| visibility | 从观察者眼高中投出视线并验连续可见体积；显式光照、检测集和感知适配器。缺资料或不支持的感知策略为 unknown；记忆不冒充当前可见 |
| line_of_effect | 发射点为 actor 圆柱中高，到明确目标点；墙、物件、楼板与穿透策略独立于可见性 |
| coverage | 圆／锥／线／多边形／立方体与目标圆柱的闭体积交叠，再按传播源、效果线和楼板策略判连续可达体积 |

圈、锥和线的高度区间是闭区间；立方体 origin 为最小 x/y/z 角，向正轴延伸；锥从 world +x 逆时针计毫度；
线宽为总宽且两端平切。闭边界接触算覆盖。路径切线／沿边仅接触不产生 enter/exit；在闭边界起步向外产生 offset=0 exit，
向内不重放 enter；到终点刚接触可产生终点 enter。零移动不产生段和事件。区域穿入又穿出不会只比较起终点。

自动路由使用从多边形边界生成的 visibility graph；先试保守角点，连通失败再试完整曲线边界。
飞行从障碍边界和实际高度面生成空间候选，并逐段核 swept cylinder。没有人工格子或地图密节点。
地形按实际体积穿越区间记录精确有理`cost_spans`；几何段和一次连接授权保持完整。
重叠的困难地形采用当前最大费率，未覆盖时为1；显式挤行另加1，不把两个加价相乘。
路径在这些连续几何候选中选较低成本；没有宣称任意加权空间或三维世界的全局最短路数学证明。

**Jump 费用只收一次。** 作者 jump 连接和显式 jump 弧段的 `movement_cost_u=0`；真实距离仍保留。
固定 10ft 移动＋1 附赠由 Jump 定义在 `cost_commit` 收取且中断保留，不能按弧长／地形收费或按中断比例退费。
walk 等按距离的路段仍提供真实空间费用。单个已选授权只可用于一段连接，跨两次跳跃需要两个动作步骤，不能复用同一授权。
包含接近步行→Jump连接→离开步行的空间路线是多步计划：K3 必须分别报价／提交，真实 Jump 报价仅含 Jump 段；
不会把整条混合路线塞进一个普通移动意图，或用一份 Jump 固定费覆盖多个跳跃。

`plan_selected_jump(compiled, intent, definition, movement_profile, ...)` 只接显式 Jump
ActionIntent，正式 target 为 `path.destination` 且 `waypoints=[]`；起点取可信 actor 快照，
落点可以是任意合法世界位置，不要求作者提前建连接。定义／意图／规则／场景必须绑定，能力来自可信 profile。
当前 `maximum_jump_distance_u` 核起终点的三维直线距离，真实弧长单独记录；上升与 apex 另受 rise 上限约束。
曲线由 BQ 构建，apex 不得超过 `maximum_jump_rise_u`；折线弦误差加整数化误差 <1u。
它返回同一 NavigationPath，`input_fingerprint=fingerprint(intent)`，供 BP-B 的
`BudgetContext.path_request.type=selected_jump` 报价并由 K3 提交。`mode=jump` 本身不是付费证明。
4096 段内无法满足曲线误差会明确拒绝；不会降低精度悄悄通过。

`build_trajectory` 用于 K3 已明确选择的强制位移、传送、坠落等来源，来源绑定 input 指纹。
传送不扫中途区域，只报告起终点成员变化；强制／坠落不消耗按距移动费。是否触发 OA、伤害或实际资源由 K3 判。
`first_collision(authority, original_path, actor_id)` 追踪原路径，返回实际遇到的阻挡与准确前缀，
不能把另一条重规划路径冒充原动作。它是内部权威 API，不能序列化给玩家；K3 只公开本次真正遇到的发现。
隐藏孔洞、原支撑面消失或桥被撤也会返回 `support_loss`，按真实圆柱首次失去支撑的位置停／发现／交K3判坠落；
不是只查墙体碰撞，也不会提前把隐藏洞放进玩家路径。

NavigationPath 的每段带 mode、准确长度／按距成本、连接／授权和排序后的候选边界。
同位置先后固定为 exit → opportunity → enter → fall → discovery，同类按对象 ID；稳定 event ID 由精确查询身份生成。
`Threat(entity_id, reach_u)` 必须由 K1/K3 显式提供，BQ 不猜敌我、武器触及或 OA 资格。

`prefix_at(path, distance_u)` 在候选点**之前**暂停，返回实际落点、共享 PathCursor、已完成前缀与未执行尾段；
`consume_stop_boundaries=True` 用于 K3 已决定处理该处边界后继续。重复同一 cursor 不重放事件。
prefix 的 `movement_spent_u` 只累计路径中按距离的空间费；固定 Jump 费在 K3 paid-cost ledger，不二次放入这个数。
完成态 canonical cursor 为 `segment_index=len(segments), offset_u=0`，全距离／全空间费及全部已处理边界精确匹配。
中途零长接缝按 segment index 推进；只有一条零长接缝也可以区分开始和完成，恢复不死循环。
保存恢复读取原 immutable path 与 cursor，不调用 RNG，也不重规划。原预览身份须精确匹配；
实际执行推进后场景revision可以变化，须用下述原绑定核验和当前后段核验分别处理。

## K5：观察者边界

玩家查询必须绑定注册 observer。只使用其 `geometry_snapshot`、当前／记忆实体与物件／门／区域／光源快照，
绝不通过“已知 ID”回查隐藏现况。缓存同时绑定完整所选投影、内容、场景 revision 和策略，不只依赖静态 geometry hash。
已核的面内几何边在该编译快照内复用，还绑定角色真实体积、许可移动模式及精确端点，最多32768条。
每次公共请求仍跑完整文档／bundle／身份校验；动作授权、预算与原始意图不会由几何缓存授予。
同一观察输入下改变隐藏墙、单位、陷阱、物件或灯，不改变公共路径、费用、原因、候选或结果。公开 CAS revision 不作为隐藏 oracle 保密。

只把 observer SceneQueryResult、Reasons、合法建议和 K3 公开投影送给应用／AI。
CompiledScene、原 SceneState、内部权威路径、碰撞详情和 ActionReceipt 都不是客户端 DTO。
本地报告只含合成场景的已知投影，不靠 CSS 透明来隐藏一整份服务器真值。

## 库、精度、打包事实

选型实验在 `probes/assumption-plan.md` 先写预测／反证／标准；实际结果在 `evidence/assumption-result.json`。
本机实测 Shapely 2.2.0 / GEOS 3.14.1 / NumPy 2.4.6，CPython 3.13.2 x64。
官方资料只确认库能力；本机命令确认真实 wheel、DLL 与算法结果，两者在证据里分开。

- [Shapely 手册](https://shapely.readthedocs.io/en/stable/manual.html)：平面内核；本包独立实现 z、楼板、体积和垂直射线。
- [官方安装说明](https://shapely.readthedocs.io/en/stable/installation.html)：wheel 含 GEOS，无需本机编译。
- [受约束三角剖分](https://shapely.readthedocs.io/en/stable/reference/shapely.constrained_delaunay_triangles.html)：用于凸体分解；实验验证面积保留，没有把未实现 funnel 冒称为已通过候选。
- `requirements.lock.txt` 与 `wheels.lock.json` 钉精确版本／文件哈希；`licenses/index.json` 记录轮子原始许可路径和摘要。
  Shapely 为 BSD-3-Clause，GEOS 为 LGPL-2.1；本目录保存实际 LICENSE_GEOS、Windows runtime 与 NumPy 依赖许可。
  未来打包须保留本地 GEOS／GEOS_C／运行库 DLL 及原许可，本包未改宿主打包脚本。

坐标取整采用半远离零；比较容差 1u 与曲线最大误差 1u 独立。平面圆弧弦误差 ≤.25u；
连续范围体积裁剪使用总误差 ≤.5u 的包络。有限 LoE witness 只可证明 positive；negative 必须经连续凸体阴影半空间裁剪，
不会因目标中心、四个方向或固定高度都被挡就漏掉窄缝／上半身。

当前未接 Host / K3 真实付费与反应 / K4 正式四图 / K5 操作入口 / Ada live；
已测本机运行不等于另一台机器的打包验收。旧 lane/graph 入口和正式存档完全不由本包启用或迁移。

## K4C发现后的区域光照窄补丁

原67文件ea5e阶段结论保留。主审另授权本补丁；原源码、manifest与交接已逐项核哈希并保存到
`service/combat_content/maps/stormwreck_v1/evidence/bq-ea5e-rollback.zip`，回退收据同目录。
共享BP1.1契约、世界数学、移动和五查询形状均未改变。原生成报告是ea5e阶段证据；新补丁证据另列，不把旧计时改写成新实测。

可信内容适配器可以注册明确的区域ambient映射：

```python
from service.combat_space.policies import Policies, SightPolicy, RegionalAmbient
policy = SightPolicy('installed.light.v1', 'installed.obscurement.v1', regional_ambient=(
    RegionalAmbient('effect.known_hold_day', 'dark', 20),
    RegionalAmbient('effect.known_lower_day', 'dim', 10),
))
```

规则只匹配所选世界中实际存在的Region.effect_instance_id，并核其有限xy区域与目标中高点的z界。
layer是位置/显示上下文，不会把同一真实体积内的飞行目标排除；楼层分光仍由作者明确的有限高度决定。

完整目标体积视线保留连续阴影裁切。已被中心射线挡住的目标仍可能经孔洞或非中心狭缝可见；
有限射线包络只排除与观察点到整个候选体积的全部可能射线均不相交的遮挡物，不用中心点替代体积判断。
没有按ID名称猜规则，也不会拿记忆ID去查询隐藏实时区域。多个覆盖规则先选priority较高者，同优先级按策略声明顺序；
与region数组顺序无关。所选等级覆盖全局ambient，不能用max把bright全局下的货舱仍照亮。
随后真实点光源可在距离及实际视线均通过时增亮；这是环境亮度，不是任意黑暗法术的解释器。

未注册／缺感知策略返回visibility和lighting均unknown。适配器内容即使保持同一ID，改变映射／顺序／优先级
也会改变已有完整策略缓存键；策略映射不可变，不靠只钉ID复用旧结果。正式映射只能由BP-B/K3可信内容构建，不能从动作请求接收。
补丁回归入口：`python -B -m unittest service.combat_space.tests.test_geometry service.combat_space.tests.test_public_api service.combat_space.tests.test_regional_ambient -v`。

## 已批准5397真实运动边界修正

主审另授权两项由真实斜桅登台发现的修正；原b3f62/68文件已逐字节核验，保存至
`service/combat_content/maps/stormwreck_v1/evidence/bq-b3f62-rollback.zip`及同目录收据。
该修正已由主审75测试及原530带场景独验APPROVED，形成5397/70文件。
本次通行增量不会冒称未改动的5397；其精确回退包也已另存。

运动扫掠使用与原静态占位一致的整数内部高度区间：脚底贴顶或头顶贴底合法，向实体内部1u或2u即受阻。
障碍、多边形物件和圆柱实体采用相同判据，运动裁剪不再额外叠加射线的垂直1u容差。
视觉／效果射线仍按原闭体积和1u容差求交，不因运动贴面可行而穿透实体表面。

空中或跨支撑身份的段内插值使用`surface_id=None`，并保留明确空中端点的layer上下文；没有空中端点时沿用源layer。
只有两端明确共用同一surface/layer，或调用方提供同一真实支持面时，段内才保留地面身份。
精确起点和落点仍是原Position，普通同面地面路径与零长度身份接缝不变。恢复只内插原不可变path，
不会向当前隐藏权威查询另一块地板，也不重规划、改距离或改付费。

新回归覆盖ground→air→ground的climb与fly、跨区Jump的中途暂停、公共SceneState回填及JSON恢复，
并核同游标不重复触发边界。运行：`python -B -m unittest discover -s service/combat_space/tests -p 'test_*.py' -v`。

## K3受信穿行与1.2费用区间候选

此接口只供已安装内容的可信Python适配器使用；HTTP行动正文不能传一份policy或approval字符串取得授权。
BQ不决定阵营、体型类别、身体大小或挤行尺寸。K3从钉住的身体／姿态模板生成真实SceneEntity.footprint，
再提供已知非敌对或已获规则许可的体型差关系。实体一直保留，范围／射线／终点占位仍可查询它。

```python
from service.combat_space.traversal import make_traversal_policy, TraversalPolicy, verify_traversal_binding
from service.combat_space.trajectories import revalidate_original_path

selected = make_traversal_policy(
    scene, actor_id, observer_id=observer_id, policies=installed_policies,
    source_id=installed_policy_id, source_fingerprint=installed_source_hash,
    profile_id=installed_body_profile_id, posture_id=selected_posture_id,
    squeeze=explicit_squeeze_selected,
    passage_grants=known_grants,  # tuple(entity_id,basis,condition_id,condition_fingerprint)
)
answer = query(scene, request, installed_content=installation,
               policies=installed_policies, traversal_policy=selected)
path = answer['result']['path']
# K3 privately saves path, selected.to_snapshot(), and selected.snapshot_fingerprint.
# Both expected pins below come from trusted installation/plan storage.
original = TraversalPolicy.restore(saved_snapshot,
    expected_source_fingerprint=installed_source_hash,
    expected_snapshot_fingerprint=saved_policy_hash)
verify_traversal_binding(path, original,
    expected_source_fingerprint=installed_source_hash,
    expected_policy_fingerprint=saved_policy_hash)
current = make_traversal_policy(current_scene, actor_id, observer_id=None,
    policies=current_installed_policies, **trusted_current_physical_inputs)
authority = compile_scene(current_scene, installed_content=installation,
    policies=current_installed_policies, traversal_policy=current)
stop = revalidate_original_path(authority, path, actor_id, original_policy=original,
    expected_source_fingerprint=installed_source_hash,
    expected_policy_fingerprint=saved_policy_hash, cursor=saved_cursor)
```

`basis`只接受`nonhostile`或`hostile_size_difference`；BQ消费已授权结论，不从ID或生物类型猜关系。
factory先投影所选世界，再过滤未知关系。policy绑定角色／实际体积／姿态／完整所选条件和几何规则；
同ID改许可、来源、observer、体积、费率或区域传播源都会拒绝旧绑定或改变新身份与缓存。
policy的完整快照保存在私有计划里；只信path_id自填hash或从请求取expected hash均不是可信恢复。

非敌对穿行按圆柱真实3D交叠区间列困难地形；高度不交叠、脚／头贴面和侧边切线不收费。
自愿最终落点始终禁止实体内部重叠。动作被迫中断可以在已授权途中位置停住，K3决定后续流程；
不能把一个主动重叠终点包装成普通行走。显式squeeze每单位距离再加1，普通成本2、困难成本2时总3。
强制位移／传送／坠落不继承穿行许可；普通`first_collision`仍查实体阻挡。

`revalidate_original_path`不会把新的authority revision误当原path伪造。它先核原policy和path，
再追踪当前原路径后段；新实体、失去支撑、关系／姿态／体积或费用条件变化返回实际前缀停点。
新增许可不会替旧报价扩大授权。该结果是私有权威候选，K3只公开本次真正遇到的发现。

共享`service.combat_rules.path_costs`是唯一费用公式：每个segment到达前缀先积分精确Fraction，
再统一半远离零取整；先前已完成segment保留其原整数总费。零接缝`cost_spans=[]`，Jump整段费率0，
固定10ft＋bonus仍只由定义在cost_commit付。20ft连接的[0,7)/[7,13)/[13,20]费率1/2/1，
全价26ft，前5ft正好5ft；不再平均扣成6.5ft。

`Prefix.partial_segment`和裁剪后的`unexecuted_segments`元素只是展示view，带`view_only`及原segment的offset范围，
不再带可冒充独立PathSegment的cost_spans；它们不能包装为新NavigationPath执行。
继续付款始终是原path helper累计额的差。2u@1/2前1u取整付1、余段再付0，不能重建tail后又付1。

## K4受信区域传播候选

体积区域不按layer名字剪裁。相同高度、真实相连的不同layer可连续穿过同一区域；实际楼板仍会阻断。
circle／cone／line／cube具有明确几何anchor；遇介入楼板时用其center／origin／start／origin作传播源。
polygon没有固有源，平面无介入楼板时可直接判断体积交叠；需要楼板传播却未提供规则时明确
`REGION_PROPAGATION_REQUIRED`，不把首顶点、外接框中心或任一采样点当施法源。

```python
from service.combat_space.policies import Policies, RegionPropagation
point_rule = RegionPropagation(region_id, effect_instance_id, installed_source_id,
    installed_source_hash, 'point', origin=(origin_x_u, origin_y_u, origin_z_u))
contact_rule = RegionPropagation(terrain_region_id, terrain_effect_id, installed_source_id,
    installed_source_hash, 'ground_contact', support_surface_ids=frozenset(actual_support_ids))
adapters = Policies(penetrations=installed_penetrations, sights=installed_sights,
                    regions=(point_rule, contact_rule))
```

point规则绑定真实region/effect实例及实际源；ground_contact明确表示承载面的接触地形，
不是从多边形首点放射的效果。真实楼板裁剪使用连续凸体shadow；移动圆柱与剩余凸体的交叠使用
完整凸投影区间及单调根括界，曲线包络误差仍在固定1u容差内。没有用有限见证点证明不相交。
相同位置零seam只有成员实际改变时才出一次边界。区域原候选只代表路径上的时点，K3执行效果前仍核当前源是否有效。

已知区域的ground_contact承载面关联也按所选world投影，不只过滤未知region ID。
只知道ground时，真实策略增加未发现upper支持面不会改公开结果／策略摘要／缓存；全未知集合投影为空，
表示没有已知接触支持，不报一个泄露隐藏面存在的错误。authority保留完整关联并实校缺失来源。

本增量真实证据见`evidence/traversal-review.json`和`evidence/profile-traversal.json`，可看报告为
`evidence/report-traversal.html`。五类各12样本保留冷／暖／新目标／人物移动／门态变化及缓存开关对照；
存在超过1s尾延迟，尤其新场景身份，明确留作K4C／正式入口性能收尾，没有宣称全性能达标。
当前profile主要热点为完整公共JSONSchema验证；本轮未增加全局验证缓存、缩场景或跳过检查。

