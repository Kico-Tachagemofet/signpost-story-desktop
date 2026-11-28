# 路标台 · 应用结构

## 2026-11-27 · 小剧场 Google Cloud NMT 中英对照、专有名词保护与加密密钥接入

`Settings → 翻译与对照`（`src/Settings.jsx`、`electron/storage.cjs`、`electron/key-manager.cjs`）新增非大模型翻译配置 `translation: { key_ref, monthly_char_limit }`（缺省月度保护上限 `450,000` 字符，低于 Google Cloud 每月 `500,000` 免费额度）。桌面端支持一键粘贴 `Google Cloud Translation API` 密钥自动经 `safeStorage` 写入 `SecretsStore`（`kind: 'translation'` 引用保护防误删，仅回传掩码与引用元数据，并在 `lan-access.cjs` 拦截远端修改 `translation` 配置）；密钥随既有 `/host/secrets` 与 `/host/config` 同步至 Python 宿主内存，亦兼容环境变量 `GOOGLE_TRANSLATE_API_KEY` 兜底。

Python 小剧场服务（`service/sillytavern_sqlite.py`、`service/sillytavern_store.py`、`service/sillytavern_runtime.py` 及 `electron/sillytavern.cjs`）在 `/sillytavern/manage` 下新增 `translation_status`、`translation_glossary_save`、`translation_test` 与 `translate_paragraphs` 四项操作：同库新增 `translation_cache`、`translation_usage` 与 `translation_glossary`（支持 `global` 全局词表与 `theater:<id>` 剧场专属词表，不触碰 `state_meta`）。后端自动跳过纯中文/无英文段落，对命中词表的专有名词做单遍词界匹配并包裹 `<span translate="no" data-g="k">` 后，在锁外经 `httpx`（遵循系统代理与 Clash TUN，使用 `X-goog-api-key` 请求头，不在 URL 拼密钥）调用 `https://translation.googleapis.com/language/translate/v2`（`format: "html"`），在 `BEGIN IMMEDIATE` 事务内原子执行月度字符熔断核对、用量记账与永久段落缓存。

前端小剧场（`src/sillytavern/Reader.jsx`、`shared.jsx`、`ArrangementPage.jsx`、`sillytavern-controller.js`）在章节栏提供 `译：关 / 对照 / 译文` 三态切换与 `词表` 快捷入口，在工作台「预设与文风」顶部提供全局/本剧场专有名词保护表编辑器。译文仅作用于 `TextBody` 的 `prose-md` 正文段落（`p` / `blockquote` / `li`），绝不改写底层存档 `message.text`、不进入演员/导演模型上下文、不触碰 HTML 沙盒卡片与状态栏，且 `ReadAloud` 朗读始终保持原英文文本。

## 2026-11-23 · 小剧场 HTML 卡片隔离沙盒渲染、输入框桥接与酒馆标签清理

主应用文档（`electron/main.cjs` 与 `electron/lan-access.cjs`）继续维持 `script-src 'self'`，仅将 `frame-src` 收窄为 `'self'`，并由共用模块 `electron/st-sandbox-page.cjs` 在 `app://grimoire/__st_sandbox__.html` 与局域网网关 `/__st_sandbox__.html` 提供零业务数据的静态沙盒壳页。该壳页独立下发 `Content-Security-Policy: default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; img-src data:; font-src data:; media-src 'none'; object-src 'none'; frame-src 'none'; child-src 'none'; connect-src 'none'; form-action 'none'; base-uri 'none'; frame-ancestors 'self'` 与 `X-Frame-Options: SAMEORIGIN`，阻断外网请求、表单外跳及嵌套框架。

小剧场消息渲染（`src/sillytavern/shared.jsx`、`src/sillytavern/Reader.jsx`）识别 ```` ```html ```` 代码块、完整 `<!DOCTYPE html>` / `<html>` 文档及带 `<style>`/`<script>`/表单控件的 `<!--code-->` 卡片，挂载至 `<iframe sandbox="allow-scripts">`（严禁 `allow-same-origin`，运行在 `null` 不透明源下，无法读取 `window.host`、`localStorage` 或局域网会话 Cookie；主进程 `will-frame-navigate` 同时阻止子帧跳往 `/__st_sandbox__.html` 以外的地址）；沙盒内剥除外链字体 `@import`、外链样式表与 `<meta http-equiv="refresh">`，转义内联脚本 JSON 字面量并重置 `100vh` 高度反馈环，经 `event.source === iframe.contentWindow` + 实例令牌校验的 `postMessage` 自动贴合卡片高度，并保留「源码 / 重置卡片」操作栏。卡片内经用户手势触发的酒馆 `/send`、`/setinput`、`triggerSlash` 及剪贴板复制调用回传宿主：指令文本仅填入底部「继续写」演员草稿框（绝不自动提交扣费），剪贴板调用不在未确认时静默覆写系统剪贴板，而是在卡片下方提供显式「复制内容 / 填入下方『继续写』」宿主按钮。同时，`splitNativeText` 在代码块与 HTML 文档之外剥除 `<Gal>`、`<game_start>` 等酒馆纯包裹壳及空 `<tableEdit><!-- --></tableEdit>` 注释，将非空 `<tableEdit>` 与 `<thinking>`/`<think>` 收进折叠栏，底层存档与底部「完整原文与标记」保持原字节不变。

## 2026-11-17 · 同 Wi-Fi 手机访问（局域网 HTTP 网关 + ?t= 口令种 Cookie + 口令重置）

Python 宿主继续只监听 `127.0.0.1` 随机端口并校验 `X-Host-Token`；Electron 主进程新增默认关闭的局域网 HTTP 网关（`electron/lan-access.cjs`，缺省监听 `0.0.0.0:7788`，启用状态与实际端口记于 `<dataDir>/settings/lan-access.json`）。口令与 Cookie HMAC 密钥经系统 `safeStorage` 加密存于独立 `<dataDir>/settings/lan-auth.bin`（`0o600` 原子写入）并登记进 `RedactingLogger.addSecrets`，不写明文 `settings.json`，也不混入模型 API `SecretsStore`。

手机在同一 Wi-Fi 首次打开 `http://<局域网IP>:<端口>/?t=<口令>` 时，主进程用常量时间比对校验通过，签发 `HttpOnly; Path=/; SameSite=Lax; Max-Age=31536000` Cookie 并 `302` 跳回干净路径（抹去地址栏 `?t=` 参数）；点「重新生成口令」同步轮换口令与 Cookie HMAC 密钥并主动关闭活动流与连接，使旧链接及旧设备 Cookie 立即全部失效。

