# -*- coding: utf-8 -*-
"""
Shared 6-layer XML startup pack builder (xmlBuilder) for antigravity-roleplay-helper.

Unified assembly engine serving BOTH:
  - Volume 1 (New conversation character-card selection & opening injection)
  - Volume 2+ (Existing remake continuation startup pack assembly)

Design invariants:
  - Prefix-cache friendly: static layers (<worldbook>, <user_persona>, <character_card>)
    ALWAYS appear before dynamic layers (<current_story_status>, <story_memory>,
    <style_and_length_rules>, <recent_dialogue>).
  - Embeds character_id="{id}" on <character_card> whenever a character_id is known,
    enabling zero-token automatic conversation binding on first sent message and
    consistent character asset reuse across volumes.
  - Pure Python standard library (zero third-party dependencies).
"""

import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import character_store

SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent
DEFAULT_TEMPLATE_PATH = REPO_ROOT / "templates" / "startup_pack.xml.tmpl"

CHAR_ID_ATTR_RE = re.compile(
    r"<(?:character_card|roleplay_session|worldbook)\b[^>]*\bcharacter_id\s*=\s*[\"']([^\"']+)[\"']",
    re.I,
)
CHAT_LOREBOOK_BLOCK_RE = re.compile(
    r"<chat_lorebook\b([^>]*)>(.*?)</chat_lorebook>",
    re.I | re.DOTALL,
)
CHAR_LOREBOOK_BLOCK_RE = re.compile(
    r"<character_lorebook\b[^>]*>(.*?)</character_lorebook>",
    re.I | re.DOTALL,
)
XML_ATTR_RE = re.compile(r'([a-zA-Z_][\w-]*)\s*=\s*(?:"([^"]*)"|\'([^\']*)\')')
CHAT_LOREBOOK_COMMENT_RE = re.compile(r"^\s*<!--.*?-->\s*", re.DOTALL)


