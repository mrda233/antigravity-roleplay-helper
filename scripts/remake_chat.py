# -*- coding: utf-8 -*-
"""
antigravity-chat-remake core service & CLI.
Generate seamless, low-token roleplay continuation startup packs (.txt) from:
  - Mode 1 (Native): Local Antigravity conversations (direct raw parsing, Turn-1 asset sniffing)
  - Mode 2 (External): Exported .txt / .md chat logs (including SillyTavern .txt exports)

Pure Python standard library (zero third-party dependencies).
Core service functions (search_conversations, prepare_remake, assemble_remake) are strictly
free of stdout side-effects so they can be imported directly by the stdio MCP server.
"""

import os
import re
import sys
import json
import uuid
import argparse
import datetime
import tempfile

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(SCRIPT_DIR)
TEMPLATE_PATH = os.path.join(REPO_ROOT, 'templates', 'startup_pack.xml.tmpl')
DEFAULT_OUT_DIR = os.path.join(os.path.expanduser('~'), 'Desktop', 'Antigravity_Remakes')

if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from adapters import (  # noqa: E402
    read_text_auto,
    sanitize_filename,
    discover_native_conversations,
    load_native_conversation,
    load_external_corpus,
    classify_asset_file,
    extract_xml_blocks,
    extract_character_id_attr,
    has_startup_pack_xml,
    strip_embedded_guardrails,
    is_chaotic_inline_turn1,
)
from analyzer import (  # noqa: E402
    analyze_style,
    generate_style_rules_text,
    build_compact_brief,
    select_recent_dialogue,
)
import binding_store  # noqa: E402
import character_store  # noqa: E402
import detector  # noqa: E402
import lorebook_store  # noqa: E402
import xml_builder  # noqa: E402


def configure_console_encoding():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            try:
                stream.reconfigure(encoding='utf-8', errors='replace')
            except Exception:
                pass


def _write_json_atomic(path, data):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp"
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _trim_utf8_bytes(text, max_bytes):
    raw = (text or '').encode('utf-8')
    if len(raw) <= max_bytes:
        return text or ''
    if max_bytes <= 4:
        return ''
    suffix = '…'
    sb = len(suffix.encode('utf-8'))
    return raw[:max(0, max_bytes - sb)].decode('utf-8', errors='ignore') + suffix


def build_unclassified_previews(paths, max_files=3, max_lines=10, max_bytes=300):
    """Build strictly capped previews (<= max_files, <= max_bytes each) for unclassified Turn-1 files."""
    previews = []
    for p in (paths or [])[:max_files]:
        try:
            text = read_text_auto(p)
            head = '\n'.join(text.splitlines()[:max_lines]).strip()
            snippet = _trim_utf8_bytes(head, max_bytes)
        except Exception:
            snippet = ''
        previews.append({
            'path': p,
            'name': os.path.basename(p or ''),
            'preview': snippet,
        })
    return previews


def search_conversations(query=None, limit=15):
    """Pure-function search over local Antigravity conversations (zero stdout side-effects)."""
    rows = discover_native_conversations(search_query=query)
    if limit and limit > 0:
        rows = rows[:limit]
    return rows


def _resolve_native_id(conv_id=None, title_query=None):
    """Resolve native conversation UUID. Returns (cid, match_count, matched_title)."""
    if conv_id:
        return conv_id.strip().lower(), 1, None
    if not title_query:
        raise ValueError("Mode 1 requires conv_id (--id) or title query (--title).")
    matches = discover_native_conversations(search_query=title_query)
    if not matches:
        raise ValueError(f"No local Antigravity conversation matched '{title_query}'.")
    return matches[0]['id'], len(matches), matches[0].get('title')


