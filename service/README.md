# service/ · 独立文游软件的宿主进程（棒 1 骨架 + 棒 2 叙述服务 + 棒 4 侧栏带入 + 棒 5a 宿主侧联调 + 棒 BR HTTP 密钥适配器）

这是契约 5《宿主接口契约》里"引擎进程"那一半的 Python 实现：本机 HTTP + 一次性令牌、健康与版本握手、
按局数据目录、事件日志追加 + 快照 + 局锁、状态切片、海滩三僵尸要用的几条引擎操作（棒 1）；再加上契约 3 的叙述服务：
`/input` 之后组输入包 → 调模型 → 校验 → 入账 → 停住等输入，每次调用都录制（棒 2）；再加上侧栏带入那一个接口：
`POST /imports` 写 `symbol.imported` + `constraint.activated`，`scene.left` 时约束过期成往事，`GET /view/constraints` 派生生效集合（棒 4）；
棒 5a 把正式入口接通：`main.py` 起来就能叙述（适配器按启动包 `config` 选）、宿主自己答浏览器预检、人物资料读 `../party/*.md`、
上下文从稳到变渲染、`retrieved` 槽位有内容。侧栏抽取本身在 `../sidebar/`（Node）；界面不含。

上游文档：`brainstorms/2026-10-19-独立文游软件研究/` 下的契约 1、2、3、4、5 与《设计决策记录.md》（§3.1 人物卡来源、§9 文风、§10 记忆与缓存）；Step Context 是
`handoffs/2026-10-20-AZ-竖切片棒1-宿主进程骨架.md`（棒 1）、`handoffs/2026-10-20-BA-竖切片棒2-叙述服务.md`（棒 2）、
`handoffs/2026-10-20-BC-竖切片棒4-侧栏切片.md`（棒 4）、`handoffs/2026-10-20-BF-竖切片棒5a-宿主侧联调.md`（棒 5a）。

## 分工（谁负责什么、数据从哪来到哪去）

| 文件 | 职责 |
|---|---|
| `main.py` | 进程入口。读启动包（stdin 第一行；开发态可用命令行参数）→ `Host` → `NarratorService(host)`（适配器按启动包 `config.providers` / `roles.beat` 每拍解析，缺省 `claude_cli`）→ 绑定 `127.0.0.1:<port>`（0 = 自选）→ stdout 打 `READY {"port", "pid"}`。绑定失败退出码 3，启动包读不出退出码 2。引擎日志写 `logs/engine/engine-YYYYMMDD.log`，令牌与密钥值进日志前被抹成 `<redacted>`。 |
| `app.py` | HTTP 接口面。除 `/health` 与预检（`OPTIONS`）外每个请求查 `X-Host-Token`，缺或错一律 401。预检由宿主自己答：`Origin` 等于启动包 `renderer_origin` 才附 CORS 头（棒 5a）。错误形状统一为 `{"ok": false, "error": {"code", "detail", "request_id"}}`。 |
| `host.py` | 宿主核心。一把进程锁；当前局上下文；写操作管线；重开对账；快照；`request_id` 幂等；事件流。棒 4：`imports()`（带入）、`constraint_expire()`（手动清）、`_expiry_drafts()`（`scene.left` 同批派生过期）、`view_constraints(include)`（生效集合 / 往事）。 |
| `engine_ops.py` | 引擎操作。直接 import `dnd_hub` / `dnd5e`，每个操作改内存态并产引擎事件草稿；状态切片。 |
| `events.py` | 事件信封（契约 2 §2）、ULID、追加式 JSONL + fsync、重开扫描与末行截断。 |
| `gamestore.py` | 每局目录、`game.json`、局锁（独占创建 + 心跳 + 残留接管）、快照文件与保留策略。 |
| `describe.py` | 一条事件 → 一句人话（演示与眼验用；叙述输入包的 `recent_beats` 事件摘要也用它）。 |
| `narrator.py` | 棒 2 叙述服务：`PacketBuilder`（契约 3 §2.1 输入包；棒 5a 加 `retrieved()` 检索槽位）、`derive_register`（契约 2 §3.19）、`PromptBundle`（提示词渲染 + 哈希；棒 5a 读队伍卡、按 `ordered_packet` 从稳到变渲染）、`Validator`（契约 3 §4.3）、`NarratorService`（工作线程里调模型、按顺序入账、取消、重新生成；棒 5a `current_adapter()` / `describe()` 按 `host.host_config` 选适配器）。 |
| `model_layer.py` | 契约 3 §7.2 最小抽象：`ModelRequest`（含 `key_ref`、`system_stable_len`）/ `ModelResult` / `CancelToken`；`FakeAdapter`（固定回复）、`ClaudeCliAdapter`（Claude Code 命令行）、`AnthropicAdapter`（Messages API 流式 + 两个缓存断点）、`OpenAICompatAdapter`（chat/completions 流式）、`UnavailableAdapter`（未知 kind 占位，调用即 `auth` 失败）；`probe_provider`（`POST /model/probe`）；`adapter_from_config(config, secrets_lookup)` 把启动包的 `providers` / `roles.beat` 变成适配器。密钥值只在调用栈上。 |
| `prompts/` | `base.md` 底层一份（≤ 70 行，"## 文风"段 ≤ 14 行）+ `occasion_exploration.md` / `occasion_dialogue.md` / `occasion_combat.md` 三块场合块（每块 ≤ 6 行）。 |
| `../party/` | 队伍人物卡 `ada.md` / `leon.md`（决策 §3.1）：`---` 之后的正文整段进 system 的"人物资料"段；本包只读，启动包 `config.party_dir` 可换目录。 |
| `fixtures/narrator/` | 假模型的固定回复（海滩三拍：提议检定 → 掷后 → 带入后）。 |
| `demo_beach.py` | Ada 的眼验入口（见下；`--model fake|claude_cli` 走棒 2 的拍流程）。 |
| `service_test.py` · `narrator_test.py` · `imports_test.py` | 无头测试（棒 1 / 棒 2 / 棒 4）。 |

`dnd_bridge.py` 继续服务酒馆，本包不 import 它。对引擎文件只加了两个入口：`dnd_hub.load_from(path)` /
`dnd_hub.save_to(data, path)`，原 `load()` / `save()` 改为调用它们，既有行为不变。

## 从源码怎么起

依赖就是仓库已有的 `requirements-dev.txt`（fastapi / uvicorn / pydantic），Python 3.13。

开发态（命令行参数代替 stdin）：

```text
cd <repo-root>
python -X utf8 -m service.main --data-dir service\.devdata --port 0
```

stdout 会打一行 `READY {"port": 51234, "pid": 12345, "token": "<64 hex>"}`。没给 `--token` 时令牌自动生成并附在这一行里
（只有开发态这样，方便手工 curl）。开发态没给 `--renderer-origin` 时预检只认 `app://grimoire`；没给 `config` 时叙述用 `claude_cli` 默认模型。之后：

```text
curl http://127.0.0.1:51234/health                       # 含 narrator: {"adapter": "claude_cli", "model": null}
curl -H "X-Host-Token: <token>" http://127.0.0.1:51234/game/list
curl -i -X OPTIONS -H "Origin: app://grimoire" -H "Access-Control-Request-Method: POST" http://127.0.0.1:51234/input   # 204 + 三条 CORS 头，免令牌
curl -H "X-Host-Token: <token>" -X POST http://127.0.0.1:51234/host/shutdown
```

发布态 / 由主进程拉起：不给命令行参数，stdin 第一行交 JSON 启动包（契约 5 §1.2-5 的形状，`port: 0` 自选端口），
就绪后 stdout 一行 `READY {"port", "pid"}`（不带令牌）。`POST /host/shutdown` 后进程退出码 0。

启动包里与叙述有关的三个字段（`config` 就是主进程 `settings.json` 的内容，`POST /host/config` 整份替换时同形）：

```json
{"boot": 1, "port": 0, "token": "<64 hex>", "data_dir": "…", "renderer_origin": "app://grimoire",
 "secrets": {},
 "config": {
   "providers": [
     {"id": "claude-cli", "kind": "claude_cli"},
     {"id": "fake-local", "kind": "fake", "fixtures": null},
     {"id": "anthropic-main", "kind": "anthropic", "base_url": null, "key_ref": {"store": "os_keychain", "name": "anthropic-main"}}
   ],
   "roles": {"beat": {"provider": "claude-cli", "model": null}},
   "rules": {"check_proposal_cap": 2, "recent_beats": 6, "sidequest_module": "off", "auto_begin_forced_encounter": false},
   "party_dir": null
 }}
```

- `providers[].kind`：`claude_cli`（无密钥，走本机 Claude Code 登录态；`model` 为 null 用命令行默认模型）、`fake`（测试用，`fixtures` 给固定回复目录，null 用 `service/fixtures/narrator/`）、
  `anthropic`（`base_url` 空取 `https://api.anthropic.com`；`key_ref.name` 对应 `secrets` 里的名字）、`openai-compatible`（`base_url` 必填且自带 `/v1`；`key_ref` 可为 null）——见"棒 BR"一节。
  密钥值没交付到 `secrets`（或 `POST /host/secrets`）时调用落 `beat.failed(error_kind=auth, detail="key_ref_missing:<name>")`，不发请求，进程不崩；kind 不认识的报 `unavailable`。
- `roles.beat.provider` 指向哪条就用哪个适配器；没给 `roles` 或 provider 找不到 → `claude_cli` 默认模型，引擎日志一行"使用默认适配器"。`POST /host/config` 换 provider 后下一拍生效。
- `renderer_origin`：预检与 CORS 只认这一个来源；缺省 `app://grimoire`。
- `party_dir`：队伍人物卡目录，缺省仓库 `party/`；换目录后下一拍重读。
- `rules.auto_begin_forced_encounter`（棒 BH，缺省 `false`，缺省值在 `config.RULES_DEFAULTS`）：为 `true` 时 `scene.entered` 之后宿主对当前地点 mode=强制、还没开过的组直接开战，不经模型（副路，决策 §5.4）。
  `POST /host/config` 推过去后，下一次进场（新建一局 / 换地点）生效；设置页暂时没有这个开关的入口。

数据目录：`<data_dir>/games/<game_id>/`（布局见契约 5 §5.1），引擎日志 `<data_dir>/logs/engine/`。
开发与演示默认用 `service/.devdata/`（已进 `.gitignore`）；测试用系统临时目录。

## 怎么跑测试

```text
python -X utf8 service\service_test.py
python -X utf8 service\narrator_test.py
python -X utf8 service\imports_test.py
python -X utf8 service\replay_test.py
python -X utf8 service\model_layer_test.py
python -X utf8 service\memory_test.py
```

各自末行 `通过 N · 失败 0`，退出码 0（2026-10-21 棒 BS：`service_test` 241、`narrator_test` 314、`imports_test` 58、`replay_test` 61、`model_layer_test` 113、`memory_test` 116）。测试用临时目录，骰子与茭杯都打了确定性桩（不 spawn 子进程），
内含一个后台线程的真 HTTP 服务（令牌 401、预检与 CORS 头、事件流续传、错误形状）。`narrator_test.py` 全部用假模型，不碰真模型；
棒 5a 加了三节：人物资料读卡 + 渲染次序、`retrieved` 槽位、按 `config` 选适配器（含 anthropic 占位 → `beat.failed(auth)`）。
棒 BH：`narrator_test` 加一节遭遇提议（结构解析、三种作废、stop 规则、落账开战、下一拍战斗拍、重新生成连带）；`service_test` 加主路（提议通过 → 开战 → 下一拍 combat / engine）与副路开 / 关两节。
棒 BR：新 `model_layer_test.py`（HTTP 密钥适配器，`httpx.MockTransport` + 本机 `http.server`，0 次真模型 / 外网）；`narrator_test` 加 Anthropic 适配器三拍一节；`service_test` 加 `POST /model/probe` 一节。
`imports_test.py`（棒 4）：两种 `into`、校验、幂等重发（内存缓存与重开后从日志重建）、场景内 / 场景外两种有效期、手动清、`include=expired`、HTTP 形状。
易 flake 的部分（流、锁心跳、取消、BEAT_IN_PROGRESS）建议跑 8 次：

```text
for ($i=1; $i -le 8; $i++) { python -X utf8 service\service_test.py | Select-Object -Last 1 }
for ($i=1; $i -le 8; $i++) { python -X utf8 service\narrator_test.py | Select-Object -Last 1 }
for ($i=1; $i -le 8; $i++) { python -X utf8 service\imports_test.py | Select-Object -Last 1 }
```

改过引擎文件时再跑 `python dnd5e_test.py`、`python dnd_bridge_test.py`（设 `DND_HUB` 指向临时文件，照 `scripts/test.ps1` 的做法）。

## 怎么跑演示（Ada 眼验）

开一个终端：

```text
cd <repo-root>
python -X utf8 service\demo_beach.py
```

**该看到**（顺序固定，数字每次不同）：

1. `[宿主] 已在 127.0.0.1:<端口> 就绪` 和 `[握手] ready=True 引擎 0.1.0+dev · engine-api/1 · events/1 · narrator/1 · state_schema 7 · pack_schema 4 · scripts {...全 True}`；
2. `[开局] 新建 beach-<时间>（风暴礁岛之龙）revision=1`，接着 `[开局] 打开 … 地点 drowned_sailors`；
3. `[输入] player.action 落账：event_id=… seq=2 beat=b-0001`；
4. `[检定] Ada 察觉：d20=<数> 修正+3 总值 <数> vs DC 12 → 成功/失败`——骰子数字来自引擎；
5. `[遭遇] 岸上一波·溺亡水手（强制）上怪 僵尸A、僵尸B、僵尸C；推进到 等 Ada 出手` 或 `战斗结束`；
6. `[事件日志]` 下面每行一句：`#1 进入场景`、`#2 你的输入`、`#3 检定`、`#4 遭遇开始`、`#5 先攻：…`，之后是轮到谁、逼近、茭杯、攻击；
7. `[关闭] 落快照 main@N，释放锁`，然后 `[重开] 从 seq N 接上（revision R，对账一致）`——N 与上一行一致；
8. `[退出] … 服务线程已退出`，最后一行 `[目录] …\service\.devdata\games\beach-<时间>`。

**不该看到**：任何 `Traceback`、`[失败]` 行、"酒馆"或 "SillyTavern" 字样、端口 8849、要你手动起别的进程的提示。

看完可以打开 `[目录]` 那个文件夹：`events.jsonl` 每行一条事件；`snapshots/main@N.json` 是关闭时的快照；
`engine_state.json` 是引擎状态（`meta.host_revision` 与 `meta.last_commit` 是对账用的）。

## 棒 2 · 叙述服务（Ada 眼验两步）

