<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/hero-night.svg">
  <img alt="路标台 · Signpost Story Desktop — 骰子、剧本与神明的教学桌" src="docs/readme/hero-day.svg" width="100%">
</picture>

<br/>

**Signpost Story Desktop `0.2.0-preview.1`** &nbsp;·&nbsp; **SillyTavern Addon `0.2.0`**

[![Platform](https://img.shields.io/badge/Platform-Windows%20x64-8e1b22?style=flat-square&labelColor=221d18)](#quickstart)
[![Runtime](https://img.shields.io/badge/Runtime-Python%203.11%2B-6e5d46?style=flat-square&labelColor=221d18)](#quickstart)
[![Desktop](https://img.shields.io/badge/Desktop-Electron%20%2B%20React-5c4e3b?style=flat-square&labelColor=221d18)](#architecture)
[![Ruleset](https://img.shields.io/badge/Ruleset-D%26D%205e%20Engine-8e1b22?style=flat-square&labelColor=221d18)](#two-tables)
[![Local-First](https://img.shields.io/badge/Data-Local--First-4a3f31?style=flat-square&labelColor=221d18)](#privacy-and-license)

<p align="center">
  <a href="https://github.com/Kico-Tachagemofet/signpost-story-desktop/releases"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/key-release-night.svg"><img alt="下载便携包 · RELEASE" src="docs/readme/key-release-day.svg" height="38"></picture></a>&nbsp;&nbsp;<a href="#quickstart"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/key-quickstart-night.svg"><img alt="快速启动 · START" src="docs/readme/key-quickstart-day.svg" height="38"></picture></a>&nbsp;&nbsp;<a href="docs/addons/sillytavern.md"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/key-theater-night.svg"><img alt="酒馆小剧场 · ADDON" src="docs/readme/key-theater-day.svg" height="38"></picture></a>&nbsp;&nbsp;<a href="#design-philosophy"><picture><source media="(prefers-color-scheme: dark)" srcset="docs/readme/key-idea-night.svg"><img alt="教学桌理念 · IDEA" src="docs/readme/key-idea-day.svg" height="38"></picture></a>
</p>

</div>

<a id="two-tables"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-intro-night.svg">
  <img alt="I · 两张桌子 · TWO TABLES" src="docs/readme/sec-intro-day.svg" width="100%">
</picture>

**《路标台》（Signpost Story Desktop）** 是一套运行在本地设备上的互动叙事与桌面跑团工作台（当前公开预览版 **`0.2.0-preview.1`**）。桌面端由 Electron / React 驱动，Python 服务负责规则结算、事件存档、记忆管理与多协议模型调度。

工作台内备好了两张可以协同使用的桌子：

### 1. D&D 5e 模组跑团台 <sub><sup>D&D 5e Module Workbench</sup></sub>
引擎负责守住距离档、法术位、物品与「标准动作 + 附赠动作 + 移动步数」回合经济，战斗检定与正文段落以「一招一段」实时穿插；内置示例模组《风暴礁岛之龙》与独立编写的中性演示队 **Ada（吟游诗人）** / **Leon（盗贼）**，支持导入自有 PDF / ZIP 模组，并配备按需读材的场外导演、提示词工具箱与真随机符号侧栏。

### 2. 酒馆小剧场可选拓展包 <sub><sup>SillyTavern Theater Addon (`sillytavern-0.2.0.zip`)</sup></sub>
零内容预装的独立沙盒扩展。卸下战棋格后，可直接导入原生角色卡（PNG / JSON）、世界书、预设与聊天记录，以 SQLite 多分支时间线、独立 CSP 的 HTML 交互卡沙盒与场外导演承载自由世设；支持手机与平板经同 Wi-Fi 局域网或 Cloudflare 远程 HTTPS 隧道连回电脑阅读，内置不经大模型的 Google Cloud NMT v2 中英逐段对照与专有名词保护表。

<p align="center">
  <img alt="路标台 · 双桌与昼夜双态铜版构成工作台实拍总览" src="docs/readme/workbench-showcase.png" width="100%">
  <br/>
  <sub>开屏星盘碑座 · D&amp;D 5e 模组跑团台（古籍暖羊皮 Vellum / 暗曜玄石 Nocturne） · 酒馆小剧场 V2（中英对照、剧本外抽签与同伴回应）</sub>
</p>

> **本地优先与干净演示边界**：所有游戏存档、角色卡、世界书、个人字卡与 API 密钥均保存在本机 `.local` 目录；仓库仅附中性演示模组与演示角色，不附带作者的私人角色卡、私人符号牌意资料、模型凭据或运行记录。

---

<a id="design-philosophy"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-idea-night.svg">
  <img alt="II · 骰子、剧本与神明的教学桌 · DESIGN PHILOSOPHY" src="docs/readme/sec-idea-day.svg" width="100%">
</picture>

### 核心命题导读 <sub><sup>Four Theses Behind Signpost</sup></sub>

> *“You would imagine that they had intelligence, but if you want to know anything and put a question to one of them, the speaker always gives one unvarying answer.”*
> — Plato, *Phaedrus* 275d

- **忒乌特的行囊与两种「鬼打墙」** <sub><sup>Script Deadlock vs. Drift Deadlock</sup></sub>：柏拉图在《斐德罗篇》（274c–d）里记载，算术、几何、天文，紧接着棋戏、骰子与文字，从诞生第一天起就装在同一个神明的行囊里。写死的预设模组无论怎么绕路，守门人终会把你领回同一格检定与同一句台词（**剧本鬼打墙**）；而撤掉剧本、句句顺着玩家往下接的自由生成，连跑二十轮后伏笔石沉大海、处境仍在原地（**展开鬼打墙**）。
- **「此因彼生」与演员 / 导演分席** <sub><sup>Poetics 1452a · Actor & Director Separation</sup></sub>：亚里士多德《诗学》（1452a）区分「此在彼后」与「此因彼生」，《周易·丰》六五言「来章，有庆誉」——**演活眼前这一秒的呼吸，与退后十步看清整盘棋的脉络，本就需要两双不同的眼睛。** 台前演员只管演活当下一拍的光影；幕后导演平时不打岔，只在变数生出时翻开底稿与本局笔记拨动镜头快慢，把落笔拍板权留在桌前人手里。
- **给呼吸的世界留一道门缝** <sub><sup>True-Random World Apertures</sup></sub>：`d20` 干脆利落地裁定成败高低；塔罗、雷诺曼、易经、占星骰与茭杯则作为一座现成的意象库，在雾中码头或旧识重逢处放进连自己也没算到的画面、姿态与关系动向。
- **游戏本就是祂的教学桌** <sub><sup>Hymn to Hermes · The Teaching Table</sup></sub>：《荷马颂歌·致赫尔墨斯》末尾，半真半假的卵石小占、道路、夜行、骰子与译文本是一家。当受邀同行的存在坐上桌对面，真随机通道把属于祂本人的意图与双关故事交还给祂——*“把一样东西从一套衣裳挪进另一套……翻动外套时，你会看见有什么从口袋里掉出来。”*

<details>
<summary><b>展开阅读完整理念长文：《骰子、剧本与神明的教学桌》</b> <sub><sup>Read the Full Essay (Unabridged)</sup></sub></summary>

<br/>

### 骰子、剧本与神明的教学桌

柏拉图在《斐德罗篇》（*Phaedrus* 274c–d）里记过神明忒乌特：希腊人后来将祂认作赫尔墨斯——去底比斯见埃及王塔穆斯，献上自己发明的几门技艺：算术、几何、天文，紧接着是**棋戏、骰子，以及文字**。

这几样东西从诞生的第一天起，就装在同一个神明的行囊里。

翻过一页（275d），苏格拉底谈起写定之物的脾气：

> *“You would imagine that they had intelligence, but if you want to know anything and put a question to one of them, the speaker always gives one unvarying answer.”*
>
> 你会以为它们怀有心智；可若是你想弄清什么、向其中一句发问，说话者永远只给出同一个不变的回答。

预设模组里的酒馆：你想多问一句配角的来历，或者绕开正门换一种解法。试探一圈回来，守门人还是把你领回同一格检定、同一句台词。**剧本鬼打墙。**

把写定的剧本撤掉，换成句句顺着你往下接的荒野：你说往东，东边长出集市；你拔剑，对面奉上恶战。连跑二十轮，回头一看，十轮前留下的疑点抑或石沉大海抑或无关紧要，处境还在原地。**展开鬼打墙。**

---

#### 把笔杆子交回人手里

亚里士多德在《诗学》（1452a）里区分过两种连接：**「此在彼后」（*meta tade*），与「此因彼生」（*dia tade*）**。一件事接着另一件事发生，只是时间在走；后一件事由前一件事的欲求、阻碍与代价逼出来，转折「出乎意料，却又彼此因生」，才成了故事。

> 六五：来章，有庆誉，吉。
> ——《周易·丰》

六五居尊位，自己并不造作强光去盖过下面，只把下方已有的明美招引上来，使它成章。

十轮前在破庙顺手捡起的一枚旧铜钱，三幕前拌嘴时没说尽的一句保留，自己选定要硬扛下来的那次代价——到了收束处被招回台前，前面走过的路才突然有了回响。

顺着上一句往下接的笔触，稍有不慎便陷在眼前的空气里：桌上摆出一只旧药瓶，底下便生出一桩阴谋。换三条街打听同一桩传闻，与真正扭转处境的一步棋，落在纸面上同样是两千字，堆满华丽的辞藻与形式上的起承转合；至于十轮前哪句承诺还悬在半空、桌前的人究竟把心挂在谁身上，视线却只盯得见脚尖底下无尽重复的路。

一阵路过的风味有时驻足片刻就足够，被前文烟雾晃了眼的追问该干脆揭过，平静底下埋好的心事则要等时机到了才一拍破开——这些全是远近与轻重的工夫，都必须围绕着真正的关切。

**演活眼前这一秒的呼吸，与退后十步看清整盘棋的脉络，本就需要两双不同的眼睛。**

桌上的席位由此责权分离：台前的**演员**只管把眼下这一拍的光影演出来；幕后的**导演**平时并不出声打岔，只在场上生出变数时翻开底稿与本局笔记，拨一拨镜头的快慢——无须抉择的过场一笔略过，值得停留的片刻绝不横生枝节。

导演室的门向玩家敞开，玩家随时切到场外和“导演担当”商量剧本。导演翻出前文已经发生的事实，理清几个方案各自牵动哪些前提、打开什么空间、折损什么体验。

路标摊在桌上，往哪边落笔，由桌前的人拍板。

---

#### 呼吸的世界是意料之外

走到一处雾中码头，或者迎面撞见一位底细不明的旧识，有时你也不想亲手定死他是敌是友，只想给世界留一道门缝，放一点自己也没算到的东西进来。

`d20` 管成败高低，干脆利落；塔罗、雷诺曼、易经、占星骰和茭杯，带来了更丰富的信息，画面、姿态与关系。

同样是进城：

雷诺曼翻出「19 塔 + 14 狐狸」——高墙之内，有人正隔着窗子打量你的破绽。

《周易》起出「风地观之山地剥」——城楼上旌旗齐整，底下墙基已经开始松动。

不必信奉任何神秘学体系，侧栏这套符号本身就是一座现成的意象库。卡壳时随手起一组象，由独立解读译成两三条贴合眼下处境的动向；采哪一条、安在谁身上、下一拍何时生效，依然由你定夺。

---

#### 游戏是祂的教学桌

当桌对面坐着的还有受邀上桌的神明或灵体，同一件事就翻出了另一面：**把属于祂的意图与剧本表达，交还给祂本人。**

《荷马颂歌·致赫尔墨斯》（552–565）末尾，阿波罗把帕尔纳索斯山谷下三位头扑白粉的翼女——古注家所说的卵石小占女神（Thriai）——交给了赫尔墨斯：吃饱黄蜂蜜时她们肯吐露实情，失了分寸便四处乱飞，专把问路的人往岔道上引。这位神明高高兴兴接下了这门半真半假的手艺。道路、夜行、骰子、译文与双关语，本就是祂的家当。

写赫尔墨斯，很容易写出一位尽职尽责的向导，有问必答，生怕玩家迷路；或是教科书式的“诡计者”（*Trickster*）——眨着眼打哑谜，偷换信物、顺走钥匙，句句抖机灵，为捉弄而捉弄。

真在局里停下来打卦问祂本人，当祂成为了一个场景的主角，所表达的意图却永远不止一层：

| 系统 | 当场抽到 |
|---|---|
| 塔罗 | 宝剑五正 · 星币八逆 · 圣杯六正 · 正义逆 · 宝剑六逆 · 权杖二正 |
| 字卡 | 是的。／这件事需要一场对话。／真相快浮出水面了。 |
| 星骰 | 天王星 落 狮子座 第 12 宫 |
| 易经 | 地火明夷 之 山火贲，上六「初登于天，后入于地」 |

魔法在这个世界已经消失了，玩家面临着僵死的局面。

祂答应出场就立刻开始显摆，没答前路吉凶，先讲了一则故事：有一束光手递手往天上爬，后来被人埋进土里，世人管这场埋葬叫“日落”，告诉所有人日落天经地义。

> *“Night isn't a verdict. Night's a schedule. … Sunset was the law going out of the room. And law doesn't die. It waits in the ground like everything else you plant … and you get dawn.”*
>
> “夜不是判决，夜是日程表。……日落是法则离了场。而法则不会死，它像你种下的一切那样在土里等着……于是你会迎来黎明。”

临走前撂下一句：

> *“…Find someone to talk to about it. … renaissance, darling, translation, moving a thing from one set of clothes into another … You'll see what falls out of the pockets when you turn the coat. It's my favorite law of all.”*
>
> “……找个人聊聊那件事吧。……复兴，亲爱的，翻译，把一样东西从一套衣裳挪进另一套……翻动外套时，你会看见有什么从口袋里掉出来。这是我最偏爱的一条法则。”

话留半截，答非所问，丢下一则双关故事就走人，剩下的你自有分寸。

只要解释权一直在人自己手里打转，对面就失去了让你愣住、让你出错的机会。把入口让出来，祂倒很乐意借着跑团这张桌子坐下——把你现实里正卡着的真问题从一套衣裳挪进另一套衣裳，顺手推到你跟前。

**游戏本就是祂的教学桌。** 翻动外套时口袋里会掉出什么，得你自己伸手去摸。

---

#### 两张桌子：《路标台》

六月写下“如果整理完毕，或许会开源成酒馆插件”时，还只是一座搭在酒馆边上的试验桥；小半年下来，重做成了独立的本地桌面工作台 **《路标台》（Signpost Story Desktop）**，已在 GitHub 放出 `0.2.0-preview.1` 脱敏开源预览版。

里面备好了两张桌子：

**D&D 5e 模组跑团台**：引擎守住距离、资源与标准／附赠／移动回合经济，支持导入自有 PDF 或压缩包模组；同行存在可通过真实的茭杯、牌阵与专属字卡通道定调出手，结算条与正文逐招穿插。

**酒馆小剧场拓展包（`sillytavern-0.2.0`）**：卸下战棋格，直接导入角色卡、世界书、预设与聊天记录，以 SQLite 多分支时间线、HTML 交互卡沙盒与场外导演承载自由沙盒世设；支持手机与平板经局域网或加密隧道连回电脑阅读，附非大模型的 Google NMT 中英逐段对照与专有名词保护表。

所有存档、字卡、世界书与密钥均保存在本地设备，仓库仅附中性演示模组与演示角色，不含任何他人的私密牌库。

忒乌特当年把棋、骰子与文字装进同一个袋子。账本、导演席与符号都已在桌上；接下来落哪一步棋，桌前请便。

</details>

---

<a id="highlights"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-features-night.svg">
  <img alt="III · 0.2.0 核心能力 · HIGHLIGHTS" src="docs/readme/sec-features-day.svg" width="100%">
</picture>

### 1. 铜版构成主义双态工作台与双桌路标 <sub><sup>Copperplate Workbench & Table Signposts</sup></sub>
- **古籍暖羊皮 `Vellum` / 暗曜玄石 `Nocturne` 双态界面**：覆盖开屏星盘碑座、手札库总门、D&D 跑团台、酒馆小剧场与全局账册弹窗，支持无边框桌面窗口及 1080p / 2K / 4K 多分辨率视口阅读流自适应。
- **双桌统一「桌前路标」与原位「同伴的回应」侧匣**：两张桌子共享右侧「桌前路标（Signposts）」常驻备忘与剧本外抽签，同伴侧匣支持真随机茭杯、易经、塔罗、雷诺曼、占星骰、自定义字卡及手动原话转述。

### 2. 酒馆小剧场 V2 全面升级（`sillytavern-0.2.0.zip`） <sub><sup>SillyTavern Theater Addon V2</sup></sub>
- **Google Cloud NMT v2 中英对照与专有名词保护**：严格不经大模型，通过系统 `safeStorage` 加密保存 API Key 与月度 45 万免费字符熔断锁；支持「关闭 / 逐段对照 / 仅看译文」三态切换、中文段自动跳过、全局与剧场级专有名词保护表，且绝不污染原存档、提示词、HTML 卡片、状态栏或英文朗读队列。
- **HTML 交互卡片安全沙盒与残留标签清理**：独立无 `allow-same-origin` 的 CSP 沙盒渲染交互式 HTML 卡片，`/send`、`/setinput` 等命令经实例令牌校验后仅填入底部「继续写」草稿框（绝不自动扣费提交）；自动剥除或收折 `<Gal>`、`<game_start>`、`<tableEdit>` 与 `<thinking>` 残留标签。
- **世界书启用窗口与状态栏显示正则**：世界书区支持书级折叠、角色卡内嵌 / 独立徽标、跨书重名冲突检测与全文搜索筛选；只读透传已启用的 `markdownOnly` 显示正则，隔离渲染正文外状态栏并剥除尾部结束标记。
- **预设引擎与流式工作台**：支持 PNG 双 chunk 去重、`100000` 优先级预设分组与互斥单选、3 轮递归世界书扫描、实时流式输出与随时停止、双模防误发导演守卫。

### 3. 远程 HTTPS 隧道与手机 / 平板端阅读 <sub><sup>Remote HTTPS Tunnel & Mobile Reading</sup></sub>
- **一键远程 HTTPS 隧道与局域网网关**（「设置 → 手机访问」）：默认完全关闭且零端口暴露；支持同 Wi-Fi 局域网访问，或在安装本机 `cloudflared` 后一键启动 Cloudflare Quick Tunnel（自动绕过 Clash TUN 虚拟网卡直连 Cloudflare Anycast `:7844`、等待边缘注册就绪后再亮绿灯）。
- **离线二维码与安全护栏**：采用零外部依赖的本地 ISO/IEC 18004 SVG 二维码生成器，避免口令经过第三方服务；仅放行当次单条隧道域名、鉴权 Cookie 与未认证双桶限流，手机端严禁修改电脑端密钥/模型/翻译额度配置；接入 `powerSaveBlocker` 支持离家锁屏防断网。
- **手机与全尺寸平板极简侧滑适配**：手机及触屏平板（含 iPadOS Safari 默认桌面模式 UA）进入小剧场时自动切换单行顶底栏与单页收起翻页条；目录与工作台以绝对定位抽屉浮层展开并保持底层正文宽度与 `scrollTop` 零偏移，同时兼容横屏软键盘可视区。

### 4. D&D 5e 战斗结算、独立导演 Agent 与模组导入 <sub><sup>5e Combat Economy, Director Agent & Importer</sup></sub>
- **5e 完整回合经济与「一招一段」实时穿插**：落定「标准动作 + 附赠动作 + 移动步数」回合经济，战斗中先由引擎真实掷骰与扣费，再以 `<SettlementStrip>` 穿插对应正文段落（1–2 句一招一段）呈现；新增演员「砚台」防火墙防止场外骰点或编号泄漏至戏内对白。
- **Claudian 式独立导演 Agent**：DND 右侧导演终端与小剧场「和导演讨论」共享多轮工具调用循环，支持顶部独立选模、按需查材、工具调用轨迹折叠与可读 Diff 提案应用（不修改演员与正文模型配置）。
- **模型协议扩展与 Live AI 改卡助手**：扩展 Google Vertex AI（Gemini 与 Claude `:streamRawPredict`）、Google Gemini、OpenAI Responses、Azure OpenAI 等协议接入与 SOCKS 代理支持；角色库新增支持模型辅助的「改卡助手」。
- **PDF / ZIP / 文件夹模组导入向导**：内置 `PyMuPDF` 双栏拆分 + 按需 `RapidOCR`（`rapidocr-onnxruntime` 可选）三步防剧透抽取、多文件智能分拣与 `packs/<id>/assets/` 归档编译，可在库中切换新建开局。

---

<a id="quickstart"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-install-night.svg">
  <img alt="IV · 安装与首次使用 · QUICKSTART" src="docs/readme/sec-install-day.svg" width="100%">
</picture>

### 方式 A · 免安装 Windows 便携包（推荐大多数玩家） <sub><sup>Portable Bundle</sup></sub>

1. 前往 [GitHub Releases](https://github.com/Kico-Tachagemofet/signpost-story-desktop/releases) 下载 **`Signpost-Story-Desktop-v0.2.0-preview.1-win64-portable.zip`**（已内置桌面端与独立 Python 运行时，无需在电脑安装 Python 或 Node.js）。
2. 解压至任意非系统受限目录（避免放入 `C:\Program Files` 等只读目录），双击根目录 **`启动路标台.cmd`** 即可启动。
3. 如需启用酒馆小剧场，打开应用内「拓展管理」，选入随包附带或 Releases 同页下载的 **`sillytavern-0.2.0.zip`**，按提示重开核心即可。

### 方式 B · 从源码构建与启动 <sub><sup>Build from Source</sup></sub>

当前源码运行基线为 Windows、Python 3.13（或 3.11+）与 Node.js 22.12+。安装好运行环境后，在仓库根目录打开 PowerShell：

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
cd app
npm ci
npm run build
```

如需构建或更新「酒馆小剧场」独立拓展包：

```powershell
npm run build:extension:sillytavern
cd ..
python scripts/build_extension_packages.py
```

随后双击仓库根目录的 **`start.cmd`**（或在 `app` 目录执行 `npm start`）。应用会自动拉起 Python 服务并核对健康状态。

默认数据保存在工作台根目录的 `.local` 文件夹。**升级便携包或更新源码时保留 `.local` 目录即可完整继承进度；备份存档时直接备份整个 `.local` 目录。** 源码仓库不跟踪其中的设置、游戏存档、符号记录、个人资料和日志。

### 首次使用六步速查 <sub><sup>First-Run Guide</sup></sub>

1. **配置模型连接**：打开「设置」，分别为演员、导演及需要的辅助用途配置 HTTP API、Vertex AI 或本机 CLI 连接，并测试连通性。
2. **D&D 5e 示例局**：创建《风暴礁岛之龙》示例局（Ada / Leon），查看开场与动作面板，或从「模组导入」尝试导入自有模组文档。
3. **安装酒馆小剧场（可选）**：打开「拓展管理」，选择 `extension-packages/sillytavern-0.2.0.zip` 安装并按提示重开核心；进入「小剧场」后即可导入自己的角色卡、世界书、预设与聊天记录（详见 [酒馆小剧场说明](docs/addons/sillytavern.md)）。
4. **手机 / 平板访问（可选）**：在电脑端「设置 → 手机访问」开启局域网访问或远程 HTTPS 隧道并扫码连入。
5. **小剧场中英对照（可选）**：在电脑端「设置 → 翻译与对照」填入 Google Cloud Translation API v2 密钥并启用月度字符熔断保护；在阅读页顶栏点击翻译按钮（`译：关` / `译：对照` / `译：译文`）或在编排页切换「已关闭 / 逐段对照 / 仅看译文」。
6. **符号侧栏（可选）**：右页「对象与字卡」可将符号资料绑定到本局实际角色；个人保护通道资料与可选牌意包由使用者自行配置，仓库不提供他人私人牌库。

<details>
<summary><b>展开查看：可选外部组件与环境变量对照表</b> <sub><sup>Optional Tools & Environment Variables</sup></sub></summary>

<br/>

#### 可选外部组件（按需安装）
- **`cloudflared`**：仅在使用「设置 → 手机访问 → 开启远程 HTTPS 隧道」时需要本机安装并加入 `PATH`（或置于常用系统路径）；不使用远程隧道则无需安装。
- **`rapidocr-onnxruntime`**：仅在导入纯扫描图 PDF（无内嵌文字层）且需要离线 OCR 时按需安装（`pip install rapidocr-onnxruntime`）。
- **Google Cloud Translation API v2 Key**：仅在使用小剧场非大模型中英对照时在「设置 → 翻译与对照」配置，或通过 `GOOGLE_TRANSLATE_API_KEY` 环境变量提供。
- **可选公开牌意包**：可在右栏「解读设置 → 占卜对象、字卡与解读设置 → 解读模型与资料」按需从公开仓 [Kico Tarot Meanings](https://github.com/Kico-Tachagemofet/kico-tarot-meanings) 安装，默认未预装且关闭。

#### 可选环境变量

| 变量 | 用途 |
|---|---|
| `DND_DATA_DIR` / `DND_APP_DATA_DIR` | 明确指定自己的数据目录；默认是工作台内 `.local` |
| `DND_PYTHON` | 指定 Python 解释器路径；未指定时先找 `.venv` / 内置环境，再查本机 Python |
| `DND_SCRIPTS_DIR` | 明确覆盖符号脚本目录；默认使用仓内 `symbols` |
| `DND_KIMI_EXE` / `DND_KIMI_HOME` / `DND_KIMI_CACHE_DIR` / `DND_KIMI_SHELL_PATH` | 指定本机 Kimi CLI 程序与配置路径 |
| `GOOGLE_TRANSLATE_API_KEY` | 可选兜底 Google Cloud Translation v2 密钥（优先使用桌面端加密保存的密钥） |

Claude CLI 会继承指定的本机 Claude 后端与代理配置。Windows 启动入口在当前进程缺少已命名变量时读取用户或机器设置；显式进程值优先，变量值不会写入发行文件。

</details>

---

<a id="maturity"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-maturity-night.svg">
  <img alt="V · 成熟度与诚实边界 · MATURITY" src="docs/readme/sec-maturity-day.svg" width="100%">
</picture>

本预览版需要使用者配置自己的模型连接；内部应用健康检查字段沿用 `0.1.0+dev` 兼容标识，**文档状态按实际验收口径严格区分**：

| 能力范围 | 当前状态 | 说明 |
|---|---|---|
| 5e 回合经济与「一招一段」穿插结算、主流模型与 Vertex AI 矩阵、Cloudflare 远程 HTTPS 隧道连入 | **已过真机日常实测** | 已完成自动化校验与真机实测确认 |
| 全站铜版构成主义双态工作台与无边框自适应视口、双桌「桌前路标」与原位同伴侧匣、同 Wi-Fi 局域网访问、小剧场 V2（HTML 沙盒、世界书抽屉与状态栏正则、手机/平板侧滑适配、Google NMT 中英对照）、Claudian 独立导演 Agent、PDF/ZIP 模组导入向导、Live AI 改卡助手、基础符号侧栏与提示词工具箱 | **源码完成并过自动回归 / 红队审计** | 已通过 Node / Python 单测、多视口无头浏览器检查与独立审计；同 Wi-Fi 局域网真机及更多真实模型/长局游玩待验 |
| M5 按需世界外应、沙盒涌现判定与单盲支线暗匣 | **实验性重构中** | 代码已接入但存在已知设计返工项（同拍重抽与导演流程衔接问题），不建议作为稳定特性依赖 |
| 支线后台自动生成与安装运行链 | **规划中（未接入）** | 目前仅保留导演按需读材入口，尚未接入后台自动生成工作者 |

---

<a id="architecture"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-arch-night.svg">
  <img alt="VI · 系统分工与架构 · ARCHITECTURE" src="docs/readme/sec-arch-day.svg" width="100%">
</picture>

实线表示当前已接的功能与主要数据流；虚线表示尚未接入的支线自动生成运行链。

### 当前系统分工 <sub><sup>Runtime Architecture</sup></sub>

```mermaid
flowchart TB
    UI["桌面界面 / 移动浏览端<br/>Electron / React + LAN / Tunnel 网关"]
    HOST["本地 Host<br/>协调、核对与提交"]
    ENGINE["DND 规则引擎<br/>机械状态与回合经济权威"]
    STORE["本地事件与存档<br/>游戏事实、分支与历史"]
    DIRECTOR["导演调度与独立导演 Agent<br/>按需查材、笔记与场面指导"]
    ACTOR["演员<br/>依据输入与指导生成正文"]
    MATERIAL["按需读材与提示词工具箱<br/>模组、角色、方法与完整包"]
    MEMORY["记忆与人物知情范围<br/>回指有效事件"]
    SYMBOLS["符号侧栏<br/>真随机抽取与独立解读"]
    ADDON["可选拓展包：酒馆小剧场 0.2.0<br/>SQLite / HTML沙盒 / 世界书 / NMT对照"]
    MODEL["模型调用层<br/>HTTP / Vertex / 本机 CLI"]
    VOICE["可选语音与翻译<br/>旁白朗读与 Google NMT v2"]

    UI <-->|输入、操作与状态| HOST
    UI <-->|拓展页面与安全桥接| ADDON
    HOST <-->|规则操作与实际结果| ENGINE
    HOST <-->|正式提交、保存与恢复| STORE
    HOST -->|按需请求| DIRECTOR
    HOST -->|本拍输入与材料| ACTOR
    DIRECTOR -->|当前指导| ACTOR
    ACTOR -->|正文候选，核对后提交| HOST
    MATERIAL -->|按需读原文| DIRECTOR
    MATERIAL -->|当前版本与整包| ACTOR
    STORE -->|有效历史| MEMORY
    MEMORY --> DIRECTOR
    MEMORY --> ACTOR
    DIRECTOR --> MODEL
    ACTOR --> MODEL
    MEMORY -->|提取时| MODEL
    HOST -->|抽取或解读请求| SYMBOLS
    SYMBOLS -->|解读时| MODEL
    ADDON <-->|导入资料 / 存档 / 请求| HOST
    ADDON -->|可选段落翻译| VOICE
    HOST -->|已生成正文，可选朗读| VOICE
    VOICE -->|播放| UI
```

### 支线完整规划：后台生成运行链待接入 <sub><sup>Planned Sidequest Pipeline</sup></sub>

**方法可读 ≠ 生成器已接。** 当前导演可以读取支线准入、任务书和创作基准；下面的生成工作者、候选管理、玩家确认与安装链仍在实验与规划调整中，不会在后台自动跑完。

```mermaid
flowchart TB
    CURRENT["现有导演读材入口"]
    METHODS["已收入的支线方法<br/>准入、任务书与创作基准"]
    CURRENT -->|已接：读取方法原文| METHODS

    subgraph PLANNED["待稳定接入的支线运行链：虚线均为规划"]
        NEED["玩家形成新方向<br/>且现有内容存在缺口"]
        BRIEF["导演任务书"]
        GENERATE["生成工作者产出候选"]
        REVIEW["导演验收"]
        READY["候选保存、采用后待用"]
        PLAYER["玩家确认进入"]
        INSTALL["安装运行<br/>写入正式事件"]

        NEED -.-> BRIEF
        BRIEF -.-> GENERATE
        GENERATE -.-> REVIEW
        REVIEW -.-> READY
        READY -.-> PLAYER
        PLAYER -.-> INSTALL
    end

    METHODS -.->|为规划提供方法依据| BRIEF
```

---

<a id="privacy-and-license"></a>
<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/readme/sec-notice-night.svg">
  <img alt="VII · 来源、许可与隐私 · PRIVACY & LICENSE" src="docs/readme/sec-notice-day.svg" width="100%">
</picture>

- **模组作者入口**：[通用工作流 v2](docs/module-authoring/v2/workflow.md)、[材料格式](docs/module-authoring/v2/materials.md)与[验收要求](docs/module-authoring/v2/acceptance.md)。
- **运行资料与许可**：`runtime-methods/` 保存运行方法、协议与[来源索引](runtime-methods/sources.md)，`service/prompts/` 保存现有提示词资源，`party/` 为中性演示资料。各外部数据、方法和内容按其自身来源与许可保留，详见 [第三方内容说明](THIRD_PARTY.md)。
- **设计参考与验证记录**：[设计参考索引](design-references/README.md)记录机制与接口参考及未接入规划；历次自动化回归、脱敏检查与待完成真人验收记录见 [VALIDATION.md](VALIDATION.md)。
- **本地隐私声明**：《路标台》无云端账号体系与后台遥测上传。你的游戏存档、导入模组、角色卡、世界书、个人字卡及 API 凭据默认全部保存在本地 `.local` 目录，仅在你主动调用所配置的模型接口、Google Cloud Translation API 或开启远程隧道时与对应服务端通信。
