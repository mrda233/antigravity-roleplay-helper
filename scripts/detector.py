# -*- coding: utf-8 -*-
"""
Zero-token local RP conversation detector, isolated user character library,
portrait asset scanner, and per-conversation preference manager for
antigravity-roleplay-helper.

Pure Python standard library (zero third-party dependencies).
"""

import json
import os
import re
import sqlite3
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPT_DIR = Path(__file__).resolve().parent
if str(_SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPT_DIR))

import binding_store  # noqa: E402
import character_store  # noqa: E402
import xml_builder  # noqa: E402

IMAGE_EXTS = character_store.IMAGE_EXTS
DETECTOR_VERSION = 3

# Strong RP opening signals (Vol 1 opening directives & Vol 2+ XML startup packs)
RP_OPENING_PATTERNS = [
    re.compile(r"^\s*Write\s+.{1,40}?'s\s+next\s+reply\s+in\s+a\s+fictional\s+(?:chat|roleplay|story|conversation)\b", re.I),
    re.compile(r"^\s*\[(?:System\s+Command\s*:\s*)?Roleplay\s+Initialization\]", re.I),
    re.compile(r"^\s*(?:请|请你)?扮演.{0,40}?(?:和我对话|与我.*?(?:对话|角色扮演)|进行沉浸式角色扮演)", re.I),
    re.compile(r"(?:进行|开始)(?:一场|一段)?(?:深度|沉浸式)?角色扮演", re.I),
    re.compile(r"请完全代入以下角色设定", re.I),
    re.compile(r"===\s*角色设定开始\s*===", re.I),
    re.compile(r"开场提示词为\s*[:：]", re.I),
    re.compile(r"沉浸式角色扮演对话", re.I),
    re.compile(r"无缝承接.*?<recent_dialogue>", re.I | re.S),
]

# Negative utility / meta-task guards (remake pack generation, novel export, dev handoff)
UTILITY_OPENING_PATTERNS = [
    re.compile(r"^\s*(?:帮我)?给.{0,120}?生成.{0,20}?(?:启动包|下一卷|续写)", re.I),
    re.compile(r"^\s*(?:帮我)?(?:打包下一卷|生成重开启动包|导出.*?(?:小说|epub|txt))", re.I),
    re.compile(r"^\s*开发上下文交接摘要", re.I),
]

XML_RP_TAGS = ("<worldbook>", "<character_card>", "<story_memory>", "<recent_dialogue>", "<current_story_status>")
XML_RP_TAG_PATTERNS = tuple(
    re.compile(r"<" + name + r"(?:\s+[^>]*)?>", re.I)
    for name in ("worldbook", "character_card", "story_memory", "recent_dialogue", "current_story_status")
)

DEFAULT_PREFS = {
    "mode": "auto",          # "auto" | "manual"
    "enabled": True,         # legacy show/hide flag (kept for backward compatibility)
    "cleared": False,        # per-conversation cleared state (hides auto/bound portrait without removing binding)
    "fit": "contain",        # "contain" (全身) | "cover" (半身特写)
    "manual_character_id": None,
    "selected_portrait": {}, # character_id -> filename
}


def get_paths(plugin_root: Optional[str] = None, data_dir: Optional[str] = None) -> Tuple[Path, Path]:
    """
    Resolve plugin_root (code/templates/UI) and data_dir (isolated user data:
    characters.json, portraits/, session_cache.json, conversations/*.json).
    """
    root = Path(plugin_root or os.environ.get("PLUGIN_ROOT") or Path(__file__).resolve().parent.parent)
    default_data = Path.home() / ".gemini" / "antigravity" / "plugin_data" / root.name
    data = Path(data_dir or os.environ.get("PLUGIN_DATA") or default_data)
    data.mkdir(parents=True, exist_ok=True)
    (data / "portraits").mkdir(parents=True, exist_ok=True)
    return root, data


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def _characters_config_path(data_dir: Path) -> Path:
    return data_dir / "characters.json"


def _ui_settings_path(data_dir: Path) -> Path:
    return data_dir / "ui_settings.json"