def _resolve_turn1_assets(
    conv_data,
    worldbook=None,
    chat_lorebook=None,
    card=None,
    user_persona=None,
    prev_pack=None,
    character_id=None,
    data_dir=None,
):
    """
    Resolve worldbook, character_card, user_persona, bound character_id, and prev_pack XML using Turn 1 ONLY.
    Priority: explicit args > bound V2 card / prev_pack XML > Turn-1 @ files > chaotic inline Turn 1.
    Example dialogue files are explicitly ignored.
    """
    assets = {
        'worldbook_files': [],
        'card_file': None,
        'user_persona_file': None,
        'prev_pack_file': None,
        'ignored_files': [],
        'unclassified_files': [],
        'inherited_xml': {},
        'inherited_chat_lorebooks': [],
        'chat_lorebook_ids': [],
        'chaotic_turn1_text': '',
        'character_id': None,
        'bound_card_has_content': False,
    }

    # 1. Inspect Turn-1 @-referenced files (only Turn 1!)
    t1_worldbooks = []
    t1_card = None
    t1_user_persona = None
    t1_prev_pack = None

    for fp in conv_data.get('turn1_referenced_files', []):
        cls = classify_asset_file(fp)
        if cls in ('ignored_example', 'ignored_non_text'):
            assets['ignored_files'].append({'path': fp, 'reason': cls})
        elif cls == 'prev_pack':
            t1_prev_pack = fp
        elif cls == 'worldbook':
            t1_worldbooks.append(fp)
        elif cls == 'character_card' and not t1_card:
            t1_card = fp
        elif cls == 'user_persona' and not t1_user_persona:
            t1_user_persona = fp
        elif cls == 'unclassified':
            assets['unclassified_files'].append(fp)

    # 2. Check for previous XML startup pack (explicit prev_pack > Turn-1 @ file > Turn-1 inline XML)
    first_user_text = next((t['content'] for t in conv_data['turns'] if t['role'] == 'user'), '')
    prev_xml = {}
    prev_pack_raw = ''

    if prev_pack:
        p_abs = os.path.abspath(prev_pack)
        assets['prev_pack_file'] = p_abs
        prev_pack_raw = read_text_auto(p_abs)
        prev_xml = extract_xml_blocks(prev_pack_raw)
    elif t1_prev_pack:
        assets['prev_pack_file'] = t1_prev_pack
        prev_pack_raw = read_text_auto(t1_prev_pack)
        prev_xml = extract_xml_blocks(prev_pack_raw)
    elif has_startup_pack_xml(first_user_text):
        prev_pack_raw = first_user_text
        prev_xml = extract_xml_blocks(first_user_text)

    if prev_xml:
        cleaned_prev = {}
        for k, v in prev_xml.items():
            cleaned_prev[k] = strip_embedded_guardrails(k, v)
        if cleaned_prev.get('worldbook'):
            char_wb_only, embedded_chat_lbs = xml_builder.split_worldbook_content(cleaned_prev['worldbook'])
            cleaned_prev['worldbook'] = char_wb_only
            if embedded_chat_lbs:
                assets['inherited_chat_lorebooks'] = embedded_chat_lbs
        assets['inherited_xml'] = cleaned_prev

    # 2.5 Resolve character_id & bound chat_lorebook_ids
    resolved_char_id = (character_id or '').strip() or None
    bound_record = None
    if data_dir is not None and conv_data.get('mode') == 'native':
        bound_record = binding_store.get_binding(data_dir, conv_data.get('source_id'))
    if not resolved_char_id and bound_record and bound_record.get('character_id'):
        resolved_char_id = str(bound_record['character_id']).strip()
    if not resolved_char_id:
        resolved_char_id = extract_character_id_attr(prev_pack_raw) or extract_character_id_attr(first_user_text)

    explicit_chat_lbs = [str(x).strip() for x in (chat_lorebook or []) if str(x).strip()]
    if explicit_chat_lbs:
        assets['chat_lorebook_ids'] = explicit_chat_lbs
    elif bound_record and bound_record.get('chat_lorebook_ids'):
        assets['chat_lorebook_ids'] = list(bound_record['chat_lorebook_ids'])

    assets['character_id'] = resolved_char_id
    if resolved_char_id and data_dir is not None:
        bound_card = character_store.load_card(data_dir, resolved_char_id)
        if bound_card:
            extracted = xml_builder.extract_static_bodies_from_card(bound_card)
            assets['bound_card_has_content'] = bool(extracted.get('character_card_body'))

    # 3. Apply explicit overrides (highest priority)
    explicit_wbs = [os.path.abspath(p) for p in (worldbook or []) if p]
    if explicit_wbs:
        assets['worldbook_files'] = explicit_wbs
    elif t1_worldbooks:
        assets['worldbook_files'] = t1_worldbooks

    if card:
        assets['card_file'] = os.path.abspath(card)
    elif t1_card:
        assets['card_file'] = t1_card

    if user_persona:
        assets['user_persona_file'] = os.path.abspath(user_persona)
    elif t1_user_persona:
        assets['user_persona_file'] = t1_user_persona

    # 4. Detect chaotic inline Turn 1 ONLY if we don't already have a clean card file, XML card, or bound V2 card
    has_clean_card = bool(
        assets['card_file']
        or assets['inherited_xml'].get('character_card')
        or assets['bound_card_has_content']
    )
    if not has_clean_card and is_chaotic_inline_turn1(first_user_text):
        assets['chaotic_turn1_text'] = first_user_text

    return assets