### 第一步：假模型跑三拍（不花钱，几秒钟）

```text
cd <repo-root>
python -X utf8 service\demo_beach.py --model fake
```

**该看到**（顺序固定）：

0. 棒 BJ 起三拍里的台词都是先英后中：拍 1 Leon 一句；拍 2 Ada 一句（`“…A ring. Someone's ring.” “……戒指。是谁的戒指。”`）+ Leon 一句；拍 3 Ada 一句 + Leon 一句；事件日志里有 `台词 Ada：…`。
1. `[模型] fake：固定回复 3 条`，`[开局] … 地点 drowned_sailors`，`[输入] 拍 1：… call_id=call-0001`；
1b. `[副路] rules.auto_begin_forced_encounter = false（缺省）；进场后 combat.active = False`；
2. `[拍 1]`：固定正文（锈剑、礁石后的呼救、Leon 一句话）；`本拍 register：{'occasion': 'exploration', 'length': 'long', … 'decided_by': 'carry'}`（缺省长拍）；`停住：check_or_engine · 等 roll`；
   `录制：第 1 次 ok · fake / fake-fixture · … · 作废 0 · 丢弃 0 · 校正 1`；`提议检定 cp-0001：Ada 察觉 DC 13` 下面三行"不确定 / 后果 / 没法直接做到"都有字；
   三条 `建议[...]`（ada 两条、leon 一条"去沉船残骸里翻那只装船长日志的铁箱"），括号里写着来源（`module_hook hook:…` / `wild`）；
   `materials：{"brief_id": null, "constraint_ids": [], "symbol_import_ids": []}`；`await.input：check_or_engine · roll`；
3. `[掷] cp-0001 → 引擎 check.resolved：Ada 察觉 d20=<数> 修正+3 总值 <数> vs DC 13 → 成功/失败（origin=narrator_proposal …）`——骰子数字来自引擎，每次不同；
4. `[拍 2（掷后）]`：正文写到铜戒与"罗盘玫瑰号"；`停住：new_info · 等 ada`；`本拍 register：… decided_by: narrator`，`mood_hint` 是拍 1 留下的那句；
5. `[带入] 脚本写入 symbol.imported + constraint.activated cn-0001（…）`；
6. `[拍 3（带入后）]`：`丢弃：action_suggestions.ada ← wild_cap`（第二条野牌建议被丢并记录）；正文写到三具僵尸到了剑尖前；
   `停住：check_or_engine · 等 ada · 遭遇开始：岸上一波·溺亡水手 · …`；`提议开战：en-0001 · 岸上一波·溺亡水手`；
   `materials：{"brief_id": null, "constraint_ids": ["cn-0001"], "symbol_import_ids": ["<一串 id>"]}`；
   接着 `[遭遇] 由叙述提议开 岸上一波·溺亡水手（en-0001，第 0 组）`、两行理由、`encounter.proposed #<n>`、
   （棒 BK 起）`[弹窗] await.input #<n> awaiting=encounter · proposal_id=en-0001 · label=… · mode=强制`、`[确认] 脚本答 begin … call_id=None（不调模型）`、
   `engine.combat encounter_started #<n+2>：… 上怪 僵尸A、僵尸B、僵尸C · cause=encounter_proposal`、`engine.combat initiative …：先攻 <五个名字按骰子排>`；
6b. `[组包] 第四次组包（只组包、不调模型）register = {occasion: combat, length: short, decided_by: engine} · state_slice.combat.active = True`；
7. 拍 1 之后两行（棒 5a）：`[人物资料] 来自 party\ada.md、party\leon.md；段落前两行：` 下面是 `### Ada（队伍人物卡 ada.md）` 与卡正文第一行；
   `[检索] retrieved 0 条 · prompt_blocks.party_sha256 <16 位>… · render_order stable-first/1`（开局第一拍没有往事，0 条是对的）；
8. `[事件日志]` 每行一句：`#3 模型调用 call-0001 第 1 次：ok（fake / fake-fixture …）`、`#4 叙述 call-0001（exploration/long by carry → 下一拍 exploration/short）`、
   `#5 台词 Leon`、`#7 提议检定`、`#8 等你的输入（check_or_engine · roll）`、`#9 你的确认`、`#10 检定`、…、`#15 符号带入`、`#16 约束生效`、
   `#23 提议开战 en-0001：岸上一波·溺亡水手（第 0 组）· …`、`#24 等你的输入（check_or_engine · ada）`、`#25 遭遇开始：… 由叙述提议开`、`#26 先攻：…`
   （先攻里僵尸排在 Ada 前面时，后面还会跟几行僵尸的回合）；
9. `[流] 看到的帧：{'call.status': 6, 'call.delta': <几十>, 'event': <二十几>, …}`，然后 `[退出] … 服务线程已退出`、`[目录] …\games\beat-fake-<时间>`。

**不该看到**：`Traceback`、`[失败]`、`结果 failed`、`作废 N`（N > 0）、`模型尝试 2 次`、任何一拍缺 `await.input`、`[人物资料] 来自 （没有人物卡，退回引擎字段）`、
`开战提议作废`、第四次组包的 `decided_by` 不是 `engine`。

**先不开战那条路**：`python -X utf8 service\demo_beach.py --model fake --encounter-choice hold`，该看到 `[确认] 脚本答 hold`、`encounter.proposal_voided … held_by_ada`、`await.input … none · 等 ada … combat.active = False`，第四次组包 `decided_by: narrator`、`combat.active = False`。

**战斗两回合（棒 BN）**：同一条 `--model fake` 命令，开战确认 begin 之后接着出现 `[回合] 第 1 回合 · 轮到 Ada · phase=ada_turn`、先攻顺序（▶ 标当前）、双方数字条与距离档、`可用动作：攻击 ▸ …（近·够不到）…；移动 ▸ approach/pull（剩 3 步）；等待`；
`[动作] POST /input kind=combat_action {...}`（够得到就先攻击，够不到先靠近）→ 若干行引擎事件（她的动作、`轮到 僵尸B`、攻击、Leon 的茭杯、`第 2 回合开始`）→ `[拍 · 战斗第 1 次]`，`本拍 register：{'occasion': 'combat', 'length': 'short', … 'decided_by': 'engine'}`、`停住 turn：{'round': 2, 'actor': 'Ada'}`；
第二次换另一种动作；骰子是真随机，谁先手、谁倒下每次不同（她被打倒或战斗提前结束时会打印"现在不是 Ada 的回合"并停手）。

**副路（进场即战）**：`python -X utf8 service\demo_beach.py --model fake --auto-begin`。该看到 `[配置] POST /host/config rules.auto_begin_forced_encounter=true`、
`[副路] … = true（--auto-begin）；进场后 combat.active = True`、紧跟一行 `engine.combat encounter_started #2：岸上一波·溺亡水手（强制）… cause=auto_forced` 与先攻；
`[组包] 拍 1 输入包 register = {occasion: combat, length: short, decided_by: engine}`；事件日志 `#2 遭遇开始：… 进场即战（副路）`。只跑这一拍就收。
不加 `--auto-begin` 时（上面第一步）`进场后 combat.active = False`，第一拍是探索拍。

### 第二步：真模型跑海滩三拍（用 Ada 的 Claude Code 订阅；三次调用，一共约三四分钟）

```text
python -X utf8 service\demo_beach.py --model claude_cli
```

三拍输入固定：「我蹲下身，拨开沙子看那截锈剑。」→「我把剑从沙里拔出来，站起身，看向水线那边爬上岸的东西。」→「我握紧剑，朝离我最近的那一具迎上去。」

**该看到**：`[模型] claude_cli：可执行文件 …\claude.exe`；`[组包] 拍 1 输入包 register = {occasion: exploration, length: long, decided_by: carry}`；
每拍 `[拍 k] … 模型尝试 1 次 · 结果 ok`；`录制：第 1 次 ok · claude_cli / <模型名> · …tokens · <几万> ms`；拍后一行 `[遭遇] …`（提议开战时有"由叙述提议开"与先攻，没提议时"这一拍没有通过的开战提议"）；
末尾 `[组包] 第四次组包 … register = …`（开过战时是 `combat / short / engine`）；
一段真模型写的正文（内容每次不同）、`停住：<五种之一>`、`下一拍 next_register：{...}`、建议带来源（多数是 `module_hook hook:…`）、`await.input`；
`[人物资料] 来自 party\ada.md、party\leon.md` 与 `[检索] retrieved 0 条 …`；
`[录制] model.call_recorded 字段：[...]`（字段名清单，里面没有 key / secret / token 一类字段）；
`[录制] 模型 … · 用量 {'input_tokens': 2, 'output_tokens': …, 'cache_read_input_tokens': 0, 'cache_creation_input_tokens': <一万上下>}`（命令行把整份提示词算进 `cache_creation`）。

**不该看到**：`结果 failed`、`错误 {...}`、`[失败] 这一拍没有正文`。看到了就把 `错误` 那一行原文发我（常见是命令行没登录：从普通终端跑 `claude` 登录后再试）。

录制在 `[目录]` 那一局的 `events.jsonl` 里：`model.call_recorded` 那一行带完整 `input_packet`、`raw_output`（模型原文逐字）、
`prompt_rendered_sha256`、`prompt_blocks`（含 `party_sha256`、`render_order`）、`usage`、`latency_ms`。2026-10-20 23:01 那一局（三拍，台词双语、她有台词，第三拍提议开战）已复制为金录像 `fixtures/golden/beach/`。

### 提示词文件在哪、怎么换场合块

- `service/prompts/base.md`：底层一份，承载职责分工（契约 3 §4.1）、停点、输出结构（§3）、文风；占主导。总行数 ≤ `config.BASE_PROMPT_MAX_LINES = 70`，
  "## 文风"段 ≤ `config.STYLE_SECTION_MAX_LINES = 14`。文风段按《参考材料评估-酒馆预设与DM卡.md》"取什么"八条写成正向句（人物关系先做现实检查、具体动作代替隐喻、
  检定失败只取消那次该给的信息、信息前置名词稳定局势可复述、后果具体至少一样可见地变了、同一情绪换承载物、人物不复述已知事件、他的负面照写），
  §9 的"这一拍结束时什么再也回不到原样"是其中一句提醒。
- `service/prompts/occasion_exploration.md` / `occasion_dialogue.md` / `occasion_combat.md`：按本拍 `register.occasion` 三选一拼在底层之后，
  每块只说这个场合注意什么，行数上限 `config.OCCASION_BLOCK_MAX_LINES = 6`（`PromptBundle.over_limit` 会列出超限的块，测试里断言为空）。
- **system 段次序（决策 §10 从稳到变）**：底层 → `## 人物资料`（`party/<name>.md` 的正文整段，按队伍顺序；没卡的队员退回引擎身份字段并留一句"尚未提供队伍人物卡"）→
  `## 本拍场合：<occasion>` + 场合块 → `## 长度`（句数带，`config.BEAT_SENTENCES`）→ `## 氛围提示`（上一拍 `next_register.mood`，有才加）。
  场合块之前的内容整局不变，供应商侧提示词缓存按这段前缀命中（约 6.4K 字、估 2.9K token；真模型金录像整份提示词 `cache_creation_input_tokens 10399`）。
- **user 段次序**：输入包 JSON 的键按 `narrator.ordered_packet` 排——`narrator_contract, game_id, branch_id, mode, style, rules, state_slice.hooks`（随幕变）→
  `retrieved` → `recent_beats` → `active_constraints` → `pending_engine_results` → `register` → `brief` → `state_slice`（其余字段）→ `input` → `at_seq, call_id, idempotency_key`。
  `state_slice.hooks` 以这个字面键名单列在前，`state_slice` 对象里不再含 `hooks`。只动渲染次序，输入包字典与 `model.call_recorded.input_packet` 不变。
- 整段 system + user 一起算 `prompt_rendered_sha256`；`model.call_recorded.prompt_blocks` 记 `base` / `occasion_sha256` / `party_sha256`（人物资料段）/ `render_order = "stable-first/1"`，换了哪块回放时能对账。
- 写法按决策 §7：职责与数据流、正向句。改完跑 `narrator_test.py`，它会 grep 禁令词与行数；改完按 `fixtures/golden/README.md` 重录金录像。

### 怎么用假模型 / 真模型（四种适配器）

- 假模型：`model_layer.FakeAdapter()` 读 `service/fixtures/narrator/*.json`（按文件名顺序取；文件里给了 `idempotency_key` 就按键匹配）。
  每个文件 `{"status": "ok", "output": {<契约 3 §3 的对象>}}`，也可以 `"raw_text"` 给一段坏原文、`"delay_ms"` 模拟慢调用、`"status": "failed"` + `"error"` 模拟失败。
  测试里直接 `FakeAdapter(responses=[...])`，每项可以是 dict / 字符串 / `callable(request)`。
- 命令行：`model_layer.ClaudeCliAdapter()`。找 `claude.exe`（npm 全局目录 `node_modules/@anthropic-ai/claude-code/bin/`，找不到退回 PATH 上的 `claude.cmd`），
  命令 `claude -p --output-format json --tools "" --no-session-persistence --system-prompt <渲染好的系统提示词> [--model X]`，用户消息（输入包 JSON）从 stdin 喂，
  cwd 是系统临时目录（不在任何仓库 `CLAUDE.md` 树下），环境里去掉 `CLAUDECODE` / `CLAUDE_CODE_*`（在 Claude Code 会话里嵌套跑也行）。
  密钥由命令行自己的登录态持有，本层不经手；`config.CLAUDE_CLI_MODEL = None` 用命令行默认模型。
