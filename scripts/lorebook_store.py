# -*- coding: utf-8 -*-
"""
Independent Chat Lorebook store for antigravity-roleplay-helper.

Stores each reusable chat lorebook as an independent JSON file under:
    <PLUGIN_DATA>/chat_lorebooks/<id>.json

Design invariants:
  - Strictly decoupled from Chara Card V2/V3 files (never mutates character cards).
  - list_lorebooks() returns lightweight metadata summaries ONLY (no `content`),
    keeping MCP App initialization payloads well below the 15 KB / aux_pane limit.
  - Full `content` is lazy-loaded on demand via get_lorebook() or resolve_lorebooks().
  - Missing / deleted lorebook IDs are skipped safely without raising errors.
  - Pure Python standard library (zero third-party dependencies).
"""

import datetime
import json
import os
import re
from pathlib import Path
from typing import Any, Dict, List, Optional

import character_store

INVALID_ID_CHARS_RE = re.compile(r'[\\/:*?"<>|\r\n\t]+')


def lorebooks_dir(data_dir: Path) -> Path:
    p = Path(data_dir) / "chat_lorebooks"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _read_json(path: Path, default: Any) -> Any:
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except Exception:
        return default


def _write_json_atomic(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(tmp, path)


def sanitize_lorebook_id(raw_id: str) -> str:
    s = INVALID_ID_CHARS_RE.sub("_", character_store.clean_text(raw_id)).strip(" .")
    return s[:64]


def slugify_lorebook_id(title: str, existing_ids: Optional[set] = None) -> str:
    clean = character_store.clean_text(title)
    ascii_part = re.sub(r"[^a-zA-Z0-9]+", "_", clean).strip("_").lower()
    if ascii_part:
        base = f"lb_{ascii_part[:40]}"
    else:
        safe_uni = sanitize_lorebook_id(clean)
        base = f"lb_{safe_uni[:36]}" if safe_uni else "lb_lorebook"
    if not existing_ids:
        return base
    low_existing = {x.lower() for x in existing_ids}
    if base.lower() not in low_existing:
        return base
    idx = 2
    while f"{base}_{idx}".lower() in low_existing:
        idx += 1
    return f"{base}_{idx}"


def lorebook_file_path(data_dir: Path, lorebook_id: str) -> Path:
    safe = sanitize_lorebook_id(lorebook_id)
    if not safe:
        raise ValueError("lorebook_id 不能为空")
    return lorebooks_dir(data_dir) / f"{safe}.json"


def normalize_tags(tags: Any) -> List[str]:
    if isinstance(tags, str):
        raw_list = [x.strip() for x in tags.replace("，", ",").split(",")]
    elif isinstance(tags, (list, tuple)):
        raw_list = [character_store.clean_text(x) for x in tags]
    else:
        raw_list = []
    out: List[str] = []
    seen = set()
    for t in raw_list:
        if not t:
            continue
        low = t.lower()
        if low in seen:
            continue
        seen.add(low)
        out.append(t)
    return out


def _normalize_record(raw: Dict[str, Any], fallback_id: str = "") -> Dict[str, Any]:
    lid = sanitize_lorebook_id(raw.get("id") or fallback_id) or fallback_id
    title = character_store.clean_text(raw.get("title")) or lid or "未命名世界书"
    tags = normalize_tags(raw.get("tags"))
    content = character_store.clean_text(raw.get("content"))
    updated_at = character_store.clean_text(raw.get("updated_at")) or datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    return {
        "id": lid,
        "title": title,
        "tags": tags,
        "content": content,
        "updated_at": updated_at,
    }


def build_summary(record: Dict[str, Any]) -> Dict[str, Any]:
    """Build lightweight metadata summary (strictly omitting `content`)."""
    content = record.get("content") or ""
    return {
        "id": record["id"],
        "title": record["title"],
        "tags": list(record.get("tags") or []),
        "char_count": len(content),
        "token_estimate": character_store.estimate_text_tokens(content),
        "updated_at": record.get("updated_at") or "",
    }


def build_detail(record: Dict[str, Any]) -> Dict[str, Any]:
    """Build full lorebook view including `content` and token estimate."""
    detail = build_summary(record)
    detail["content"] = record.get("content") or ""
    return detail


def list_lorebooks(data_dir: Path) -> List[Dict[str, Any]]:
    """List all chat lorebooks as lightweight metadata summaries (no `content`)."""
    ldir = lorebooks_dir(data_dir)
    items: List[Dict[str, Any]] = []
    for fp in sorted(ldir.glob("*.json"), key=lambda p: p.name.lower()):
        raw = _read_json(fp, None)
        if not isinstance(raw, dict):
            continue
        rec = _normalize_record(raw, fallback_id=fp.stem)
        items.append(build_summary(rec))
    items.sort(key=lambda x: (x.get("updated_at") or "", x.get("title") or ""), reverse=True)
    return items


def get_lorebook(data_dir: Path, lorebook_id: str) -> Optional[Dict[str, Any]]:
    """Lazy-load a single chat lorebook (including `content`) by ID."""
    key = sanitize_lorebook_id(lorebook_id)
    if not key:
        return None
    direct = lorebooks_dir(data_dir) / f"{key}.json"
    if direct.is_file():
        raw = _read_json(direct, None)
        if isinstance(raw, dict):
            return build_detail(_normalize_record(raw, fallback_id=direct.stem))
    low = key.lower()
    for fp in sorted(lorebooks_dir(data_dir).glob("*.json")):
        if fp.stem.lower() == low:
            raw = _read_json(fp, None)
            if isinstance(raw, dict):
                return build_detail(_normalize_record(raw, fallback_id=fp.stem))
    return None


def resolve_lorebooks(data_dir: Path, lorebook_ids: Optional[List[str]]) -> List[Dict[str, Any]]:
    """
    Resolve an ordered list of chat_lorebook_ids into full lorebook dicts.
    Missing / deleted IDs are safely skipped without error; duplicates are deduplicated.
    """
    if not lorebook_ids:
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for raw_id in lorebook_ids:
        clean_id = sanitize_lorebook_id(str(raw_id or ""))
        if not clean_id:
            continue
        low = clean_id.lower()
        if low in seen:
            continue
        seen.add(low)
        lb = get_lorebook(data_dir, clean_id)
        if lb is not None:
            out.append(lb)
    return out


def save_lorebook(
    data_dir: Path,
    title: str,
    content: str = "",
    tags: Any = None,
    lorebook_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create or update a chat lorebook atomically and return its full detail view."""
    clean_title = character_store.clean_text(title)
    if not clean_title:
        raise ValueError("世界书标题不能为空")
    ldir = lorebooks_dir(data_dir)
    existing_ids = {p.stem.lower() for p in ldir.glob("*.json")}
    lid = sanitize_lorebook_id(lorebook_id or "")
    if not lid:
        lid = slugify_lorebook_id(clean_title, existing_ids=existing_ids)

    now_iso = datetime.datetime.now().strftime("%Y-%m-%dT%H:%M:%S")
    rec = {
        "id": lid,
        "title": clean_title,
        "tags": normalize_tags(tags),
        "content": character_store.clean_text(content),
        "updated_at": now_iso,
    }
    _write_json_atomic(lorebook_file_path(data_dir, lid), rec)
    return build_detail(rec)


def parse_tavern_worldbook_json(
    raw_obj: Dict[str, Any],
    filename: str = "",
) -> Dict[str, Any]:
    """
    Parse a standalone SillyTavern World Info / Lorebook JSON (e.g. {"entries": {"0": {...}}})
    or native chat_lorebook JSON ({"title": ..., "content": ...}) into a single consolidated
    chat lorebook payload: {title, tags, content, entry_count}.

    Handles SillyTavern standalone field conventions:
      - entries as dict ("0", "1", ...) or list
      - disable: true (or enabled: false) -> skipped
      - ordering by (order / insertion_order, displayIndex / display_index, uid / id, index)
      - multi-entry consolidation with `## <comment>` headings
    """
    if not isinstance(raw_obj, dict):
        raise ValueError("世界书 JSON 顶层必须为对象")

    file_stem = character_store.clean_text(Path(filename).stem) if filename else ""

    # Native chat_lorebook JSON format: {"title": ..., "content": ...}
    if "entries" not in raw_obj and "character_book" not in raw_obj and isinstance(raw_obj.get("content"), str):
        title = character_store.clean_text(raw_obj.get("title") or raw_obj.get("name") or file_stem) or "导入的世界书"
        content = character_store.clean_text(raw_obj.get("content"))
        if not content:
            raise ValueError("世界书正文为空")
        tags = normalize_tags(raw_obj.get("tags") or ["导入"])
        return {
            "title": title,
            "tags": tags,
            "content": content,
            "entry_count": 1,
        }

    # Unwrap {"character_book": {...}} if present
    book = raw_obj.get("character_book") if isinstance(raw_obj.get("character_book"), dict) else raw_obj
    raw_entries = book.get("entries")
    if isinstance(raw_entries, dict):
        entries = list(raw_entries.values())
    elif isinstance(raw_entries, list):
        entries = raw_entries
    else:
        raise ValueError("未在 JSON 中找到有效的 entries 世界书条目列表")

    indexed = []
    for idx, entry in enumerate(entries):
        if not isinstance(entry, dict):
            continue
        if entry.get("disable") is True or entry.get("enabled") is False:
            continue
        content = character_store.meaningful_text(entry.get("content"))
        if not content:
            continue
        ext = entry.get("extensions") if isinstance(entry.get("extensions"), dict) else {}
        order_val = entry.get("order")
        if order_val is None:
            order_val = entry.get("insertion_order")
        disp_val = entry.get("displayIndex")
        if disp_val is None:
            disp_val = ext.get("display_index")
        uid_val = entry.get("uid")
        if uid_val is None:
            uid_val = entry.get("id")
        sort_key = (
            int(order_val) if isinstance(order_val, (int, float)) else 100,
            int(disp_val) if isinstance(disp_val, (int, float)) else 999999,
            int(uid_val) if isinstance(uid_val, (int, float)) else 999999,
            idx,
        )
        indexed.append((sort_key, entry))

    if not indexed:
        raise ValueError("世界书中没有已启用的非空条目")

    indexed.sort(key=lambda pair: pair[0])
    multi = len(indexed) > 1
    parts: List[str] = []
    first_comment = ""
    for _, entry in indexed:
        content = character_store.meaningful_text(entry.get("content"))
        comment = character_store.meaningful_text(entry.get("comment") or entry.get("name"))
        if comment and not first_comment:
            first_comment = comment
        if multi and comment and not content.startswith(f"## {comment}") and not content.startswith(f"# {comment}"):
            parts.append(f"## {comment}\n{content}")
        else:
            parts.append(content)

    merged_content = "\n\n".join(parts)
    title = (
        character_store.meaningful_text(book.get("name") or raw_obj.get("title") or raw_obj.get("name"))
        or file_stem
        or first_comment
        or "导入的世界书"
    )
    tags = normalize_tags(raw_obj.get("tags") or ["导入"])
    return {
        "title": title,
        "tags": tags,
        "content": merged_content,
        "entry_count": len(indexed),
    }


def import_tavern_lorebook_json(
    data_dir: Path,
    raw_obj: Dict[str, Any],
    filename: str = "",
    title_override: str = "",
    lorebook_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Parse and persist a SillyTavern standalone lorebook JSON as a Chat Lorebook."""
    parsed = parse_tavern_worldbook_json(raw_obj, filename=filename)
    final_title = character_store.clean_text(title_override) or parsed["title"]
    saved = save_lorebook(
        data_dir=data_dir,
        title=final_title,
        content=parsed["content"],
        tags=parsed["tags"],
        lorebook_id=lorebook_id,
    )
    saved["imported_entry_count"] = parsed["entry_count"]
    return saved


def delete_lorebook(data_dir: Path, lorebook_id: str) -> bool:
    """Delete <PLUGIN_DATA>/chat_lorebooks/<id>.json if present."""
    key = sanitize_lorebook_id(lorebook_id)
    if not key:
        return False
    direct = lorebooks_dir(data_dir) / f"{key}.json"
    if direct.is_file():
        direct.unlink()
        return True
    low = key.lower()
    for fp in sorted(lorebooks_dir(data_dir).glob("*.json")):
        if fp.stem.lower() == low:
            fp.unlink()
            return True
    return False
