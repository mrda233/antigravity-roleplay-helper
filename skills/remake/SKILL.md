---
name: roleplay-remake
description: "Generate low-token, high-fidelity roleplay continuation startup packs (.txt) from Antigravity native conversations or external .txt/.md chat logs (including SillyTavern exports) via the 2-call MCP fast-path (prepare -> assemble), with automatic style/POV detection, milestone-tiered rolling memory, and meme/motif deduplication."
---

# Roleplay Remake — Low-Token MCP Fast-Path

Generate seamless continuation startup packs (`.txt`) in **3–4 turns total** via the plugin's native MCP tool `rp_remake_run` (Server: `antigravity-roleplay-helper_rp`, zero terminal sandbox retries).

## When to Trigger
Trigger whenever the user asks to:
- "给这个对话打包下一卷 / 生成重开启动包 / 做续写启动包"
- "Remake this roleplay chat / generate a continuation startup pack"
- "把酒馆导出的 txt 聊天记录做成反重力启动包"
- "把 `@聊天记录.txt` + `@世界书.txt` + `@角色设定.txt` 整理成下一卷启动包"

## Strict Low-Turn Discipline (MUST OBEY)
1. **MCP Fast-Path ONLY**: Always call `call_mcp_tool(ServerName="antigravity-roleplay-helper_rp", ToolName="rp_remake_run", Arguments=...)`. **NEVER** call `run_command` to run `run_remake.ps1` / `remake_chat.py` or probe Python paths.
2. **Single Read Only**: After `prepare`, call `read_file` **ONCE** on `brief_path` (dual-capped at ≤ 42 KB & ≤ 760 lines so it always fits in 1 read). **NEVER** read `manifest.json`, `inherited_assets.json`, `style_rules.txt`, `recent_dialogue.txt`, or the raw full chat log.
3. **Inline Summary, Zero Temp Writes**: Pass the 4-field `summary` object directly into `rp_remake_run(action="assemble", workdir=..., summary={...})`. **NEVER** call `write_file` to create `summary.json`.
4. **Zero Post-Read & Zero Idle Turns**: After `assemble` succeeds, report directly from its ≤ 1 KB receipt. **NEVER** read back the generated `.txt` file, and **NEVER** emit standalone `update_steps` turns without a real tool call.

---

## 3-Step Execution Protocol

### Step 1: Call `rp_remake_run(action="prepare", ...)`
- **Native Antigravity chat (Mode 1)**:
  - Pass `conv_id` if UUID is known, OR `query` (title keyword) — unique match prepares in 1 call; multiple matches return a slim `candidates` list to disambiguate.
  - Omit `conv_id`/`query` ONLY when remaking the current active RP conversation (if invoked from a fresh chat with ≤ 2 messages, the backend returns `status: "needs_target"` with recent candidates).
- **External chat log (Mode 2, e.g., SillyTavern `.txt`/`.md`)**:
  - Pass `input_path` plus optional `worldbook` (array), `card`, `user_persona`, `prev_pack`, `chat_lorebook` (IDs).
- **Rolling memory (default ON)**: Pass `rolling: false` ONLY if the user explicitly asks "不要滚动旧记忆 / 只总结本卷".
- **Unclassified files**: `prepare` already includes capped previews (≤ 3 files, ≤ 300 B each) in `unclassified_previews`; classify directly from them and pass any override (`worldbook`/`card`/`user_persona`) into `assemble` without extra `read_file` calls.

### Step 2: Single `read_file(brief_path)` & Distill 4-Field `summary`
Read `brief_path` once and draft the `summary` object in memory:
```json
{
  "current_story_status": "...",
  "story_memory": "...",
  "worldbook_note": "",
  "cleaned_character_card": ""
}
```

#### Strict Authoring Rules for `summary`:
1. **`current_story_status` — Latest State + Meme/Motif Dictionary**
   - **Section 1: 当前最新状态** — Overwrite (do NOT stack obsolete states): current time/location, active relationship milestone, outfit/physical state, active special plot status, unresolved promises/tasks.
   - **Section 2: `## 2. 专属梗、暗语、敏感带与道具服饰词典（按需自然调用）`** — Use a natural narrative heading (**NEVER** leak engineering terms like `Upsert` or `增量去重`). When rolling: keep unchanged recurring memes verbatim, merge duplicates, append only genuine evolutions, drop obsolete temporary items.
2. **`story_memory` — Milestone-Only Tiered Compression (NO Filler)**
   - Cut routine filler (generic meals, baths, repetitive small talk) unless a key shift or meme originated there.
   - When rolling (`Vol 3+`): compress earlier volumes (`Vol 1 ~ Vol N-2`) to **≤ 300–500 chars per volume** (landmarks, confessions, vows, unresolved foreshadowing only); keep the most recent volume (`Vol N`) at **800–1200 chars** leading cleanly into `<recent_dialogue>`. Keep total `story_memory` crisp (~1000–3000 chars).
3. **`worldbook_note` (Optional, default `""`)**
   - Fill ONLY when current status conflicts with canon worldbook memories (e.g., temporary amnesia overriding canon memories until cured).
4. **`cleaned_character_card` (Conditional, default `""`)**
   - Fill ONLY when `prepare` reports `assets.needs_chaotic_turn1_strip == true`: strip the old Vol-1 opening scene/action prompt from the chaotic Turn-1 section in `brief.md`, keeping pure reusable character definition.

### Step 3: Call `rp_remake_run(action="assemble", ...)` & Report
Invoke:
```json
{
  "action": "assemble",
  "workdir": "<workdir_from_prepare>",
  "summary": {
    "current_story_status": "...",
    "story_memory": "...",
    "worldbook_note": "",
    "cleaned_character_card": ""
  },
  "volume": "第二卷启动包"
}
```
Optionally pass `out_dir`, `filename`, `overwrite`, or reclassified `worldbook`/`card`/`user_persona`/`chat_lorebook`.

Then report concisely to the user using the `assemble` receipt (clickable `file://` link to `output_path`, char count & estimated tokens, detected style profile, loaded/inherited/ignored assets, rolling status, and any soft `warnings`).
