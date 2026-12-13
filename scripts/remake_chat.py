# -*- coding: utf-8 -*-
"""
antigravity-chat-remake CLI
Generate seamless, low-token roleplay continuation startup packs (.txt) from:
  - Mode 1 (Native): Local Antigravity conversations (direct raw parsing, Turn-1 asset sniffing)
  - Mode 2 (External): Exported .txt / .md chat logs (including SillyTavern .txt exports)

Pure Python standard library (zero third-party dependencies).
"""

import os
import sys
import json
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


def cmd_list(search_query=None):
    rows = discover_native_conversations(search_query=search_query)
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


def _resolve_native_id(conv_id=None, title_query=None):
    if conv_id:
        return conv_id.strip().lower()
    if not title_query:
        raise ValueError("Mode 1 requires --id <uuid> or --title <keyword>.")
    matches = discover_native_conversations(search_query=title_query)
    if not matches:
        raise ValueError(f"No local Antigravity conversation matched '{title_query}'.")
    if len(matches) > 1:
        print(f"[Info] Multiple matches for '{title_query}', picking newest: {matches[0]['title']} ({matches[0]['id']})")
    return matches[0]['id']


def _resolve_turn1_assets(conv_data, args, data_dir=None):
    """
    Resolve worldbook, character_card, user_persona, bound character_id, and prev_pack XML using Turn 1 ONLY.
    Priority: explicit CLI args > bound V2 card / prev_pack XML > Turn-1 @ files > chaotic inline Turn 1.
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

    # 2. Check for previous XML startup pack (explicit --prev-pack > Turn-1 @ file > Turn-1 inline XML)
    first_user_text = next((t['content'] for t in conv_data['turns'] if t['role'] == 'user'), '')
    prev_xml = {}
    prev_pack_raw = ''

    if args.prev_pack:
        p_abs = os.path.abspath(args.prev_pack)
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
    resolved_char_id = (getattr(args, 'character_id', None) or '').strip() or None
    bound_record = None
    if data_dir is not None and conv_data.get('mode') == 'native':
        bound_record = binding_store.get_binding(data_dir, conv_data.get('source_id'))
    if not resolved_char_id and bound_record and bound_record.get('character_id'):
        resolved_char_id = str(bound_record['character_id']).strip()
    if not resolved_char_id:
        resolved_char_id = extract_character_id_attr(prev_pack_raw) or extract_character_id_attr(first_user_text)

    explicit_chat_lbs = [str(x).strip() for x in (getattr(args, 'chat_lorebook', None) or []) if str(x).strip()]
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

    # 3. Apply explicit CLI overrides (highest priority)
    explicit_wbs = [os.path.abspath(p) for p in (args.worldbook or []) if p]
    if explicit_wbs:
        assets['worldbook_files'] = explicit_wbs
    elif t1_worldbooks:
        assets['worldbook_files'] = t1_worldbooks

    if args.card:
        assets['card_file'] = os.path.abspath(args.card)
    elif t1_card:
        assets['card_file'] = t1_card

    if args.user_persona:
        assets['user_persona_file'] = os.path.abspath(args.user_persona)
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


def cmd_prepare(args):
    if args.input:
        conv_data = load_external_corpus(
            args.input,
            manual_user=args.user,
            manual_char=args.char,
        )
    else:
        cid = _resolve_native_id(conv_id=args.id, title_query=args.title)
        conv_data = load_native_conversation(cid)
        if args.user:
            conv_data['user_name'] = args.user
        if args.char:
            conv_data['char_name'] = args.char

    turns = conv_data['turns']
    if not turns:
        raise ValueError("Loaded conversation has 0 messages.")

    user_name = conv_data['user_name']
    char_name = conv_data['char_name']
    rolling = args.rolling

    _, data_dir = detector.get_paths(data_dir=getattr(args, 'data_dir', None))
    assets = _resolve_turn1_assets(conv_data, args, data_dir=data_dir)
    stats = analyze_style(turns, user_name=user_name, char_name=char_name)
    style_rules = generate_style_rules_text(stats, char_name=char_name, user_name=user_name)
    recent_dialogue = select_recent_dialogue(
        turns,
        user_name=user_name,
        char_name=char_name,
        speaker_style=conv_data['speaker_style'],
        recent_pairs=args.recent_turns,
    )
    brief_md = build_compact_brief(
        turns,
        user_name=user_name,
        char_name=char_name,
        stats=stats,
        prev_xml=assets['inherited_xml'],
        rolling=rolling,
        chaotic_turn1_text=assets['chaotic_turn1_text'],
    )

    slug = sanitize_filename(conv_data['title'])[:40]
    ts_tag = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    workdir = os.path.abspath(args.workdir) if args.workdir else os.path.join(
        tempfile.gettempdir(), 'antigravity_remake_work', f"{ts_tag}_{slug}"
    )
    os.makedirs(workdir, exist_ok=True)

    brief_path = os.path.join(workdir, 'brief.md')
    recent_path = os.path.join(workdir, 'recent_dialogue.txt')
    style_path = os.path.join(workdir, 'style_rules.txt')
    manifest_path = os.path.join(workdir, 'manifest.json')

    with open(brief_path, 'w', encoding='utf-8') as f:
        f.write(brief_md)
    with open(recent_path, 'w', encoding='utf-8') as f:
        f.write(recent_dialogue)
    with open(style_path, 'w', encoding='utf-8') as f:
        f.write(style_rules)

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
        },
        'inherited_xml': assets['inherited_xml'],
        'inherited_chat_lorebooks': assets.get('inherited_chat_lorebooks') or [],
        'files': {
            'brief': brief_path,
            'recent_dialogue': recent_path,
            'style_rules': style_path,
            'manifest': manifest_path,
        },
    }
    with open(manifest_path, 'w', encoding='utf-8') as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    print("=== PREPARE COMPLETE ===")
    print(f"Mode        : {manifest['mode']} ({manifest['format']})")
    print(f"Title       : {manifest['title']}")
    print(f"Speakers    : User='{user_name}' | Char='{char_name}'")
    print(f"Rolling     : {'ON (merge & compress old memory)' if rolling else 'OFF (current volume only)'}")
    print(
        f"Style Stats : median={stats['char_median']} chars (target {stats['target_min']}-{stats['target_max']}), "
        f"paras={stats['para_median']}, dial={int(stats['dialogue_ratio']*100)}%, "
        f"POV={stats['pov']}, fmt={stats['narration_format']}"
    )
    print(f"Worldbooks  : {assets['worldbook_files'] or ('<bound V2 card>' if assets.get('character_id') else ('<inherited from prev XML>' if assets['inherited_xml'].get('worldbook') else 'None'))}")
    if assets.get('chat_lorebook_ids') or assets.get('inherited_chat_lorebooks'):
        clb_desc = assets['chat_lorebook_ids'] if assets.get('chat_lorebook_ids') else [x.get('title') for x in assets['inherited_chat_lorebooks']]
        print(f"Chat Lore   : {clb_desc}")
    print(f"Char Card   : {assets['card_file'] or ('<bound V2 card: ' + assets['character_id'] + '>' if assets.get('bound_card_has_content') else ('<inherited from prev XML>' if assets['inherited_xml'].get('character_card') else ('<needs chaotic Turn-1 strip>' if assets['chaotic_turn1_text'] else 'None')))}")
    if assets.get('character_id'):
        print(f"Character ID: {assets['character_id']}")
    print(f"User Persona: {assets['user_persona_file'] or ('<inherited from prev XML>' if assets['inherited_xml'].get('user_persona') else 'None')}")
    if assets['ignored_files']:
        print(f"Ignored     : {[x['path'] for x in assets['ignored_files']]}")
    if assets['unclassified_files']:
        print(f"Unclassified: {assets['unclassified_files']}  <-- inspect head & pass explicitly to --assemble if needed")
    print(f"\nManifest    : {manifest_path}")
    print(f"Brief ({len(brief_md)} chars): {brief_path}")
    print(f"Recent ({len(recent_dialogue)} chars): {recent_path}")
    print(f"Style Rules : {style_path}")
    return 0


def _build_section(tag, header_lines, body):
    body_clean = (body or '').strip()
    if not body_clean:
        return ""
    header = "\n".join(line for line in header_lines if line)
    if header:
        return f"\n<{tag}>\n{header}\n\n{body_clean}\n</{tag}>\n"
    return f"\n<{tag}>\n{body_clean}\n</{tag}>\n"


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


def cmd_assemble(args):
    manifest = json.loads(read_text_auto(args.manifest))
    summary = json.loads(read_text_auto(args.summary_json))

    user_name = manifest['user_name']
    char_name = manifest['char_name']
    inherited = manifest.get('inherited_xml') or {}
    _, data_dir = detector.get_paths(data_dir=getattr(args, 'data_dir', None))

    character_id = (
        (getattr(args, 'character_id', None) or '').strip()
        or (manifest.get('assets') or {}).get('character_id')
        or None
    )
    bound_static = {}
    if character_id:
        bound_card = character_store.load_card(data_dir, character_id)
        if bound_card:
            bound_static = xml_builder.extract_static_bodies_from_card(bound_card)

    # Worldbook resolution (CLI override > manifest files > bound V2 card > inherited XML char lorebook)
    explicit_wbs = [os.path.abspath(p) for p in (args.worldbook or []) if p]
    manifest_wbs = manifest['assets'].get('worldbook_files') or []
    inherited_wb_raw = inherited.get('worldbook', '')
    inherited_char_wb, inherited_inline_chat_lbs = xml_builder.split_worldbook_content(inherited_wb_raw)
    if explicit_wbs:
        wb_body = "\n\n".join(read_text_auto(p).strip() for p in explicit_wbs if read_text_auto(p).strip())
    elif manifest_wbs:
        wb_body = "\n\n".join(read_text_auto(p).strip() for p in manifest_wbs if read_text_auto(p).strip())
    elif bound_static.get('worldbook_body'):
        wb_body = bound_static['worldbook_body']
    else:
        wb_body = inherited_char_wb

    wb_note = (summary.get('worldbook_note') or '').strip()

    # Chat Lorebook resolution:
    #   1. Explicit CLI --chat-lorebook IDs
    #   2. Live conversation binding chat_lorebook_ids (or manifest chat_lorebook_ids)
    #   3. Fallback to lossless Turn-1 embedded <chat_lorebook> blocks when unbound
    explicit_chat_lb_ids = [str(x).strip() for x in (getattr(args, 'chat_lorebook', None) or []) if str(x).strip()]
    bound_chat_lb_ids = []
    if manifest.get('mode') == 'native' and manifest.get('source_id'):
        live_binding = binding_store.get_binding(data_dir, manifest.get('source_id'))
        if live_binding and live_binding.get('chat_lorebook_ids'):
            bound_chat_lb_ids = list(live_binding['chat_lorebook_ids'])
    manifest_chat_lb_ids = list((manifest.get('assets') or {}).get('chat_lorebook_ids') or [])
    inherited_chat_lbs = list(manifest.get('inherited_chat_lorebooks') or []) or inherited_inline_chat_lbs

    if explicit_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(data_dir, explicit_chat_lb_ids)
    elif bound_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(data_dir, bound_chat_lb_ids)
    elif manifest_chat_lb_ids:
        chat_lorebooks = lorebook_store.resolve_lorebooks(data_dir, manifest_chat_lb_ids)
    elif inherited_chat_lbs:
        chat_lorebooks = inherited_chat_lbs
    else:
        chat_lorebooks = []

    # User persona resolution
    up_file = os.path.abspath(args.user_persona) if args.user_persona else manifest['assets'].get('user_persona_file')
    up_body = read_text_auto(up_file).strip() if up_file else inherited.get('user_persona', '')

    # Character card resolution (CLI override > manifest card file > bound V2 card > inherited XML > LLM cleaned_character_card)
    card_file = os.path.abspath(args.card) if args.card else manifest['assets'].get('card_file')
    if card_file:
        card_body = read_text_auto(card_file).strip()
    elif bound_static.get('character_card_body'):
        card_body = bound_static['character_card_body']
    elif inherited.get('character_card'):
        card_body = inherited['character_card'].strip()
    else:
        card_body = (summary.get('cleaned_character_card') or '').strip()

    # Dynamic sections from LLM summary JSON
    status_body = (summary.get('current_story_status') or '').strip()
    memory_body = (summary.get('story_memory') or '').strip()

    # Style rules & verbatim recent dialogue
    style_rules = (summary.get('style_rules_override') or '').strip() or read_text_auto(manifest['files']['style_rules']).strip()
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
        character_id=character_id,
        template_path=TEMPLATE_PATH,
        chat_lorebooks=chat_lorebooks,
    )

    out_dir = os.path.abspath(args.out) if args.out else DEFAULT_OUT_DIR
    today = datetime.datetime.now().strftime('%Y-%m-%d')
    if args.filename:
        fname = args.filename if args.filename.lower().endswith('.txt') else f"{args.filename}.txt"
    else:
        vol_suffix = f"_{sanitize_filename(args.volume)}" if args.volume else "_remake"
        fname = f"{today}_{sanitize_filename(manifest['title'])}{vol_suffix}.txt"

    out_path = _unique_output_path(out_dir, fname, overwrite=args.overwrite)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(final_text)

    est_tokens = int(len(final_text) * 0.75)
    print("=== ASSEMBLE COMPLETE ===")
    print(f"Output File : {out_path}")
    print(f"Total Chars : {len(final_text)} chars (~{est_tokens} tokens)")
    if character_id:
        print(f"Character ID: {character_id}")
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