def prepare_remake(
    conv_id=None,
    title=None,
    input_path=None,
    worldbook=None,
    chat_lorebook=None,
    card=None,
    user_persona=None,
    prev_pack=None,
    character_id=None,
    data_dir=None,
    user=None,
    char=None,
    rolling=True,
    recent_turns=2,
    workdir=None,
    max_recent_chars=4200,
    brief_max_bytes=42000,
    brief_max_lines=760,
):
    """
    Pure-function Step 1: parse conversation, analyze style, build dual-capped brief.md,
    isolate heavy inherited XML/lorebooks into inherited_assets.json, and write slim manifest.json.
    Zero stdout side-effects.
    """
    matched_count = 1
    if input_path:
        conv_data = load_external_corpus(
            input_path,
            manual_user=user,
            manual_char=char,
        )
    else:
        cid, matched_count, _ = _resolve_native_id(conv_id=conv_id, title_query=title)
        conv_data = load_native_conversation(cid)
        if user:
            conv_data['user_name'] = user
        if char:
            conv_data['char_name'] = char

    turns = conv_data['turns']
    if not turns:
        raise ValueError("Loaded conversation has 0 messages.")

    user_name = conv_data['user_name']
    char_name = conv_data['char_name']
    rolling = bool(rolling)

    _, resolved_data_dir = detector.get_paths(data_dir=data_dir)
    assets = _resolve_turn1_assets(
        conv_data,
        worldbook=worldbook,
        chat_lorebook=chat_lorebook,
        card=card,
        user_persona=user_persona,
        prev_pack=prev_pack,
        character_id=character_id,
        data_dir=resolved_data_dir,
    )
    stats = analyze_style(turns, user_name=user_name, char_name=char_name)
    style_rules = generate_style_rules_text(stats, char_name=char_name, user_name=user_name)
    recent_dialogue = select_recent_dialogue(
        turns,
        user_name=user_name,
        char_name=char_name,
        speaker_style=conv_data['speaker_style'],
        recent_pairs=recent_turns,
        max_chars=max_recent_chars,
    )
    brief_md = build_compact_brief(
        turns,
        user_name=user_name,
        char_name=char_name,
        stats=stats,
        prev_xml=assets['inherited_xml'],
        rolling=rolling,
        chaotic_turn1_text=assets['chaotic_turn1_text'],
        max_bytes=brief_max_bytes,
        max_lines=brief_max_lines,
    )

    slug = sanitize_filename(conv_data['title'])[:40]
    ts_tag = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    work_dir_abs = os.path.abspath(workdir) if workdir else os.path.join(
        tempfile.gettempdir(), 'antigravity_remake_work', f"{ts_tag}_{slug}"
    )
    os.makedirs(work_dir_abs, exist_ok=True)

    brief_path = os.path.join(work_dir_abs, 'brief.md')
    recent_path = os.path.join(work_dir_abs, 'recent_dialogue.txt')
    style_path = os.path.join(work_dir_abs, 'style_rules.txt')
    manifest_path = os.path.join(work_dir_abs, 'manifest.json')
    inherited_assets_path = os.path.join(work_dir_abs, 'inherited_assets.json')

    with open(brief_path, 'w', encoding='utf-8') as f:
        f.write(brief_md)
    with open(recent_path, 'w', encoding='utf-8') as f:
        f.write(recent_dialogue)
    with open(style_path, 'w', encoding='utf-8') as f:
        f.write(style_rules)

    # Isolate heavy inherited XML & embedded chat lorebooks out of manifest.json
    inherited_payload = {
        'inherited_xml': assets['inherited_xml'],
        'inherited_chat_lorebooks': assets.get('inherited_chat_lorebooks') or [],
    }
    _write_json_atomic(inherited_assets_path, inherited_payload)

    prev_status_chars = len((assets['inherited_xml'].get('current_story_status') or '').strip())
    prev_memory_chars = len((assets['inherited_xml'].get('story_memory') or '').strip())

    manifest = {
        'mode': conv_data['mode'],
        'format': conv_data['format'],
        'source_id': conv_data['source_id'],
        'title': conv_data['title'],
        'user_name': user_name,
        'char_name': char_name,
        'speaker_style': conv_data['speaker_style'],
        'rolling': rolling,
        'total_messages': len(turns),
        'stats': stats,
        'prev_metrics': {
            'status_chars': prev_status_chars,
            'memory_chars': prev_memory_chars,
        },
        'assets': {
            'worldbook_files': assets['worldbook_files'],
            'card_file': assets['card_file'],
            'user_persona_file': assets['user_persona_file'],
            'prev_pack_file': assets['prev_pack_file'],
            'ignored_files': assets['ignored_files'],
            'unclassified_files': assets['unclassified_files'],
            'has_inherited_xml': bool(assets['inherited_xml']),
            'inherited_xml_keys': sorted(assets['inherited_xml'].keys()),
            'needs_chaotic_turn1_strip': bool(assets['chaotic_turn1_text']),
            'character_id': assets.get('character_id'),
            'bound_card_has_content': bool(assets.get('bound_card_has_content')),
            'chat_lorebook_ids': list(assets.get('chat_lorebook_ids') or []),
            'inherited_chat_lorebook_count': len(assets.get('inherited_chat_lorebooks') or []),
            'inherited_chat_lorebook_titles': [
                x.get('title') for x in (assets.get('inherited_chat_lorebooks') or []) if isinstance(x, dict)
            ],
        },
        'files': {
            'brief': brief_path,
            'recent_dialogue': recent_path,
            'style_rules': style_path,
            'manifest': manifest_path,
            'inherited_assets': inherited_assets_path,
        },
    }
    _write_json_atomic(manifest_path, manifest)

    brief_bytes = len(brief_md.encode('utf-8'))
    brief_lines = brief_md.count('\n') + 1 if brief_md else 0

    return {
        'workdir': work_dir_abs,
        'manifest_path': manifest_path,
        'brief_path': brief_path,
        'recent_path': recent_path,
        'style_path': style_path,
        'inherited_assets_path': inherited_assets_path,
        'brief_chars': len(brief_md),
        'brief_bytes': brief_bytes,
        'brief_lines': brief_lines,
        'recent_dialogue_chars': len(recent_dialogue),
        'matched_count': matched_count,
        'manifest': manifest,
        'unclassified_previews': build_unclassified_previews(assets['unclassified_files'], max_files=3, max_lines=10, max_bytes=300),
    }