网关下发网页不暴露 Python `X-Host-Token` 或本机真实端口：`/engine/*` 由主进程代填 `X-Host-Token` 做带背压的流式/二进制透传（POST 限制 4 MiB 并剥除客户端 `Content-Length`/`Transfer-Encoding` 防走私），清洗 `/health` 中的 `pid` 与供应商地址，并拦截 `/host`、`/model`、`/module-import`、`/spirit`、`/extensions`、`/sillytavern`、`/memory/history/import` 等内部管理前缀（不重试 POST）；`/lan/ipc` 仅放行玩法/阅读/侧栏/规则偏好等安全白名单通道，拦截密钥管理、手机口令管理、模型连接配置修改/任意 `base_url` 探测、拓展选文件方法及退出应用，并脱敏 `host:engine:retry`、`host:models:describe` 与 `host:app:info`；`/lan/*` 与 `/engine/*` 强制校验私网 `Host` 白名单、Cookie 与 `X-Grimoire-Lan: 1` 头且不下发跨域允许头。前端 `src/lan-host.js` 在无 `window.host` 的 HTTP 浏览器上下文提供同源宿主垫片、非 HTTPS 下的 `crypto.randomUUID()`/`clipboard` 回退，并由 `Settings → 手机访问`（`src/LanAccessSettings.jsx`）提供桌面开关、链接复制与口令重置。

## 2026-10-30 · 首批静态布局候选（源码与静态交接完成，未验证）

本轮候选保留单例 GameClient 与 Play/Journey/World/Runtime/Memory 控制器。正文与 Composer 持续挂载；查阅、工具、创作和设置经明确导航按需进入，同一查阅区域只挂载当前一项。符号工具默认收起，抽取、解读、用户改定与明确带入沿原链分开。

实际运行战斗仍由 runtime 状态、阅读门和反应窗口决定，旧存档沿 legacy 控制器兼容；移出正文的旅行/能力入口不创造自然语言机械执行。导演与独立 director_probe 继续使用最新已提交接线。本轮仅交源码，不证明构建、交互或真实模型效果；基线整合与未接范围见 implementation-notes 和本轮 handoff。

## 2026-10-28 · 正式源码与规则整合

WorldActionPanel/原RuntimeBegin及typed入口已接2.2；Host负责当前资源、C4下一场、同伴计划、原请求归档查询和真实胜利后的零秒模组后果。后果未齐时game.open只续原结果。默认v4声明与v3准入选择b071；旧0e在v2准入保持身份。规则从已装payload读取，开发源码closure不再作为正常简化空间加载条件。

新建/动作/保存、跨进程冷回、旧档、实际create_app+health及纯Vite构建获有限独验；Electron/原生及真实模型仍未验。具体源码分层、安装身份和恢复清单见正式交付。

## T064 · M3d手动记忆修复（2026-10-25，#14网页APPROVED并completed／UI仍待）

62180a7的原技术结论因#14实际反例已撤回；修后e8a7f4c已获网页APPROVED，#14为closed/completed，见结案记录。清理按钮固定渲染时意图/scope/目标，memory.cjs向后端传递，后端同Host锁内精确匹配仍为closed_empty的原组；目标变化409，不退到另一组模型修复。相同ID绑定操作，可见面板在正常落账后合并只读刷新，无隐式POST。省略intent兼容旧通用repair。根与网页方各自后端873/0、前端62/0、构建通过，结果分列。用户禁止computer use，本轮未重复测试或操作窗口，原生UI仍待。

M3c的09efd82已网页APPROVED，#10/#12结案。M3d按公共契约增加顶部记忆Modal、独立MemoryController与三项专用memory IPC；生产Host持有scope与修复结果，renderer只显示、提交明确按钮和只读查询。相同局/分支关开也更换Session身份，HTTP受理与锁内scope核对相连；既有300秒直接调用语义不改。

