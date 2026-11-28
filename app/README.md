# 路标台 · 桌面应用说明

本目录为桌面版界面与 Electron 外壳，运行时由桌面窗口自动拉起本机 Python 宿主（`service/main.py`），负责展示手札正文、时间线、队伍与角色库、检定与战斗面板以及本机设置。

## 安装与启动

需要本机已安装 Node.js 与 Python 3.11+（推荐 Python 3.13），并在仓库根目录或 `app/` 完成依赖安装：

```powershell
python -m pip install -r ..\requirements.txt
npm ci
```

在 `app/` 目录启动开发窗口：

```powershell
npm run dev
```

也可直接从发行目录根部运行 `start.cmd` 或 `scripts/start.ps1`。应用启动后会自动拉起 Python 宿主并在版本核对完成后显示“引擎就绪”；关闭窗口会请求宿主停止当前调用、保存快照并退出。

## 数据目录与日志

- 公开桌面发行版默认将用户存档、角色库与设置保存在桌面根目录下的 `.local/`（可通过环境变量 `DND_DATA_DIR` 或 `DND_APP_DATA_DIR` 指定其他目录）。
- 在窗口按 **Ctrl + Shift + I** 或顶部菜单“查看 → 开发者工具”可打开调试面板。
- 通过“关于 / 日志 → 打开日志”查看运行日志（位于数据目录下 `logs/app/` 与 `logs/engine/`），或通过“导出诊断”打包日志与当前局末尾事件；API 密钥由系统加密机制独立保存，不写入诊断包。
- 若 Python 不在系统 `PATH` 中，可在启动前设置 `$env:DND_PYTHON='C:\Python313\python.exe'`。

## 模型连接、手机访问与附加能力

- **叙述与辅助模型**：支持本机 Claude Code / Codex / Kimi CLI，或配置 Anthropic Messages、OpenAI 兼容 / Responses、Azure OpenAI、Google Gemini 与 Vertex AI 接口；右栏符号解读连接独立保存，不会覆盖叙述、记忆或朗读的模型设置。
- **符号抽取与牌意资料**：公开桌面版默认使用内置公共基础符号与牌库（`service/spirit_resources/method/`，基于公开仓 [Symbol Anchor Check](https://github.com/Kico-Tachagemofet/symbol-anchor-check)）。可选的 [Kico 大阿卡纳牌意包](https://github.com/Kico-Tachagemofet/kico-tarot-meanings)（`meanings/`）**默认未预装**，且默认 `meanings_enabled=False`；如需启用，可在右栏「解读设置 → 占卜对象、字卡与解读设置 → 解读模型与资料」中从公开仓 `Kico-Tachagemofet/kico-tarot-meanings` 或本地目录按需安装（代码 MIT，牌意内容 CC BY-NC-SA 4.0，详见根目录 `THIRD_PARTY.md`）。
- **手机与远程访问**（「设置 → 手机访问」）：默认关闭；开启后支持同 Wi-Fi 局域网扫码连入；若本机已安装 `cloudflared`，可一键「开启远程 HTTPS 隧道」并启用离家防休眠，访问二维码纯本地离线生成，仅允许在电脑端管理口令与连接设置。
- **小剧场中英对照翻译**（「设置 → 翻译与对照」）：可选填入 Google Cloud Translation API v2 密钥，密钥通过系统 `safeStorage` 加密存储，支持月度字符熔断保护与专有名词保护表，翻译不经过大模型。

## 本地自检与固定回复冒烟

在 `app/` 目录可运行前端单测、加密存储检查与固定回复冒烟窗口：

```powershell
npm test
node testing/check-storage.cjs
npm run smoke:ui
```