def detect_system_ui_lang() -> str:
    """
    Detect the host OS display language (independent of Antigravity's English-only UI).
    Returns 'zh' for Chinese OS locales, otherwise 'en'.
    """
    if os.name == "nt":
        try:
            import ctypes
            lang_id = int(ctypes.windll.kernel32.GetUserDefaultUILanguage())
            if lang_id:
                return "zh" if (lang_id & 0x3FF) == 0x04 else "en"
        except Exception:
            pass
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(85)
            if ctypes.windll.kernel32.GetUserDefaultLocaleName(buf, 85):
                loc_name = (buf.value or "").strip().lower()
                if loc_name:
                    return "zh" if loc_name.startswith("zh") else "en"
        except Exception:
            pass
    elif sys.platform == "darwin":
        try:
            import subprocess
            out = subprocess.check_output(
                ["defaults", "read", "-g", "AppleLanguages"],
                stderr=subprocess.DEVNULL,
                timeout=1.5,
            ).decode("utf-8", errors="ignore").lower()
            m = re.search(r'"([a-z]{2,3}(?:-[a-z0-9]+)*)"', out)
            if m:
                return "zh" if m.group(1).startswith("zh") else "en"
        except Exception:
            pass

    for env_key in ("LC_ALL", "LC_MESSAGES", "LANGUAGE", "LANG"):
        val = (os.environ.get(env_key) or "").strip().lower()
        if val and val not in ("c", "posix"):
            first = val.split(":")[0]
            return "zh" if first.startswith("zh") else "en"

    try:
        import locale
        loc = locale.getlocale()[0] or ""
        if loc:
            return "zh" if loc.lower().startswith("zh") else "en"
    except Exception:
        pass
    return "en"


def load_ui_settings(data_dir: Path) -> Dict[str, Any]:
    """Load persisted UI language preference from PLUGIN_DATA/ui_settings.json."""
    raw = _read_json(_ui_settings_path(data_dir), {})
    pref = str(raw.get("ui_lang") or "auto").strip().lower() if isinstance(raw, dict) else "auto"
    if pref not in ("auto", "zh", "en"):
        pref = "auto"
    sys_lang = detect_system_ui_lang()
    effective = sys_lang if pref == "auto" else pref
    return {
        "ui_lang": effective,
        "ui_lang_pref": pref,
        "system_lang": sys_lang,
    }


def save_ui_lang(data_dir: Path, ui_lang: str) -> Dict[str, Any]:
    """Persist UI language preference ('auto' | 'zh' | 'en') atomically under PLUGIN_DATA."""
    pref = str(ui_lang or "auto").strip().lower()
    if pref not in ("auto", "zh", "en"):
        pref = "auto"
    _write_json_atomic(_ui_settings_path(data_dir), {"ui_lang": pref})
    return load_ui_settings(data_dir)


def _portraits_root(data_dir: Path) -> Path:
    p = data_dir / "portraits"
    p.mkdir(parents=True, exist_ok=True)
    return p


def load_character_library(plugin_root: Path, data_dir: Optional[Path] = None) -> List[Dict[str, Any]]:
    """
    Load user characters from data_dir/characters/*.json (auto-migrating legacy
    data_dir/characters.json once) AND auto-discover any subfolders created inside
    data_dir/portraits/ (plus optional fallback scan of plugin_root/portraits/).
    """
    if data_dir is None:
        _, data_dir = get_paths(str(plugin_root))
    return character_store.list_characters(
        data_dir=data_dir,
        plugin_root=plugin_root,
        include_auto_discovered_folders=True,
    )


def _decode_varint(buf: bytes, offset: int) -> Tuple[int, int]:
    result = 0
    shift = 0
    while offset < len(buf):
        b = buf[offset]
        offset += 1
        result |= (b & 0x7F) << shift
        shift += 7
        if not (b & 0x80):
            break
    return result, offset


def _parse_protobuf(buf: bytes) -> Dict[int, List[Any]]:
    fields: Dict[int, List[Any]] = {}
    offset = 0
    limit = len(buf)
    while offset < limit:
        tag_wire, offset = _decode_varint(buf, offset)
        if offset > limit:
            break
        wire_type = tag_wire & 0x07
        field_num = tag_wire >> 3
        if wire_type == 0:
            val, offset = _decode_varint(buf, offset)
            fields.setdefault(field_num, []).append(val)
        elif wire_type == 1:
            offset += 8
        elif wire_type == 2:
            length, offset = _decode_varint(buf, offset)
            val = buf[offset : offset + length]
            offset += length
            fields.setdefault(field_num, []).append(val)
        elif wire_type == 5:
            offset += 4
        else:
            break
    return fields