def parse_summary_payload(summary=None, summary_json_path=None):
    """
    Accept either a dict, a JSON string (tolerating fenced ```json blocks), or a file path.
    Always returns a dict or raises ValueError.
    """
    if summary is not None:
        if isinstance(summary, dict):
            return summary
        if isinstance(summary, str):
            raw = summary.strip()
            if not raw:
                raise ValueError("summary string is empty.")
            # Tolerate markdown code fences if a model accidentally wrapped JSON
            m = re.match(r'^```(?:json)?\s*\n(.*?)\n```\s*$', raw, flags=re.DOTALL | re.I)
            if m:
                raw = m.group(1).strip()
            try:
                parsed = json.loads(raw)
            except Exception as e:
                raise ValueError(f"Invalid summary JSON string: {e}")
            if not isinstance(parsed, dict):
                raise ValueError("summary JSON must decode to an object.")
            return parsed
        raise ValueError("summary must be a JSON object or JSON string.")

    if summary_json_path:
        raw = read_text_auto(summary_json_path)
        if not raw.strip():
            raise ValueError(f"summary_json file is empty or not found: {summary_json_path}")
        try:
            parsed = json.loads(raw)
        except Exception as e:
            raise ValueError(f"Failed to parse summary_json file: {e}")
        if not isinstance(parsed, dict):
            raise ValueError("summary_json file must contain a JSON object.")
        return parsed

    raise ValueError("assemble requires either summary object/string or summary_json_path.")


def _load_inherited_assets(manifest, workdir):
    """Load inherited XML and chat lorebooks from inherited_assets.json (with legacy manifest fallback)."""
    inherited_xml = {}
    inherited_chat_lbs = []

    ia_path = (manifest.get('files') or {}).get('inherited_assets')
    if not ia_path and workdir:
        cand = os.path.join(workdir, 'inherited_assets.json')
        if os.path.isfile(cand):
            ia_path = cand

    if ia_path and os.path.isfile(ia_path):
        try:
            payload = json.loads(read_text_auto(ia_path))
            if isinstance(payload, dict):
                inherited_xml = payload.get('inherited_xml') or {}
                inherited_chat_lbs = payload.get('inherited_chat_lorebooks') or []
                return inherited_xml, inherited_chat_lbs
        except Exception:
            pass

    # Backward compatibility for pre-split manifests
    return (manifest.get('inherited_xml') or {}), list(manifest.get('inherited_chat_lorebooks') or [])


def _unique_output_path(out_dir, base_name, overwrite=False):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, base_name)
    if overwrite or not os.path.exists(path):
        return path
    stem, ext = os.path.splitext(base_name)
    idx = 2
    while True:
        cand = os.path.join(out_dir, f"{stem}_{idx}{ext}")
        if not os.path.exists(cand):
            return cand
        idx += 1