- **命令行 JSON 的实测形状**（2026-10-20，Claude Code 2.1.304）：stdout 一个对象
  `{"type":"result","subtype":"success","is_error":false,"duration_ms":…,"num_turns":1,"result":"<模型回复文本>","session_id":"<uuid>",
  "usage":{"input_tokens":2,"output_tokens":2674,"cache_read_input_tokens":0,"cache_creation_input_tokens":8487,…},"modelUsage":{"<模型名>":{…}},"total_cost_usd":…}`。
  `result` 是模型文本，本次带 ```` ```json ```` 围栏；`ClaudeCliAdapter.unwrap` 取 `structured_output`（若有）→ `result`，`parse_output` 再去围栏、找首尾花括号。
  模型名从 `modelUsage` 的键取；`provider_request_id` 记 `session_id`；`usage` 照录（命令行把提示词算进 `cache_creation_input_tokens`，所以 `input_tokens` 很小）。
- 接法：`svc = narrator.NarratorService(host, adapter)`，它把自己挂到 `host.narrator` / `host.narrator_hook`；`adapter` 给了就固定用（演示 / 测试）。
  `main.py` 用 `NarratorService(host)`（不给适配器）：每拍 `current_adapter()` 按 `host.host_config` 解析（`model_layer.adapter_from_config`），配置没变就复用同一个实例；
  `describe()` 给 `/health.narrator`。

### 棒 BR · HTTP 密钥适配器（`anthropic` / `openai-compatible`）

两个适配器都在 `model_layer.py`，HTTP 客户端用仓库已装的 `httpx`（不引供应商 SDK，SSE 解码是自己的 `iter_sse`）。设置页选好供应商、填好密钥之后，下一拍就走 HTTP：流式出字、能取消、密钥只在内存、Anthropic 侧提示词缓存真正命中。

**密钥流向**（契约 5 §6）：设置页 → 主进程钥匙串 → 启动包 `secrets` / `POST /host/secrets` → `Host.secrets` 内存表 `{name → value}`。
`providers[].key_ref {store, name}` 只有名字，`ModelRequest.key_ref` 也只有名字；适配器在每次调用时用 `Host.secret_lookup(name)` 取值，值只活在那一次调用的栈上：
不挂到适配器实例、不进 `ModelResult` / `provider_meta`、不进 `model.call_recorded`、不进日志、不进 `call.delta` 帧；错误 detail（含供应商回显、httpx 异常文本）过 `_scrub` 把密钥值换成 `<redacted>`。
取不到值 → `ModelResult(status="failed", error={"kind": "auth", "detail": "key_ref_missing:<name>"})`，一个请求也不发，拍卡显示报错（auth 不重试）。换密钥（`POST /host/secrets`）后下一拍即用，适配器实例不用重建。

**anthropic**：`POST {base_url}/v1/messages`，`stream: true`，头 `x-api-key` + `anthropic-version: 2023-06-01`（`config.ANTHROPIC_API_VERSION`）。`base_url` 为空取 `https://api.anthropic.com`（填到域名为止）。请求体（密钥在头里，不在体里）：

```json
{"model": "<roles.beat.model>", "max_tokens": 2000, "stream": true,
 "system": [
   {"type": "text", "text": "<底层提示词 + 人物资料>",   "cache_control": {"type": "ephemeral"}},
   {"type": "text", "text": "<场合块 + 长度 + 氛围提示>", "cache_control": {"type": "ephemeral"}}],
 "messages": [{"role": "user", "content": "<输入包 JSON + 回复要求>"}]}
```

- **缓存断点两个**（决策 §10）：`PromptBundle.render` 顺带给出 `blocks["stable_prefix_chars"]`（`## 本拍场合` 之前的字符数，分隔空行留在前缀里），适配器据此把 system 切成两块：
  第一块（底层提示词 + 人物资料，约 2.9K token，高于 Anthropic 1024 token 的最低门槛）整局不变 → 第二拍起 `cache_read_input_tokens` > 0；第二块到 system 末尾，同场合同长度的连续拍命中。user 消息不加。
  两块拼起来逐字等于渲染出的 system，`prompt_rendered_sha256` 与棒 BR 之前完全一致（`replay_test` 与 `beach_fake` 金录像不受影响）。
  `config.ANTHROPIC_CACHE_TTL = "1h"` 可把第一块的存活期改成一小时（她两拍之间常超过 5 分钟；写入价约两倍），缺省 `None` 用供应商缺省 5 分钟。
- SSE 事件：`message_start`（`message.id` / `model` / `usage` 里的 `input_tokens` / `cache_creation_input_tokens` / `cache_read_input_tokens`）→ `content_block_delta`（`delta.type = text_delta` 的 `text` 逐段经 `on_delta` 推成 `call.delta` 帧）→ `message_delta`（`stop_reason`、`usage.output_tokens`）→ `message_stop`；`ping` 忽略；流里的 `error` 事件按 `error.type` 分类。
  `provider_request_id` 取响应头 `request-id`；`usage` 键名与命令行适配器相同（四键）。**本棒 0 次真调用**，事件名与字段按 Messages API 的公开格式写在代码注释里；Ada 第一次真调用若报 `schema`（HTTP 400），按 `beat.failed.detail` 里供应商的说明回修。
- `stop_reason = max_tokens` 不算失败（`provider_meta.max_tokens_hit = true`），原文照常交给校验器。

**openai-compatible**：`POST {base_url}/chat/completions`，`base_url` 必填且自带 `/v1`（如 `http://127.0.0.1:11434/v1`，或本机 `:8848/v1` 的 claude-p 桥；缺 → `error.kind = transport`，不发请求）。`key_ref` 为空就不带 `Authorization`（本机服务）。请求体：

```json
{"model": "<roles.beat.model>", "stream": true, "max_tokens": 2000, "stream_options": {"include_usage": true},
 "messages": [{"role": "system", "content": "<整份 system>"}, {"role": "user", "content": "<输入包 JSON + 回复要求>"}]}
```

- 流：每行 `data: {…}`，`choices[0].delta.content` 是增量，`choices[0].finish_reason`（`length` 记为 `max_tokens_hit`），末尾 `data: [DONE]`。
  `usage` 在最后一帧（原版 OpenAI 要 `stream_options.include_usage`；个别兼容服务不认这个字段时 `config.OPENAI_STREAM_USAGE = False`）：`prompt_tokens → input_tokens`、`completion_tokens → output_tokens`、`prompt_tokens_details.cached_tokens → cache_read_input_tokens`（有才记），原样留在 `provider_meta.usage_raw`。
  不做显式缓存标记（各家不同）；各家 SSE 细节不一，本棒按 OpenAI 原版。

**流式 / 取消 / 错误分类**（两者共用）：socket 上的阻塞读在一个读线程里，主循环每 `config.HTTP_STREAM_POLL_S` 看一眼取消令牌、截止时间、进度帧（`call.status running` 每秒一帧照推）。
`POST /call/<id>/cancel` → 关闭响应与客户端 → `status = cancelled`（已到的部分留在 `raw_text` 只作预览）。超过 `ModelRequest.timeout_ms` → `timeout`。
HTTP 401 / 403 → `auth`；429 → `rate_limit`；5xx → `server`（Anthropic 错误体里的 `error.type` 优先，比如 529 overloaded）；其余 4xx（400 / 404：模型名错、字段不认）→ `schema`，不重试，detail 带回供应商说明；
连接 / 读超时 → `timeout`；其余传输异常 → `transport`。退避重试仍在叙述服务（`config.MODEL_TRANSPORT_RETRIES`），适配器自己不重试。

**`POST /model/probe {provider_id, model?}`**（契约 5 §6.5，设置页"测试连接"）：对 `host_config.providers[]` 里那一条发一次最小请求——anthropic `max_tokens: 1` 的非流式 `/v1/messages`（模型名：请求体 `model` → `roles` 里选用该供应商的角色，beat 优先），openai-compatible `GET {base_url}/models`。
不写事件、不录制、不占局锁（没开局也能探）。响应：

```json
{"ok": true,  "provider": "anthropic-main", "kind": "anthropic", "model": "<模型名>", "base_url": "https://api.anthropic.com", "latency_ms": 812, "request_id": "req_…"}
{"ok": false, "provider": "anthropic-main", "kind": "anthropic", "model": "<模型名>", "base_url": "…", "latency_ms": 640,
 "error": {"kind": "auth" | "transport" | "key_ref_missing", "detail": "http_401 …<redacted>…"}}
```

`provider_id` 不在 `providers[]` → 404 `PROVIDER_UNKNOWN`；缺 `provider_id` → 422；限流 / 服务端错 / 超时在这里都归 `transport`，`detail` 开头写原因（`rate_limit: http_429 …`）。

**`/health.narrator`**：HTTP 供应商报 `{"adapter": "anthropic" | "openai-compatible", "model", "base_url"}`；`claude_cli` / `fake` 仍是两键；`providers[].kind` 不认识的才报 `unavailable`（`config.ADAPTER_KINDS_IMPLEMENTED`）。

**回放**：`python -X utf8 -m service.replay golden/beach --adapter anthropic --config <settings.json> [--provider anthropic-main] [--model X]`。
`--config` 是启动包 `config` 同形的 JSON（`providers` / `roles`；也接受整个启动包），密钥只从环境变量读：变量名就是那条 provider 的 `key_ref.name`（参数里不出现密钥值；钥匙串是主进程的，这里读不到）。
与 `claude_cli` 一样默认只重跑第 1 拍，`--beats all` 才全跑。回放同样走两块缓存断点。

**测试**：`python -X utf8 service\model_layer_test.py`（新；`httpx.MockTransport` + 一个本机 `http.server`，0 次真模型、0 次外网）：SSE 解码、两个适配器的请求形状、流式增量与进度帧、中途取消（Mock 与真 socket 各一）、整体截止、
401 / 403 / 429 / 5xx / 400 / 404 分类、连接超时 / 读超时 / 连接拒绝、`max_tokens`、密钥缺失不发请求、流中 `error` 事件、usage 透传（含 `cached_tokens`）、probe 各种结果、`adapter_from_config`，
末尾对结果 / `provider_meta` / 错误文本 / 请求形状 / 日志全文 grep 两个独特假密钥 = 0。`narrator_test.py` 加一节：Anthropic 适配器走完整三拍（稳定块逐字相同、第二拍 `cache_read` > 0、`call.delta` 帧、错密钥 → `beat.failed(auth)` 不崩、改回即好、录制 / 磁盘 / 日志无密钥值）；
`service_test.py` 加一节 `POST /model/probe` 走真 HTTP 打本机假供应商。

### Ada 眼验（棒 BR，三条；需要一个真密钥，前两条各一次真调用计费）

**① 设置页选 Anthropic、填密钥、保存 → 健康显示 adapter=anthropic**

打开应用 → 设置页 → 供应商选 Anthropic、填模型名（如 `claude-sonnet-4-5`）、粘贴密钥、保存；点"测试连接"。
**该看到**：供应商卡片一句"成功"（`/model/probe` 回 `ok: true`，约一秒）；关于页 / 健康一行 `adapter: anthropic · model: <你填的> · base_url: https://api.anthropic.com`。
**不该看到**：`unavailable`；"认证失败"（那是密钥错）；"网络不通"（那是 base_url 或代理）。

**② 玩两拍：第一拍 cache_creation > 0，第二拍 cache_read > 0，每拍等待明显短于命令行**

开一局（或续一局），输入一句 → 等第一拍；再输入一句 → 等第二拍。时间线里展开每拍的"调用记录"（`model.call_recorded`）。
**该看到**：正文一边出字一边长（`call.delta`）；第一拍 `usage.cache_creation_input_tokens` 是几千、`cache_read_input_tokens` 是 0；
第二拍 `cache_read_input_tokens` 是几千（≈ 第一拍的 cache_creation）、`cache_creation_input_tokens` 很小或 0；每拍从发送到停住十几秒上下（命令行适配器是 36–90 秒）。
**不该看到**：两拍都是 `cache_read 0`（说明稳定块变了——人物卡 / 底层提示词两拍之间改过？或两拍相隔超过 5 分钟且没开 `ANTHROPIC_CACHE_TTL`）；拍卡"报错 · schema"（请求体被拒，把 detail 发给 CC）。

**③ 故意填错密钥 → 拍卡显示报错（auth），引擎不崩，改回密钥下一拍正常**

设置页把密钥改成随便几个字母保存 → 游戏页再输入一句。
**该看到**：拍卡"报错"，错误类型 `auth`，detail 以 `http_401` 开头、里面若回显密钥是 `<redacted>`；输入框还能用，`/health` 仍 `ready: true`。
设置页改回正确密钥保存 → 再输入一句。**该看到**：这一拍正常出字入账，`cache_read_input_tokens` 仍 > 0（缓存没因为那次失败丢）。
**不该看到**：进程退出、应用提示"引擎断开"、时间线里出现密钥字样。

### 一拍怎么走（入账顺序）与端点

1. `POST /input` → 宿主守门（`BEAT_IN_PROGRESS`：上一拍调用没结束；`confirms` 指向的提议不存在或已处理 → `VALIDATION`）→ 落 `player.action` → 回 `{event_id, seq, beat_id, call_id}`。
2. `confirms: {proposal_id, choice: "roll"|"pass"}`：`roll` 走引擎 `/dnd/check`（`origin=narrator_proposal`，Leon 自动茭杯）落 `check.resolved`；`pass` 落 `check.waived`；两者之后都再触发一拍。
3. 工作线程：组包（`model.call_recorded.input_packet` 就是它）→ 渲染 → 调模型（事件流上 `call.status running` 每秒一帧、`call.delta` 预览）→ 解析 + 校验
   （结构不合至多修复重试 1 次 `config.MODEL_REPAIR_RETRIES`；传输类失败指数退避至多 2 次 `config.MODEL_TRANSPORT_RETRIES`；认证错误直接失败）。
4. 一次 `_commit`：每次尝试一条 `model.call_recorded` → `narration.rendered`（校验后版本，`materials` 由宿主按输入包填）→ `npc.line` / `env.changed` / `check.proposed`（宿主分配 `cp-NNNN`，模型给的留在 `model_proposal_id`）/ `check.proposal_voided` / `time.skip_proposed` / `encounter.proposed`（宿主分配 `en-NNNN`）/ `encounter.proposal_voided` → `await.input`（落拍边界快照）。
   遭遇提议通过时，同一把锁里紧接着跑引擎 `combat/begin(foe_index)`（`Host.run_engine_op`，`causation_id` 指向 `encounter.proposed`）：`engine.combat encounter_started`（payload 多 `cause: "encounter_proposal"`、`proposal_id`）/ `initiative` / 推进到第一个手动角色的回合段，
   这些引擎事件进下一拍 `pending_engine_results`，下一拍组包时 `state_slice.combat.active = true` → `register = combat / short / engine`。引擎拒绝开战（重新生成时战斗已经开了）→ 补一条 `encounter.proposal_voided(reason=combat_active)`，这一拍照旧有效。
   坏到不能用：`beat.failed(error_kind=invalid_output|…)`，没有 `await.input`；取消：只写 `model.call_recorded(status=cancelled)`。最后一帧 `call.status done|failed|cancelled`。
5. `POST /call/<call_id>/cancel` → `{ok, status: "cancelling"}`；没在跑 → `CALL_NOT_RUNNING`。
6. `POST /regenerate {target_event_id, request_id}`：目标是最后一条 `narration.rendered` → 写 `record.voided`（连带同 `call_id` 的 `npc.line` / `env.changed` / 未掷未过的 `check.proposed` / `time.skip_proposed` / 还没开成战的 `encounter.proposed`；已经开了战的提议留着，引擎状态不回滚），
   用录制里**同一份**输入包重调（`attempt_group + 1`，幂等键末段加一）；目标是 `beat.failed` → 直接重调（这就是界面上的"重试"）；其他目标 → `TARGET_NOT_VOIDABLE`。