历史621精确候选四套794/0、前端56项及BSyrLDJm/DJewspRN构建记录保留，不能覆盖当时漏测的新组合。Ada混合状态和根空清理/双击/面板关开/失败显式重试有旧窗口证据；真正关开、在途换分支、只读/无局等入口门仍open，未代签全UI通过。逐条待核对编辑未做；#13、T063-F1、Narrator313/1、M4/M5、真实服务与整版保持未完成。见历史M3d根复核及本轮交接。

## T065 · 完整符号侧栏与独立解读连接（2026-10-24，code-complete／实施者应用验证通过／根独验进行中）

Electron 的 `sidebar.cjs` 现为受控 `/spirit` HTTP 转发层，原始结果与历史由 Host 内 `SpiritService` 持有；renderer 只交引用、问题和改定答案。七种工具逐项点击、完整包缺项提示、补牌绑定、历史／导出、完整 anchor-check 对话、answer 默认预填和本地资料／可选订阅入口已接线。`roles.reading` 独立配置 API 或本机 CLI，独立 provider 与密钥引用避免改到其他角色；未配置时使用自己的 Claude CLI 默认，不继承演员模型。

原始 Node `<data>/sidebar` 日志只读兼容，新日志在 `<data>/spirit`；导入锁内核对目标局／分支／场景。解读冻结可见上下文、原问和资料版本；原符号和技术分析留记录，只有可编辑 answer 进入本场约束。未知提交结果的请求正文／ID 先保存在本机，失联后仅显式查询原请求，编辑和关闭窗口不会悄悄重发一次付费调用。本地 `.local/spirit-sources.json` 只在普通启动引导来源，隔离测试禁用真人来源。

相关测试与实际 Electron 证据见 T065 UI 交付，最终独验由根会话登记。下面 BG 部分是旧架构检查点，不是 T065 当前接线。

## T062 · v4朗读与独立旁白翻译（2026-10-24，code-complete／根独验APPROVED）

`VoiceSettings`提供默认关闭的朗读／自动播放／旁白、受保护密钥、分页声音库和分角色声音；旁白翻译可复用已有连接或添加独立API地址／密钥／模型，不改变正文演员。高级设置只有v4的稳定度／相似度和本地播放倍速；声音名称本地缓存，重开保留。

`AudioController`是全应用单实例，`SpeechPlayer`在普通正文、历史和runtime阅读门加入整拍／段落喇叭与当前段标示。服务端只接受事件与完整source span，音频凭令牌请求头fetch成Blob；CSP仅增加blob音频。实时流初始水位排除历史补载，设置旧回包不可覆盖新设置；自动待播有上限，切段／关局／撤回释放旧音频。恢复分成重新确认原请求、重读现成音频、明确发起新生成三种，不把网络读取失败变成重新收费。

根独立完整窗口验收 **16/16**：报告。实际Audio解码15次、playing16次，包含正在播放时保存1.25倍速不换Audio、不停播、不多发TTS，以及普通／历史／新进程重开／生产Host准备的runtime读门。根已看设置、翻译模型与播放截图；受验构建`index-8OnjR4XO.js`。根相关57项及并行narrative_style加入后的设置20项通过；原型替身测试不替代此窗口证据。**未commit，未调用真实账户，真实音色与译文语义待短试听**。首轮至第七轮原报告保留，最终第八轮及根独立窗口通过；UI04因果未证明，未据不可达交错修改fresh判据。详见T062交付。

## T063 · 苏丹文风开关（2026-10-24，code-complete／根技术独验APPROVED）

设置已增加默认关闭的“苏丹文风”，内部 `rules.narrative_style=default|sultan`，应用级保存、重开/换局沿用。设置层严格校验枚举，保存前重读最新配置，未编辑的风格选项不覆盖其他页面新值；语音/记忆设置保留。下一次生成及主动重生成采用当前选择，旧正文不自动改写，在途正文按启动时选择完成。文风内容使用用户冻结Gemini版本，Ada演出权限照底层。

构建 `index-8OnjR4XO.js`，根相关设置16/16、实际Electron root-ui-02 13/13及后台专项通过，并亲看开关、双语朗读与新进程重开截图。**未commit，Ada真模型文风体验Pending。** 首轮root-ui-01在原保存路径遇到WinError5，旧方法对照也可复现，另列T063-F1；第二轮无产品/脚本改动通过不代表保存占用问题已修。全量桌面142/144，固定先攻及已实现适配器的两项旧期望漂移保留。接线/回退 · 根独验。

## T061 · 可选语音表演（2026-10-24，code-complete／根独验APPROVED）

设置已加入默认关闭的语音表演开关。`speech.js`验证来源与角色，`SpeechCopy.jsx`在每拍／历史／战斗轮末提供角色选择、英文稿预览和系统剪贴板复制；正文继续显示中文叙述和双语台词。来源绑定的`speech/1`副本携带声音标签，主持人只复制英文叙述、角色只复制本人的英文台词。缺稿显示partial/unavailable并保留其他已确认片段，绝不回退中文或自动补译。显示层保护普通方括号及转义／行内代码字面量，声音指令不闪入流式正文。

