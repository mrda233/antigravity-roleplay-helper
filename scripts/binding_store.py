# -*- coding: utf-8 -*-
"""
Conversation-level character binding & per-conversation sprite override store
for antigravity-roleplay-helper.

Persists atomically to:
    <PLUGIN_DATA>/conversation_bindings.json

Schema:
{
  "version": 1,
  "bindings": {
    "<conversation_id>": {
      "character_id": "char_example_01",
      "override_sprite": "portraits/char_example_01/blush.png",
      "bound_at": 1765500000,
      "updated_at": 1765503600
    }
  }
}

Updating override_sprite NEVER modifies any character V2 JSON's default_sprite.
Pure Python standard library (zero third-party dependencies).
"""

import json
import os
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

BINDINGS_FILENAME = "conversation_bindings.json"
BINDINGS_VERSION = 1


def bindings_path(data_dir: Path) -> Path:
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir / BINDINGS_FILENAME


def _normalize_conv_id(conversation_id: Optional[str]) -> str:
    return (conversation_id or "").strip().lower()


def _read_store(data_dir: Path) -> Dict[str, Any]:
    path = bindings_path(data_dir)
    if not path.is_file():
        return {"version": BINDINGS_VERSION, "bindings": {}}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict):
            return {"version": BINDINGS_VERSION, "bindings": {}}
        bindings = raw.get("bindings")
        if not isinstance(bindings, dict):
            bindings = {}
        return {
            "version": int(raw.get("version") or BINDINGS_VERSION),
            "bindings": bindings,
        }
    except Exception:
        return {"version": BINDINGS_VERSION, "bindings": {}}