7. `POST /input {kind: "ui", register_pin: {occasion?, length?, lock}}`：Ada 的场合 / 长度开关，落 `register.pinned`（author 事件），不触发调用；下一拍组包按契约 2 §3.19 派生 `register`。

### 棒 6 回放从哪读

- 每局 `events.jsonl` 里的 `model.call_recorded`：`input_packet`（原样）、`raw_output`（逐字）、`prompt_rendered_sha256` + `prompt_blocks`、`validation`（`voided` / `dropped` / `fixed` / `errors`）、`status`、`attempt`、`idempotency_key`。
- 叙述回放（棒 6 已做，见下一节）：拿 `input_packet` 喂 `PromptBundle.render` + 适配器，再过 `Validator`，对比 `narration.rendered` 的 `stop.reason` / `check_proposals` / `action_suggestions` / `next_register`。
- 组包回放（后续）：对同一局用 `PacketBuilder.build` 重建，与录下的 `input_packet` 比对（`register` 派生、生效约束、有效视图）。`Session.effective_view()` 已剔除 `record.voided` 指向的事件（含 `cascade`）。
- 引擎结果不重掷：`check.resolved` / `jiaobei.cast` 都在日志里。
- 金录像：`service/fixtures/golden/beach/`（真模型海滩三拍，第三拍提议开战）与 `golden/beach_fake/`（假模型三拍），各自的日期 / 模型 / 提示词哈希见 `fixtures/golden/README.md`。

## 棒 6 · 录制回放（`replay.py`）

### 它做什么、不做什么

- **回放模式（本棒）**：读一局 `events.jsonl` 的有效视图（`record.voided` 的 `target_ids` + `cascade` 剔除），按 `call_id` 取每一拍 `model.call_recorded` 的 `input_packet`，
  用指定的提示词目录**原样**重新渲染、用指定的适配器调用一次（结构不合时与服务一样修复重试 `config.MODEL_REPAIR_RETRIES` 次），再过同一个 `Validator`，
  与录像里这一拍校验后的 `narration.rendered` 逐字段对比，写一份 Markdown 报告。每拍独立：新输出只进报告，既不喂给下一拍，也不写回游戏日志。
  用途：改了提示词 / 换了模型 / 改了校验器之后，看"同样的处境，它现在会怎么答"，一拍一拍对。
- **连续模式（后续，本棒没做）**：把新输出当作下一拍的历史继续组包往下跑，看整局会往哪走。它需要组包回放先落地（输入包要按新历史重建），而且每拍都依赖上一拍的新输出，
  跑出来的是"另一局"，对不回原录像的拍。两种模式各有用处：回放模式回答"这一拍变了没有"，连续模式回答"整局走向变了没有"。
- 不做：界面、自动判定"变好变坏"（报告只列差异）、把回放结果写回日志。

### 怎么跑

```text
cd <repo-root>
python -X utf8 -m service.replay golden/beach_fake --adapter fake --out service\.devdata\replay\r0.md
python -X utf8 -m service.replay golden/beach --adapter claude_cli --out service\.devdata\replay\r1.md
```

- 第一个参数：`golden/<名>`（`service/fixtures/golden/` 下的金录像）、一局的目录（`service/.devdata/games/<局>`）或 `events.jsonl` 路径。
- `--adapter fake|claude_cli|anthropic|openai-compatible`：假模型读 `--fixtures <目录>`（默认 `service/fixtures/narrator/`），按这一拍在整局叙述调用里的位置取第 k 个 fixture（被跳过的拍也占位；fixture 里给了 `idempotency_key` 就按键匹配）；
  `claude_cli` 走 Claude Code 命令行，`--model <名>` 传给 `--model`（默认命令行当前模型）；
  `anthropic` / `openai-compatible`（棒 BR）要 `--config <settings.json>`（启动包 `config` 同形）与可选 `--provider <id>`、`--model <名>`（默认 `roles.beat.model`），密钥从环境变量 `<key_ref.name>` 读。
- `--prompts <目录>`：提示词目录（默认 `service/prompts/`）。目录不同 → 各块 sha256 不同，报告头部列出哪块变了。
- `--beats all|1|1,3|2-3`：选拍。`claude_cli` / `anthropic` / `openai-compatible` 默认只重跑第 1 拍（避免烧调用），`--beats all` 才全跑；`fake` 默认全跑。
- `--out <文件>`：报告路径；省略时写到 `service/.devdata/replay/<局>-<适配器>-<时间>.md`。
- 退出码：0 跑完；2 没跑（找不到录像、录像里没有一拍可回放——比如旧录像的 `model.call_recorded` 没录 `input_packet`，提示会写明是哪几条）。

### 报告怎么读

1. **头部**：录像路径、本次时间与适配器、拍数（有效视图里几拍可回放、本次跑了几拍、作废跳过几拍、缺输入包跳过几拍）、原录像与本次的适配器 / 模型、
   **提示词块哈希对照**（`base`、`occasion_exploration` / `dialogue` / `combat` 各自"原 → 本次"，变了的标 **变了**）、"变了的提示词块"一行、按场景分组（取输入包里的 `scene_id`，与事件信封无关）。
2. **逐拍一节**：标题是拍号 / `beat_id` / `call_id` / `seq` / 场景 / 场合；下面是这一拍的输入、原与本次的模型 / 状态 / 尝试次数 / 耗时 / 用量、`prompt_rendered_sha256` 对照、原输出来源、**变化字段**一行。
   八个字段各一小节：`prose`、`stop`、`check_proposals`、`time_skip_proposal`、`encounter_proposal`（棒 BH：哪一组、两句理由）、`action_suggestions`（含来源 kind / ref / role）、`next_register`、`validation`（作废 / 遭遇提议作废 / 丢弃 / 校正）。
   旧录像没有 `encounter_proposal` 字段时按 null 比。
   一致的写"一致 · 摘要"；变了的给 ```` ```diff ```` 块，`-` 行是原录像、`+` 行是本次，正文按句子对比，其余字段按人读的行对比。
   提议只比内容（actor / key / DC / context / 三条理由），宿主分配的 `cp-NNNN` 与模型回显的 id 都不参与对比。
3. **统计**：变了几拍（列出拍号）、每个字段变了几次、最常变的字段、校验器丢弃 / 作废 / 校正数原 → 本次、本次调用失败的拍。

真模型重跑同一份输入包，**正文每次都会不同**，`prose` 那一节几乎总是"变了"；`npc_line.prose_span` 之类跟着正文走的校正项也会跟着变。
报告的价值在结构字段——停住原因与等谁、提议有没有、建议来源是 `module_hook` 还是 `wild`、下一拍的场合长度——以及校验器有没有作废 / 丢弃什么。
看 `validation` 时看 `fixed` 不只看 `passed`（棒 2 的校验器会校正回显字段并记进 `fixed`）。

### 金录像怎么更新

见 `service/fixtures/golden/README.md`：改了 `prompts/`、校验器规则、组包字段、`config.py` 的句数带 / 上限或 `fixtures/narrator/` 之后，先对旧金录像跑一次回放留档，再用 `demo_beach.py` 重录、复制 `events.jsonl`、更新那份 README 里的日期 / 模型 / 块哈希。
`replay_test.py` 第一节在提示词块与 `beach_fake` 不一致时会亮红，就是在提醒这一步。换金录像时核一遍文件里没有令牌 / 密钥字段。

### 怎么跑测试

```text
python -X utf8 service\replay_test.py
```

末行 `通过 58 · 失败 0`。全部用假模型与 `golden/beach_fake`，临时目录，不碰真模型。

### Ada 眼验（棒 6，两步）

**第一步**：

```text
cd <repo-root>
python -X utf8 -m service.replay golden/beach_fake --adapter fake --out service\.devdata\replay\r0.md
```

**该看到**：终端四行——`[回放] beat-fake-20261020-214051 · 3 拍可回放 · 重跑 3 拍 · 适配器 fake · 提示词块与录像一致`，
然后 `[拍 1] … 变化字段 无`、`[拍 2] … 变化字段 无`、`[拍 3] … 变化字段 无`，最后 `[报告] …\r0.md · 变了 0 / 3 拍`。

**第二步**：用记事本或 Obsidian 打开 `service\.devdata\replay\r0.md`。

**该看到**：标题 `# 回放报告 · beat-fake-20261020-214051`；头部"变了的提示词块：无"、"按场景分组 … `hs-0001`：拍 1、拍 2、拍 3"；
三节 `## 拍 1 / 拍 2 / 拍 3`，每节"变化字段：无（8 个字段全部一致）"，下面八行 `### … ：一致 · …`（拍 1 的停住是 `check_or_engine · 等 roll`，拍 3 是 `check_or_engine · 等 ada`，拍 3 的遭遇提议是"第 0 组 · 岸上一波·溺亡水手"）；
末尾 `## 统计` 里"变了的拍：0 / 3"、"校验器：丢弃 原 1 → 本次 1"。

**不该看到**：`Traceback`、`[回放] 没跑`、任何 ```` ```diff ```` 块、"变了"字样、头部"作废跳过"或"缺 input_packet 跳过"的数字不是 0。

想看"变了"长什么样：对 `golden/beach --adapter claude_cli` 跑一次（默认只跑第 1 拍，约 1 分钟，一次真调用），打开报告，`### 正文 prose：变了` 下面是 `-` / `+` 句子对比，`stop` / `action_suggestions` / `next_register` 各自标"一致"或给 diff。

## 棒 BS · 记忆 M1 · 记忆页与在场要点（《记忆系统设计v1.md》；契约 2 §3.20、契约 3 §2.1 `standing`）

一场玩很久不换地点，早期的承诺 / 秘密 / 冲突 / 未解决问题仍能影响当前回应；撤回的剧情立刻不再影响；页随时可查、可追溯来源。代码在 `memory.py`（`MemoryService` + 派生函数），叙述服务只在组包处各调一个函数。

### 数据流

1. **触发**（都挂在 `Host._commit` 末尾的一行回调 `memory.on_commit(host, s, envs)`，只认事件类型与字数，宿主锁内只做判断、起线程）：
   - (a) 字数：上次页之后的有效正文（`narration.rendered.prose` + `npc.line.text`）累计 ≥ `config.MEMORY_EXTRACT_MIN_CHARS`（暂 3000）；
   - (b) 重要事件入账：`engine.combat kind=encounter_started / combat_ended`、`constraint.activated`（带入生效）、`time.skipped`、`scene.left`（换场收尾；页的 `scene_id` 是离开的那一场、覆盖到 `scene.left` 为止）——不足额也提；
   - (c) 手动 `POST /memory/extract {request_id, scene_id?}`。
   同一时刻只跑一个任务；任务进行中到达的 (b)(c) 排队（同一事件只排一次），任务结束接着跑；(a) 在每个任务结束后重算。上次页之后没有正文也没有台词的段落不提（只有引擎事件没东西可记）。
2. **这一段** = 有效视图里 `last_page_to + 1` 到触发事件（(b)）或日志末条（(a)(c)）的事件：事件经 `describe()` 的人话、各拍正文、台词、在场名单（队伍 + 社交名册）、地点、日期（`clock` 占位）、之前两页的摘要（只作上下文）。这就是 `model.call_recorded.input_packet`。
3. **提取调用**：`prompts/memory_extract.md`（≤ 40 行，过与叙述同一套七词 grep）→ 适配器：`roles.memory` → 没配就 `roles.beat`（在 `memory.py` 里映射成 `adapter_from_config` 认的形状，密钥查找同叙述 `host.secret_lookup`；`kind=fake` 没指定目录时用 `fixtures/memory/`）→ 输出 JSON `{summary, facts[{text, kind ∈ promise|secret|conflict|relation|open_question|event, subjects[], conditions, status ∈ open|resolved, known_by[], source_seqs[]}], entities[]}`。
   校验器：结构不合（没有 summary、facts 不是数组、顶层不是对象）修复重试 1 次再不合 → 两条 `model.call_recorded(invalid_output)`、无页；`kind` 不认 / `text` 空 → 丢那一条（`dropped`）；`known_by` 只认在场名单（不在的去掉，记 `fixed`）；`source_seqs` 只认落在本段范围内的（记 `fixed`）；`status` 不认 → `open`。传输类失败指数退避重试（同叙述）。
4. **代次校验**：任务起步时记 `epoch = (game_id, branch_id, record.voided 条数)`，落账前核对；局关了 / 分支变了 / 中途有作废（重新生成）→ 结果整个不写（无页、无录制），`last_result.status = "dropped"`，`GET /view/memory.last_result.dropped_reason` 写明。
5. **落账**：一次 `_commit`：`model.call_recorded(purpose="memory")`（每次尝试一条）→ `memory.page_written`（`causation_id` 指向触发事件；`request_id` = `<手动 request_id | memory>:mc-NNNN`）。不落快照。
6. **派生（每拍重算，零模型调用）**：
   - 停用：页的 `source_event_ids`（这一段里的内容事件：正文、台词、环境、引擎事件、输入……不含录制与 `await.input`）任一被 `record.voided` 指向（含 cascade）→ 页停用；`GET /view/memory` 标 `active: false` + `deactivated: {reason: "source_voided", voided_source_event_ids}`。不写新事件，页本身留档。
   - `standing`（在场要点）：未停用页里 `status=open`、kind ∈ promise / secret / conflict / open_question / relation 的 facts，按页新到旧，同文去重，上限 `config.STANDING_MAX`（暂 8），每条截到 `config.STANDING_TEXT_MAX`（120）字，带 `known_by` 与 `source.page_id`。进输入包新字段 `standing`（在 `retrieved` 之前；渲染次序里属"按场变"一档，`RENDER_MID` 首位）。`base.md` 多一段：这些是仍在起作用的事，带条件与谁知道；写某人的反应只用他知道的。
   - 检索：`PacketBuilder.retrieved` 的精确匹配（在场人名 / 地点 / 输入里的专名）同样扫未停用页的 `summary` / `facts.text`，命中条目 `kind=memory_page`（取命中的 facts 原文，没命中 facts 取摘要），只取覆盖到最近 N 拍之前的页，与旧正文共用 `RETRIEVED_MAX`、合起来按新到旧。