根已独跑相关33项＋后补真实runtime GateCard组件1项，通过；最终构建`index-D3YzSacf.js`。根实际Electron固定样例24项通过（报告），含设置往返、三角色真实Windows剪贴板逐字校对、历史、缺稿、新进程只读重开，并核对截图。生产runtime服务链另由后端22项覆盖，未在本夹具打完整战斗。**Ada真模型／ElevenLabs试听Pending，未接API播放、未commit**。关闭开关即可让新拍恢复旧路径，已有稿件仍可读。接口、眼验与回退见Step Context。

## T057 C7 · 预览路径与遮挡反馈（2026-10-23）

**验收补记（2026-10-23）**：Ada已确认本轮地图／机关试玩完成，下文交付时的C7亲验Pending已收口。固定测试正文误导单列待修；真实叙事／抽牌与性能仍未因此通过。

基线6d6e600。新增纯展示`runtime-visual.js`绑定请求／scope／战斗／观察者／revision／preview身份；计算中显示灰色意向线，成功后照原path画折线并按服务端反馈画施法瞄准线／可信阻挡点。图形置于棋子上层、使用屏幕定宽虚线与箭头；取消／换点／异局清理旧图形，普通攻击与相同点保留重复保护。提交、未知结果和等待反应保留原请求快照，收到对应结果与新view后才清除，前端不推算规则或费用。

根相关7套54/54通过，后补真实火焰箭响应绑定所在专项9/9通过；构建及实际Electron已验，自动故障首段6项＋同局续段4项、进程重开2/2。先前脚本误认机关楼层／绕行点、比较了预期变化的颜色，以及最小化窗口截图超时均保留历史；恢复准确身份窗口后截图成功，未用这些工具问题修改产品规则。最终构建`index-B54zVWXD.js`仅在功能验证后改一行计算文案。新pin811aa、新初态入口`c7-ship-eye-01`、零延迟／故障注入。状态为**code-complete／功能APPROVED，C7 Ada亲验Pending**；C6亲验已过，性能仍单列。详见C7接续。

## T057 C6 · 二维分层与可靠反馈（2026-10-23）

C6 前端消费同一 Host 玩家投影：困难地形使用连续纹理，不描内部计算分片；人物所在层和正在查看层分别显示；切层保留模式与报价；地图可展开收回，右页同伴入口保留。连接点、机关、完整报价、已知门态和当前资源均取自Host，前端不计算移动费用、攻击范围或隐藏知识。

C5真人新点曾确认72.538秒，前端60秒先超时而后台成功一次。C6保持60秒等待，之后按同局／分支／request查询状态；只有正确combat、observer及不落后于已提交结果的view到达，才解锁操作。普通200响应缺view／result_pending及409 RESULT_UNCONFIRMED同样保留原请求；旧probe不得回退当前revision。回执的等待反应与动作完成分别显示，结果摘要附真实扣费和剩余资源；同种移动支出只合计回执中的实际已付，不从路径或预计值计算。实际应用已覆盖65秒等待过期、提交后故障、原body/id重试仅一回执和freshview恢复。

最终安装c165a4c3的新隔离应用`c6-ship-ui-03`普通链8/8、退出后新进程重开5/5，根已核报告及完成／恢复截图；相关前端43/43，构建通过。C6眼验入口为`c6-ship-eye-02`，旧8b3a试制入口已关闭。状态为本棒code-complete／功能APPROVED，Ada已于2026-10-23明确亲验通过。她新增的虚线路径／遮挡位置提示已由上方C7实现，等待新一轮本人眼验。无故障注入时，两旧点附近确认2.856／2.223秒、首次移动7.146秒、连接点9.593秒，秒内性能仍Pending，不能用恢复成功冒充即时响应。见 C6接续单。

## T057 C5 · 历史检查点（2026-10-22）

`src/combat_v1/`消费Host的运行战斗投影，动作只发服务端预览／确认；同伴仍由宿主自主推进，轮末正文成功后等玩家确认继续。生产NarratorService现已接入该阅读门。主会话在`c5-narrator-root-02`独立跑完同局UI9项与生产记录／最终输入框13项，固定适配器的一次失败与手动重试均走正式生产服务；真实模型另有用户授权的一次CLI服务验证，不能合称为一次真实模型UI游玩。

分层地图接收端读取`map_display`清单和`ActionPreview.area`，点选只给平面坐标／楼层／可选支撑，确认原样使用宿主解析的`resolved_command`与runtime revision。无地图元数据的旧训练场保持兼容。26项相关前端回归通过，`c5-ship-ui-03`实际楼层切换／鼠标跨层移动／范围施法7项与退出进程后重开3项通过；根已核报告并亲看关键图。实际移动预览12.398秒、确认27.690秒，功能APPROVED但性能与Ada本人眼验Pending。测试入口均用独立`.testdata-c5-*`，不迁移现有应用数据。

`events.js`将同一局／分支／战斗／轮次／已结算范围的后续有效正文识别为该次runtime生成失败的恢复，清除当前输入框的过期错误；失败事件仍在时间线，其他请求或探索失败不被一并抹去。主会话已用最终截图核实战斗收场后恢复“等你的输入”。

状态：2026-10-20，BB 与 BG 代码完成；BG 完整测试23/23、正式模型两拍及原生侧栏路径独立验证通过，Ada 本人眼验待完成。上游为 Handoff BB / BG 与契约1–5，证据见 VERIFICATION.md。

