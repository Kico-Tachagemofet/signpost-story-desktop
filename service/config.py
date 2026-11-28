"""service 的配置常量。契约 5 里标"起步值、可调"的数字与各契约版本号都收在这里，代码里只引用名字。"""

# ── 版本握手（契约 5 §4）──
ENGINE_VERSION = "0.1.0+dev"          # 发布态由构建脚本生成（契约 5 §7.3）；开发态固定此串
API_CONTRACT = "engine-api/1"         # 契约 1
EVENT_CONTRACT = "events/1"           # 契约 2 §2 信封版本 v=1
NARRATOR_CONTRACT = "narrator/1"      # 契约 3 §7.1
NARRATOR_CONTRACT_V2 = "narrator/2"   # T-059：显式版本联合；旧 narrator/1 事件与录制不改写
DIRECTOR_CONTRACT_V2 = "director/2"   # T-059：导演 v2 交付 / 请求；director/1 保持原义
EVENT_ENVELOPE_V = 1

# ── 局锁（契约 5 §5.4）──
LOCK_HEARTBEAT_S = 30                 # 持锁进程每隔这么久更新一次 lock 文件修改时间
LOCK_STALE_S = 90                     # 修改时间超过这么久、或 pid 已不在 → 视为残留锁，接管

# ── 快照（契约 5 §5.3）──
SNAPSHOT_KEEP_BEAT = 20               # 拍边界快照只留最近 N 个；scene / shutdown / manual / pre_restore 全留
SNAPSHOT_TRIGGER_TYPES = ("await.input", "scene.left")   # 写操作产生这些事件时自动落快照
SNAPSHOT_LABEL_BY_TYPE = {"await.input": "beat", "scene.left": "scene"}

# ── 事件流（契约 5 §3.2）──
STREAM_IDLE_FRAME_S = 15.0            # 流上没有新事件时，每隔这么久发一帧 engine.status 作保活
STREAM_POLL_S = 0.5                   # 流内部轮询粒度（检查退出标志用）

# ── 关闭顺序（契约 5 §1.6）──
SHUTDOWN_WRITE_WAIT_S = 5.0           # 等进行中的写操作提交的上限

# ── 请求幂等缓存 ──
REQUEST_CACHE_MAX = 512               # 每局内存里保留的 request_id → 响应 条数；超出后从日志按 request_id 查

# ── 日志（契约 5 §9）──
LOG_RETENTION_DAYS = 14

# ── 符号脚本（契约 5 §1.2-9）：/health.scripts 逐项报告，缺任一项 ready:false ──
REQUIRED_SCRIPTS = {"jiaobei": "jiaobei.py", "lenormand": "lenormand.py", "astro": "tarot_astro_draw.py"}

# ── 图片类资源路由接受 ?t=<token>（契约 5 §1.3）；本棒没有这些路由，前缀表先留着 ──
ASSET_PATH_PREFIXES = ("/dnd/map/asset/", "/dnd/spatial/asset/")

# ── 单条事件外置 blob 的阈值（契约 2 §5.1）；本棒只定常量，外置逻辑随棒 2 的录制一起做 ──
BLOB_THRESHOLD_BYTES = 256 * 1024

# ── 导出 / 导入（契约 5 §5.6）：本棒只留接口名 ──
EXPORT_MANIFEST_VERSION = 1

# ══ 棒 2 · 叙述服务（契约 3；决策 §5.3、§8 暂定数字）══
RECENT_BEATS_N = 6                                      # 输入包带最近几拍的正文与事件摘要（契约 3 §2.1，默认 6）
BEAT_SENTENCES = {"short": [2, 4],                      # 短拍句数带（决策 §2）
                  "long": {"max_paragraphs": 2, "max_sentences": 12}}   # 长拍暂定 ≤2 段、≤12 句（决策 §8）