7. **重开续做**：关闭软件 / 关局时进行中的任务不保存也不恢复（结果按代次丢弃）；下一次触发按"上次页之后"从日志重算，天然续上。
8. **开关**：自动触发 (a)(b) 只在配置里有 `roles.memory` 或 `roles.beat` 时开（启动包没给 `config.roles` 的开发态不自动，手动端点回 `MEMORY_NO_MODEL`）；`rules.memory_auto: false`（`POST /host/config`，缺省 `true`，`config.RULES_DEFAULTS`）关自动，手动不受它管；一次提取失败后自动触发冷却 `config.MEMORY_FAIL_COOLDOWN_S`（300 秒），免得对同一段反复调模型。
9. **挂接**：`app.create_app(host)` 起接口面时若 `host.memory` 为空就挂一个 `MemoryService(host)`（`main.py` 的拉起路径与演示 / 测试的 `start_server` 都经这里；`main.py` 本棒没改）；演示 / 测试可以先 `MemoryService(host, adapter)` 自己挂。`host.py` 只动了三处：`Host.__init__` 加 `self.memory`、`_commit` 末尾一行回调、新增 `memory_extract` / `view_memory` / `view_standing` 三个转发；`narrator.py` 只动了 `RENDER_MID`（`ordered_packet` 的次序表）、`PacketBuilder.retrieved`（多扫一类）、`PacketBuilder.build`（加 `standing`）；战斗路径一行没动。

### 不做（后续棒）

embedding / 混合检索（M2）、作废后自动重提（M3；现在只停用，下一次触发自然会把这一段重新提成新页）、酒馆旧页导入（M4）、按人物过滤往事（M5）、提示词次序与缓存重排（C1）、应用侧界面（Codex）。`known_by` 已记全，M5 才做严格过滤。

### 怎么跑测试与演示

`python -X utf8 service\memory_test.py`（116；带线程的"晚到任务 / 排队"两节建议跑 8 次）；`narrator_test` 加一节 `standing` 槽位与次序、检索含页；`service_test` 加一节三个端点的 HTTP 形状；`replay_test` 加一节证明 `purpose=memory` 的录制与 `memory.page_written` 不进回放。
演示：`python -X utf8 service\demo_beach.py --model fake`（缺省 `--memory fake`，假提取回复 `fixtures/memory/01–03` 按顺序）。录金录像时加 `--memory off`（叙述金录像里不跑提取），`beach_fake` 另加 `--no-combat-turns`（录像形状与 `fixtures/golden/README.md` 一致）。

### Ada 眼验（棒 BS，三条；假模型即可，真模型效果见 task-board 记的那一次手动提取样本）

```text
cd <repo-root>
python -X utf8 service\demo_beach.py --model fake
```

① **提取触发、页可查**：拍 2 之后出现 `[记忆] 手动提取 POST /memory/extract → started=True call_id=mc-0001 覆盖第 1–15 条`，紧接着 `[记忆] 手动提取之后：GET /view/memory → 1 页`，下面一行 `记忆：第 1 页 mp-0001 · 来源第 1–15 条 · 场景 hs-0001 · manual · 生效`、一段摘要、三条 `要点[…]`（其中 `要点[event·resolved]` 那条"知道的人"只有 Ada、Leon——假回复里故意多写的 Runara 被去掉，`录制：… 校正 1` 那行写明）。
   事件日志末尾有 `记忆提取调用 mc-0001 第 1 次：ok` 与 `记忆：第 1 页 mp-0001 · 来源第 1–15 条 · 3 条要点（manual）：…`。**不该看到**：`Traceback`、`[失败]`、`出自第  条`（source_seqs 为空）。
② **下一拍带在场要点**：`[带入] … constraint.activated cn-0001` 之后出现 `[记忆] 带入生效（constraint.activated）触发的自动提取：GET /view/memory → 2 页`（第 2 页 `model · 生效`）；然后 `[拍 3（带入后）]` 下面一行 `这一拍 · 材料：在场要点 standing 3 条`，其中一条是 `[promise] Leon 要她动手前先看清楚：“Don't touch it. See what's under it first.”…（条件：只要她先看清锈剑底下压着什么再动手…） · 知道的人：Ada、Leon · 来源 mp-0002`——他在拍 1 说过的话，带条件。开战之后两个战斗拍各自也有 `在场要点 standing 4 条`。
③ **重新生成即停用**：①之后紧接着 `[重生成] POST /regenerate 作废 narration.rendered #12 → 新 call call-0003`，然后 `[记忆] 重新生成之后（这一页的来源被作废）：GET /view/memory → 1 页`，那一页变成 `… manual · 停用（source_voided：来源 3 条已作废）`，`在场要点 GET /view/standing：0 条（空）`，`[核对] 生效的页 0 页 · 在场要点 0 条`（**不该**带 `← 应为 0 / 0` 尾巴）。
   最后 `[退出] shutdown 快照 …；服务线程已退出`。

## T-058 · 记忆 M2a · 边界一次过 pass + 来源回查（《记忆系统设计v1.md》§2–§4；契约 2 §3.20、§5）

`memory_index.py`（索引 / embedding / 相似度 / 重建）从 `9949393` 起就在仓库里，但一直没有接进运行时；这一棒把它接上，并把「提取 → 补索引 → 来源自检」合成一个边界任务。语义检索（narrator 组包）留给下一棒 M2b：本棒 `narrator.py`、`prompts/`、金录像都没动。

### 一次 pass

1. **触发**：`Host._commit` 末尾 `memory.on_commit` 的自动边界（换场 `scene.left`、开战 / 战斗结束、带入生效、上次页之后正文 ≥ `MEMORY_EXTRACT_MIN_CHARS`）+ 手动 `POST /memory/pass {request_id, scene_id?}`。`rules.memory_auto` 仍是总开关；关掉 = 只手动。
2. **提取**：与 M1 相同的提示词、适配器选择与校验；一次 `_commit` 落 `model.call_recorded(purpose="memory")` → `memory.page_written`。
3. **补索引**（`Embeddings.run_backfill`）：页提交后，在宿主锁内取当前分支谱系里**应在、还没进索引（或文本变了）**的条目（页的 facts / 摘要 + 过期约束，含停用页），按 id 去重，最多 `config.MEMORY_PASS_BACKFILL_MAX`（256）条；embedding 在锁外跑（每批 `config.EMBED_BATCH`），写回前核对局 / 分支。补不完的留 `pending`，下一次 pass 继续；`POST /memory/reindex` 重算当前谱系并原子合并（R4 起保留其他分支行）。`MemoryIndex.add` 对已存在的 id 跳过，重跑不产生重复行。
4. **来源自检**（`memory_verify`）：`verify_all` 的 error = 页没有任何来源、来源事件在日志里找不到、来源事件序号落在 `seq_range` 外、fact 序号落在页范围外；warn = fact 没有 `source_seqs`、fact 指的序号不在本页来源集合里、页已停用、索引还有 pending、embedding 不可用。停用页仍可按 id 回查原文。
5. **解耦**：索引或 verify 自己抛错只进报告（`partial: true`），已写的页与 `extract.status="ok"` 不受影响；取消 / dropped / 关局 → 跳过索引与自检。
6. **无内容 pass**：`empty_ok` 让「没有新正文、但索引有旧账」也能跑补课 + verify（`extract.status="empty"`）。
7. **队列**：`_finish` → `_start` 之间加 `_chaining` 交接深度，`busy()` / `wait_idle()` / 手动端点都看它；`_start` 因无内容返回 `None` 时用 drain 循环取下一条，不卡队头。手动 pass 在**宿主锁外**等 ticket 的最终报告；同一 `request_id` 进行中重发等同一份，完成后重放回缓存里的最终报告（不是 `started` 回执）；忙 → 409 `MEMORY_IN_PROGRESS`。
8. **降级**：embedding 没配 / 密钥错 / 调用失败 → 提取照常写页，`index.status="skipped"`（`reason` 带原因），verify 给 warning；叙述不受影响。
9. **可见性**：`GET /view/memory` 多 `pending_chars`（自上次页以来未整理的字数）与 `last_pass`；`/health.memory` 报 `{busy, auto, extractor, embedding}`（embedding 走 `Embeddings.label(None)`，不在宿主锁里加载索引文件）。演示 / 测试放进来的 M1 占位对象（如 `demo_beach.py --memory off` 的 `_NoMemory`）没有这些方法 → `/health.memory` 为 null、`/health` 照常 200；五个新端点对这类对象回 501 `NOT_IMPLEMENTED`，`game_close` / `shutdown` 跳过它的 `cancel_all`。
10. **取消**：`game_close` / `shutdown` 先调 `memory.cancel_all`（锁外等），提取 / embedding 中的任务在等待预算内结束，不写半页。

### open source / verify / index

- `GET /view/memory/page?page_id=mp-0001`：页级 `source_event_ids` 逐条解析成原文（`present` / `voided` / `unknown` / `missing`）；每条 fact 的 `source_seqs` 解析到原文，找不到的进 `missing_seqs`，不拿别的页顶替。响应明确写 `fact_citation: "model_asserted"`：fact 的来源是模型自指、只做过范围校验；页级来源才是系统校验过的。
- `GET /view/memory/verify[?page_id=]`：`{ok, healthy, pages, errors[], warnings[], page_checks[], index}`；`healthy = errors 为空`。pass 结束自动跑一次，结果也进 `last_pass.verify`。
- `GET /view/memory/index`：条目数、`pending`、`index_version`、embedding 状态。
- 版本隔离：`index_version = sha256(模型 · 维度 · 文本模板)` 前 16 位，换任何一个 → 换文件；旧文件留着不读。

### 怎么跑测试与演示

```text
python -X utf8 service\memory_pass_test.py
python -X utf8 service\memory_index_test.py
```

`memory_index_test.py`（81）覆盖条目拼装、索引文件、补课 cap / pending / 去重、分支守卫、reindex 失败保留旧文件、版本隔离、`label(None)` 不加载索引；`memory_pass_test.py`（120）覆盖 pass 报告 / 重放 / busy、排队与 `_chaining`、drain、无内容 pass、索引 / verify 抛错（partial）、取消、open source 四种状态、verify 分类、health 与 reindex。带线程的几节建议跑 8 次。

演示（0 次真模型 / 真网络，临时目录，跑完删除）：

```text
python -X utf8 service\demo_memory_pass.py --model fake --embedding fake
python -X utf8 service\demo_memory_pass.py --model fake --embedding fake --break-source
python -X utf8 service\demo_memory_pass.py --model fake --embedding fail
```

### Ada 眼验（三条，假模型即可；三条都应退出码 0）

① `--embedding fake`：`[pass]` 下面 `extract: ok · 页 mp-0001`、`index: ok · 补 2 条 · pending 0`、`verify: 0 error`；`[open source]` 列出 `source #4 [narration.rendered] present` 与 `fact 1（model_asserted）→ #4`；`[verify] healthy=True`。**不该看到**：`Traceback`、`[失败]`、`index: skipped`。
② 加 `--break-source`：多出 `[演示注入]`，下面一行 `error source_missing：page=mp-0002 … 来源事件在日志里找不到`、`healthy=False`。这是明确的 error，不是静默通过，也不是 Traceback。
③ 加 `--embedding fail`：pass 仍写页（`extract: ok`），`index: skipped · embedding_unavailable:auth · pending 2`，`verify` 两条 warn（`embedding_unavailable` / `index_pending`），叙述拍照常出。**不该看到**：页丢失、整体 `failed`、Traceback。

## T-058 · R4 · 分支索引保护（`memory_index.py` 原子合并）

`POST /memory/reindex` 现在重算**当前分支谱系**的条目，再按 id 原子合并进每局共享的索引文件：

- 本次重算的同 id 行覆盖旧行（哈希 / 向量 / 来源完整替换）；其他 id 的行逐值保留，不重新送 embedding、不重新归一化。
- 空谱系：返回 `embedded=0`，不清空文件、不新增 embedding 调用。
- 写临时文件 → `os.replace` 成功后才更新内存 rows；embedding / 写文件失败时旧文件字节与旧内存行都保持。
- 最终 session / branch 核对与索引提交在同一个宿主锁边界内；取消 / 换分支不提交旧任务。
- 统计口径：`embedded` = 本次重算条目数；`GET /view/memory/index.entries` = 该版本文件全部条目数；`expected` / `pending` = 当前谱系；多分支时 `entries > expected` 正常。当前候选仍只来自 `expected_entries`，不会把其他分支的事带进来。
- `replace_all` 仍保留给既有全量操作；reindex 用新的 `MemoryIndex.merge`。

演示（假模型 / 假 embedding / 临时局 / 真实 HTTP）：

```text
python -X utf8 service\demo_memory_branch_index.py
python -X utf8 service\demo_memory_branch_index.py --fail-reindex
```

该看到：路线 A 建索引 → 从 C 快照开 B、写 B、重建后 `entries > expected` 且 B 候选不含 A → 关闭重开索引仍在、B pending 0 → 回 A 续玩路线候选含 C/A 不含 B、pending 0。`--fail-reindex` 看到 `status=failed`、`entries` 仍为 C/A 的数量、`pending` 为 B 未写入的数量，并提示旧索引保留。**不该看到**：原页消失、回 A 索引归零、跨路线候选混入、Traceback。

这是后台隔离演示；应用内真人入口与真模型长局仍未验。

## T-058 · M2b · 语义检索与叙述接线

检索从「精确匹配」扩成「精确 + 语义」：候选来自当前有效分支谱系里 active 记忆页的 facts / summary 与过期带入往事，索引文件里保留的兄弟分支行不进入候选。`narrator.py` 的普通拍与 `runtime_narrator.py` 的战斗轮末走同一流程。

### 三段与锁

1. **prepare（宿主锁内，只取快照）**：从最终 packet（runtime 是公开投影之后的 packet）准备候选、来源绑定、查询文本、精确 fallback 与版本/配置身份；不调外部模型。
2. **query（宿主锁外，可取消）**：`Embeddings.query_semantic` 走现有适配器与查询缓存；缓存键含 `(index_version, 适配器配置签名, 文本 sha256)`，同文本/版本/配置第二次零新增 embedding；没有可用候选时不发查询。查询录制绑 prepare 的局/分支，晚到结果不归新分支。
3. **finalize（宿主锁内）**：重核 session / game / branch / 上下文签名与来源仍有效；通过后只更新 `packet.retrieved`，保留原 `at_seq` / 幂等身份。上下文签名忽略 `model.call_recorded` 与 `memory.page_written`（本次查询自己的 embedding 录制、正常后台整理出的派生页不算上下文变化），但会看见 `record.voided` / 新正文 / 换分支 / 相关世界状态改变。叙事提交前再核一次绑定；普通拍与 runtime 都适用。runtime 在锁外查询期间取消、finalize 失配，或正文模型返回后、提交前发现记忆／上下文绑定失效时，`runtime_narrator.settle_abort` 按既有失败／可重试协议收口阅读门（`narrative_failed`），不自动另起同一 generation 的调用；正文模型已经执行过的调用录制随失败一起入账，不丢审计；binding 已换新 generation / 新局时只丢弃旧任务，不污染新门。

### 检索与预算