- `electron/`：主进程负责单实例、拉起 Python、版本核对、崩溃看护、关机、设置及 safeStorage；`sidebar.cjs` 通过限定 IPC 转发到 Host 的符号服务，窗口不执行抽取算法。
- `src/`：React 负责页面与临时草稿；引擎客户端用带令牌的 fetch 读取分页事件与 NDJSON 流，以事件重建画面。
- `testing/`：独立固定回复宿主、锁与 HTTP 探针、红队检查辅助。固定回复工厂保留自己的适配器，所有输入测试先核对 `health.narrator.adapter=fake`。实际入口为仓库 `service/main.py`。
- `tests/`：接缝与恢复行为验证。事件和骰子结果来自真实宿主，不在界面生成。
- `.devdata/`：开发数据、加密密钥与日志；忽略入库。测试另用独立目录。

渲染层用 `window.host.engine.endpoint()` 与 `onStatus(cb)` 接收 `{port,token,status,health,restart_attempt?,detail?}`。
设置接口为 `host.settings.get()/set(patch)`；密钥接口为 `host.secrets.set({name,value})/list()/remove(name)`，列表仅返回名字。
系统入口为 `host.app.quit()/openLogs()/exportDiagnostics()`；另有 `host.engine.retry()`、`host.app.info()`、`host.game.listReadOnly()/readEvents(game_id)` 供诊断与版本不符时回看。
`onStatus` 返回退订函数；所有 IPC 都异步。错误以 `{ok:false,error:...}` 返回；设置校验另带 `errors`。
渲染源为 `app://grimoire`；宿主直接响应无令牌 OPTIONS，CORS 只给这个源。主进程预检补头已移除；IPC 同时校验本窗口、同源与主 frame。
正式入口启动 `service/main.py`，新设置与旧空设置缺省为 `claude-cli` / `claude_cli`、模型 null；已有 HTTP 配置保持原选择。设置推送后刷新 `/health.narrator`，设置与关于两处展示实际运行信息。

## BG 侧栏与材料流（历史检查点，T065 已替换接线）

- `host.sidebar.openSession / draw / note / copy / allowedInto / import / closeSession` 经预加载到主进程，`host.clipboard.writeText` 写系统剪贴板。抽取与笔记不调用模型。
- 账根为 `<应用数据目录>/sidebar/`；主进程用对象、会话、抽取三元键保存原组，复制与带入均取该原组，渲染层改传的符号内容不参与请求构造。ID 在进入文件系统前校验。
- 带入由主进程经带令牌的 `POST /imports` 发送并写 `sb.import_sent`。同请求冻结原句、目标与编号；丢回执重试保持原编号，本地记回执失败只补本地账。退出先等在途带入落账，再逐对象关会话。
- 带入窗单一输入，空白仅只留记录；写句后开放本场与只留记录，简报显示灰色“后续”。临时断连与主动返回保留同目标草稿，成功后下一次主动带入才生成新编号。
- 左栏读 `/view/constraints` 的生效句子；拍卡按 `materials.constraint_ids` 从 `include=expired` 查原句。只读回看使用所读存档里的真实约束事件。两类视图均隔离旧局、旧分支与旧引擎响应。
- 手动清走写过期事件，左栏随之移除，旧拍仍显示原句及“已成为往事”。原符号留在侧栏账与 `symbol.imported`；正式两拍材料包中的原符号、读法、问题字段及所抽牌名均为0。

宿主边界：`/imports` 尚无锁内目标校验。界面在带入时暂停切局，主进程在发送与重试前核对目标；异局回执会留账并明确报错。同局外部写者在末次检查后换场景，仍可能把材料落到新场景，此项留给宿主后续棒。

Ada 已在本会话授权 `service/host.py` 的一处范围扩展：空闲心跳在锁内取得 frame、锁外输出。原文件备份在 `app/.testdata-bg-service-backup/`；相对备份只有−1/+2行，其他既有改动保持原字节。

## 任务清单

- [x] 主进程与预加载入口、看护、关机、密钥。
- [x] 已批准版面、拍流、输入、提议检定、时间线与设置。
- [x] 新游戏 / 继续入口、占位面板与四种状态。
- [x] 原宿主真实启动、事件续传与假模型三拍联调（进程三拍；原生到第二拍）。
- [x] 崩溃恢复、关后重开、密钥明文扫描、范围与用语核对。
- [x] 实际开窗与截图、README 眼验清单、交接记录。
- [ ] Ada 本人眼验（交付后，由 CC 跟踪）。

回退：关掉应用即可停止本机进程；本棒只新增 `app/`，既有引擎与酒馆数据不迁移。

## BG · 棒 5b 验收清单

上游：`handoffs/2026-10-20-BG-Codex-竖切片棒5b-应用联调与侧栏.md`。以下状态对应本棒实际证据；根任务板由 CC 接收交付后登记。

