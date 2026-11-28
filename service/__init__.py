"""service — 独立文游软件的宿主进程（Python 后台进程，契约 5）。

职责分工（谁负责什么、数据从哪来到哪去）：
- `main.py`     读启动包（stdin 第一行或命令行参数）→ 绑定 127.0.0.1 → 打 READY 行到 stdout。
- `app.py`      HTTP 接口面：令牌校验、统一错误形状、各端点只做参数整理后调 `host.Host`。
- `host.py`     宿主核心：一把进程锁、当前局上下文、写操作管线（引擎状态原子写 → 事件追加 → 推流）、
                重开对账、快照、请求幂等。棒 2 的叙述调用挂点在这里（`Host.narrator_hook`）。
- `engine_ops.py` 引擎操作：直接调 `dnd_hub` / `dnd5e`，每个操作返回结果 + 引擎事件草稿。
- `events.py`   事件日志：信封、ULID、追加式 JSONL + fsync、重开时扫描与末行截断。
- `gamestore.py` 每局的数据目录、`game.json`、局锁、快照文件。
- `describe.py` 把一条事件翻成一句人话（演示与 README 用）。
- `narrator.py` 叙述服务（棒 2，契约 3）：组输入包、渲染提示词、调模型、校验输出、按顺序入账、停住等输入；取消与重新生成。
- `model_layer.py` 模型调用层：`ModelRequest` / `ModelResult` / `CancelToken`；假模型（固定回复）与 Claude Code 命令行两个适配器。
- `prompts/`     底层提示词 `base.md` + 三块场合块；`fixtures/narrator/` 假模型的固定回复。

引擎文件（`dnd_hub.py` / `dnd5e.py` / `spatial_*.py`）由本包 import；`dnd_bridge.py` 继续服务酒馆，本包不 import 它。
"""