def escape_xml_attr(value: str) -> str:
    return (
        str(value or "")
        .replace("&", "&amp;")
        .replace('"', "&quot;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


def unescape_xml_attr(value: str) -> str:
    return (
        str(value or "")
        .replace("&quot;", '"')
        .replace("&lt;", "<")
        .replace("&gt;", ">")
        .replace("&amp;", "&")
    )


def _parse_xml_attrs(attr_text: str) -> Dict[str, str]:
    attrs: Dict[str, str] = {}
    for m in XML_ATTR_RE.finditer(attr_text or ""):
        key = m.group(1).lower()
        val = m.group(2) if m.group(2) is not None else (m.group(3) or "")
        attrs[key] = unescape_xml_attr(val).strip()
    return attrs


def extract_character_id(text: str) -> Optional[str]:
    """Extract character_id attribute from a startup pack XML prompt, if present."""
    if not text:
        return None
    m = CHAR_ID_ATTR_RE.search(text)
    if not m:
        return None
    cid = m.group(1).strip()
    return cid or None


def extract_chat_lorebooks(text: str) -> List[Dict[str, str]]:
    """Extract all <chat_lorebook ...>...</chat_lorebook> blocks in order."""
    if not text:
        return []
    out: List[Dict[str, str]] = []
    for m in CHAT_LOREBOOK_BLOCK_RE.finditer(text):
        attrs = _parse_xml_attrs(m.group(1))
        body = CHAT_LOREBOOK_COMMENT_RE.sub("", m.group(2) or "").strip()
        body = character_store.clean_text(body)
        if not body:
            continue
        out.append({
            "id": attrs.get("id", ""),
            "title": attrs.get("title", "") or attrs.get("id", "") or "本局世界书",
            "content": body,
        })
    return out


def extract_chat_lorebook_ids(text: str) -> List[str]:
    """Extract ordered, deduplicated chat_lorebook id attributes from XML text."""
    ids: List[str] = []
    seen = set()
    for lb in extract_chat_lorebooks(text):
        lid = (lb.get("id") or "").strip()
        if lid and lid.lower() not in seen:
            seen.add(lid.lower())
            ids.append(lid)
    return ids


def split_worldbook_content(worldbook_body: str) -> Tuple[str, List[Dict[str, str]]]:
    """
    Split a stripped <worldbook> inner text into:
      (character_lorebook_body, chat_lorebooks_list)
    Fully backward compatible with flat (non-nested) legacy <worldbook> blocks.
    """
    raw = character_store.clean_text(worldbook_body)
    if not raw:
        return "", []
    chat_lbs = extract_chat_lorebooks(raw)
    char_m = CHAR_LOREBOOK_BLOCK_RE.search(raw)
    if char_m:
        char_body = CHAT_LOREBOOK_COMMENT_RE.sub("", char_m.group(1) or "").strip()
        return character_store.clean_text(char_body), chat_lbs
    if chat_lbs:
        rem = CHAT_LOREBOOK_BLOCK_RE.sub("", raw)
        rem = CHAT_LOREBOOK_COMMENT_RE.sub("", rem).strip()
        return character_store.clean_text(rem), chat_lbs
    return raw, []


def format_worldbook_body(
    worldbook_body: str = "",
    chat_lorebooks: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Build the inner content of <worldbook>:
      - Empty state (no chat lorebooks): returns plain character worldbook text
        (100% backward compatible, zero empty <chat_lorebook> tags).
      - With 1+ chat lorebooks: nests <character_lorebook> (if non-empty) above
        one or more <chat_lorebook title="..." priority="override"> blocks.
    """
    char_wb = character_store.clean_text(worldbook_body)
    valid_chat_lbs: List[Dict[str, str]] = []
    for item in (chat_lorebooks or []):
        if not isinstance(item, dict):
            continue
        content = character_store.clean_text(item.get("content"))
        if not content:
            continue
        lid = character_store.clean_text(item.get("id"))
        title = character_store.clean_text(item.get("title")) or lid or "本局世界书"
        valid_chat_lbs.append({"id": lid, "title": title, "content": content})

    if not valid_chat_lbs:
        return char_wb

    blocks: List[str] = []
    if char_wb:
        blocks.append(f"<character_lorebook>\n{char_wb}\n</character_lorebook>")

    for lb in valid_chat_lbs:
        attr_parts: List[str] = []
        if lb["id"]:
            attr_parts.append(f'id="{escape_xml_attr(lb["id"])}"')
        attr_parts.append(f'title="{escape_xml_attr(lb["title"])}"')
        attr_parts.append('priority="override"')
        attrs_str = " ".join(attr_parts)
        blocks.append(
            f"<{ 'chat_lorebook' } {attrs_str}>\n"
            f"<!-- 本局专属世界书（与上方常驻设定冲突时，本局以此为准） -->\n"
            f"{lb['content']}\n"
            f"</chat_lorebook>"
        )

    return "\n\n".join(blocks)


def build_section(
    tag: str,
    header_lines: Optional[List[str]],
    body: str,
    attrs: Optional[Dict[str, str]] = None,
) -> str:
    body_clean = character_store.clean_text(body)
    if not body_clean:
        return ""
    attr_str = ""
    if attrs:
        parts = [f'{k}="{escape_xml_attr(v)}"' for k, v in attrs.items() if v]
        if parts:
            attr_str = " " + " ".join(parts)
    header = "\n".join(line for line in (header_lines or []) if line)
    if header:
        return f"\n<{tag}{attr_str}>\n{header}\n\n{body_clean}\n</{tag}>\n"
    return f"\n<{tag}{attr_str}>\n{body_clean}\n</{tag}>\n"


def _build_static_sections(
    char_name: str,
    user_name: str,
    worldbook_body: str = "",
    worldbook_note: str = "",
    user_persona_body: str = "",
    character_card_body: str = "",
    character_id: Optional[str] = None,
    chat_lorebooks: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, str]:
    wb_headers = [
        "# 世界观、性格深层机制与背景设定集",
        "【模块使用规则】：",
        "1. 防文风污染：以下内容仅为客观背景与设定底座，严禁模仿本模块客观干瘪的说明书文风！",
    ]
    clean_note = character_store.clean_text(worldbook_note)
    if clean_note:
        wb_headers.append(f"2. 当前记忆/状态联动：{clean_note}")
    combined_wb_body = format_worldbook_body(worldbook_body, chat_lorebooks=chat_lorebooks)
    worldbook_section = build_section("worldbook", wb_headers, combined_wb_body)

    up_headers = [
        f"# 用户角色设定：{user_name}",
        f"【使用边界：仅供理解{user_name}的外貌、能力与性格底色。严禁替{user_name}生成台词、心理描写或决定下一步行动；严禁开启全知读心视角！】",
    ]
    user_persona_section = build_section("user_persona", up_headers, user_persona_body)

    card_headers = [
        f"# 扮演角色完整设定：{char_name}",
        f"【用户角色（{user_name}）交互边界：严禁替{user_name}生成台词、心理描写或决定下一步行动；严禁开启全知读心视角！】",
    ]
    card_attrs = {"character_id": character_id.strip()} if character_id and character_id.strip() else None
    character_card_section = build_section("character_card", card_headers, character_card_body, attrs=card_attrs)

    return {
        "worldbook_section": worldbook_section,
        "user_persona_section": user_persona_section,
        "character_card_section": character_card_section,
    }


def extract_static_bodies_from_card(card: Dict[str, Any]) -> Dict[str, str]:
    """
    Extract clean static-layer texts from a normalized Chara Card V2/V3 dict:
      - character_id, char_name, default_user_name
      - worldbook_body, character_card_body, mes_example, post_history_instructions
    """
    data = card.get("data") if isinstance(card.get("data"), dict) else card
    ext = data.get("extensions") if isinstance(data.get("extensions"), dict) else {}
    rp = ext.get("antigravity_rp") if isinstance(ext.get("antigravity_rp"), dict) else {}

    char_id = character_store.clean_text(rp.get("id"))
    char_name = character_store.clean_text(rp.get("full_name") or data.get("name") or rp.get("short_name") or "角色")
    default_user_name = character_store.clean_text(rp.get("default_user_name"))

    wb_body = character_store.extract_worldbook_text(card)
    card_body = character_store.get_character_description_combined(card)
    sys_prompt = character_store.meaningful_text(data.get("system_prompt"))
    if sys_prompt:
        card_body = f"{card_body}\n\n## 补充系统规范\n{sys_prompt}".strip() if card_body else sys_prompt

    return {
        "character_id": char_id,
        "char_name": char_name,
        "default_user_name": default_user_name,
        "worldbook_body": wb_body,
        "character_card_body": card_body,
        "mes_example": character_store.meaningful_text(data.get("mes_example")),
        "post_history_instructions": character_store.meaningful_text(data.get("post_history_instructions")),
    }


def _default_volume1_style_rules(char_name: str, user_name: str, extra_instructions: str = "") -> str:
    rules = (
        "# 叙事风格与演绎规范\n"
        f"1. **角色沉浸与边界**：始终以 {char_name} 的口吻、性格逻辑与情感节奏回应 {user_name}；"
        f"严禁替 {user_name} 生成台词、心理描写或越权决定行动，严禁开启全知读心视角。\n"
        "2. **去机械化与防复读**：严禁在回复开头原样照抄或大段复述用户的整句输入来凑篇幅；"
        "微表情、动作细节与语气词应随当下情绪自然流露，避免每轮机械罗列全部外貌特征或重复固定句式。\n"
        "3. **篇幅与自然收尾**：根据当前场景张力自然伸缩回复篇幅，细腻描写神态、动作与心理；"
        "视氛围自然收尾并留出互动空间，无需每轮刻意制造悬念钩子。"
    )
    extra = character_store.meaningful_text(extra_instructions)
    if extra:
        rules += f"\n\n## 角色卡补充说明\n{extra}"
    return rules


def _format_volume1_recent_dialogue(
    char_name: str,
    mes_example: str = "",
    greeting: str = "",
) -> str:
    parts: List[str] = []
    ex = character_store.meaningful_text(mes_example)
    gr = character_store.meaningful_text(greeting)

    if ex:
        parts.append(f"# 参考对话示例（供对齐语气、排版与叙事节奏）\n{ex}")

    if gr:
        # Preserve speaker bracket if user already supplied explicit speaker tags
        if re.match(r"^【[^】\n]{1,24}】", gr):
            scene_block = gr
        else:
            scene_block = f"【{char_name}】\n{gr}"
        if ex:
            parts.append(f"# 本次开场现场\n{scene_block}")
        else:
            parts.append(scene_block)

    return "\n\n".join(parts)


def build_volume1_pack(
    card: Dict[str, Any],
    greeting: Optional[str] = None,
    user_name: Optional[str] = None,
    user_persona_body: str = "",
    style_rules: Optional[str] = None,
    include_mes_example: bool = True,
    chat_lorebooks: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Assemble a Volume-1 (new conversation) 6-layer XML startup pack from a
    Chara Card V2/V3 dict + selected/custom opening greeting.

    Static layers (<worldbook>, <user_persona>, <character_card character_id="...">)
    appear first for prefix-cache efficiency; dynamic memory layers are omitted;
    reference dialogue (mes_example) + opening greeting are placed in <recent_dialogue>.
    """
    extracted = extract_static_bodies_from_card(card)
    char_id = extracted["character_id"]
    char_name = extracted["char_name"]
    final_user = character_store.clean_text(user_name) or extracted["default_user_name"] or "用户"

    # If greeting not explicitly passed, fall back to card's first_mes
    if greeting is None:
        greetings = character_store.get_greetings(card)
        final_greeting = greetings[0] if greetings else ""
    else:
        final_greeting = character_store.meaningful_text(greeting)

    card_body = extracted["character_card_body"] or (f"角色名称：{char_name}" if char_id else "")

    static = _build_static_sections(
        char_name=char_name,
        user_name=final_user,
        worldbook_body=extracted["worldbook_body"],
        worldbook_note="",
        user_persona_body=user_persona_body,
        character_card_body=card_body,
        character_id=char_id,
        chat_lorebooks=chat_lorebooks,
    )

    final_style = (
        character_store.clean_text(style_rules)
        if style_rules is not None
        else _default_volume1_style_rules(
            char_name=char_name,
            user_name=final_user,
            extra_instructions=extracted["post_history_instructions"],
        )
    )
    style_section = build_section("style_and_length_rules", [], final_style)

    recent_body = _format_volume1_recent_dialogue(
        char_name=char_name,
        mes_example=extracted["mes_example"] if include_mes_example else "",
        greeting=final_greeting,
    )
    recent_section = build_section("recent_dialogue", [], recent_body)

    if recent_section:
        guide_line = "请严格遵循以下各 XML 模块设定，并自然承接文件最末尾 `<recent_dialogue>` 中的最新现场继续回复。"
    else:
        guide_line = "请严格遵循以下各 XML 模块设定开始角色扮演对话。"

    header = (
        f"Write {char_name}'s next reply in a fictional chat between {char_name} and {final_user}.\n"
        f"{guide_line}\n"
    )
    body = (
        static["worldbook_section"]
        + static["user_persona_section"]
        + static["character_card_section"]
        + style_section
        + recent_section
    )
    return (header + body).strip() + "\n"


def build_volume2_pack(
    char_name: str,
    user_name: str,
    worldbook_body: str = "",
    worldbook_note: str = "",
    user_persona_body: str = "",
    character_card_body: str = "",
    current_story_status: str = "",
    story_memory: str = "",
    style_rules: str = "",
    recent_dialogue: str = "",
    character_id: Optional[str] = None,
    template_path: Optional[Path] = None,
    chat_lorebooks: Optional[List[Dict[str, Any]]] = None,
) -> str:
    """
    Assemble a Volume-2+ continuation startup pack using templates/startup_pack.xml.tmpl
    (isomorphic with Volume 1 and preserving character_id on <character_card>).
    """
    static = _build_static_sections(
        char_name=char_name,
        user_name=user_name,
        worldbook_body=worldbook_body,
        worldbook_note=worldbook_note,
        user_persona_body=user_persona_body,
        character_card_body=character_card_body,
        character_id=character_id,
        chat_lorebooks=chat_lorebooks,
    )

    current_story_status_section = build_section("current_story_status", [], current_story_status)
    story_memory_section = build_section("story_memory", [], story_memory)

    tpath = Path(template_path) if template_path else DEFAULT_TEMPLATE_PATH
    if tpath.is_file():
        tmpl = tpath.read_text(encoding="utf-8-sig").replace("\r\n", "\n").replace("\r", "\n")
    else:
        tmpl = (
            "Write {char_name}'s next reply in a fictional chat between {char_name} and {user_name}.\n"
            "请严格遵循以下各 XML 模块设定，并无缝承接文件最末尾 `<recent_dialogue>` 中的最新现场继续回复。\n"
            "{worldbook_section}{user_persona_section}{character_card_section}"
            "{current_story_status_section}{story_memory_section}\n"
            "<style_and_length_rules>\n{style_rules}\n</style_and_length_rules>\n\n"
            "<recent_dialogue>\n{recent_dialogue}\n</recent_dialogue>"
        )

    return tmpl.format(
        char_name=char_name,
        user_name=user_name,
        worldbook_section=static["worldbook_section"],
        user_persona_section=static["user_persona_section"],
        character_card_section=static["character_card_section"],
        current_story_status_section=current_story_status_section,
        story_memory_section=story_memory_section,
        style_rules=character_store.clean_text(style_rules),
        recent_dialogue=character_store.clean_text(recent_dialogue),
    )