- [x] 入口：主进程加载只读 `sidebar/` 逻辑，经预加载暴露限定侧栏与剪贴板接口，退出逐对象关会话。
- [x] 右页：问他带处境、自由抽取留空、六牌位、复制、记一笔、带入窗与回执。
- [x] 联调：左栏本场材料、手动清除、拍卡按约束标识显示那句话；只有句子进入演出材料。
- [x] 设置：Claude Code 命令行缺省、HTTP 配置保留、实际叙述适配器与模型显示。
- [x] 宿主预检实测通过后，移除主进程过渡补头与对应测试。
- [x] 自动验证：完整应用测试、真实侧栏带入接缝、系统存储明文扫描与范围核对。
- [x] 正式入口：真模型两拍、侧栏复制到记事本、句子带入与下一拍使用材料的事件证据、实际窗口截图。
- [x] 收尾：README 十条眼验、验证记录、实施偏差、Handoff Block。
- [ ] Ada 本人眼验（由 CC 跟踪；本棒自动验证与代理实际操作不替代此项）。
- [ ] CC 接收交接，在根任务板与根架构登记本棒状态和剩余边界。

本棒回退：关闭应用后，保留独立验证数据与截图，按交付清单回看 `app/`。宿主只逆转获准的心跳 hunk；若无后续修改，也可在核对哈希后从原字节备份恢复，保留 BF 原有工作。

## BI · 遭遇标签与进场规则

状态：2026-10-20，BI 代码完成，主会话独立测试26/26、构建、系统存储检查及正式入口固定回复两路验证通过；Ada 本人眼验待完成。上游为 Handoff BI、决策 §5.4 / §7、契约2 §3.2d / §3.2e 与 service/README.md 的 BH 接口。

- 时间线从 `encounter.proposed.payload.label` 显示“提议开战：…”；`encounter.proposal_voided.payload.reason` 的三种原因转成中文。两类事件沿用 `source=narrator` 的叙述分色，宿主派生标记留在记录详情。`engine.combat` 的 `encounter_started` 从 `data.label` 显示“遭遇开始”，`initiative` 逐项照抄 `data.order` 的名字与总值；拍卡停住原因继续直接使用宿主内容。
- 设置规则区新增“进场自动开强制遭遇”。`settings.json.rules.auto_begin_forced_encounter` 缺省为 `false`，由主进程设置存储校验布尔值；保存后沿既有 `host.settings.set → HostManager.pushConfig → POST /host/config` 推送完整规则，下次进场生效。
- 表单构造设置时保留原有规则，再覆盖表单字段；界面只读宿主事件，开战与先攻由宿主和引擎处理。

### BI 显式任务清单

- [x] 入口：两类时间线中文摘要、三种作废原因与规则开关。
- [x] 联调检查：真实表单与设置文件，默认关闭、打开再关闭、完整规则送到 HostManager 配置请求体。
- [x] 自动验证：事件摘要与来源、旧设置补默认、严格布尔校验；`npm test` 26/26，退出码0。
- [x] 独立验收：主会话构建、核对原字节差异与系统存储扫描；正式入口固定回复主路三拍与副路首拍两张截图。
- [x] 收尾：README 眼验说明、实施记录与交接清单。
- [ ] Ada 本人眼验（由 CC 跟踪，代理验证只记验证结果）。
- [ ] CC 接收交接，在根任务板登记 BI 状态和剩余事项。

BI 回退：先关闭应用，核对 `app/.testdata-bi-baseline/manifest.json` 与后续改动，再按本棒文件清单恢复原字节；新添测试按清单单独移除。旧设置缺少该字段时由宿主按关闭处理；若要恢复进场节奏，先在设置里关闭并保存。独立数据与截图保留供回看。

BI 自动验证记录：首次 `npm test` 在受限进程环境中15项通过、11项在 Python READY 前失败；其中 stderr 明确为 `Failed to find real location of C:\Python313\python.exe`。同一命令以正常本机进程权限复跑26/26通过，未为此修改应用或宿主。所有会送 `/input` 的进程测试均在输入前核对 `health.narrator.adapter=fake`；新增表单接缝检查使用固定响应的请求记录器。

BI 独立验收记录：主会话另跑 `npm test` 26/26，退出码0、10.209秒；`npm run build` 通过23个模块；`node testing/check-storage.cjs` 的本机加密、重载解密和删除持久化检查均为 `true`，`plaintext_matches=0`，用语检查0命中。

正式 `npm run dev` 启动 `service/main.py`，数据独立放在 `app/.testdata-bi-formal/`。主路三拍出现 `#21 encounter.proposed → #23 encounter_started → #24 initiative`，开战原因为 `encounter_proposal`，第三拍拍卡显示“遭遇开始”，3条调用记录的供应商均为 `fake`。设置初始未勾选；在界面勾选保存后新建局，尚未输入或调用模型就出现 `#2 auto_forced` 开战与 `#3` 先攻，随后首拍为引擎决定的短战斗拍。重开设置仍选中，独立窗口正常退出，原用户窗口保留。

两张原生截图：主路三拍时间线、副路首拍战斗。截图保存原始 JPEG 格式；独立验收证据 记录两局共4次固定回复调用、0次真模型调用。眼验新代码前先关闭原有应用窗口，再重新运行启动命令，以加载本轮构建。

## BL · 分岔选项、开战确认与正文呈现

状态：2026-10-21，BL 代码完成（code-complete），本单范围独立验收 APPROVED；主会话回归33/33、构建通过，原生分岔、确认恢复、两种回答、弹窗次序与台词分色验证通过，红队独立探针12/12。共享工作树完整 `npm test` 最新一次46项43过、3项外部 BO 测试失败，共享测试门仍待 BO 收口；Ada 本人眼验与 CC 根任务板登记待完成。上游为 Handoff BL / BK、决策 §5.4 / §11 / §12、契约2 / 3 与 service/README.md 的 BK 接口。