def _extract_turn1_from_db(conversation_id: str) -> str:
    """Fallback for older Antigravity conversations stored only in conversations/<uuid>.db."""
    if not conversation_id:
        return ""
    db_path = Path.home() / ".gemini" / "antigravity" / "conversations" / f"{conversation_id.lower()}.db"
    if not db_path.is_file():
        return ""
    conn = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1.0)
        cur = conn.cursor()
        cur.execute(
            "SELECT step_payload FROM steps WHERE step_type = 14 ORDER BY CAST(idx AS INTEGER) ASC LIMIT 3"
        )
        for (payload,) in cur.fetchall():
            if not payload:
                continue
            fields = _parse_protobuf(payload)
            for f19 in fields.get(19, []):
                if not isinstance(f19, bytes):
                    continue
                sub = _parse_protobuf(f19)
                text = ""
                if 2 in sub and isinstance(sub[2][0], bytes):
                    text = sub[2][0].decode("utf-8", errors="ignore").strip()
                elif 3 in sub and isinstance(sub[3][0], bytes):
                    sub3 = _parse_protobuf(sub[3][0])
                    if 1 in sub3 and isinstance(sub3[1][0], bytes):
                        text = sub3[1][0].decode("utf-8", errors="ignore").strip()
                if text:
                    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", text, flags=re.DOTALL)
                    return (m.group(1) if m else text).strip()
    except Exception:
        return ""
    finally:
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass
    return ""


def extract_turn1_user_text(
    transcript_path: Optional[str] = None,
    conversation_id: Optional[str] = None,
    fallback_last_input: Optional[str] = None,
) -> str:
    """
    Fast extraction of Turn-1 user prompt. Stops immediately after reading the
    first USER_INPUT line (~1ms), with SQLite .db fallback for older chats.
    """
    candidates: List[Path] = []
    if transcript_path:
        tp = Path(transcript_path)
        candidates.append(tp.parent / "transcript_full.jsonl")
        candidates.append(tp)
    if conversation_id:
        brain_logs = Path.home() / ".gemini" / "antigravity" / "brain" / conversation_id / ".system_generated" / "logs"
        candidates.append(brain_logs / "transcript_full.jsonl")
        candidates.append(brain_logs / "transcript.jsonl")

    seen = set()
    for path in candidates:
        norm = str(path).lower()
        if norm in seen or not path.is_file():
            continue
        seen.add(norm)
        try:
            with path.open("r", encoding="utf-8", errors="replace") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        obj = json.loads(line)
                    except Exception:
                        continue
                    if obj.get("type") == "USER_INPUT" and obj.get("source") == "USER_EXPLICIT":
                        raw = obj.get("content") or ""
                        m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, flags=re.DOTALL)
                        return (m.group(1) if m else raw).strip()
        except Exception:
            continue

    if conversation_id:
        db_text = _extract_turn1_from_db(conversation_id)
        if db_text:
            return db_text

    return (fallback_last_input or "").strip()