- 精确与语义使用同一套结构化候选：`PacketBuilder.retrieved` 里的页命中只作为「哪一页被字面命中」的线索，按页换回同页 fact/summary 候选；不消费已截短／拼接的页文本，所以精确 fallback 同样保留完整 `conditions/status/known_by`。同一 item 的 `source_id` 在两条路径一致，相关精确 + 语义命中得到一条 `matched_by=both`，不重复两条。
- 精确候选与语义 top-K 取并集；沿用 `EMBED_MIN_COSINE` / `EMBED_RELATIVE_Z` / `EMBED_TOP_K` / `EMBED_EXACT_BOOST` / `EMBED_RECENCY_BOOST`；稳定排序。
- 来源化去重发生在语义 top-K / 最终预算之前：最近 N 拍已覆盖来源的 fact（来源全在 recent 内）与碰到 recent 的 summary 不进入候选；standing 已常驻事实不进候选，且 standing 页的 summary 不能把同一内容绕回；跨 recent 边界的页只排除 recent 来源的条目，旧来源 fact 仍可找回；同页 fact 与相同文本 summary 只占一槽。旧承诺只因人名长期出现不会被挤掉。
- 统一 `RETRIEVED_MAX` / `RETRIEVED_CHAR_BUDGET` / 每条长度；带条件的 fact 保留 `conditions/status/subjects/known_by`，装不下完整条件时换下一条，不把条件裁掉冒充无条件承诺。
- 每条保留 `text/date/source/kind`，另带 `source_id` / `scope` / `source_branch` / `provenance` / `score` / `matched_by ∈ exact / semantic / both`；`date` 用来源事件时间，不拿页写入时间冒充事件发生时间。summary 没有 fact 级 `known_by` 时如实为未知（严格按人过滤仍是 M5）。
- 查询服务失败（未配 / 缺索引 / 维度不兼容 / 超时 / 错误）退回同一套有效候选的精确匹配；叙述不因检索失败 `beat.failed`。取消 / 切分支 / 来源撤回属于上下文失效：结束本拍、不写旧上下文，不以清空 retrieved 后继续。普通拍的后台整理在模型执行期间完成时，既有的已封包输入仍有效。

### 演示与测试

```text
python -X utf8 service\demo_retrieval.py --embedding fake
python -X utf8 service\demo_retrieval.py --embedding charhash
python -X utf8 service\demo_retrieval.py --embedding fail
```

`--embedding fake` 是**可控假向量**（按关键词给固定方向，不是真实语义模型）：能看到换说法命中旧承诺（`matched_by=semantic`）、条件/状态保留、撤回后不再出现、另一分支不混入；`--embedding charhash` 是字符 hash（只有字面重叠、无语义，通常命不中目标，用来证明字面 hash 不等于语义）；`--embedding fail` 看到 `exact` fallback、叙述照常出拍。输出会注明假向量类型，不把固定正文当真实试玩结果。

测试：`python -X utf8 service\memory_retrieval_test.py`（49：语义命中 / 干扰项 / 条件 / 来源 / 缓存 / fallback 三路径 / stale / 慢查询锁外 / 重生成不重复 / 预算 / R4 来源去重与槽位 / 背景整理不误判 / 生产录制）、`python -X utf8 service\memory_retrieval_runtime_test.py`（36：runtime 公开 packet 同一检索、公开参与者进 query、未公开实体不进 query、慢 query 取消后阅读门收口且只在明确重试后新调用、stale 收口、runtime 生成期间真实提取不误丢当前正文、正文模型返回后提交前撤回来源的最终失效窗口（调用保持 1、失败门 1、录制保留、明确重试才新调用）、新增派生页 additive 对照）、`python -X utf8 service\memory_retrieval_http_test.py`（24：真实 HTTP `/input`、`/regenerate`、`/combat/runtime/*` 阅读门，重渲染录制 prompt 哈希，repair/replay 零重复查询）。涉及退出 / 后台并发的定向例跑 8 次。旧录像按原包回放；已有 packet 的 regenerate 复用检索材料，不重复查询。

**边界**：M5 按人严格过滤、M3 撤回自动修复、M4 导入、C1 提示词缓存重排仍未做；应用内记忆诊断界面与真模型长局未验。相关性效果须真实 embedding 另验，不能拿假向量流程测试标 done。

### 真实 embedding 相关性验收入口（T-058 M2b · 2026-10-24）

`service/eval_memory_retrieval.py` 是独立入口；原 `demo_retrieval.py` 继续是 fake / charhash / fail 演示，行为不变。
它用固定的全合成历史与问题，走生产链（补索引 → `memory_retrieval.prepare/query/finalize`），把「服务是否返回」「真实向量原始排序」「生产筛选后的最终 retrieved」分开报出来。

```text
python -X utf8 service\eval_memory_retrieval.py --mode plan
python -X utf8 service\eval_memory_retrieval.py --mode mock
python -X utf8 service\eval_memory_retrieval.py --mode real --config <本地配置.json> --out <新结果目录>
```

- **plan**（缺省）：零网络、零模型调用。列 fixture 版本 / 修订 / SHA、页数 / 条目数 / 问题数、冻结发送范围、预计 embedding 批次和报告位置；给 `--config` 时只检查配置形状与 `key_ref` 是否可用，不打印密钥。
- **mock**：本机 `httpx.MockTransport` + 既有 `OpenAICompatEmbeddingAdapter`，0 真实网络。请求带 `x-mock-embedding: t058`；报告 `real_relevance_status=NOT_RUN`，逐例只标 `MOCK_*`，不冒充真实语义通过。
- **real**：显式选择并提供 config；只调用 `roles.embedding` 的 OpenAI 兼容服务，不调用正文模型，不读 party / canon / 真人存档。密钥只按 provider 的 `key_ref.name` 从环境变量读取；缺变量、缺 `roles.embedding`、provider 不是 `openai-compatible` 时给可操作错误，不退回 CLI 或其他模型。

配置示例（无密钥值）：`service/fixtures/memory_relevance_v1/config.example.json`。

```text
copy service\fixtures\memory_relevance_v1\config.example.json <本地配置.json>
$env:DND_EVAL_EMBEDDING_API_KEY = "<值>"
python -X utf8 service\eval_memory_retrieval.py --mode plan --config <本地配置.json>
python -X utf8 service\eval_memory_retrieval.py --mode real --config <本地配置.json>
```

报告写在 `outputs/t058-memory-eval/<run_id>/`（repo 忽略目录；`--out` 必须不存在或为空，不覆盖旧报告）：

| 文件 | 内容 |
|---|---|
| `report.md` / `report.json` | 每例的问题、预期来源、精确基线、原始余弦名次、最终 retrieved 与 `matched_by`、条件 / 状态、来源 ID、失败原因；索引 / 查询 / 缓存分阶段请求数、usage、耗时；配置模型、索引与查询实际返回模型身份、实际维度、缓存重复 |
| `manifest.json` | **冻结发送范围**：只从 fixture 独立推导的合成索引 / 查询文本；实际发送以 `model.call_recorded` 的 `input_sha256` 对账。不含答案标签 |
| `game/` / `engine.log` | 该次隔离局与引擎日志，供复核 |

> `game/` 只是隔离局脚手架（Host 需要合法模组，当前用 `stormwreck`）；评测 packet 不读其中的 party / canon，实际发送范围以 `manifest.json` 与录制的 `input_sha256` 为准。

判读：

- **发送范围守卫**：索引 / 查询待发送文本必须在 fixture 独立推导的冻结范围内，且在 HTTP 之前校验；未知文本直接 ERROR、不发送。预期查询由评测 oracle 自己构造，**不调用**生产 `memory_retrieval._query_texts`；不会把待检查输入先加入允许清单，也不会让待检构造函数污染预期。
- **模型身份**：索引批次之间、或历史 / 查询之间实际返回模型漂移 → 停止后续请求、partial ERROR、退出码 3；配置名与一个稳定返回名不同只记 warning，不混为跨请求漂移。
- **阶段账目**：索引 / 查询 / 缓存各自从调用录制归账；索引第一批成功、第二批失败时，已发生调用与 usage 仍归索引，查询数不会被“总数减成功索引”误记。
- `real_relevance_status`：`PASS` 要求真实建索引和查询均成功、未靠 fallback、模型身份一致、冻结判据全部满足（含条件 / 状态与规则对照）；任一必过案例不满足即 `FAIL`。`ERROR` / `INCOMPLETE` 是配置 / 密钥 / 连接 / 维度 / 模型漂移 / 取消，精确 fallback 可以出现在报告里，但不能掩盖本次真实验收未完成。`NOT_RUN` 是 plan / mock / 人工跳过。
- 退出码：`0` = 该模式正常完成且自身判据通过；`2` = 真实相关性 FAIL；`3` = ERROR / INCOMPLETE（含 `--out` 非空、缺密钥、模型漂移、取消）。
- mock 成功不等于真实语义通过；真实 embedding 结果、应用内真人长局和供应商限流 / 费用仍需另记。fixture 首轮真实运行前冻结（当前修订 `r3-pre-real-2026-10-24`：c05 改为「关于修补船底裂缝，能找谁，前提是什么？」——任一可找的人及前提即可），真实结果出来后不原地改题 / 改答案 / 改阈值；确需纠正无效 fixture 时另升版本。

## 棒 BN · 战斗拍（宿主与叙述侧，决策 §13）

### 一回合 = 一拍

1. **她的回合**：引擎停在 `combat.awaiting == "Ada"`。她从动作条选一个：
   `POST /input {request_id, kind: "combat_action", action: "attack" | "move" | "wait", target?, intent?, text?}`
   - `attack`：`target` 必给（`/view/combat` 的 `actions.attack.targets[].name`）→ 引擎 `attack{attacker: Ada, target}`（d20 vs AC，块照引擎）。够不到 → `409 ENGINE_RULE rule_code=OUT_OF_REACH`（"Ada 够不到 僵尸A（近·先移动靠近）"）。
   - `move`：`intent` ∈ `approach`（靠近，缺省）/ `pull`（拉开），`target` 可选（缺省最近的活敌）→ 新宿主 op `combat/move`（包 `dnd5e.combat_move`，本回合剩余步数照桥的移动额度）→ `engine.combat kind=move`，块 `dnd_hub.receipt3_public_block`（与桥同一渲染）。
   - `wait`：宿主 op `combat/wait`，只记一条 `engine.combat kind=turn_segment`，`data.note = "等待"`。
   - 不是她的回合（不在战斗中 / 引擎没在等人 / 等的是别人）→ `409 NOT_YOUR_TURN`，`detail` 是人话（"现在轮到 僵尸B，不是 Ada 的回合，不能攻击"），**什么都不落账**；`action` 不在三种里 → `422 VALIDATION`。
2. **她动完**（同一把宿主锁里）：落 `player.action`（`payload.combat_action = {action, target, intent}`）→ 跑那条 op → 战斗还在就自动 `combat/advance`，怪与 Leon 按引擎 AI 结算（他的出手带 `jiaobei.cast`），推到再轮到她或战斗结束。这一段的引擎事件 `causation_id` 都指回她这条输入。
3. **叙述一拍**：全部落账后触发一次叙述调用（trigger = 这条输入）。输入包 `register = combat / short / engine`；`pending_engine_results` 是上一拍之后的全部引擎事件（她出手 + 推进的整段）；`occasion_combat.md` 说写到引擎停住那一步、轮到她时停 `awaiting: ada`、战斗结束那拍用 `scene_end_or_move` 或 `none`。
   停住时战斗还在 → `narration.rendered.stop.turn` 与 `await.input.turn` 都是 `{round, actor: "Ada"}`。
4. **战斗结束**：引擎 `combat_ended`（推进里检测到敌人全倒 / 队伍全倒）→ 那一拍仍是战斗拍（上一拍之后出现 `combat_ended` 时 register 照样由引擎定为 combat，收尾一拍）→ 之后回到探索 / 对话，长度按模型判。
5. **自由落笔**（暂定，Ada 玩后可能改）：战斗中 `kind: act` 的普通输入照旧走一拍叙述，**不**推进、她的回合不算用掉；这一拍若叙述层提议检定，她掷完 / 直接过（`confirms {proposal_id, choice: roll | pass}`）之后宿主 `combat/advance`（她的回合算用掉），再出一拍。
6. 回包：`{ok, event_id, seq, beat_id, call_id, action, result, advance, engine_events, combat: {active, awaiting, round}, revision}`；同一 `request_id` 重发拿首次结果。

### 切片与 `/view/combat`

- `GET /dnd/state/slice?scope=combat` 的 `combat` 多两项：`current: {round, actor}`（先攻指针当前那位；不在战斗中 null）、`distances: {单位名: {band, band_name, distance_ft, status} | null}`（以她为准，`dnd_hub.distance_packet` 给什么写什么；没有空间运行态时整个为 null）。`party` 作用域照旧有 hp / max / ac / conditions / down / dead。叙述输入包 `state_slice.combat` 同样带 `current`、`distances`，每个敌人多 `distance`。
- `GET /view/combat`（只读，给 BO）：
  `{ok, revision, last_seq, phase, active, round, awaiting, current, spatial_model,`
  ` order: [{name, total, side, current, down, dead}],`
  ` party: [{name, hp, max, temp_hp, ac, conditions, down, dead, role, level, …, distance}], foes: [{name, hp, max, temp_hp, ac, conditions, down, dead, distance}],`
  ` actions: {available, actor: "Ada", attack: {targets: [{name, hp, max, distance, in_reach}]}, move: {intents: ["approach","pull"] | [], targets: [{name, distance}], remaining_steps}, wait: {available}}}`。
  候选全从引擎状态推：攻击目标 = 活着的敌人，`in_reach` 用 `dnd_hub.can_reach`；移动额度在状态副本上算，不改真状态；不是她的回合时 `actions.available = false`、候选为空。
  `phase` ∈ `ada_turn`（等她出手）/ `resolving`（战斗中但引擎没在等她，一般看不到：推进在一次请求里做完）/ `narrating`（叙述调用进行中）/ `inactive`（不在战斗中）。

### BO 接哪里（应用侧，Codex）