def _write_store_atomic(data_dir: Path, store: Dict[str, Any]) -> None:
    path = bindings_path(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def load_all_bindings(data_dir: Path) -> Dict[str, Dict[str, Any]]:
    """Return a copy of the bindings mapping (conversation_id -> binding record)."""
    store = _read_store(data_dir)
    return dict(store.get("bindings") or {})


def _normalize_lorebook_ids(ids: Any) -> List[str]:
    if not ids:
        return []
    if isinstance(ids, str):
        raw_items = [x.strip() for x in ids.replace("，", ",").split(",")]
    elif isinstance(ids, (list, tuple)):
        raw_items = [str(x or "").strip() for x in ids]
    else:
        return []
    out: List[str] = []
    seen = set()
    for item in raw_items:
        if not item:
            continue
        low = item.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(item)
    return out


def get_binding(data_dir: Path, conversation_id: Optional[str]) -> Optional[Dict[str, Any]]:
    """Fetch binding record for a conversation_id, or None if unbound."""
    cid = _normalize_conv_id(conversation_id)
    if not cid:
        return None
    store = _read_store(data_dir)
    rec = (store.get("bindings") or {}).get(cid)
    if not isinstance(rec, dict):
        return None
    out = dict(rec)
    out["chat_lorebook_ids"] = _normalize_lorebook_ids(out.get("chat_lorebook_ids"))
    return out


def bind_conversation(
    data_dir: Path,
    conversation_id: str,
    character_id: str,
    override_sprite: Optional[str] = None,
    preserve_override: bool = True,
    chat_lorebook_ids: Optional[List[str]] = None,
    preserve_lorebooks: bool = True,
) -> Dict[str, Any]:
    """
    Bind a conversation_id to a character_id atomically.
    - When already bound to the same character_id and preserve_override=True,
      keeps the existing override_sprite and bound_at intact.
    - When binding to a new character_id, resets override_sprite to the passed value (default None).
    - Preserves existing chat_lorebook_ids when chat_lorebook_ids is None and preserve_lorebooks=True.
    """
    cid = _normalize_conv_id(conversation_id)
    char_id = (character_id or "").strip()
    if not cid:
        raise ValueError("conversation_id 不能为空")
    if not char_id:
        raise ValueError("character_id 不能为空")

    store = _read_store(data_dir)
    bindings = store.setdefault("bindings", {})
    existing = bindings.get(cid)
    now = int(time.time())

    if isinstance(existing, dict) and existing.get("character_id") == char_id:
        bound_at = int(existing.get("bound_at") or now)
        if override_sprite is not None:
            final_override = override_sprite.strip() or None
        elif preserve_override:
            final_override = existing.get("override_sprite") or None
        else:
            final_override = None
    else:
        bound_at = now
        final_override = (override_sprite.strip() or None) if isinstance(override_sprite, str) else None

    if chat_lorebook_ids is not None:
        final_lorebook_ids = _normalize_lorebook_ids(chat_lorebook_ids)
    elif isinstance(existing, dict) and preserve_lorebooks:
        final_lorebook_ids = _normalize_lorebook_ids(existing.get("chat_lorebook_ids"))
    else:
        final_lorebook_ids = []

    rec = {
        "character_id": char_id,
        "override_sprite": final_override,
        "chat_lorebook_ids": final_lorebook_ids,
        "bound_at": bound_at,
        "updated_at": now,
    }
    bindings[cid] = rec
    _write_store_atomic(data_dir, store)
    return dict(rec)


def set_override_sprite(
    data_dir: Path,
    conversation_id: str,
    override_sprite: Optional[str],
    character_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Update override_sprite for an existing bound conversation (or bind first if
    character_id is explicitly provided). Never touches character V2 JSON.
    """
    cid = _normalize_conv_id(conversation_id)
    if not cid:
        return None

    store = _read_store(data_dir)
    bindings = store.setdefault("bindings", {})
    existing = bindings.get(cid)
    now = int(time.time())

    clean_sprite = (override_sprite.strip() or None) if isinstance(override_sprite, str) else None

    if isinstance(existing, dict):
        if character_id and character_id.strip():
            existing["character_id"] = character_id.strip()
        existing["override_sprite"] = clean_sprite
        existing["chat_lorebook_ids"] = _normalize_lorebook_ids(existing.get("chat_lorebook_ids"))
        existing["updated_at"] = now
        bindings[cid] = existing
        _write_store_atomic(data_dir, store)
        return dict(existing)

    if character_id and character_id.strip():
        rec = {
            "character_id": character_id.strip(),
            "override_sprite": clean_sprite,
            "chat_lorebook_ids": [],
            "bound_at": now,
            "updated_at": now,
        }
        bindings[cid] = rec
        _write_store_atomic(data_dir, store)
        return dict(rec)

    return None


def set_chat_lorebooks(
    data_dir: Path,
    conversation_id: str,
    chat_lorebook_ids: Optional[List[str]],
    character_id: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    Update chat_lorebook_ids for an existing bound conversation (or create binding
    when character_id is explicitly provided). Preserves existing override_sprite.
    """
    cid = _normalize_conv_id(conversation_id)
    if not cid:
        return None

    store = _read_store(data_dir)
    bindings = store.setdefault("bindings", {})
    existing = bindings.get(cid)
    now = int(time.time())
    clean_ids = _normalize_lorebook_ids(chat_lorebook_ids)

    if isinstance(existing, dict):
        if character_id and character_id.strip():
            existing["character_id"] = character_id.strip()
        existing["chat_lorebook_ids"] = clean_ids
        existing["updated_at"] = now
        bindings[cid] = existing
        _write_store_atomic(data_dir, store)
        return dict(existing)

    if character_id and character_id.strip():
        rec = {
            "character_id": character_id.strip(),
            "override_sprite": None,
            "chat_lorebook_ids": clean_ids,
            "bound_at": now,
            "updated_at": now,
        }
        bindings[cid] = rec
        _write_store_atomic(data_dir, store)
        return dict(rec)

    return None


def unbind_conversation(data_dir: Path, conversation_id: str) -> bool:
    """Remove a conversation binding if present."""
    cid = _normalize_conv_id(conversation_id)
    if not cid:
        return False
    store = _read_store(data_dir)
    bindings = store.get("bindings") or {}
    if cid not in bindings:
        return False
    bindings.pop(cid, None)
    store["bindings"] = bindings
    _write_store_atomic(data_dir, store)
    return True