呈现结构：`src/beat-presentation.jsx` 由正文与时间线共用，以原文 Unicode 码点区间对齐 `npc_lines[].prose_span`；分岔卡仅取当前有效最新拍。最新有效 `await.input(awaiting=encounter)` 恢复开战确认，沿现有 `/input` 的 `kind=confirm` 路径提交 `begin | hold`；按钮只送选择，战斗与先攻继续展示宿主事件。确认窗出现时暂收起其他模态窗并保留侧栏草稿，等待期间普通落笔暂停。Ada 台词与建议区“给你”共用颜色类。`GameClient.encounterConfirmation` 仅记录已获回执但仍等事件的状态，收到对应事件后清掉。

### BL 显式任务清单

- [x] 入口代码：正文与时间线分段、台词区间、当前真分岔卡与开战提醒。
- [x] 确认代码与组件接缝：从事件恢复弹窗、两种回答、错误重试、与侧栏带入窗的次序。
- [x] 接缝检查：确认回包 `call_id=null` 不留生成状态；换局、换分支、重生成及只读回看隔离。
- [x] 本单自动验证：四类真实渲染 / 回调检查，本单与原有应用回归33/33、构建通过。
- [ ] 共享工作树完整测试全绿：最新一次46项43过，剩外部 BO 的3项测试。
- [x] 独立验收：主会话正式固定回复入口、关后重开、两种回答、弹窗与侧栏次序、存储扫描、范围与用语核对、三张截图。
- [x] 收尾：README 三条眼验与固定回复路径、实施记录、Handoff Block。
- [ ] Ada 本人眼验（CC 接收后跟踪；代理验证单独记录）。
- [ ] CC 接收交接，在根任务板登记 BL 状态与共享测试门。

BL 回退：先关闭本轮独立应用，核对 `app/.testdata-bl-baseline-20261021-root/` 基线与后续改动，再按本棒文件清单恢复原字节；新增呈现组件与测试按清单单独移除。独立验证数据与截图保留供回看。

BL 改动文件清单（共10份；同文件中其后追加的 BO 内容另行归属）：

- `app/src/main.jsx`：呈现入口、确认窗次序与普通输入锁定。
- `app/src/events.js`：码点分段、当前拍判定与开战确认摘要。
- `app/src/client.js`：确认回执后的待事件锁与重试时序。
- `app/src/styles.css`：台词段、分岔卡与 Ada 颜色。
- `app/src/beat-presentation.jsx`：新增共享正文、选项卡、确认窗与台词呈现组件。
- `app/tests/beat-presentation.test.cjs`：新增7项真实呈现和输入回调检查。
- `app/tests/encounter-events.test.cjs`：BK 金录像先攻摘要与先不开战的中文说明。
- `app/tests/real-host.test.cjs`：BK 先确认再开战及重生成预期。
- `app/README.md`：入口说明、三条眼验与截图证据链接。
- `app/ARCHITECTURE.md`：结构、任务、验证、实施记录与回退范围。

### Deviations

- 按本单仅写 `app/` 的范围，将临时实施记录放在此节，复用三类记录；根任务板与额外实施笔记由 CC 接收时处理。
- 现有 `tests/real-host.test.cjs` 仍按 BH 自动开战断言；本棒把它更新为 BK 的先确认流程。`encounter-events.test.cjs` 的固定先攻文本同时对齐 BK 重录金录像，新增 `held_by_ada` 人话检查。

### Discovered edge cases

- `engages=0` 是有效提醒；`prose_span` 是码点偏移，emoji 与 CRLF 都要计入原文长度。
- begin / hold 的 `call_id=null` 表示确认已处理；事件可能先于 HTTP 回包到达，界面据事件结束等待。
- 红队实测 HTTP 先到时可重复确认，已补待事件锁；测试覆盖新渲染按钮与旧回调再次点按都只发一次。回执丢失时仍用原输入编号重试。
- 默认固定回复三拍没有真分岔选项，独立正式验收需使用复制到应用验证目录的固定回复样例，保留来源说明。

### Questions for review

- None

BL 验证记录：新增 `tests/beat-presentation.test.cjs` 7项确定性检查通过，覆盖分段与 emoji / CRLF 码点区间、真实卡点击与两个弹窗按钮的请求体、台词颜色类、恢复隔离、Esc / 背景处理及侧栏模态窗暂停。正常本机进程权限运行这份测试与原7份应用测试，共33/33，退出码0、12.035秒；`npm run build` 退出码0、24模块。红队另跑7/7与独立探针12/12，给出 BL 代码范围 APPROVED。

主会话独立复跑上述8份非 BO 测试文件，33/33，退出码0、11.026秒；正式开发构建通过24模块，重开后确认加载 `index-CBCR3-jf.js`，包含确认回执后的待事件锁。系统存储检查的本机加密、重载解密、删除持久化均为 `true`，`plaintext_matches=0`；范围外1254份文件两次哈希核对均0变化，文案七词检查0命中。本棒无 commit。

本轮原生证据与验收结论对应上述 BL 构建。原生复验之后，外部 BO 会话另在 `main.jsx` 接入 `CombatPanel`、在 `client.js` 加入 `lastCallStatus` 等变化；这些内容完整保留，其原生验证由 BO 独立跟踪。