OCCASION_BLOCK_MAX_LINES = 6                            # 场合块行数上限（决策 §7、§8 暂定）
CHECK_PROPOSAL_CAP_PER_SCENE = 99                       # 随 scene.entered 重置
CHECK_PROPOSAL_DC_AUTO_SUCCESS = 8                      # 难度 ≤ 此值的提议作废、按成功算（决策 §5.1）
WILD_SUGGESTION_CAP = 1                                 # 每拍 wild 建议两侧合计上限（契约 3 §4.3-3）
SUGGESTIONS_PER_SIDE_MAX = 3                            # 每侧行动建议条数上限（契约 3 §3）
LEON_JIAOBEI_CONTEXTS = (
    "acrobatics", "animal_handling", "arcana", "athletics", "deception", "history", "insight",
    "intimidation", "investigation", "medicine", "nature", "perception", "performance",
    "persuasion", "religion", "sleight_of_hand", "stealth", "survival",
)  # 历史输入包字段的技能提示；裁定接受任意语境
BIG_DECISION_LIST_VERSION = "draft-2026-10-19"          # 契约 3 §5.2，清单待 Ada 删改
BIG_DECISION_LIST = ("bd.oath", "bd.key_request", "bd.intimacy", "bd.sovereignty",
                     "bd.turning_stance", "bd.third_party", "bd.canon_ontology")

# ── 模型调用层（契约 3 §7）──
MODEL_TIMEOUT_MS = 240_000                              # 单次调用超时（命令行适配器含冷启动）
MODEL_MAX_OUTPUT_TOKENS = None                          # 兼容常量名；缺省不发送应用输出上限，由供应商协议决定
MODEL_TRANSPORT_RETRIES = 2                             # 传输 / 限流 / 服务端 / 超时 → 指数退避重试上限（契约 3 §7.3）
MODEL_REPAIR_RETRIES = 1                                # 输出结构不合 → 修复重试上限（契约 3 §6，可配为 0）
MODEL_RETRY_BACKOFF_S = 0.5                             # 退避起步秒数，每次翻倍
CALL_STATUS_INTERVAL_S = 1.0                            # 调用进行中每隔这么久推一帧 call.status
CLAUDE_CLI_MODEL = None                                 # None = 用命令行当前默认模型；填模型名则 --model 传入
CLAUDE_CLI_EXTRA_ARGS = ()                              # 额外命令行参数（排障用）

# ══ 棒 5a · 宿主侧联调（决策 §3.1 人物卡、§10 从稳到变；契约 5 §3.2 预检）══
import os as _os                                        # noqa: E402
REPO_DIR = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
PARTY_DIR = _os.path.join(REPO_DIR, "party")            # 队伍人物卡目录 party/<name>.md；启动包 config.party_dir 可覆盖
RETRIEVED_MAX = 5                                       # 检索槽位：最近 N 拍之外的正文 / 台词按新到旧至多这么多条（§10 第一阶段）
RETRIEVED_TEXT_MAX = 200                                # 每条检索文本的字数上限
PROMPT_RENDER_ORDER = "stable-first/1"                  # 输入包键的渲染次序版本（§10 从稳到变）；记进 prompt_blocks.render_order
BASE_PROMPT_MAX_LINES = 70                              # 底层提示词 base.md 总行数上限
STYLE_SECTION_MAX_LINES = 14                            # base.md "## 文风" 段的非空行上限
DEFAULT_RENDERER_ORIGIN = "app://grimoire"              # 启动包没给 renderer_origin 时的渲染层来源（开发态命令行同此缺省）
CORS_MAX_AGE_S = 3600                                   # 预检结果在浏览器里的缓存时长（小时级）
ADAPTER_KINDS_IMPLEMENTED = ("claude_cli", "codex_cli", "kimi_cli", "fake", "anthropic", "openai-compatible",
                             "google_vertex", "google_gemini", "openai_responses", "azure_openai")   # providers[].kind 里已有适配器的；其余 kind 走 UnavailableAdapter

