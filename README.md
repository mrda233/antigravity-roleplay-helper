[简体中文](#简体中文) | [English](#english)

# 简体中文

## Antigravity Roleplay Helper（反重力角色扮演全能插件）

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/Python-3.x-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(Stdlib%20Only)-brightgreen.svg)](#安装指南)

**`antigravity-roleplay-helper`** 是一个专为 **Google Antigravity** 打造的一体化角色扮演（Roleplay）原生插件，将「**低 Token 换卷续写启动包（Remake）**」、「**Chara Card V2/V3 角色卡库与酒馆互通**」、「**独立聊天世界书（Chat Lorebooks）**」以及「**0 Token 自动识别侧边栏角色立绘看板（RP 立绘）**」合并为单一插件包——跑 RP 时开一个开关全就绪，纯开发时一个开关全静默。

> 与姊妹项目 [antigravity-chat-exporter-novel](https://github.com/mrda233/antigravity-chat-exporter-novel) 的定位区分：
> - **`antigravity-chat-exporter-novel`**（独立项目）：专注 **长对话归档与电子书/墨水屏阅读**（MD / 小说 TXT / EPUB），通用所有对话；
> - **`antigravity-roleplay-helper`**（本项目）：专注 **角色扮演体验闭环**（角色卡 & 聊天世界书管理 + 第 1 卷 XML 开局打包 + 低消耗换卷续写 + 侧边栏角色立绘，纯 Python 标准库零第三方依赖）。

---

### 效果预览

| 侧边栏立绘看板（自动模式） | 侧边栏立绘看板（手动切换立绘） |
| :---: | :---: |
| ![侧边栏立绘看板-自动模式](assets/screenshots/01-portrait-auto.png) | ![侧边栏立绘看板-手动模式](assets/screenshots/02-portrait-manual.png) |

| 全局「RP 角色库」主页 | 角色卡 & 聊天世界书管理 |
| :---: | :---: |
| ![全局RP角色库主页](assets/screenshots/03-card-library.png) | ![角色卡与聊天世界书管理](assets/screenshots/04-card-detail.png) |

<p align="center">
  <strong>选卡开局 · 多选聊天世界书 · 24k Token 预算条 · 一键复制第 1 卷 XML</strong><br>
  <img src="assets/screenshots/05-greeting-picker.png" alt="选卡开局与开场白轮盘" width="90%">
</p>

---

### 核心功能

#### 模块一：长对话换卷重开（`roleplay-remake` Skill）
当角色扮演聊到 35–100 轮、上下文飙升到 100k–170k tokens 导致额度消耗过大时，将超长对话无损压缩为 **5k–10k tokens 的 6 层 XML 续写启动包（`.txt`）**：
- **双模式输入**：
  - **模式一（Native）**：直读本地 Antigravity 日志（`transcript_full.jsonl` / `.db`），仅在首轮自动嗅探 `@` 引用的世界书、角色卡、玩家人设与旧启动包 XML（自动忽略独立 `对话示例` 文件）；
  - **模式二（External）**：支持导入 `.txt` / `.md`（含 **SillyTavern 酒馆导出 `.txt`**、小说导出 `.txt` 与 Markdown 对话，支持带空格角色名且忽略空格差异）。
- **两段式省 Token + 动态文风锁死**：本地脚本先将原文压成 ≤2.4 万字简报（`brief.md`）喂给模型总结，再无损焊合静态设定与末尾清洁原文；剥离台词后自动探测人称、排版风格、字数与段落密度；插图轮放宽 AI 头部截取并抽取中段高频梗。
- **无限滚动续写（默认开启，`--no-rolling` 可关）**：第 3 卷起早期卷自动压成 ≤300–500 字核心里程碑（去流水账），梗词典采用 Upsert 增量去重合并；已绑定的**聊天世界书**也会在换卷时自动跨卷继承（对话绑定优先，首轮 XML 内嵌兜底）。

#### 模块二：角色卡库、酒馆双向互通 & 独立聊天世界书（MCP App）
内置全局侧边栏入口与角色卡管理中心，从「选卡开局」到「酒馆迁移」一站完成：
- **Chara Card V2/V3 角色卡库 & 第 1 卷 XML 一键开局**：
  - 统一管理角色设定、角色专属世界书、对话示例（`mes_example`）与多条开场白；选卡页支持直接切换/微调开场白、勾选是否注入对话示例，并实时显示 **24k 三段静态 Token 预算条**（角色设定 / 角色世界书 / 聊天世界书）；
  - 一键拼装 6 层 XML 开局启动包并复制到剪贴板，同时自动建立单对话与角色卡/专属立绘/聊天世界书的绑定关系。
- **SillyTavern（酒馆）JSON & PNG 角色卡双向互通**：
  - 纯 Python 标准库原生实现 PNG `tEXt / iTXt / zTXt` 块编解码与 `chara_card_v3` JSON 规范，零第三方依赖；
  - **导入**：同时支持 `.json` 与 `.png` 角色卡（按 `ccv3` 优先、`chara` 兜底解析，自动收留干净卡面图作为立绘，并精准分离角色卡内嵌 `character_book`）；
  - **导出**：在卡片视图、开场白页与详情页均提供统一下拉导出菜单，支持二选一导出为 **酒馆 V3 JSON** 或 **带内嵌元数据的 PNG 角色卡**（双写 `chara` + `ccv3`，自动剔除本机路径与隐私字段，无 PNG 立绘时前端自动转码兜底，落盘 `Downloads` 并自动定位文件夹）。
- **独立聊天世界书（Chat Lorebooks）**：
  - 与角色卡本体完全解耦的共享世界观 / 情景 / AU 规则库，管理页提供专属 **「聊天世界书」** Tab，支持新建、编辑、标签分类与 **独立导入酒馆 World Info JSON**（兼容 `entries` 字典、`disable: true` 与 `order/displayIndex/uid` 排序合并）；
  - 选卡开局时支持**多选叠加**任意聊天世界书并实时联动 24k 预算条；XML 输出采用嵌套 `<worldbook>` 结构（`<character_lorebook>` 在上、`<chat_lorebook id="..." title="..." priority="override">` 在下，空态自动省略），不污染角色卡本体。

#### 模块三：0 Token 侧边栏立绘看板（MCP App + Lifecycle Hook）
完全不改动主聊天区 DOM 与流式输出，仅在右侧辅助边栏（`aux_pane`）提供一个清爽的 Galgame 风格立绘面板：
- **0 Token 本地自动识别**：内置轻量 `PreInvocation` Hook + 按标签页独立的对话 ID 解析（同时兼容 `transcript_full.jsonl` 与早期 `.db` 历史对话），根据首轮开场指令 / XML 启动包特征与对话绑定表自动识别 RP 对话并匹配角色库；普通开发对话与启动包生成对话自动隐藏，绝不误触。
- **单对话独立记忆与无损清空**：每个对话的立绘选择、全身/特写模式、自动/手动模式、隐藏/清空状态均按 `conversation_id` 独立存储——**同一个角色的不同对话/不同分卷可以各自固定不同立绘**，单对话清空仅写入局部 `cleared` 标记，不破坏对话↔角色绑定，切换标签页互不串台。
- **代码与隐私数据完全隔离**：个人角色卡（`characters/`、`characters.json`）、聊天世界书（`chat_lorebooks/`）、立绘图片（`portraits/`）与单对话绑定/缓存全部存放在 Antigravity 持久化目录 **`PLUGIN_DATA`** 下，不进入插件代码仓库，更新代码不丢图、提交代码不泄密。
- **多种加角色 / 放图与管理方式**：
  - 侧边栏顶部 **`+ 角色`** 创建角色，或直接**导入酒馆 `.json` / `.png` 角色卡**，支持一键 **`↻ 刷新`** 与安全删除（通过 `ignored_folders.json` 防止保留的立绘目录自动复活为伪角色）；
  - **`+ 导入`** 按钮或直接**拖拽图片**（PNG / WebP / JPG / JFIF / GIF / AVIF）到侧边栏即可添加立绘；
  - **`目录`** 按钮一键打开本机立绘文件夹批量放图；
  - **`rp-portrait-manager` Skill**：任意对话中用自然语言即可增删改角色或挂载外置立绘目录。

---

### 安装指南

**全程使用 Python 3 标准库，无需 `pip install` 任何第三方依赖。**

1. 克隆到 Antigravity 全局插件目录：
   - **Windows (PowerShell)**：
     ```powershell
     git clone https://github.com/mrda233/antigravity-roleplay-helper.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-roleplay-helper"
     ```
   - **macOS / Linux**：
     ```bash
     git clone https://github.com/mrda233/antigravity-roleplay-helper.git ~/.gemini/config/plugins/antigravity-roleplay-helper
     ```
2. 插件会自动被 Antigravity 发现。在右侧边栏点 **`+`** → 选择 **「RP 立绘」** 即可打开立绘看板；新开空白对话即可自然语言触发换卷打包与角色库管理。

---

### 快速使用

#### 1. 换卷重开（建议新开空白对话触发以省额度）
- *"帮我把《对话标题》打包成下一卷启动包，输出到桌面"*
- *"给《对话标题》做第三卷启动包，世界书换用 `@世界书.txt`，角色设定用 `@角色卡.txt`"*
- *"帮我把 `@酒馆导出记录.txt` 做成反重力续写启动包，配上 `@世界书.txt` 和 `@角色卡.txt`"*

#### 2. 角色卡库、聊天世界书与侧边栏立绘
- 点击右侧边栏 **`+`** → **「RP 立绘」**（或从全局侧边栏入口）打开面板：
  - 点 **`+ 角色`** 手动建卡，或直接**导入酒馆 `.json` / `.png` 角色卡**，拖入立绘即可使用；
  - 切到 **「聊天世界书」** Tab 可新建或**导入酒馆独立 World Info `.json`**；
  - 点击任意角色卡片进入选卡页，挑选开场白与要叠加的聊天世界书，查看 24k 预算条后一键复制第 1 卷 XML 启动包开局，或随时通过导出菜单导出为酒馆 V3 JSON / PNG 角色卡；
- 也可以直接用自然语言管理角色库：
  - *"把新角色加进立绘角色库，别名 XXX，副标题 XXX"*
  - *"给某个角色挂载本地立绘目录 `D:\Portraits\...`"*
  - *"看看立绘角色库里现在有哪些角色"*

---

### 目录结构

```text
antigravity-roleplay-helper/
├── plugin.json                     # Antigravity 插件清单
├── mcp_config.json                 # 跨机便携 MCP Server 配置（零硬编码路径）
├── hooks.json                      # 0-Token 本地 RP 自动识别 Hook
├── characters.example.json         # 通用角色配置示例模板
├── assets/
│   ├── logo.svg                    # 插件图标
│   └── screenshots/                # README 效果预览截图
├── sidecars/
│   └── rp_portrait/                # 全局侧边栏入口配置
├── templates/
│   └── startup_pack.xml.tmpl       # 6 层 XML 续写启动包模板
├── ui/
│   └── portrait_app.html           # 单文件自包含 MCP App 前端（立绘看板 + 角色卡库 + 聊天世界书）
├── scripts/
│   ├── run_python.cmd              # Windows 通用 Python 3 启动器（跳过 WindowsApps 空壳）
│   ├── run_remake.ps1              # Remake Windows 免探测启动器
│   ├── remake_chat.py              # Remake CLI（--list / --search / --prepare / --assemble）
│   ├── adapters.py                 # Native + External 双模式读取层
│   ├── analyzer.py                 # 动态文风探测 + 压缩简报 + 末尾锚点筛选
│   ├── character_store.py          # Chara Card V2/V3 存储 + 酒馆 JSON/PNG 编解码 + 孤儿目录忽略
│   ├── lorebook_store.py           # 独立聊天世界书存储 + 酒馆 World Info JSON 导入合并
│   ├── binding_store.py            # 单对话↔角色 / 专属立绘 / 聊天世界书绑定表
│   ├── xml_builder.py              # 第 1 卷 6 层 XML & 嵌套 <worldbook> 拼装与解析
│   ├── detector.py                 # 0-Token RP 识别 + 单对话偏好管理
│   ├── hook_pre_invocation.py      # PreInvocation Hook 入口
│   ├── mcp_server.py               # 纯 Python 标准库 SEP-1865 MCP App 服务
│   └── manage_characters.py        # 角色库管理 CLI
└── skills/
    ├── remake/SKILL.md             # 换卷重开 Skill
    └── portrait-manager/SKILL.md   # 自然语言角色库管理 Skill
```

---

### 开发避坑指南（Antigravity MCP App 侧边栏）

#### 坑点：重启 Antigravity 后，右侧 `aux_pane` 侧边栏标签页丢失并退回系统默认

- **典型现象**：
  - 导入多张内容较丰富的酒馆 V2 角色卡后，新建/派生对话中打开的「RP 立绘」侧边栏在重启 Antigravity 后消失，直接退回系统默认边栏；
  - 早期角色库还很小时打开过的老对话重启仍能留住，但只要在老对话里把该标签**关闭再重新打开**，下次重启后也会一起丢失；
  - 同环境下对比体积更小的 MCP App 侧边栏插件（入口返回约 13 KB），同样开关插件、重开标签并重启，侧边栏始终能够正常拉起。
- **代码级根因**：
  - Antigravity 宿主会将 `aux_pane` 入口工具的 `CallToolResult` 持久化到标签状态中用于重启恢复，且存在**体积阈值（实测超过 ~64 KB 即会丢弃/失效）**。
  - 早期实现将全库角色卡的完整 `description / worldbook / mes_example / greetings` 直接塞进了入口工具 `open_rp_portrait` 的 `structuredContent`：仅存少量轻量角色时返回约 **5 KB**（正常）；导入两张约 36~38 KB 的大型 V2 角色卡后，返回体直接飙升至 **79,846 字节（~80 KB）**，导致所有新写入该入口结果的侧边栏标签在重启时被宿主丢弃。
- **正确做法（开发铁律）**：
  1. **入口工具返回必须恒定轻量（建议 `< 1 KB`）**：`scripts/mcp_server.py` 中的 `tool_open_rp_portrait` 只返回最小就绪信号与会话摘要（`{"ready": true, "active_session": ...}`，实测仅 **465 字节**，无论后续存多少张大卡都不会膨胀）。
  2. **完整数据改由前端按需拉取**：`ui/portrait_app.html` 在 `ontoolresult` 收到 `ready` 信号（或初始化完成）后，立刻通过 `visibility: ["app"]` 的 `get_state` 工具拉取完整角色库，不占用宿主侧边栏标签的持久化配额。
  3. **统一使用 `${PLUGIN_ROOT}` 绝对占位符**：`mcp_config.json` 中显式写明 `${PLUGIN_ROOT}\scripts\run_python.cmd` 与 `${PLUGIN_ROOT}\scripts\mcp_server.py`，避免重启恢复时因工作目录差异导致拉起失败。
- **复测验证步骤**：
  1. 修改后先重启一次 Antigravity，使新版 `mcp_server.py` 与 `mcp_config.json` 生效；
  2. 在此前重启会掉标签的对话中重新打开「RP 立绘」（用 465 B 轻量结果刷新该标签状态）；
  3. 再次重启 Antigravity，确认侧边栏标签页稳定保留。

---

### 致谢、项目关系与授权条款

1. **[william00115511/antigravity-chat-exporter-skill](https://github.com/william00115511/antigravity-chat-exporter-skill)**（上游原版，MIT License）：提供 Antigravity 本地 SQLite（`.db`）、Protobuf `steps` 与 `transcript_full.jsonl` 日志解析思路。
2. **[mrda233/antigravity-chat-exporter-novel](https://github.com/mrda233/antigravity-chat-exporter-novel)**（姊妹项目，MIT License）：专注通用长对话归档与电子书 / 墨水屏阅读（MD / 小说 TXT / EPUB）。
3. **`antigravity-roleplay-helper`**（本项目，基于 `antigravity-chat-remake` 合并升级，MIT License）：整合低消耗换卷续写与 0-Token 侧边栏立绘看板，提供完整的反重力长篇角色扮演辅助体验。

采用 **MIT License** 开源授权，详见 [LICENSE](LICENSE)。

---

<br>

# English

## Antigravity Roleplay Helper

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](https://opensource.org/licenses/MIT)
[![Python](https://img.shields.io/badge/Python-3.x-blue.svg)](https://www.python.org/)
[![Dependencies](https://img.shields.io/badge/Dependencies-Zero%20(Stdlib%20Only)-brightgreen.svg)](#installation)

**`antigravity-roleplay-helper`** is an all-in-one native **Google Antigravity** plugin for long-form roleplay, unifying **low-token XML continuation startup packs (`roleplay-remake`)**, a **Chara Card V2/V3 library with SillyTavern JSON/PNG I/O**, **independent Chat Lorebooks**, and a **zero-token auto-detecting side-pane character portrait viewer (`RP 立绘`)** in a single toggleable bundle — one switch for full RP immersion, one switch for silent coding.

> How it differs from sister project [antigravity-chat-exporter-novel](https://github.com/mrda233/antigravity-chat-exporter-novel):
> - **`antigravity-chat-exporter-novel`** (standalone): Focused on **long-chat archiving and e-book / E-ink reading** (Markdown / Novel TXT / EPUB) for any conversation;
> - **`antigravity-roleplay-helper`** (this project): Focused on the **end-to-end roleplay workflow** (Character Cards & Chat Lorebooks + 1-click Volume-1 XML startup packs + low-token volume remakes + side-pane character portraits, 100% Python standard library with zero third-party dependencies).

---

### Screenshots

| Side-Pane Portrait (Auto Mode) | Side-Pane Portrait (Manual Switch) |
| :---: | :---: |
| ![Side-Pane Portrait Auto](assets/screenshots/01-portrait-auto.png) | ![Side-Pane Portrait Manual](assets/screenshots/02-portrait-manual.png) |

| Global Character Card Library | Card & Chat Lorebook Manager |
| :---: | :---: |
| ![Global Character Card Library](assets/screenshots/03-card-library.png) | ![Card and Chat Lorebook Manager](assets/screenshots/04-card-detail.png) |

<p align="center">
  <strong>Greeting Picker · Multi-Select Chat Lorebooks · 24k Static Token Meter · 1-Click Volume-1 XML</strong><br>
  <img src="assets/screenshots/05-greeting-picker.png" alt="Greeting Picker and Chat Lorebooks" width="90%">
</p>

---

### Core Features

#### Module 1: Long-Chat Volume Remake (`roleplay-remake` Skill)
When an RP conversation reaches 35–100 turns and context balloons to 100k–170k+ tokens, losslessly compress it into a **5k–10k token 6-layer XML continuation startup pack (`.txt`)**:
- **Dual-Mode Input**:
  - **Native Mode**: Reads local Antigravity logs (`transcript_full.jsonl` / `.db`) directly, sniffing `@`-referenced worldbooks, character cards, user personas, and previous startup XML on Turn 1 only (automatically skipping standalone dialogue-example files);
  - **External Mode**: Imports `.txt` / `.md` logs (including **SillyTavern `.txt` exports**, novel `.txt` exports, and Markdown chats, handling character names with spaces cleanly).
- **Two-Stage Token Savings + Dynamic Style Lock**: A local script first distills the raw log into a compact brief (`brief.md`, ≤24k chars) for model summarization, then welds static settings and clean trailing dialogue turns losslessly. Automatically detects POV, formatting style, length, and paragraph density after stripping dialogue, while preserving illustration turns and recurring mid-chat motifs.
- **Infinite Rolling Continuation (enabled by default; disable via `--no-rolling`)**: Starting from Volume 3, older volumes fold into concise ≤300–500-word milestones, running gags/motifs merge via upsert deduplication, and bound **Chat Lorebooks** are automatically inherited across volumes (conversation binding first, Turn 1 embedded XML fallback).

#### Module 2: Character Card Library, SillyTavern I/O & Independent Chat Lorebooks (MCP App)
Provides a global sidebar entry and full character card management center covering everything from session launch to SillyTavern migration:
- **Chara Card V2/V3 Library & 1-Click Volume-1 XML Launch**:
  - Manage character profiles, embedded character lorebooks, `mes_example`, and multiple greetings in one place. On the picker page, switch or edit greetings, toggle `mes_example` injection, and monitor a live **24k 3-segment static token budget meter** (Character Persona / Character Lorebook / Chat Lorebooks);
  - Assemble a 6-layer Volume-1 XML startup pack to your clipboard in one click while automatically binding the conversation to its character card, portrait, and selected chat lorebooks.
- **Bidirectional SillyTavern JSON & PNG Card I/O**:
  - Pure Python stdlib PNG `tEXt / iTXt / zTXt` chunk codec and `chara_card_v3` JSON implementation — zero external dependencies;
  - **Import**: Supports both `.json` and `.png` character cards (`ccv3` preferred, `chara` fallback), automatically saving the clean cover artwork as a portrait and extracting embedded `character_book` entries cleanly;
  - **Export**: Unified dropdown export menu across the library grid, greeting picker, and detail views for **SillyTavern V3 JSON** or **embedded-metadata PNG cards** (dual-writing `chara` + `ccv3`, stripping local paths/private fields, with automatic frontend `<canvas>` PNG fallback when needed, saving to `Downloads` and revealing the file in your OS file manager).
- **Independent Chat Lorebooks**:
  - Reusable worldview, scenario, and AU rulebooks decoupled from character cards (`PLUGIN_DATA/chat_lorebooks/`). Includes a dedicated **Chat Lorebooks** tab for creating, editing, tagging, and **importing standalone SillyTavern World Info JSON** (supporting `entries` dicts, `disable: true`, and `order`/`displayIndex`/`uid` sorting and merging);
  - Multi-select any combination of chat lorebooks per session with real-time 24k budget updates; outputs clean nested `<worldbook>` XML (`<character_lorebook>` first, `<chat_lorebook id="..." title="..." priority="override">` below, omitted when empty) without mutating the character card.

#### Module 3: Zero-Token Side-Pane Portrait Viewer (MCP App + Lifecycle Hook)
Leaves the main chat DOM and streaming output completely untouched, rendering a clean visual-novel style portrait panel in the auxiliary side pane (`aux_pane`):
- **Zero-Token Local Auto-Detection**: Lightweight `PreInvocation` Hook + per-tab conversation ID resolution (compatible with both `transcript_full.jsonl` and legacy `.db` chats) detects RP sessions from Turn 1 prompts, XML packs, and conversation bindings; stays hidden automatically in normal coding chats and remake-generation chats.
- **Per-Conversation Memory & Lossless Clear**: Portrait selection, full-body/close-up framing, auto/manual mode, and hide/clear state are stored independently per `conversation_id` — **different chats or volumes of the same character can pin different portraits** without interfering. Clearing a pane writes only a local per-conversation `cleared` flag without breaking character bindings.
- **Strict Code / Personal Data Separation**: Personal character cards (`characters/`, `characters.json`), chat lorebooks (`chat_lorebooks/`), portrait images (`portraits/`), and per-conversation bindings/caches all live under Antigravity's isolated **`PLUGIN_DATA`** directory — never inside the git repository.
- **Flexible Character & Portrait Management**:
  - Create cards via **`+ 角色`**, import SillyTavern `.json` / `.png` cards, manually refresh (`↻`), and delete safely (`ignored_folders.json` prevents retained portrait folders from respawning as ghost characters);
  - Click **`+ 导入`** or **drag and drop images** (PNG / WebP / JPG / JFIF / GIF / AVIF) directly onto the side pane;
  - Click **`目录`** to open the local portraits folder for bulk additions;
  - **`rp-portrait-manager` Skill**: Add, edit, list, or mount external portrait folders via natural language in any conversation.

---

### Installation

**100% Python 3 standard library — no `pip install` required.**

1. Clone into Antigravity's global plugins directory:
   - **Windows (PowerShell)**:
     ```powershell
     git clone https://github.com/mrda233/antigravity-roleplay-helper.git "$env:USERPROFILE\.gemini\config\plugins\antigravity-roleplay-helper"
     ```
   - **macOS / Linux**:
     ```bash
     git clone https://github.com/mrda233/antigravity-roleplay-helper.git ~/.gemini/config/plugins/antigravity-roleplay-helper
     ```
2. Antigravity discovers the plugin automatically. Click **`+`** in the right side pane → choose **「RP 立绘」** (or open the global sidebar entry) to launch the panel, or start a blank chat to trigger volume remakes and character library management via natural language.

---

### Quick Start

#### 1. Volume Remake (recommended in a fresh blank chat to save tokens)
- *"Pack `<conversation title>` into the next volume startup pack and save it to Desktop"*
- *"Create Volume 3 for `<conversation title>`, replacing the worldbook with `@worldbook.txt` and character card with `@card.txt`"*
- *"Turn `@sillytavern_export.txt` into an Antigravity continuation startup pack with `@worldbook.txt` and `@card.txt`"*

#### 2. Character Cards, Chat Lorebooks & Side-Pane Portraits
- Open **「RP 立绘」** from the right side pane **`+`** button or the global sidebar:
  - Create a card manually with **`+ 角色`** or import a SillyTavern `.json` / `.png` card, then drag in portrait images;
  - Switch to the **Chat Lorebooks** tab to author new lorebooks or import standalone SillyTavern World Info `.json` files;
  - Click any character card to pick a greeting, stack optional chat lorebooks, check the 24k token meter, and copy a Volume-1 XML startup pack — or export the card back to SillyTavern V3 JSON / PNG anytime;
- Or manage your library in natural language:
  - *"Add a new character to my portrait library with alias XXX and subtitle XXX"*
  - *"Mount local portrait folder `D:\Portraits\...` for `<character>`"*
  - *"List all characters currently in my portrait library"*

---

### Directory Structure

```text
antigravity-roleplay-helper/
├── plugin.json                     # Antigravity plugin manifest
├── mcp_config.json                 # Portable MCP Server config (zero hardcoded paths)
├── hooks.json                      # Zero-token local RP auto-detection Hook
├── characters.example.json         # Sample character configuration template
├── assets/
│   ├── logo.svg                    # Plugin icon
│   └── screenshots/                # README preview screenshots
├── sidecars/
│   └── rp_portrait/                # Global sidebar entry config
├── templates/
│   └── startup_pack.xml.tmpl       # 6-layer XML continuation startup pack template
├── ui/
│   └── portrait_app.html           # Self-contained MCP App UI (portraits + card library + chat lorebooks)
├── scripts/
│   ├── run_python.cmd              # Windows Python 3 launcher (skips WindowsApps stub)
│   ├── run_remake.ps1              # Windows zero-probe launcher for Remake
│   ├── remake_chat.py              # Remake CLI (--list / --search / --prepare / --assemble)
│   ├── adapters.py                 # Native + External dual-mode log reader
│   ├── analyzer.py                 # Dynamic style detector + brief compressor + tail anchor selector
│   ├── character_store.py          # Chara Card V2/V3 store + stdlib JSON/PNG codec + ignored-folder guard
│   ├── lorebook_store.py           # Independent Chat Lorebooks store + SillyTavern World Info JSON importer
│   ├── binding_store.py            # Per-conversation character / portrait / chat lorebook bindings
│   ├── xml_builder.py              # Volume-1 6-layer XML & nested <worldbook> builder/parser
│   ├── detector.py                 # Zero-token RP detector + per-conversation display preferences
│   ├── hook_pre_invocation.py      # PreInvocation Hook entrypoint
│   ├── mcp_server.py               # Pure-stdlib SEP-1865 MCP App server
│   └── manage_characters.py        # Character library management CLI
└── skills/
    ├── remake/SKILL.md             # Volume remake Skill
    └── portrait-manager/SKILL.md   # Natural-language character library management Skill
```

---

### Developer Pitfalls (Antigravity MCP App Side Pane)

#### Pitfall: Side-pane (`aux_pane`) tab disappears and resets to default after restarting Antigravity

- **Symptoms**:
  - After importing several content-rich SillyTavern V2/V3 character cards, the「RP 立绘」side-pane tab opened in new or forked chats disappears after restarting Antigravity;
  - Older tabs opened when the library was small survive restarts, but closing and reopening the tab causes it to disappear on the next restart as well.
- **Root Cause**:
  - Antigravity persists the `aux_pane` entrypoint tool's `CallToolResult` to restore side-pane tabs across restarts, subject to a **payload size ceiling (observed to drop once it exceeds ~64 KB)**.
  - Returning the entire character library (`description / worldbook / mes_example / greetings` — easily **~80 KB+** with just two large cards) inside `open_rp_portrait`'s `structuredContent` exceeds this ceiling and causes the host to discard the tab on restart.
- **Fix / Best Practices**:
  1. **Keep the entrypoint payload tiny (`< 1 KB`)**: `tool_open_rp_portrait` in `scripts/mcp_server.py` returns only a minimal ready signal and session summary (`{"ready": true, "active_session": ...}`, **465 bytes**, constant regardless of library size).
  2. **Hydrate full data lazily from the frontend**: Once `ui/portrait_app.html` receives `ready` in `ontoolresult` (or initializes), it fetches the full library immediately via the app-only `get_state` tool (`visibility: ["app"]`).
  3. **Use `${PLUGIN_ROOT}` placeholders in `mcp_config.json`**: Reference `${PLUGIN_ROOT}\scripts\run_python.cmd` and `${PLUGIN_ROOT}\scripts\mcp_server.py` explicitly so restart restoration never depends on the working directory.
- **Verification**:
  1. Restart Antigravity once so the updated `mcp_server.py` and `mcp_config.json` take effect;
  2. Reopen「RP 立绘」in an affected conversation (refreshing its persisted tab state with the lightweight payload);
  3. Restart Antigravity again and verify the side-pane tab stays intact.

---

### Credits & License

1. **[william00115511/antigravity-chat-exporter-skill](https://github.com/william00115511/antigravity-chat-exporter-skill)** (upstream, MIT License): Foundation for local Antigravity SQLite (`.db`), Protobuf `steps`, and `transcript_full.jsonl` parsing.
2. **[mrda233/antigravity-chat-exporter-novel](https://github.com/mrda233/antigravity-chat-exporter-novel)** (sister project, MIT License): General-purpose long-chat archiving and e-book / E-ink reading (MD / Novel TXT / EPUB).
3. **`antigravity-roleplay-helper`** (this project, evolved from `antigravity-chat-remake`, MIT License): Unified low-token volume remakes, Chara Card V2/V3 & Chat Lorebook management, and zero-token side-pane character portraits for Antigravity.

Released under the **MIT License** — see [LICENSE](LICENSE).