正式原生验收使用 `npm run dev → service/main.py` 与独立目录 `app/.testdata-bl-formal-20261021-root/`。前三拍的前两份固定回复取 BK 海滩金录像原始输出，第三份取原宿主03样例。第一拍5段，3张分岔卡中2张带“会开战”；点卡后原文作为 `player.action(kind=act)` 落账。第三拍弹“他们到了跟前”，显示“岸上一波·溺亡水手 / 强制”；Esc 保留弹窗。关窗正常退出0，再开同一局恢复同一提议；点“先不”得到 `#25 player.action(confirm) → #26 held_by_ada → #27 await.input(none/ada)`，战斗仍未开始，固定回复调用仍3次。

随后原生侧栏抽一次并打开带入窗，草稿为“本轮只验证弹窗恢复，这句话先留在草稿里。”。为检验同时出现的次序，验收代理只向独立宿主临时送入仅03目录的 `fake` 配置，再送下一句，构成第4次固定回复调用。开战窗优先出现，点背景仍留在确认；点“开战”得到 `#36 player.action(confirm) → #37 encounter_started → #38 initiative → #39 await.input(ada)`。原带入窗恢复在前台、草稿原句保留；关闭草稿后回时间线，无残留生成状态。

时间线实测 Ada 独立台词为 `speaker-ada`、颜色 `rgb(140,104,88)`；Leon 保持原类与 `rgb(41,46,39)`。四拍拍卡段数为5 / 3 / 5 / 5。4次叙述调用全为 `fake`，真模型0；独立测试窗口通过自身退出接口关闭，进程退出码0，原用户窗口保留。

三张截图：分段与分岔卡、重开恢复确认、时间线台词与先攻。汇总证据 含截图哈希、事件与 DOM 诊断。临时 `fake` 配置只在该次宿主进程中生效，重开后需重新配置再核对；`npm run dev` 本身沿用已保存的正式设置。

完整 `npm test` 首次在受限进程环境41项28过、13败，12项在 Python READY 前失败（stderr 为 `Failed to find real location of C:\Python313\python.exe`），另1项为当时外部 BO 的动作等待测试。正常本机权限复跑当次完整43项42过、1败，退出码1、11.708秒；唯一失败为 `tests/bo-combat-host.test.cjs:76`，期待 `OUT_OF_REACH`、实际 `undefined`，保留给 BO 会话处理。本棒没有为此改宿主、BO 模块或 BO 测试。

主会话最新完整 `npm test` 已随 BO 新增到46项，43过、3败，退出码1、10.700秒。3项均属外部 BO：`bo-combat-host.test.cjs:80` 期待 `OUT_OF_REACH`、实际 `undefined`；`bo-combat.test.cjs:381` 的终态重读断言；`bo-combat.test.cjs:448` 的移动事件标签仍为 `engine.combat`。BL 本单独验通过与共享全套测试待收口分别记录，后续由 BO 会话处理这3项。

实施记录小结：

- 偏差2项。
- 最可能回看的是外部 BO 完成后共享测试的状态。
- 已记录边界4项。
- 下次先读本节与主会话正式入口证据。
- Ada 本人眼验仍单列。

## BO · 战斗拍界面

状态：2026-10-21，code-complete，主会话独立验收 APPROVED；Ada 本人眼验待完成。上游为 BO、决策§13与宿主 BN，开战入口沿用 BL。最新共享测试48/48通过，覆盖并关闭 BL 记录中当时留给 BO 的三项失败。

- `Combat.jsx`、`combat.js` 与 `combat.css` 提供输入区上方的独立战斗面板。`CombatController` 从 `GET /view/combat` 读取回合、数字、距离和动作候选，在引擎事件、等待输入与调用终态后刷新；按局、分支、客户端代次、端口令牌与请求序号隔离异步响应。
- 攻击、靠近、拉开和等待经 `GameClient.submit → POST /input`。动作开放同时核对宿主phase/actions、连接、提交、调用与新回合边界；首次自动开战尚无输入边界时可由新鲜宿主视图开放。规则错误保留结构化字段，在动作区显示中文。
- `GameClient.lastCallStatus` 让正文已落账、稍后调用才结束的通知仍可触发重读。结束横幅保留到成功收尾落账后再收起。引擎块按原字节展示，时间线补齐中文战斗摘要。
- 主页面即时自动跟随并观察视区尺寸，战斗面板伸缩时保持最新拍可见；主动上翻回看继续保持原位置。

### BO 任务状态

- [x] 页面入口、读取、动作与中文事件摘要。
- [x] 确定性、正式宿主接线、完整48项测试、构建、存储和用语检查。
- [x] 主会话正式入口固定回复：7回合、7次战斗调用，三种动作与结束回探索均通过。
- [x] 主会话唯一真模型局：5回合胜利，5次战斗加1次探索，共6次成功调用；截图与逐拍等待已保存。
- [x] 原生窗口与正文跟随复验、红队复验、README三条眼验及交接记录。
- [ ] Ada 本人眼验。
- [ ] 交接接收方在根任务板登记；本轮写入范围为 `app/`。

证据、回合与等待时间见 BO 验收记录，偏差与回退见 BO 实现记录。本棒未提交。