def assemble_remake(
    manifest_path=None,
    workdir=None,
    summary=None,
    summary_json_path=None,
    worldbook=None,
    chat_lorebook=None,
    card=None,
    user_persona=None,
    character_id=None,
    data_dir=None,
    out_dir=None,
    filename=None,
    volume=None,
    overwrite=False,
):
    """
    Pure-function Step 2: validate summary (fatal on empty core fields, soft warnings on bloat),
    persist summary.json if supplied inline, losslessly assemble 6-layer XML startup pack, and
    write output .txt. Zero stdout side-effects.
    """
    resolved_manifest_path = manifest_path
    if not resolved_manifest_path and workdir:
        resolved_manifest_path = os.path.join(os.path.abspath(workdir), 'manifest.json')
    if not resolved_manifest_path or not os.path.isfile(resolved_manifest_path):
        raise ValueError(f"manifest.json not found: {resolved_manifest_path or workdir}")

    work_dir_abs = os.path.dirname(os.path.abspath(resolved_manifest_path))
    manifest = json.loads(read_text_auto(resolved_manifest_path))
    summary_dict = parse_summary_payload(summary=summary, summary_json_path=summary_json_path)

    # Persist inline summary to workdir/summary.json for auditability
    persisted_summary_path = summary_json_path
    if summary is not None:
        persisted_summary_path = os.path.join(work_dir_abs, 'summary.json')
        _write_json_atomic(persisted_summary_path, summary_dict)

    status_body = str(summary_dict.get('current_story_status') or '').strip()
    memory_body = str(summary_dict.get('story_memory') or '').strip()
    wb_note = str(summary_dict.get('worldbook_note') or '').strip()
    cleaned_card = str(summary_dict.get('cleaned_character_card') or '').strip()

    # Fatal structural checks (block only when core dynamic memory is completely missing)
    missing = []
    if not status_body:
        missing.append('current_story_status')
    if not memory_body:
        missing.append('story_memory')
    if missing:
        raise ValueError(f"summary is missing required non-empty field(s): {', '.join(missing)}")

    # Soft quality/bloat warnings (never block output write to avoid costly retry loops)
    warnings = []
    if re.search(r'(?i)\bupsert\b|增量去重', status_body):
        warnings.append("current_story_status contains engineering wording ('Upsert'/'增量去重'); prefer natural narrative heading.")
    if len(memory_body) > 3500:
        warnings.append(f"story_memory is long ({len(memory_body)} chars; recommended ~1000-3000 chars).")
    if len(status_body) > 2500:
        warnings.append(f"current_story_status is long ({len(status_body)} chars; recommended <= 2500 chars).")

    prev_metrics = manifest.get('prev_metrics') or {}
    prev_mem = int(prev_metrics.get('memory_chars') or 0)
    prev_stat = int(prev_metrics.get('status_chars') or 0)
    if prev_mem > 0 and len(memory_body) > int(prev_mem * 1.35) and (len(memory_body) - prev_mem) > 500:
        pct = int(round((len(memory_body) - prev_mem) * 100.0 / prev_mem))
        warnings.append(f"story_memory grew +{pct}% vs previous volume ({prev_mem} -> {len(memory_body)} chars).")
    if prev_stat > 0 and len(status_body) > int(prev_stat * 1.40) and (len(status_body) - prev_stat) > 400:
        pct = int(round((len(status_body) - prev_stat) * 100.0 / prev_stat))
        warnings.append(f"current_story_status grew +{pct}% vs previous volume ({prev_stat} -> {len(status_body)} chars).")

    user_name = manifest['user_name']
    char_name = manifest['char_name']
    inherited, inherited_chat_lbs_file = _load_inherited_assets(manifest, work_dir_abs)
    _, resolved_data_dir = detector.get_paths(data_dir=data_dir)

    resolved_char_id = (
        (character_id or '').strip()
        or (manifest.get('assets') or {}).get('character_id')
        or None
    )
    bound_static = {}
    if resolved_char_id:
        bound_card = character_store.load_card(resolved_data_dir, resolved_char_id)
        if bound_card:
            bound_static = xml_builder.extract_static_bodies_from_card(bound_card)

    # Worldbook resolution (explicit override > manifest files > bound V2 card > inherited XML char lorebook)
    explicit_wbs = [os.path.abspath(p) for p in (worldbook or []) if p]
    manifest_wbs = (manifest.get('assets') or {}).get('worldbook_files') or []
    inherited_wb_raw = inherited.get('worldbook', '')
    inherited_char_wb, inherited_inline_chat_lbs = xml_builder.split_worldbook_content(inherited_wb_raw)
    if explicit_wbs:
        wb_body = "\n\n".join(read_text_auto(p).strip() for p in explicit_wbs if read_text_auto(p).strip())
        wb_source = 'explicit'
    elif manifest_wbs:
        wb_body = "\n\n".join(read_text_auto(p).strip() for p in manifest_wbs if read_text_auto(p).strip())
        wb_source = 'turn1_file'
    elif bound_static.get('worldbook_body'):
        wb_body = bound_static['worldbook_body']
        wb_source = 'bound_v2_card'
    elif inherited_char_wb:
        wb_body = inherited_char_wb
        wb_source = 'inherited_xml'
    else:
        wb_body = ''
        wb_source = 'none'

    # Chat Lorebook resolution
    explicit_chat_lb_ids = [str(x).strip() for x in (chat_lorebook or []) if str(x).strip()]
    bound_chat_lb_ids = []
    if manifest.get('mode') == 'native' and manifest.get('source_id'):
        live_binding = binding_store.get_binding(resolved_data_dir, manifest.get('source_id'))
        if live_binding and live_binding.get('chat_lorebook_ids'):
            bound_chat_lb_ids = list(live_binding['chat_lorebook_ids'])
    manifest_chat_lb_ids = list((manifest.get('assets') or {}).get('chat_lorebook_ids') or [])
    inherited_chat_lbs = list(inherited_chat_lbs_file or []) or inherited_inline_chat_lbs

    if explicit_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(resolved_data_dir, explicit_chat_lb_ids)
    elif bound_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(resolved_data_dir, bound_chat_lb_ids)
    elif manifest_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(resolved_data_dir, manifest_chat_lb_ids)
    elif inherited_chat_lbs:
        chat_lorebooks = inherited_chat_lbs
    else:
        chat_lorebooks = []

    # User persona resolution
    up_file = os.path.abspath(user_persona) if user_persona else (manifest.get('assets') or {}).get('user_persona_file')
    if up_file:
        up_body = read_text_auto(up_file).strip()
        up_source = 'file'
    elif inherited.get('user_persona'):
        up_body = inherited.get('user_persona', '').strip()
        up_source = 'inherited_xml'
    else:
        up_body = ''
        up_source = 'none'

    # Character card resolution
    card_file = os.path.abspath(card) if card else (manifest.get('assets') or {}).get('card_file')
    if card_file:
        card_body = read_text_auto(card_file).strip()
        card_source = 'file'
    elif bound_static.get('character_card_body'):
        card_body = bound_static['character_card_body']
        card_source = 'bound_v2_card'
    elif inherited.get('character_card'):
        card_body = inherited['character_card'].strip()
        card_source = 'inherited_xml'
    else:
        card_body = cleaned_card
        card_source = 'cleaned_turn1' if card_body else 'none'

    if (manifest.get('assets') or {}).get('needs_chaotic_turn1_strip') and not card_body:
        warnings.append("needs_chaotic_turn1_strip was true but cleaned_character_card was empty; output has no <character_card>.")

    # Style rules & verbatim recent dialogue
    style_rules = (
        str(summary_dict.get('style_rules_override') or '').strip()
        or read_text_auto(manifest['files']['style_rules']).strip()
    )
    recent_dialogue = read_text_auto(manifest['files']['recent_dialogue']).strip()

    final_text = xml_builder.build_volume2_pack(
        char_name=char_name,
        user_name=user_name,
        worldbook_body=wb_body,
        worldbook_note=wb_note,
        user_persona_body=up_body,
        character_card_body=card_body,
        current_story_status=status_body,
        story_memory=memory_body,
        style_rules=style_rules,
        recent_dialogue=recent_dialogue,
        character_id=resolved_char_id,
        template_path=TEMPLATE_PATH,
        chat_lorebooks=chat_lorebooks,
    )

    resolved_out_dir = os.path.abspath(out_dir) if out_dir else DEFAULT_OUT_DIR
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    if filename:
        fname = filename if filename.lower().endswith('.txt') else f"{filename}.txt"
    else:
        vol_suffix = f"_{sanitize_filename(volume)}" if volume else "_remake"
        fname = f"{today}_{sanitize_filename(manifest['title'])}{vol_suffix}.txt"

    out_path = _unique_output_path(resolved_out_dir, fname, overwrite=bool(overwrite))
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(final_text)

    total_chars = len(final_text)
    total_bytes = len(final_text.encode('utf-8'))
    est_tokens = int(total_chars * 0.75)

    return {
        'output_path': out_path,
        'summary_path': persisted_summary_path,
        'total_chars': total_chars,
        'total_bytes': total_bytes,
        'est_tokens': est_tokens,
        'character_id': resolved_char_id,
        'title': manifest.get('title'),
        'rolling': bool(manifest.get('rolling', True)),
        'stats': manifest.get('stats') or {},
        'metrics': {
            'status_chars': len(status_body),
            'memory_chars': len(memory_body),
            'recent_dialogue_chars': len(recent_dialogue),
            'prev_status_chars': prev_stat,
            'prev_memory_chars': prev_mem,
        },
        'sources': {
            'worldbook': wb_source,
            'chat_lorebooks': [x.get('title') or x.get('id') for x in chat_lorebooks],
            'character_card': card_source,
            'user_persona': up_source,
            'ignored_count': len((manifest.get('assets') or {}).get('ignored_files') or []),
        },
        'warnings': warnings,
    }