# ══ 棒 BR · HTTP 密钥适配器（契约 3 §7.2、契约 5 §6；决策 §10 缓存）══
ANTHROPIC_DEFAULT_BASE_URL = "https://api.anthropic.com"    # providers[].base_url 为空时用；填到域名为止，路径 /v1/messages 由适配器接
ANTHROPIC_API_VERSION = "2023-06-01"                        # 请求头 anthropic-version；Messages API 与 SSE 事件名按这一版
ANTHROPIC_CACHE_TTL = None                                  # 稳定前缀那一块的缓存存活期：None = 供应商缺省（5 分钟）；"1h" = 一小时（决策 §10；写入价约两倍）
OPENAI_STREAM_USAGE = True                                  # openai-compatible 请求带 stream_options.include_usage（原版 OpenAI 才在流末给 usage；个别兼容服务不认这个字段时关掉）
HTTP_CONNECT_TIMEOUT_S = 15.0                               # 建连 / 写请求 / 连接池的超时；读超时取 ModelRequest.timeout_ms
HTTP_TRUST_ENV_PROXY = True                                 # 外网供应商沿用环境代理（HTTPS_PROXY / ALL_PROXY / NO_PROXY）；base_url 指向本机时一律直连
HTTP_STREAM_POLL_S = 0.1                                    # 流式读取循环检查取消 / 截止 / 进度的粒度
MODEL_PROBE_TIMEOUT_MS = 120_000                            # POST /model/probe(s) 单次最小请求的超时（覆盖慢思考模型如 gemini-4-carbon）

# ══ 棒 BH · 遭遇怎么开（决策 §5.4；契约 3 §4.3 第 5 步）══
# 宿主规则缺省值。`POST /host/config`（或启动包 `config`）的 `rules` 里给了同名键就用给的值，没给就用这里的。
RULES_DEFAULTS = {
    "auto_begin_forced_encounter": False,   # 副路：scene.entered 之后对当前地点 mode=强制、未开过的组直接 combat/begin（缺省关）
    "v3_author_samples": True,             # 缺省启用已核定的作者样本与场景来源（可经 rules 显式关）
    "voice_performance": False,            # 可选英文朗读副本；不改变阅读稿或机械结算
    "narrative_style": "unified_scene",    # 旧值兼容读取；新请求统一注册库装配
}

# ══ 棒 BS · 记忆 M1（《记忆系统设计v1.md》§3 ①②⑥；契约 2 §3.20、契约 3 §2.1 `standing`）══
MEMORY_CONTRACT = "memory/1"                            # 提取调用的输入 / 输出结构版本（进 model.call_recorded.input_packet）
MEMORY_EXTRACT_MIN_CHARS = 3000                         # 触发 (a)：上次页之后的有效正文（prose + 台词）累计到这么多字就后台提一页
MEMORY_TRIGGER_EVENT_TYPES = ("constraint.activated", "time.skipped", "scene.left")   # 触发 (b)：这些事件入账即提（不足额也提）
MEMORY_TRIGGER_COMBAT_KINDS = ("encounter_started", "combat_ended")                   # 触发 (b)：engine.combat 里这两种 kind
MEMORY_AUTO_DEFAULT = True                              # rules.memory_auto 缺省：自动触发 (a)(b) 开着；手动端点不受它管
MEMORY_FAIL_COOLDOWN_S = 300                            # 一次提取失败后，自动触发停这么久（手动端点照常），免得对同一段反复调模型
MEMORY_FACT_KINDS = ("promise", "secret", "conflict", "relation", "open_question", "event")
MEMORY_FACT_STATUSES = ("open", "resolved")
MEMORY_PROMPT_MAX_LINES = 40                            # prompts/memory_extract.md 总行数上限
STANDING_KINDS = ("promise", "secret", "conflict", "open_question", "relation")       # 在场要点只取这几类、status=open 的 facts
STANDING_MAX = 8                                        # 在场要点条数上限（按最近更新排）
STANDING_TEXT_MAX = 120                                 # 每条要点正文字数上限
RULES_DEFAULTS["memory_auto"] = MEMORY_AUTO_DEFAULT       # 宿主规则：`POST /host/config` 的 rules.memory_auto 可关自动提取