- **状态机**：她的回合（`phase=ada_turn`，动作条亮）→ 点动作发 `combat_action`（请求进行中显示"引擎结算中"）→ 回包后 `call_id` 非空即"叙述中"（`call.status` 帧照旧）→ 叙述拍落账、`await.input.turn.actor == "Ada"` → 回到她的回合；`combat.active = false` 且拍卡停在 `scene_end_or_move` / `none` → 战斗结束，回到探索界面。
- **回合横幅**：`/view/combat` 的 `round`、`current.actor`、`order[].current`（高亮那一格）。
- **数字条**：`party[]` / `foes[]` 的 `hp / max / ac / conditions / down / dead`；距离档 `distance.band_name`（贴身 / 近 / 远，引擎给什么写什么，不自算）。
- **动作条**：只在 `actions.available` 时亮。攻击 ▸ `actions.attack.targets`（`in_reach=false` 的灰掉，点了宿主也会 409）；移动 ▸ 靠近 / 拉开 + `actions.move.targets`（剩 `remaining_steps` 步，`intents` 为空即这场没有距离档）；等待；自由落笔 = 现有输入框。
- **块**：引擎事件 `engine.combat.payload.block_text`（`<DND_SYS>` 原文）照旧折在拍卡里；Leon 的回合不停、不问她，他的茭杯在 `jiaobei.cast` 与块里。
- 每次 `combat_action` / 叙述拍落账后重新 `GET /view/combat`（或跟事件流里的 `engine.combat` 刷新）。

## 棒 BK · 正文的形状 + 开战确认 + 分岔选项（决策 §12、§5.4 2026-10-21 改）

- **正文的形状**（提示词）：句数带是上限，写到该停的地方停；底层文风不再写"对话优先"，结构跟着这一拍发生的事走；探索块"他不是每拍都开口，开口一到两句；写环境、动作、后果"，对话块"你来我往、少写环境"。
  **换行**：每句台词（英文加中文）自成一段，叙述另起段，段与段之间空一行（`prose` 里是两个换行 `\n\n`）；`prose_span` 照旧按码点算，换行也占码点。一句双语算一句，台词不顶替叙述。
- **开战确认**：校验器接受 `encounter_proposal` 后本拍 `stop = {reason: check_or_engine, awaiting: "encounter"}`，`await.input` payload 多 `{proposal_id, label, mode}`（mode 取潜在敌情那组的 强制 / 可避）；本拍**不再**自动开战。
  落账前宿主再对一次实时引擎状态（战斗进行中 / 那组已开过 → 改记作废，停住原因退回 `none · ada`，不再写"遭遇开始"——BH 第二轮记下的那条）。
- **Ada 的回答 = 现有确认提议的输入形状**（与检定提议的 掷 / 直接过 同一条路）：`POST /input {request_id, kind: "confirm", confirms: {proposal_id: "en-NNNN", choice: "begin" | "hold"}}`。
  - `begin`：开战前实时核对 → `combat/begin(foe_index)`（`engine.combat encounter_started` 带 `cause: "encounter_proposal"`、`proposal_id`，causation 指向 `encounter.proposed`）→ `await.input {reason: check_or_engine, awaiting: ada, detail: "开战：…，先攻已排"}`；beat 快照随这条 `await.input` 落在开战之后。核对或引擎不过 → `encounter.proposal_voided`（`combat_active` / `unknown_or_engaged`）+ `await.input(none · ada)`。
  - `hold`：`encounter.proposal_voided {reason: held_by_ada}` → `await.input {reason: none, awaiting: ada}`；下一拍模型可再提。
  - 两种都**不调模型**（回包 `call_id: null`）；下一拍等她的下一句输入，战斗中由引擎定为战斗拍。
  - 等确认时来了别的输入（普通一句或别的确认）→ 先记一条 `encounter.proposal_voided(held_by_ada)`（causation 指向这条输入），再照常处理它。
  - `choice` 不对（开战提议给了 roll / pass，检定提议给了 begin / hold）、提议已处理或已随重新生成作废 → `VALIDATION`。
- **`options.engages`**：选项每项 `{text, triggers_sideline, engages}`；`engages` 是 `potential_foes[].index`，宿主核实（int、在本拍潜在敌情里、战斗没在进行），核实不过置 null 并记 `fixed`（`options.engages`）。`narration.rendered.options` 带校验后的版本。
- 副路 `auto_begin_forced_encounter` 不变（进场即战，不弹窗）。
- **BL 接哪里**（应用侧，Codex）：
  - **按段渲染**：`prose` 按两个换行切段，每段一个块；台词段可用 `npc_lines[].prose_span` 认出来（`npc_ref` 区分 Ada / Leon）。
  - **选项卡**：`narration.rendered.stop.reason == "consequential_branch"` 时把 `options[]` 画成卡，点了把 `text` 送进 `POST /input {kind: "act", text}`；`engages` 非 null 的卡标"会开战"（只是提醒，开战仍走弹窗）。
  - **弹窗**：最新 `await.input.awaiting == "encounter"` 时弹「他们到了跟前，开战？」（标题用 `label`，可按 `mode` 区分强制 / 可避），两个按钮发 `confirms {proposal_id, choice: begin | hold}`；回包 `call_id` 为 null，等事件流里的开战事件与新的 `await.input`。
  - 时间线新出现 `encounter.proposal_voided reason=held_by_ada`；`check.proposal_voided` 之外这一类也需要人话标签。

## 棒 BJ · 演她一段 + 台词双语（决策 §11）

- **分工**（`base.md` 第一条）：Ada 的输入是这一拍的方向；叙述照 `party/ada.md` 演她的台词、当场反应、注意到什么、小动作（对他话多连贯，对陌生人社恐、读空气、收着），和演 Leon 一样。
  她的决定、输入里没有的新动作、走到下一个停点，仍由她在下一拍写；五种停点不变。`party/ada.md` 只改了开头那一句（"Her decisions and any new action come from the player's own input; her lines and in-the-moment reactions are played from the speech samples below."），说话样本一字未动。
- **台词双语**：所有人物台词先英后中，英文是场面里说出口的那句，中文紧跟，两句都在正文里。`npc_lines.text` 存这一整段原样（英文加中文），`prose_span` 覆盖整段；Ada 的台词 `npc_ref:"Ada"`。
  双语靠提示词，校验器不查"是不是双语"；`npc_ref:"Ada"` 在拍模式照常通过（校验器本来就没有拦它的规则，`narrator_test.py` 有一条测试证明）。
- **句数带口径**：按叙述句算，一句双语台词（英文那句加中文那句）算一句（写在 `base.md`"## 长短"里）。双语让每拍长三成左右。
- 事件日志里 Ada 的台词是 `npc.line`，`npc_ref` 为 `Ada`；应用时间线若要给她的台词分色，需要应用侧补（本棒不碰 `app/`）。

## 棒 BH · 遭遇怎么开、缺省长拍（决策 §5.3、§5.4）

- **缺省长拍**：`narrator.DEFAULT_REGISTER = {exploration, long}`，开局第一拍与"沿用"都按长拍（`config.BEAT_SENTENCES.long`：≤ 2 段、≤ 12 句）；`base.md` 新一节"## 长短"说长是常态、短拍留给战斗 / 没事发生 / 过渡。
  `next_register.length` 的判定规则不变（引擎战斗 > Ada 开关 > 模型判 > 沿用）。
- **主路 · 叙述提议开战**：输出字段 `encounter_proposal {proposal_id, foe_index, label, justification:{noticed, no_escape}}`（每拍至多一个）。`foe_index` 取输入包 `state_slice.potential_foes[].index`（组包本来就带，`engine_ops.state_slice` 的 `cast.potential_foes`）。
  校验器第 5 步：战斗进行中 → `combat_active`；不在本拍潜在敌情里（含已开过的组）→ `unknown_or_engaged`；两句理由任一空 → `missing_justification`；通过即接受。结构不合（不是对象、`foe_index` 不是 int——小数、字符串数字、布尔都算）按 `drop` 记；理由两句不是字符串按空算 → `missing_justification`。
  被 drop 与被作废同等处理停住；另有通用兜底：`awaiting=roll` 却没有通过的检定提议、也没有引擎待办 → 改等 `ada`，`check_or_engine` → `none`。
  作废时与检定提议同样处理停住：没有通过的检定提议、没有引擎检定待掷时 `check_or_engine` → `none`。通过时宿主把 `stop` 校正为 `check_or_engine · 等 ada`，`detail` 前缀"遭遇开始：<那组的名字>"（界面"这一拍"卡上显示"等检定与引擎结果：遭遇开始：…"）。
  作废项记进 `model.call_recorded.validation.encounter_voided`（与检定提议的 `voided` 分开），并各落一条 `encounter.proposal_voided`。
  开战前宿主再对一次实时引擎状态（校验器只看输入包，重新生成用的是旧包）：战斗进行中 → `combat_active`；那组已开过 / 不在实时潜在敌情里 → `unknown_or_engaged`，都不开。
  有通过的遭遇提议时，这一拍的 `beat` 快照落在开战事件之后（恢复到这一拍时战斗与先攻都在）。
- **副路 · 进场即战（缺省关）**：`rules.auto_begin_forced_encounter`。宿主在两处 `scene.entered` 之后查：新建一局（`game_create`）、换地点（`/dnd/move` 经 `run_engine_op`）。
  对当前地点 mode=强制、还没开过的敌对组 `combat/begin`，`encounter_started` 带 `cause: "auto_forced"`、`causation_id` 指回 `scene.entered`；一组开战后战斗即在进行中，同地点后面的强制组等这一仗打完（现在海滩只有一组）。缺省关时行为与之前一致。
- **两类新事件**：`encounter.proposed`（narrator）、`encounter.proposal_voided`（narrator，`derived_by: host`，`reason` ∈ `combat_active` / `unknown_or_engaged` / `missing_justification`；引擎拒绝时多一个 `detail`）。`describe.py` 各一行人话。

## 接口面（已开）

| 端点 | 说明 |
|---|---|
| `OPTIONS *` | 预检（棒 5a）：免令牌，204；`Origin` = 启动包 `renderer_origin` 时附 `Access-Control-Allow-Origin: <那一个源>` / `Allow-Headers: X-Host-Token, Content-Type` / `Allow-Methods: GET, POST` / `Max-Age: 3600`；来源不匹配 204 无任何 CORS 头。其余响应（含 401）对同一来源附 `Allow-Origin` |
| `GET /health` | 契约 5 §4 全字段；免令牌；棒 5a 多报 `narrator: {adapter, model}`（`claude_cli` / `fake`；没挂叙述服务时两项 null）；棒 BR：`anthropic` / `openai-compatible` 另带 `base_url`，kind 不认识才 `unavailable`；T-058：`memory: {busy, auto, extractor, embedding}` 或 null |
| `GET /game/list` · `POST /game/create {module_id, party_spec?, game_id?, request_id}` | `MODULE_INVALID` / `GAME_EXISTS` |
| `POST /game/open {game_id}` · `POST /game/close` | `GAME_LOCKED` / `NEEDS_RECOVERY`（带 `snapshots`）/ `SCHEMA_AHEAD` |
| `POST /game/snapshot {label, request_id}` · `POST /game/restore {game_id?, snapshot_id, new_branch_id, request_id}` | restore 可在 NEEDS_RECOVERY 状态下调（局未打开时传 `game_id`） |
| `POST /dnd/<op>` | `op` ∈ `combat/begin` · `combat/advance` · `combat/end` · `combat/move` · `combat/wait`（棒 BN）· `init` · `check` · `save` · `attack` · `move`；都要 `request_id` + `expected_revision`；`REVISION_MISMATCH` / `ENGINE_RULE{rule_code}`。`move` 进场后副路开着时，回包 `events` 里接着有开战事件，`revision` 是开战之后的 |
| `GET /dnd/state/slice?scope=a,b` | `presence` `clock` `party` `inventory` `combat` `cast` `plot` `quest` |
| `GET /dnd/module/list` | 模组清单 |
| `POST /input {request_id, text, kind, addressed_to?, confirms?, engine_request?, expected_revision?}` | 落 `player.action`，触发一拍叙述调用，回 `{event_id, seq, beat_id, call_id}`；`BEAT_IN_PROGRESS`；`kind=ui` + `register_pin` 落 `register.pinned` |
| `POST /call/{call_id}/cancel` · `POST /regenerate {target_event_id, request_id}` | 棒 2：取消进行中的调用（`CALL_NOT_RUNNING`）/ 作废最后一拍并用同一份输入包重调（`TARGET_NOT_VOIDABLE`） |
| `GET /events?branch=&after_seq=&limit=` | 分页 |
| `GET /events/stream?after_seq=` | 每行一个 JSON 帧：`engine.status` / `event` / `call.status` / `call.delta`；空闲 15 秒一帧 `engine.status` 保活 |
| `GET /view/combat`（棒 BN） | 战斗界面一包：先攻（当前高亮）、回合、等谁、双方数字条与距离档、她能做的动作与候选、`phase`；见"棒 BN"一节 |
| `POST /memory/extract {request_id, scene_id?}`（棒 BS） | 手动提一页（触发 (c)）：回 `{started: true, call_id: "mc-NNNN", seq_range}`；上次页之后没有正文 / 台词 → `{started: false, reason: "nothing_to_extract"}`；提取进行中 409 `MEMORY_IN_PROGRESS`；配置里没有 `roles.memory` / `roles.beat` → 409 `MEMORY_NO_MODEL`；`request_id` 幂等 |
| `GET /view/memory[?scene_id=]` · `GET /view/standing`（棒 BS） | 页列表 `{pages[{…payload, event_id, seq, ts, active, deactivated: null \| {reason: "source_voided", voided_source_event_ids}}], last_page_to, pending_chars, task, chaining, queued, last_result, last_pass, auto, model}`；在场要点 `{standing[]}`（与下一拍输入包的 `standing` 同一份派生） |
| `POST /memory/pass {request_id, scene_id?}`（T-058） | 边界一次过 pass（提取 → 补索引 → 来源自检），**锁外等最终报告**返回 `{ok, status, extract, index, verify, elapsed_ms, partial}`；同一 `request_id` 进行中重发等同一份，完成后重放回最终报告；忙 → 409 `MEMORY_IN_PROGRESS`；没有提取模型 → 409 `MEMORY_NO_MODEL` |
| `POST /memory/reindex {request_id}`（T-058） | 重算当前分支谱系的条目，按 id 原子合并进共享索引（其他分支行逐值保留），锁外等最终报告 `{status, embedded, index_version, elapsed_ms}`；`embedded` = 本次重算条目数，文件总数看 `GET /view/memory/index.entries`；空谱系 embedded 0、不清空；与 pass / 补索引共用单飞槽（忙 → 409） |
| `GET /view/memory/page?page_id=`（T-058） | 回到原文：`{page, active, deactivated, fact_citation: "model_asserted", citation_note, sources[{event_id, seq, type, status ∈ present/voided/unknown/missing, text, truncated}], facts[{…, citation, resolved[], missing_seqs[]}], missing[]}`；未知页 404 `MEMORY_PAGE_UNKNOWN`，缺 `page_id` 422 |
| `GET /view/memory/verify[?page_id=]`（T-058） | 来源 / 索引健康检查：`{ok, healthy, pages, errors[], warnings[], page_checks[], index, checked_at}`；`healthy = errors 为空`；未知页 404 |
| `GET /view/memory/index`（T-058） | `{index_version, entries, pending, expected, model, dimensions, status, last_error, cooldown_s, path?}` |
| 事件（棒 BS 新增一类） | `memory.page_written`（契约 2 §3.20）：`{page_id(mp-NNNN), scene_id, branch_id, segment_n, seq_range, source_event_ids, date, entities, summary, facts[], source: model \| manual, trigger, model_call_id, present, chars}`；同批前面是 `model.call_recorded(purpose="memory")`（`input_packet` 是提取输入，`memory_contract: "memory/1"`） |
| `GET /view/constraints[?include=expired]` · `GET /view/quest` | 生效约束集合由日志派生（已激活、未过期、未作废；每条带 `content` 那句话、`scope`、`expires`、`source`）；`include=expired` 另附 `expired`：每条 `kind=past_constraint`，带 `record {at, ts, scene_id, location_id, text}` 与 `reason`。quest 形状对、内容空 |
| `POST /imports`（棒 4，主进程调） | 契约 4 §3.5 的请求体；幂等键 `import_request_id`。`into=constraint` → 一批写 `symbol.imported` + `constraint.activated`（`kind` = `purpose`，`scope.scene_id` = 当前场景或 null，`expires.on` = `scene_left` / `next_scene_left`，`or_manual: true`）；`into=record` → 只写 `symbol.imported`。回执 `{import_request_id, game_id, branch_id, symbol_imported_event_id, constraint_activated_event_id, constraint_id, seq, revision}`。`VALIDATION`：带入框空着却 `into=constraint`、`into=brief`（走简报草稿，后续棒）、`raw` 键与 `tools` 不对应、缺 `subject` / `draw_id` / `sidebar_session_id` |
| `POST /constraints/{constraint_id}/expire {request_id?}`（棒 4） | Ada 手动清：author 事件 `constraint.expired(reason=manual)`；已过期再清返回 `already_expired: true` 不再写；`CONSTRAINT_UNKNOWN`(404) |
| `POST /host/config` · `POST /host/secrets` · `POST /host/shutdown` | 主进程调。`/host/config` 整份替换 `providers` / `roles` / `rules` / `party_dir`；换 provider 或 `party_dir` 后下一拍生效；`/host/secrets` 整份替换密钥内存表，下一拍即用；`rules.auto_begin_forced_encounter`（缺省 `false`）下一次进场生效 |
| `POST /model/probe {provider_id, model?}`（棒 BR，主进程调） | 对一条 provider 发一次最小请求：`{ok, provider, kind, model, base_url, latency_ms, request_id?}` 或 `{ok: false, …, error: {kind ∈ auth / transport / key_ref_missing, detail}}`；不写事件、不录制、不占局锁；`PROVIDER_UNKNOWN`(404)、缺 `provider_id` 422 |
| 事件（棒 BH 新增两类） | `encounter.proposed`：`{proposal_id(en-NNNN), model_proposal_id, foe_index, label, justification:{noticed, no_escape}}`；`encounter.proposal_voided`：`{proposal_id, reason, derived_by: "host", proposal, detail?}`。开战本身照常是 `engine.combat`（`encounter_started` 的 payload 多 `cause` ∈ `encounter_proposal` / `auto_forced`，前者带 `proposal_id`） |