# ---------------------------------------------------------------------------
# Thin CLI wrappers (preserve backward compatibility with run_remake.ps1)
# ---------------------------------------------------------------------------

def cmd_list(search_query=None):
    rows = search_conversations(query=search_query, limit=0)
    if not rows:
        if search_query:
            print(f"No Antigravity conversations matching '{search_query}'.")
        else:
            print("No local Antigravity conversations found.")
        return 0

    suffix = f" matching '{search_query}'" if search_query else ""
    print(f"Found {len(rows)} conversation(s){suffix}:\n")
    print(f"{'UUID':<36} | {'Updated':<16} | {'Project':<16} | Title")
    print(f"{'-' * 36}-+-{'-' * 16}-+-{'-' * 16}-+-{'-' * 30}")
    for r in rows:
        proj = r['project'] if len(r['project']) <= 16 else r['project'][:15] + '…'
        print(f"{r['id']:<36} | {r['updated']:<16} | {proj:<16} | {r['title']}")
    return 0


def cmd_prepare(args):
    res = prepare_remake(
        conv_id=args.id,
        title=args.title,
        input_path=args.input,
        worldbook=args.worldbook,
        chat_lorebook=getattr(args, 'chat_lorebook', None),
        card=args.card,
        user_persona=args.user_persona,
        prev_pack=args.prev_pack,
        character_id=getattr(args, 'character_id', None),
        data_dir=getattr(args, 'data_dir', None),
        user=args.user,
        char=args.char,
        rolling=args.rolling,
        recent_turns=args.recent_turns,
        workdir=args.workdir,
        max_recent_chars=getattr(args, 'max_recent_chars', 4200),
    )
    manifest = res['manifest']
    stats = manifest['stats']
    assets = manifest['assets']

    if res['matched_count'] > 1 and args.title:
        print(f"[Info] Multiple matches ({res['matched_count']}) for '{args.title}', picking newest: {manifest['title']} ({manifest['source_id']})")
    print("=== PREPARE COMPLETE ===")
    print(f"Mode        : {manifest['mode']} ({manifest['format']})")
    print(f"Title       : {manifest['title']}")
    print(f"Speakers    : User='{manifest['user_name']}' | Char='{manifest['char_name']}'")
    print(f"Rolling     : {'ON (merge & compress old memory)' if manifest['rolling'] else 'OFF (current volume only)'}")
    print(
        f"Style Stats : median={stats['char_median']} chars (target {stats['target_min']}-{stats['target_max']}), "
        f"paras={stats['para_median']}, dial={int(stats['dialogue_ratio']*100)}%, "
        f"POV={stats['pov']}, fmt={stats['narration_format']}"
    )
    wb_label = (
        assets['worldbook_files']
        or ('<bound V2 card>' if assets.get('character_id') else ('<inherited from prev XML>' if 'worldbook' in assets.get('inherited_xml_keys', []) else 'None'))
    )
    print(f"Worldbooks  : {wb_label}")
    if assets.get('chat_lorebook_ids') or assets.get('inherited_chat_lorebook_titles'):
        clb_desc = assets['chat_lorebook_ids'] if assets.get('chat_lorebook_ids') else assets['inherited_chat_lorebook_titles']
        print(f"Chat Lore   : {clb_desc}")
    card_label = (
        assets['card_file']
        or (f"<bound V2 card: {assets['character_id']}>" if assets.get('bound_card_has_content') else (
            '<inherited from prev XML>' if 'character_card' in assets.get('inherited_xml_keys', []) else (
                '<needs chaotic Turn-1 strip>' if assets.get('needs_chaotic_turn1_strip') else 'None'
            )
        ))
    )
    print(f"Char Card   : {card_label}")
    if assets.get('character_id'):
        print(f"Character ID: {assets['character_id']}")
    up_label = assets['user_persona_file'] or ('<inherited from prev XML>' if 'user_persona' in assets.get('inherited_xml_keys', []) else 'None')
    print(f"User Persona: {up_label}")
    if assets['ignored_files']:
        print(f"Ignored     : {[x['path'] for x in assets['ignored_files']]}")
    if assets['unclassified_files']:
        print(f"Unclassified: {assets['unclassified_files']}  <-- inspect head & pass explicitly to --assemble if needed")
    print(f"\nManifest    : {res['manifest_path']}")
    print(f"Brief ({res['brief_chars']} chars, {res['brief_bytes']} B, {res['brief_lines']} lines): {res['brief_path']}")
    print(f"Recent ({res['recent_dialogue_chars']} chars): {res['recent_path']}")
    print(f"Style Rules : {res['style_path']}")
    return 0