def detect_rp_and_character(turn1_text: str, characters: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Determine whether Turn 1 starts a roleplay conversation and match it against
    the character library. Pure heuristic, 0 LLM tokens.
    """
    text = (turn1_text or "").strip()
    if not text:
        return {
            "is_rp": False,
            "character_id": None,
            "character_name": None,
            "reason": "empty_turn1",
        }

    head = text[:320]
    head_short = text[:200]

    has_rp_opening = any(pat.search(head) for pat in RP_OPENING_PATTERNS)
    xml_hits = sum(1 for pat in XML_RP_TAG_PATTERNS if pat.search(text))
    has_xml_pack = xml_hits >= 2
    is_utility = any(pat.search(head) for pat in UTILITY_OPENING_PATTERNS)

    if is_utility and not (has_rp_opening or has_xml_pack):
        return {
            "is_rp": False,
            "character_id": None,
            "character_name": None,
            "reason": "utility_task",
        }

    if not (has_rp_opening or has_xml_pack):
        return {
            "is_rp": False,
            "character_id": None,
            "character_name": None,
            "reason": "no_rp_signal",
        }

    matched = None
    match_source = ""

    best_pos = None
    for ch in characters:
        for alias in ch["aliases"]:
            idx = head_short.lower().find(alias.lower())
            if idx != -1:
                if best_pos is None or idx < best_pos[0]:
                    best_pos = (idx, ch)
    if best_pos is not None:
        matched = best_pos[1]
        match_source = "opening_directive"

    if matched is None:
        sample = text[:8000].lower()
        best_count = 0
        for ch in characters:
            cnt = sum(sample.count(alias.lower()) for alias in ch["aliases"])
            if cnt > best_count:
                best_count = cnt
                matched = ch
        if matched is not None:
            match_source = "turn1_body"

    if matched is None:
        return {
            "is_rp": True,
            "character_id": None,
            "character_name": None,
            "reason": "rp_detected_unknown_char",
        }

    return {
        "is_rp": True,
        "character_id": matched["id"],
        "character_name": matched["name"],
        "reason": f"{'xml_pack' if has_xml_pack else 'rp_opening'}+{match_source}",
    }


def _find_character_in_list(characters: List[Dict[str, Any]], char_id: Optional[str]) -> Optional[Dict[str, Any]]:
    key = (char_id or "").strip()
    if not key:
        return None
    for ch in characters:
        if ch.get("id") == key:
            return ch
    low = key.lower()
    for ch in characters:
        if str(ch.get("id") or "").lower() == low:
            return ch
    return None


def resolve_override_sprite_filename(
    data_dir: Path,
    ch: Optional[Dict[str, Any]],
    override_sprite: Optional[str],
) -> Optional[str]:
    """
    Validate that an override_sprite reference exists on disk and map it to
    its matching filename in ch["portraits"]. Returns None if unset or missing,
    so callers cleanly fall back to the character's default_sprite.
    """
    raw = (override_sprite or "").strip()
    if not raw or not ch:
        return None

    portraits = ch.get("portraits") or []
    search_dirs: List[Path] = []
    if ch.get("folder_path"):
        search_dirs.append(Path(ch["folder_path"]))
    for d in ch.get("extra_dirs") or []:
        if d:
            p = Path(str(d))
            search_dirs.append(p if p.is_absolute() else (data_dir / p))

    resolved = character_store.resolve_sprite_path(data_dir, raw, search_dirs=search_dirs)
    if not resolved or not resolved.is_file():
        return None

    try:
        resolved_norm = str(resolved.resolve()).lower()
    except Exception:
        resolved_norm = str(resolved).lower()

    # Exact path match first, then ref/filename match
    for item in portraits:
        item_path = item.get("path") or ""
        if item_path:
            try:
                if str(Path(item_path).resolve()).lower() == resolved_norm:
                    return item["filename"]
            except Exception:
                if str(item_path).lower() == resolved_norm:
                    return item["filename"]

    raw_posix = raw.replace("\\", "/")
    resolved_name_low = resolved.name.lower()
    for item in portraits:
        if item.get("ref") == raw_posix or item.get("filename", "").lower() == resolved_name_low:
            return item["filename"]

    return None


def build_binding_view(
    data_dir: Path,
    conversation_id: Optional[str],
    characters: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Build the runtime binding summary for a conversation_id using strict 3-tier
    priority:
      1. Valid existing override_sprite on this conversation
      2. Bound character's default_sprite (or first available portrait)
      3. None (unbound -> caller falls back to legacy auto-detection / standby)
    """
    cid = (conversation_id or "").strip().lower()
    if not cid:
        return None
    rec = binding_store.get_binding(data_dir, cid)
    if not rec:
        return None
    ch = _find_character_in_list(characters, rec.get("character_id"))
    if not ch:
        return None

    override_ref = rec.get("override_sprite") or None
    override_filename = resolve_override_sprite_filename(data_dir, ch, override_ref)
    default_filename = ch.get("default_sprite_filename") or (
        ch["portraits"][0]["filename"] if ch.get("portraits") else None
    )
    if override_filename:
        effective_filename = override_filename
        sprite_source = "override"
    else:
        effective_filename = default_filename
        sprite_source = "default"

    return {
        "conversation_id": cid,
        "character_id": ch["id"],
        "character_name": ch["name"],
        "override_sprite": override_ref,
        "override_sprite_filename": override_filename,
        "override_valid": bool(override_filename),
        "default_sprite_filename": default_filename,
        "effective_sprite_filename": effective_filename,
        "sprite_source": sprite_source,
        "chat_lorebook_ids": list(rec.get("chat_lorebook_ids") or []),
        "bound_at": rec.get("bound_at", 0),
        "updated_at": rec.get("updated_at", 0),
    }


def resolve_conversation_session(
    conversation_id: str,
    transcript_path: Optional[str],
    last_user_input: Optional[str],
    plugin_root: Path,
    data_dir: Path,
    write_active: bool = True,
) -> Dict[str, Any]:
    cache_path = data_dir / "session_cache.json"
    active_path = data_dir / "active_session.json"
    cache = _read_json(cache_path, {})
    characters = load_character_library(plugin_root, data_dir)
    char_ids = {c["id"] for c in characters}
    conv_norm = (conversation_id or "").strip().lower()

    # Priority 1 & 2: Already bound in conversation_bindings.json
    binding_view = build_binding_view(data_dir, conv_norm, characters)
    if binding_view is not None:
        session = {
            "conversation_id": conv_norm,
            "is_rp": True,
            "bound": True,
            "character_id": binding_view["character_id"],
            "character_name": binding_view["character_name"],
            "override_sprite": binding_view["override_sprite"],
            "override_sprite_filename": binding_view["override_sprite_filename"],
            "sprite_source": binding_view["sprite_source"],
            "reason": "conversation_binding",
            "updated_at": int(time.time()),
        }
        if write_active:
            _write_json_atomic(active_path, session)
        return session

    cached = cache.get(conv_norm) or cache.get(conversation_id)
    need_detect = (
        not isinstance(cached, dict)
        or cached.get("detector_version") != DETECTOR_VERSION
        or (cached.get("is_rp") and cached.get("character_id") not in char_ids)
    )

    result: Dict[str, Any]
    if need_detect:
        turn1 = extract_turn1_user_text(
            transcript_path=transcript_path,
            conversation_id=conv_norm or conversation_id,
            fallback_last_input=last_user_input,
        )
        # Auto-bind when Turn 1 carries an embedded character_id attribute
        embedded_char_id = xml_builder.extract_character_id(turn1) if turn1 else None
        embedded_lb_ids = xml_builder.extract_chat_lorebook_ids(turn1) if turn1 else []
        matched_embedded = _find_character_in_list(characters, embedded_char_id) if embedded_char_id else None

        if matched_embedded is not None and conv_norm:
            binding_store.bind_conversation(
                data_dir=data_dir,
                conversation_id=conv_norm,
                character_id=matched_embedded["id"],
                preserve_override=True,
                chat_lorebook_ids=embedded_lb_ids if embedded_lb_ids else None,
                preserve_lorebooks=True,
            )
            binding_view = build_binding_view(data_dir, conv_norm, characters)
            result = {
                "is_rp": True,
                "bound": True,
                "character_id": matched_embedded["id"],
                "character_name": matched_embedded["name"],
                "reason": "xml_character_id_bound",
            }
            cache[conv_norm] = {
                **result,
                "detector_version": DETECTOR_VERSION,
                "cached_at": int(time.time()),
            }
            if len(cache) > 300:
                oldest = sorted(cache.items(), key=lambda kv: kv[1].get("cached_at", 0))[:-250]
                for k, _ in oldest:
                    cache.pop(k, None)
            _write_json_atomic(cache_path, cache)
            session = {
                "conversation_id": conv_norm,
                "is_rp": True,
                "bound": True,
                "character_id": matched_embedded["id"],
                "character_name": matched_embedded["name"],
                "override_sprite": binding_view["override_sprite"] if binding_view else None,
                "override_sprite_filename": binding_view["override_sprite_filename"] if binding_view else None,
                "sprite_source": binding_view["sprite_source"] if binding_view else "default",
                "reason": "xml_character_id_bound",
                "updated_at": int(time.time()),
            }
            if write_active:
                _write_json_atomic(active_path, session)
            return session

        # Priority 3: Legacy automatic heuristic fallback
        result = detect_rp_and_character(turn1, characters)
        if result.get("reason") != "empty_turn1" and conv_norm:
            cache[conv_norm] = {
                **result,
                "detector_version": DETECTOR_VERSION,
                "cached_at": int(time.time()),
            }
            if len(cache) > 300:
                oldest = sorted(cache.items(), key=lambda kv: kv[1].get("cached_at", 0))[:-250]
                for k, _ in oldest:
                    cache.pop(k, None)
            _write_json_atomic(cache_path, cache)
    else:
        result = cached

    session = {
        "conversation_id": conv_norm or conversation_id,
        "is_rp": bool(result.get("is_rp")),
        "bound": False,
        "character_id": result.get("character_id"),
        "character_name": result.get("character_name"),
        "override_sprite": None,
        "override_sprite_filename": None,
        "sprite_source": "auto_fallback" if result.get("is_rp") else "none",
        "reason": result.get("reason", ""),
        "updated_at": int(time.time()),
    }
    if write_active:
        _write_json_atomic(active_path, session)
    return session


def update_session_state(
    conversation_id: str,
    transcript_path: Optional[str],
    last_user_input: Optional[str],
    plugin_root: Path,
    data_dir: Path,
) -> Dict[str, Any]:
    return resolve_conversation_session(
        conversation_id=conversation_id,
        transcript_path=transcript_path,
        last_user_input=last_user_input,
        plugin_root=plugin_root,
        data_dir=data_dir,
        write_active=True,
    )


def load_active_session(data_dir: Path) -> Dict[str, Any]:
    return _read_json(
        data_dir / "active_session.json",
        {
            "conversation_id": "",
            "is_rp": False,
            "character_id": None,
            "character_name": None,
            "reason": "no_active_session",
            "updated_at": 0,
        },
    )


def _conv_prefs_path(data_dir: Path, conversation_id: str) -> Path:
    safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", conversation_id.strip().lower())
    return data_dir / "conversations" / f"{safe_id}.json"


def load_prefs(data_dir: Path, conversation_id: Optional[str] = None) -> Dict[str, Any]:
    global_prefs = _read_json(data_dir / "prefs.json", dict(DEFAULT_PREFS))
    if not conversation_id:
        merged = dict(DEFAULT_PREFS)
        merged.update(global_prefs)
        merged["selected_portrait"] = dict(global_prefs.get("selected_portrait") or {})
        return merged

    cpath = _conv_prefs_path(data_dir, conversation_id)
    conv_prefs = _read_json(cpath, {})
    merged = dict(DEFAULT_PREFS)
    for k in ("mode", "enabled", "cleared", "fit", "manual_character_id"):
        if k in conv_prefs:
            merged[k] = conv_prefs[k]
    sp = dict(global_prefs.get("selected_portrait") or {})
    if isinstance(conv_prefs.get("selected_portrait"), dict):
        sp.update(conv_prefs["selected_portrait"])
    merged["selected_portrait"] = sp
    merged["conversation_id"] = conversation_id
    return merged


def save_prefs(
    data_dir: Path,
    updates: Dict[str, Any],
    conversation_id: Optional[str] = None,
) -> Dict[str, Any]:
    if conversation_id:
        cpath = _conv_prefs_path(data_dir, conversation_id)
        conv_prefs = _read_json(cpath, {"conversation_id": conversation_id})
        for k in ("mode", "enabled", "cleared", "fit", "manual_character_id"):
            if k in updates:
                conv_prefs[k] = updates[k]
        if isinstance(updates.get("selected_portrait"), dict):
            sp = dict(conv_prefs.get("selected_portrait") or {})
            sp.update(updates["selected_portrait"])
            conv_prefs["selected_portrait"] = sp
        conv_prefs["updated_at"] = int(time.time())
        _write_json_atomic(cpath, conv_prefs)
        return load_prefs(data_dir, conversation_id)

    prefs = load_prefs(data_dir, None)
    for k in ("mode", "enabled", "cleared", "fit", "manual_character_id"):
        if k in updates:
            prefs[k] = updates[k]
    if isinstance(updates.get("selected_portrait"), dict):
        sp = dict(prefs.get("selected_portrait") or {})
        sp.update(updates["selected_portrait"])
        prefs["selected_portrait"] = sp
    _write_json_atomic(data_dir / "prefs.json", prefs)
    return prefs


def _slugify_char_id(name: str, existing_ids: set) -> str:
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_").lower()
    base = ascii_part if ascii_part else re.sub(r'[\\/:*?"<>|\s]+', "_", name).strip("_")
    if not base:
        base = f"char_{int(time.time())}"
    cid = base
    n = 2
    while cid in existing_ids:
        cid = f"{base}_{n}"
        n += 1
    return cid


def upsert_character(
    data_dir: Path,
    name: str,
    full_name: str = "",
    aliases: Optional[List[str]] = None,
    subtitle: str = "",
    accent: str = "",
    folder: str = "",
    extra_dirs: Optional[List[str]] = None,
    default_user_name: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Create or update a character entry in data_dir/characters/<id>.json (Chara Card V2)
    and ensure its data_dir/portraits/<folder>/ directory exists.
    """
    return character_store.upsert_character_from_fields(
        data_dir=data_dir,
        name=name,
        full_name=full_name,
        aliases=aliases,
        subtitle=subtitle,
        accent=accent,
        default_user_name=default_user_name,
        folder=folder,
        extra_dirs=extra_dirs,
        merge_aliases=True,
        merge_extra_dirs=True,
    )


def remove_character(data_dir: Path, name_or_id: str) -> bool:
    """Remove a character V2 JSON from data_dir/characters/ (never deletes image files)."""
    return character_store.delete_character(data_dir, name_or_id)