## 棒 4 · 侧栏带入（已接）

### 数据流

1. 主进程（侧栏逻辑在 `../sidebar/`）`POST /imports`，请求体是契约 4 §3.5 的形状，`content` 是 Ada 在带入框里写的那句话 `{attitude, wants}`。
2. `Host.imports`：校验 → 同一批 `_commit(state_changed=False)` 写 `symbol.imported`（`raw` 原符号、`reading` 读法、`question`、`asked_at` 都留在这里）
   + `constraint.activated`（`content` 只有那句话；`source.event_id` 指向前一条；`causation_id` 同）→ 回执。`import_request_id` 重发：先查内存缓存，再按日志里的 `request_id` 重建回执，两种都不再写事件。
3. 下一拍组包：`narrator.PacketBuilder` 读 `view_constraints()["constraints"]`，`active_constraints` 里每条只有 `constraint_id / subject / kind / content / scope / source`，没有原符号（`narrator_test.py` §10 断言 `raw` 不在输入包里）。
4. 过期：`_op_context.scene_leave`（现在只有 `/dnd/move` 走到它）先定 `scene.left` 的 `event_id`，再由 `_expiry_drafts` 对生效集合逐条判：
   `expires.on = scene_left` 且 `scope.scene_id` 是离开的这一场 → `constraint.expired(reason=scene_left)`；`expires.on = next_scene_left`（场景外带入、延续进这一场）→ `reason=next_scene_left`。
   过期事件与 `scene.left` 同一批、`trigger_event_id` / `causation_id` 指向它，`record` 是带日期、带场景、带地点的一句话（`"<subject>在这一场的态度：<attitude>；想做的：<wants>"`）。
   引擎的场景进出（契约 1 §3.6）落地后，这一步跟着 `scene_leave` 搬。
5. 手动清：`POST /constraints/<id>/expire` → author 事件，`record.scene_id` 取约束的 `scope.scene_id`，场景外带入的取当前场景。
6. `GET /view/constraints?include=expired`：往事列表（`kind=past_constraint`）；棒 5a 起 `PacketBuilder.retrieved()` 把它们全部放进输入包的 `retrieved`，和旧正文 / 台词一样带日期与来源。

`events.envelope` 多认一个草稿自带的 `event_id`（同一批里后一条引用前一条时用），其余草稿照旧由信封生成。

### Ada 眼验（棒 4）

入口在 `../sidebar/README.md`"眼验"一节：`node sidebar/bin/demo_import.js`，它会拉起本进程（`python -X utf8 -m service.main --data-dir service/.devdata --port 0`）。
该看到 / 不该看到的清单写在那里。只看宿主这边的话，跑 `python -X utf8 service\imports_test.py`，末行 `通过 58 · 失败 0`。

## BG（Electron）接哪里（棒 5a 之后，宿主侧已就绪）

- **拉起**：按 `main.py` 顶部注释（stdin 启动包 → 读 `READY` 行），启动包 `config` 直接给 `settings.json` 的内容，`renderer_origin` 给 `app://grimoire`。
  握手 `GET /health`：`narrator.adapter` 为 `claude_cli` / `fake` / `anthropic` / `openai-compatible` 时能叙述（HTTP 两种另带 `base_url`）；`unavailable` 只剩 kind 不认识的情况。
  设置页"测试连接"调 `POST /model/probe {provider_id}`，三种结果对应 `ok: true` / `error.kind = auth` / `error.kind ∈ transport, key_ref_missing`（契约 5 §6.2）。
- **删预检过渡**：宿主现在对 `OPTIONS *` 免令牌回 204 并对 `renderer_origin` 附 CORS 头（`Allow-Headers: X-Host-Token, Content-Type`、`Allow-Methods: GET, POST`、`Max-Age 3600`），
  主进程里"为本窗口 / 本源 / 本端口的 OPTIONS 补 `X-Host-Token`"那段可以删。其余响应（含 401）也附 `Allow-Origin`，渲染层读得到错误体。
- **换 provider**：设置页改完 `POST /host/config` 整份推（含 `party_dir` 可选），下一拍按新配置；`/health.narrator` 立刻反映。
- **`retrieved` 现在有什么**：输入包里每条 `{text(≤200 字), date:{at, ts}, source:{event_id, seq, scene_id}, kind}`，`kind` ∈ `past_constraint`（过期约束的往事记录，全部进）、
  `narration` / `npc_line`（最近 N 拍之外、正文含本拍在场人物名 / 当前地点 id / 输入里出现的引擎名单专名的旧正文与台词，按新到旧至多 `config.RETRIEVED_MAX = 5` 条，
  同一拍正文命中了就不再取它的台词）。界面若要展示"这一拍参考了哪些往事"，读 `model.call_recorded.input_packet.retrieved`。
- **侧栏**：把 `../sidebar/` 的 `SidebarService` 挂进主进程（对应表在 `../sidebar/README.md`），带入经 `POST /imports`；左栏"本场材料"读 `GET /view/constraints`。
- 事件流用带头的 fetch 读流（`application/x-ndjson`），每个写操作带 `request_id` + `expected_revision`，重试同一 `request_id` 会拿到首次结果（棒 3 已接）。
- **棒 BH**：时间线新出现 `encounter.proposed` / `encounter.proposal_voided` 两类，应用若按类型分色需补（`app/src/events.js` 的 `eventSummary` 名表里还没有这两类，眼下显示原类型名）。
  设置页规则里还没有 `auto_begin_forced_encounter` 的开关，要用就由主进程 `POST /host/config` 的 `rules` 带上。

## 已知边界（本棒不做）

棒 BS：
- 自动提取的"这一段"按引擎在场名单校 `known_by`（当前队伍 + 社交名册）；提取发生在事件之后一点，名单取的是任务起步那一刻，长段里中途离场的人不另算。
- 页的 `date.at` 取 `clock` 切片，眼下仍是占位 `0 / 0`；`date.ts` 是落账时间。
- （T-058 已补）`game_close` / `shutdown` 现在会调 `memory.cancel_all`（锁外等），命令行适配器的 `claude -p` 在取消时被结束；记忆任务的结果按代次丢弃。
- `main.py` 没改：记忆服务由 `create_app` 挂；`/health.memory` 现在报记忆 / embedding 状态（T-058 补上），`GET /view/memory.model` 仍报完整描述。
- 同一段提取失败后冷却 300 秒才再自动试（手动随时可）；连续重新生成只是把页停用，重提靠下一次触发（M3 做自动）。

T-058 / M2a：
- 语义检索在 M2a 时未接进叙述组包；M2b（2026-10-24 返工后）已接普通拍与 runtime 组包，状态 code-complete 待主审独验。
- pass 报告只在内存（`last_pass`），重启即丢；页与索引是持久的。要审计留痕，以后再加事件类型。
- fact 级来源仍是模型自指：open source 展示它指到哪几条原文，不宣称证明。
- 补课有上限（每次 256 条）；旧账多时第一次补不完，报告留 `pending`，下一次 pass 继续，或 `POST /memory/reindex` 整份补完；R4 起 reindex 重算当前谱系并原子合并，保留其他分支已有行。
- 分支 / 作废竞态：embedding 在锁外跑，写回前核对局 / 分支；更复杂的代次协调不做。
- M3 的撤回修复不做：中间某页停用后，后面的页还在，`last_page_to` 不回退，可能留一个永久缺口。

棒 5a：
- （棒 BR 已做 HTTP 密钥适配器。）命令行适配器仍没法自己设缓存断点与存活期（决策 §10），它的 `cache_creation` / `cache_read` 只是照录。
- `retrieved` 是 §10 第一阶段：关键词 / 名字精确匹配；T-058 M2b 起同一次组包可带语义 embedding 查询（未配 / 失败 / 缺索引时退回精确），背团产物 `gm_notes`、续局现状仍不在。
- `retrieved[].date.at` 对旧正文 / 台词是 null（事件信封没有引擎时钟），只有过期约束的往事记录带 `record.at`（眼下也是占位 `0 / 0`）。
- （已在棒 BH 处理：`fixtures/narrator/03` 改成"僵尸到跟前，提议开战"的拍，与人物卡"不惧日光"相冲的那句换掉了，`beach_fake` 已重录。）

棒 BR：
- 解读轮 `POST /model/reading` 不在本棒（侧栏解读线程另棒）；应用侧设置页已能填供应商与密钥，本棒没改应用。
- Anthropic 的 SSE 事件名与 usage 字段按公开格式写，本棒 0 次真调用；第一次真调用若 400，按 `beat.failed.detail` 回修。`ANTHROPIC_CACHE_TTL = "1h"` 是否需要额外请求头，等真调用核。
- `main.py` 的日志抹除器只认启动包里交付的密钥值；之后 `POST /host/secrets` 换进来的新值靠适配器自己的 `_scrub`（错误 detail / 异常文本），引擎日志里本来也没有写密钥的地方。
- openai-compatible 各家 usage / SSE 细节不一，按 OpenAI 原版；本机 `:8848/v1` 可作眼验替代目标但没有缓存收益。

棒 BH：
- 应用里的开战按钮（手动开）留给战斗 / 地图棒；战斗拍的提示词没调。
- 模型对可避遭遇也可能提议开战；兜底只有理由字段、每拍一个、重生成作废，不另加一层判断（决策 §5.4）。
- 副路开着时同一地点有多组强制遭遇，只开第一组（开战后战斗进行中，后面的组 `combat/begin` 会被引擎拒绝）；打完之后不会自动接着开下一组。

棒 2：
- 场模式（`brief.submitted`）、支线、时间跳跃的执行：提议照契约输出并入账（`time.skip_proposed`），宿主先不执行；`confirms` 指向跳时间提议时只当普通输入再触发一拍。
- `clock` 仍是占位。
- `state_slice.plot.current_node_ids` 由 `packs/stormwreck/hooks.json` 的 `act_nodes` 把 `campaign.act` 映射成节点 id（引擎还没有主线剧本状态，契约 1 §3.7 落地后换）。
- 命令行适配器的流式预览只在结束时整段推一帧 `call.delta`（`call.status running` 每秒照推）；逐字流式（`--output-format stream-json`）留后续。
- 单条事件外置 blob（`config.BLOB_THRESHOLD_BYTES`）未做；海滩输入包约 3.5 KB，远低于阈值。

棒 4：
- 约束的 `record.at {day, minute}` 取自 `clock` 切片，眼下是占位 `0 / 0`；`record.ts` 是落账时间。
- "两场之间"（`scene_id = null`）的带入路径已实现并有测试，但本棒宿主只有作者级传送会换场景，离开场景后立即进入下一场，没有真正停在场景外的操作；`imports_test.py` 用直接清 `meta.scene` 模拟。契约 1 §3.6 落地后换成真路径。
- `into=brief` 与简报草稿区、解读线程的 `reading` 字段只做形状校验、原样留档。

棒 1：
- `clock` 切片是占位（引擎还没有时钟，契约 1 §3.4）；`scene_id` 由宿主分配（`hs-NNNN`），契约 1 §3.6 的引擎场景进出落地后替换。
- `party_spec` 只记进 `game.json`，建卡仍用引擎默认队伍。
- 模组清单只读仓库 `packs/`（`dnd_hub.list_modules()`）；数据目录 `packs/` 的合并与 `packs_builtin_dir` 的生效留给后续。
- 导出 / 导入 zip 只留了 `Host.export_game` / `Host.import_game` 接口名；派生快照只建了目录。
- 战斗内移动（`/dnd/combat/move`）、施法、用物品等沿用操作未接入，海滩场景用不到。