def cmd_assemble(args):
    res = assemble_remake(
        manifest_path=args.manifest,
        summary_json_path=args.summary_json,
        worldbook=args.worldbook,
        chat_lorebook=getattr(args, 'chat_lorebook', None),
        card=args.card,
        user_persona=args.user_persona,
        character_id=getattr(args, 'character_id', None),
        data_dir=getattr(args, 'data_dir', None),
        out_dir=args.out,
        filename=args.filename,
        volume=args.volume,
        overwrite=args.overwrite,
    )
    print("=== ASSEMBLE COMPLETE ===")
    print(f"Output File : {res['output_path']}")
    print(f"Total Chars : {res['total_chars']} chars (~{res['est_tokens']} tokens)")
    if res.get('character_id'):
        print(f"Character ID: {res['character_id']}")
    for w in res.get('warnings') or []:
        print(f"[Warning] {w}")
    return 0


def build_parser():
    parser = argparse.ArgumentParser(
        description="antigravity-chat-remake: Generate seamless RP continuation startup packs (.txt)."
    )
    parser.add_argument('--list', action='store_true', help='List all local Antigravity conversations.')
    parser.add_argument('--search', type=str, help='Search local Antigravity conversations by keyword.')

    parser.add_argument('--prepare', action='store_true', help='Step 1: Parse chat, compute style stats, and build compact brief.')
    parser.add_argument('--assemble', action='store_true', help='Step 2: Losslessly assemble final startup pack .txt from manifest + LLM summary JSON.')

    # Mode 1 / Mode 2 input selectors
    parser.add_argument('--id', type=str, help='Mode 1: Antigravity conversation UUID.')
    parser.add_argument('--title', type=str, help='Mode 1: Antigravity conversation title keyword.')
    parser.add_argument('--input', type=str, help='Mode 2: External .txt or .md chat log path.')

    # Asset overrides (shared by prepare & assemble)
    parser.add_argument('--worldbook', action='append', help='Explicit worldbook .txt/.md path (repeatable).')
    parser.add_argument('--chat-lorebook', action='append', help='Explicit chat lorebook ID in PLUGIN_DATA (repeatable).')
    parser.add_argument('--card', type=str, help='Explicit character card .txt/.md path.')
    parser.add_argument('--user-persona', type=str, help='Explicit user persona .txt/.md path.')
    parser.add_argument('--prev-pack', type=str, help='Explicit previous startup pack .txt for rolling memory.')
    parser.add_argument('--character-id', type=str, help='Optional Chara Card V2 character_id in PLUGIN_DATA.')
    parser.add_argument('--data-dir', type=str, help='Optional override for plugin data directory.')

    # Options
    parser.add_argument('--user', type=str, help='Manual user/protagonist name override.')
    parser.add_argument('--char', type=str, help='Manual AI character name override.')
    parser.add_argument('--rolling', dest='rolling', action='store_true', default=True, help='Enable infinite rolling memory merge (default: ON).')
    parser.add_argument('--no-rolling', dest='rolling', action='store_false', help='Disable rolling old memory; summarize only current volume.')
    parser.add_argument('--recent-turns', type=int, default=2, help='Number of clean tail User+AI pairs to preserve verbatim (default: 2).')
    parser.add_argument('--max-recent-chars', type=int, default=4200, help='Soft char cap for multi-pair recent_dialogue before stepping back to final 1 pair (default: 4200).')
    parser.add_argument('--workdir', type=str, help='Working directory for intermediate manifest/brief files.')

    # Assemble-specific args
    parser.add_argument('--manifest', type=str, help='Path to manifest.json produced by --prepare.')
    parser.add_argument('--summary-json', type=str, help='Path to summary.json authored by the Agent.')
    parser.add_argument('--out', type=str, help=f'Output directory (default: {DEFAULT_OUT_DIR}).')
    parser.add_argument('--filename', type=str, help='Custom output filename.')
    parser.add_argument('--volume', type=str, help='Optional volume label suffix (e.g. 第二卷启动包).')
    parser.add_argument('--overwrite', action='store_true', help='Overwrite existing output file instead of auto-numbering.')

    return parser


def main():
    configure_console_encoding()
    parser = build_parser()
    args = parser.parse_args()

    if args.list:
        return cmd_list()
    if args.search:
        return cmd_list(search_query=args.search)
    if args.prepare:
        return cmd_prepare(args)
    if args.assemble:
        if not args.manifest or not args.summary_json:
            parser.error("--assemble requires --manifest and --summary-json.")
        return cmd_assemble(args)

    parser.print_help()
    return 0


if __name__ == '__main__':
    sys.exit(main())