# ══ 棒 BT · 记忆 M2 · 混合检索（《记忆系统设计v1.md》§3 ③；契约 3 §2.1 `retrieved`、契约 2 §5 记忆索引侧文件）══
# embedding 供应商：roles.embedding {provider, model, dimensions}，provider 指 providers[] 里 kind=openai-compatible（或测试用 fake）的一条。
EMBED_BATCH = 32                                        # 一次 /embeddings 请求最多带这么多条文本；多的分批，每批各录一条 model.call_recorded(purpose="embedding")
EMBED_DIMENSIONS_DEFAULT = 256                          # roles.embedding.dimensions 没写时的值（Ada 在酒馆用的同一维度）；显式 null / 0 → 请求里不带
EMBED_TIMEOUT_MS = 10_000                               # 单次 embedding 请求超时；组包时的查询调用在宿主锁里同步跑，这是一拍因此多等的上限
EMBED_COOLDOWN_S = 120                                  # 一次 embedding 调用失败后这么久内不再调：检索退回精确匹配，后台补索引跳过（手动重建不受它管）
EMBED_TOP_K = 12                                        # 语义候选：余弦前 K 条
EMBED_MIN_COSINE = 0.1                                  # 语义候选的余弦绝对下限
EMBED_RELATIVE_Z = 1.0                                  # 相关性：可比条目 ≥ EMBED_RELATIVE_MIN_N 条时，语义候选还要高于"均值 + Z × 标准差"（换模型不用重调绝对阈值）
EMBED_RELATIVE_MIN_N = 8
EMBED_EXACT_BOOST = 0.15                                # 打分：精确匹配加成（打分 = 余弦 + 精确匹配加成 + 新近加成）
EMBED_RECENCY_BOOST = 0.05                              # 打分：新近加成上限，按 来源 seq / 当前末条 seq 线性给 0..这么多
EMBED_QUERY_RECENT_BEATS = 2                            # 查询文本：最近几拍正文的尾部
EMBED_QUERY_TAIL_CHARS = 300                            # 查询文本：每拍正文尾部取这么多字
EMBED_QUERY_STANDING_MAX = 5                            # 查询文本：在场要点里 open 条目取前几条
EMBED_QUERY_INPUT_VECTOR = True                         # 本拍输入另算一条向量（与整段查询文本同一次请求），语义分取两者较高的
EMBED_QUERY_CACHE_MAX = 64                              # 查询向量缓存条数：同一查询文本（sha256）命中就不再调
MEMORY_INDEX_TEXT_TEMPLATE = "mi-text/1"                # 条目文本模板版本（进 index_version；改了条目怎么拼成文本就改这里，索引整体换新文件）
RETRIEVED_CHAR_BUDGET = 1200                            # retrieved 总字数预算：按分数取前 RETRIEVED_MAX 条之后再按它截
RETRIEVED_MIN_CLIP_CHARS = 40                           # 预算剩下不到这么多字就不放下一条；够就把那条截短放进去

# ══ T-058 · 记忆 M2a · 边界 pass + 来源回查（《记忆系统设计v1.md》§4；契约 2 §3.20、§5）══
MEMORY_PASS_BACKFILL_MAX = 256                          # 一次 pass 最多补这么多条索引；旧账多时报告留 pending，下一次 pass 继续，或 POST /memory/reindex 整份重建
MEMORY_OPEN_SOURCE_TEXT_MAX = 400                       # open source 每条原文的字数上限（超出截断并标 truncated）
MEMORY_PASS_WAIT_S = 300.0                              # 手动 pass / reindex 在锁外等最终报告的上限（提取 240s + 补索引若干批 embedding）

# ══ T-059 · 导演 v2 · 可选探针 ══
# 探针默认关闭；开启后按项目定稿推荐 DeepSeek Flash 显式 Max。推荐值只是界面建议，
# 调用永远使用用户显式保存的 director_probe 用途，不静默借用叙述或导演连接。
DIRECTOR_PROBE_RECOMMENDED_MODEL = "deepseek-flash"
DIRECTOR_PROBE_THINKING = {"type": "enabled"}
DIRECTOR_PROBE_REASONING_EFFORT = "max"
DIRECTOR_PROBE_TIMEOUT_MS = 600_000
DIRECTOR_CURRENT_CONTRACT = "director/2"
DIRECTOR_READ_TEXT_MAX = 12000                         # 单条补读原文交给导演的上限（超出标 truncated）
DIRECTOR_READ_TOTAL_MAX = 60000                        # 一次补读总数上限
DIRECTOR_EVENT_DELTA_MAX = 32                          # 导演材料里未处理事件上限（相关取材，不冒充全史）
DIRECTOR_PROBE_SOURCE_MAX = 20000                      # 探针来源表单条原文上限
DIRECTOR_PROBE_SOURCES_MAX = 24                        # 探针来源表条数上限
DIRECTOR_FOLLOWUP_MAX = 16
