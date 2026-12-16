# -*- coding: utf-8 -*-
"""
Adapters for loading roleplay conversations from:
  - Mode 1 (Native): Antigravity local conversation logs (.db + transcript_full.jsonl)
  - Mode 2 (External): Exported .txt / .md logs (Antigravity novel TXT, SillyTavern TXT,
    Markdown chat exports, and generic colon-prefixed chat logs)

Pure Python standard library (zero third-party dependencies).
"""

import os
import re
import json
import sqlite3
import datetime
from collections import Counter
from urllib.parse import unquote

# Antigravity local paths
BASE_DIR = os.path.expanduser(r'~/.gemini')
ANTIGRAVITY_DIR = os.path.join(BASE_DIR, 'antigravity')
BRAIN_DIR = os.path.join(ANTIGRAVITY_DIR, 'brain')
CONV_DIR = os.path.join(ANTIGRAVITY_DIR, 'conversations')
PROJECTS_DIR = os.path.join(BASE_DIR, 'config', 'projects')
PB_PATH = os.path.join(ANTIGRAVITY_DIR, 'agyhub_summaries_proto.pb')

UUID_RE = re.compile(r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$', re.I)
IMAGE_EXTS = ('.png', '.jpg', '.jpeg', '.webp', '.gif', '.bmp')
TEXT_EXTS = ('.txt', '.md', '.markdown', '.xml')

XML_PACK_TAGS = (
    'worldbook',
    'user_persona',
    'character_card',
    'current_story_status',
    'story_memory',
    'style_and_length_rules',
    'recent_dialogue',
)

SYSTEM_LOG_LINE_PATTERNS = [
    re.compile(r'^\s*\[(?:Notice|System|SYSTEM|Message|DEBUG|INFO|WARNING|ERROR)\b.*$', re.I),
    re.compile(r'^\s*Created At:\s*\d{4}-\d{2}-\d{2}T.*$'),
    re.compile(r'^\s*Completed At:\s*\d{4}-\d{2}-\d{2}T.*$'),
    re.compile(r'^\s*Command exited with code\s+-?\d+.*$'),
    re.compile(r'^\s*Task id\s+"[^"]+"\s+finished.*$', re.I),
    re.compile(r'^\s*Tool (?:call|output|result|is running as a background task).*$', re.I),
    re.compile(r'^\s*Log:\s*file:///.*$', re.I),
]

NAME_STOPWORDS = {
    '角色', '名称', '名字', '姓名', '用户', '玩家', '主角', '助手', '系统',
    '模型', '女孩', '女生', '男孩', '男生', '女友', '女朋友', '男友', '男朋友',
    '人物', '对象', '自己', '大家', '我们', '你们', '他们', '她们', '别人',
    '什么', '那个', '这个', '一个', '一位', '所有', '这样', '那样', '人家',
    'ai', 'model', 'user', 'assistant', 'antigravity', 'character', 'persona',
    'system', 'narrator', '旁白', '系统',
}


# ---------------------------------------------------------------------------
# Encoding & basic text helpers
# ---------------------------------------------------------------------------

def read_text_auto(path):
    """Read local text file handling UTF-8 BOM, UTF-8, and GB18030 gracefully."""
    if not path or not os.path.isfile(path):
        return ""
    with open(path, 'rb') as f:
        raw = f.read()
    for enc in ('utf-8-sig', 'utf-8', 'gb18030'):
        try:
            return raw.decode(enc).replace('\r\n', '\n').replace('\r', '\n')
        except UnicodeDecodeError:
            continue
    return raw.decode('utf-8', errors='replace').replace('\r\n', '\n').replace('\r', '\n')


def sanitize_filename(name):
    cleaned = re.sub(r'[\\/:*?"<>|\r\n\t]', '_', name or '')
    cleaned = re.sub(r'\s+', ' ', cleaned).strip()
    return cleaned[:80] if cleaned else 'Untitled'


def normalize_speaker_key(name):
    """Normalize speaker names for tolerant matching (ignores spaces & case, e.g. 'Alice Smith' == 'alicesmith')."""
    if not name:
        return ""
    return re.sub(r'[\s\u3000]+', '', name).strip().lower()


def normalize_local_path(raw_path):
    if not raw_path:
        return ""
    p = raw_path.strip().strip('"\'<>()[]')
    if p.lower().startswith('file:///'):
        p = unquote(p[8:])
        if os.name != 'nt' and not p.startswith('/'):
            p = '/' + p
    elif p.lower().startswith('file://'):
        p = unquote(p[7:])
    p = p.split('?')[0].split('#')[0]
    return os.path.normpath(p)


def clean_message_content(text, strip_think=True):
    """Remove <think>/<thought> blocks, system wrappers, and export dividers."""
    if not text:
        return ""
    s = text.replace('\r\n', '\n').replace('\r', '\n')

    if strip_think:
        for tag in ('think', 'thought', 'thinking', 'reasoning'):
            s = re.sub(r'<' + tag + r'\b[^>]*>.*?</' + tag + r'>', '', s, flags=re.DOTALL | re.I)
        s = re.sub(r'<think\b[^>]*>.*$', '', s, flags=re.DOTALL | re.I)
        s = re.sub(
            r'<details\b[^>]*>\s*<summary\b[^>]*>\s*(?:Thought|Thinking|思考过程|思考)[^<]*</summary>.*?</details>',
            '',
            s,
            flags=re.DOTALL | re.I,
        )

    for tag in (
        'SYSTEM_MESSAGE',
        'ADDITIONAL_METADATA',
        'USER_SETTINGS_CHANGE',
        'EPHEMERAL_MESSAGE',
        'user_information',
    ):
        s = re.sub(r'<' + tag + r'\b[^>]*>.*?</' + tag + r'>', '', s, flags=re.DOTALL | re.I)
    s = re.sub(r'</?USER_REQUEST>', '', s, flags=re.I)
    s = re.sub(r'<RULE\[[^\]]*\]>.*?</RULE\[[^\]]*\]>', '', s, flags=re.DOTALL | re.I)

    filtered = []
    for line in s.split('\n'):
        if any(pat.match(line) for pat in SYSTEM_LOG_LINE_PATTERNS):
            continue
        filtered.append(line)
    s = '\n'.join(filtered)

    # Strip novel-export trailing chapter dividers and turn dot dividers
    s = re.sub(r'\n+第\s*\d+\s*章[^\n]*\n[-=]{3,}\s*$', '', s).strip()
    s = re.sub(r'\n+\s*[·•\.]{3,}\s*$', '', s).strip()
    s = re.sub(r'\n{3,}', '\n\n', s)
    return s.strip()


# ---------------------------------------------------------------------------
# XML Startup Pack extraction & asset classification
# ---------------------------------------------------------------------------

def extract_xml_blocks(text):
    """
    Extract known top-level remake XML blocks from a startup pack or Turn 1 prompt.
    Uses line-anchored block matching so inline backticked references such as
    `<recent_dialogue>` or `<current_story_status>` in instructions/prose can never
    swallow surrounding blocks.
    """
    if not text:
        return {}
    norm = text.replace('\r\n', '\n').replace('\r', '\n')
    found = {}
    for tag in XML_PACK_TAGS:
        # 1) Standard multi-line XML block with opening and closing tags on their own lines
        m = re.search(
            r'^[ \t]*<' + tag + r'(?:\s+[^>\n]*)?>[ \t]*\n(.*?)\n[ \t]*</' + tag + r'>[ \t]*$',
            norm,
            flags=re.MULTILINE | re.DOTALL | re.I,
        )
        if not m:
            # 2) Fallback: single-line block anchored at line start/end (still immune to inline mentions)
            m = re.search(
                r'^[ \t]*<' + tag + r'(?:\s+[^>\n]*)?>([^\n]*?)</' + tag + r'>[ \t]*$',
                norm,
                flags=re.MULTILINE | re.I,
            )
        if m:
            body = m.group(1).strip()
            if body:
                found[tag] = body
    return found


def extract_character_id_attr(text):
    """Extract character_id attribute from XML tags such as <character_card character_id='...'>."""
    if not text:
        return None
    norm = text.replace('\r\n', '\n').replace('\r', '\n')
    # Prefer line-anchored opening tags to avoid matching inline backticked examples
    m = re.search(
        r'^[ \t]*<(?:character_card|roleplay_session|worldbook)\b[^>\n]*\bcharacter_id\s*=\s*["\']([^"\']+)["\']',
        norm,
        flags=re.MULTILINE | re.I,
    )
    if not m:
        m = re.search(
            r'(?<!`)<(?:character_card|roleplay_session|worldbook)\b[^>\n]*\bcharacter_id\s*=\s*["\']([^"\']+)["\']',
            norm,
            flags=re.I,
        )
    return m.group(1).strip() if m and m.group(1).strip() else None


def has_startup_pack_xml(text):
    blocks = extract_xml_blocks(text)
    core_hits = sum(1 for k in ('worldbook', 'character_card', 'story_memory', 'current_story_status') if k in blocks)
    if core_hits >= 2:
        return True
    return 'character_card' in blocks and ('style_and_length_rules' in blocks or 'recent_dialogue' in blocks)


def strip_embedded_guardrails(tag, content):
    """
    Remove boilerplate module header/rules injected by our own template when rolling.
    Backward-compatible with both legacy and slimmed guardrail headers.
    """
    if not content:
        return ""
    s = content.replace('\r\n', '\n').replace('\r', '\n').strip()
    patterns = {
        'worldbook': r'^# 世界观[^\n]*\n【模块使用规则】.*?\n\n',
        'character_card': r'^# 扮演角色[^\n]*\n【(?:用户角色|交互边界)[^\n]*\n\n',
        'user_persona': r'^# 用户角色设定[^\n]*\n【(?:使用边界|仅供理解)[^\n]*\n\n',
    }
    pat = patterns.get(tag)
    if pat:
        # Strip up to 2 layers in case an older roll accidentally duplicated a header
        for _ in range(2):
            m = re.search(pat, s, flags=re.DOTALL)
            if not m:
                break
            s = s[m.end():].strip()
    return s


def classify_asset_file(path, text=None):
    """
    Classify a candidate Turn-1 text file into:
      'ignored_example' | 'prev_pack' | 'worldbook' | 'character_card' | 'user_persona' | 'unclassified'
    """
    base = os.path.basename(path or '').lower()
    if not any(base.endswith(ext) for ext in TEXT_EXTS):
        return 'ignored_non_text'

    # Explicitly ignore standalone example dialogue files per design spec
    if any(k in base for k in ('对话示例', 'example_dialogue', 'example-dialogue', 'examples', '示例对话', '开场白', 'first_message')):
        return 'ignored_example'

    if text is None and path and os.path.isfile(path):
        text = read_text_auto(path)
    sample = (text or '')[:4000]

    if has_startup_pack_xml(text or ''):
        return 'prev_pack'

    if any(k in base for k in ('启动包', 'remake', '续写', 'startup_pack', 'relay')):
        if '<' in sample and ('story_memory' in sample or 'character_card' in sample or '第一卷' in sample or '时间轴' in sample):
            return 'prev_pack'

    if any(k in base for k in ('世界书', 'worldbook', 'lorebook', 'lore', '世界观', '背景设定')):
        return 'worldbook'

    if any(k in base for k in ('玩家人设', '主角设定', '用户人设', 'user_persona', 'persona_user', '男主设定', '女主我方')):
        return 'user_persona'

    if any(k in base for k in ('角色设定', '角色卡', '人设', 'character_card', 'char_card', 'card')):
        return 'character_card'

    # Content-based heuristics fallback
    if re.search(r'#\s*角色名称|核心性格矩阵|角色扮演指南|System Prompt for AI', sample, re.I):
        return 'character_card'
    if re.search(r'##\s*(?:名场面|核心设定|习惯/模式)|世界观设定|地理与势力', sample, re.I):
        return 'worldbook'

    return 'unclassified'


def is_chaotic_inline_turn1(text):
    """
    Detect whether Turn 1 mixes an opening RP instruction/scene with inline character settings
    (e.g., '扮演XXX和我对话，开场提示词为：... # 角色名称 ...').
    """
    if not text or has_startup_pack_xml(text):
        return False
    if len(text) < 250:
        return False
    setting_markers = (
        '# 角色名称', '# 基本设定', '# 核心性格', '# 角色扮演指南',
        '角色名称', '基本设定', '性格特征', '人物设定', '外貌特征', '背景设定',
        'System Prompt', 'Personality', '扮演',
    )
    hits = sum(1 for m in setting_markers if m in text)
    return hits >= 2


# ---------------------------------------------------------------------------
# Protobuf parsing (Mode 1: Antigravity local metadata & SQLite DB)
# ---------------------------------------------------------------------------

def _decode_varint(buf, offset):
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


def parse_protobuf(buf, offset=0, limit=None):
    if limit is None:
        limit = len(buf)
    fields = {}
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
            val = buf[offset:offset + length]
            offset += length
            fields.setdefault(field_num, []).append(val)
        elif wire_type == 5:
            offset += 4
        else:
            break
    return fields


def load_pb_summaries():
    if not os.path.isfile(PB_PATH):
        return b"", {}
    try:
        with open(PB_PATH, 'rb') as f:
            pb_data = f.read()
    except Exception:
        return b"", {}

    summaries = {}
    root = parse_protobuf(pb_data)
    for block in root.get(1, []):
        if not isinstance(block, bytes):
            continue
        try:
            entry = parse_protobuf(block)
            if 1 not in entry or not isinstance(entry[1][0], bytes):
                continue
            cid = entry[1][0].decode('ascii', errors='ignore').strip().lower()
            if not UUID_RE.match(cid):
                continue
            title = ""
            project_id = None
            if 2 in entry and isinstance(entry[2][0], bytes):
                sub = parse_protobuf(entry[2][0])
                if 1 in sub and isinstance(sub[1][0], bytes):
                    title = sub[1][0].decode('utf-8', errors='ignore').strip()
                if 4 in sub and isinstance(sub[4][0], bytes):
                    cand = sub[4][0].decode('ascii', errors='ignore').strip().lower()
                    if UUID_RE.match(cand):
                        project_id = cand
            summaries[cid] = {'title': title, 'project_id': project_id}
        except Exception:
            continue
    return pb_data, summaries


def load_project_map():
    project_map = {}
    if not os.path.isdir(PROJECTS_DIR):
        return project_map
    for name in os.listdir(PROJECTS_DIR):
        pdir = os.path.join(PROJECTS_DIR, name)
        if not os.path.isdir(pdir):
            continue
        meta_path = os.path.join(pdir, 'project.json')
        if os.path.isfile(meta_path):
            try:
                data = json.loads(read_text_auto(meta_path))
                pid = (data.get('id') or name).lower()
                pname = data.get('name') or data.get('title') or name
                project_map[pid] = pname
            except Exception:
                project_map[name.lower()] = name
    return project_map


def discover_native_conversations(search_query=None):
    """Return sorted list of local Antigravity conversations (newest first)."""
    _, pb_summaries = load_pb_summaries()
    project_map = load_project_map()

    all_cids = set()
    if os.path.isdir(CONV_DIR):
        for fn in os.listdir(CONV_DIR):
            if fn.endswith('.db'):
                cid = fn[:-3].lower()
                if UUID_RE.match(cid):
                    all_cids.add(cid)
    if os.path.isdir(BRAIN_DIR):
        for name in os.listdir(BRAIN_DIR):
            cid = name.lower()
            if UUID_RE.match(cid):
                for log_name in ('transcript_full.jsonl', 'transcript.jsonl'):
                    p = os.path.join(BRAIN_DIR, name, '.system_generated', 'logs', log_name)
                    if os.path.isfile(p):
                        all_cids.add(cid)
                        break

    q = (search_query or '').strip().lower()
    rows = []
    for cid in all_cids:
        meta = pb_summaries.get(cid, {})
        title = (meta.get('title') or '').strip() or '(Untitled)'
        pid = meta.get('project_id')
        project = project_map.get(pid, 'Conversations') if pid else 'Conversations'

        if q and (q not in title.lower() and q not in cid.lower() and q not in project.lower()):
            continue

        mtime = 0.0
        for p in (
            os.path.join(CONV_DIR, f"{cid}.db"),
            os.path.join(BRAIN_DIR, cid, '.system_generated', 'logs', 'transcript_full.jsonl'),
            os.path.join(BRAIN_DIR, cid, '.system_generated', 'logs', 'transcript.jsonl'),
        ):
            if os.path.isfile(p):
                try:
                    mtime = max(mtime, os.path.getmtime(p))
                except Exception:
                    pass
        updated = datetime.datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M') if mtime > 0 else 'Unknown'
        rows.append({
            'id': cid,
            'title': title,
            'project': project,
            'updated': updated,
            'mtime': mtime,
        })

    rows.sort(key=lambda r: r['mtime'], reverse=True)
    return rows


# ---------------------------------------------------------------------------
# Turn-1 reference extraction (BEFORE stripping <ADDITIONAL_METADATA>)
# ---------------------------------------------------------------------------

def extract_referenced_files_from_raw(raw_content):
    """
    Extract @-referenced file paths from raw Turn-1 user message & <ADDITIONAL_METADATA>.
    Must run BEFORE clean_message_content strips <ADDITIONAL_METADATA>.
    """
    if not raw_content:
        return []
    found = []
    seen = set()

    def _add(p):
        norm = normalize_local_path(p)
        if not norm or not os.path.isfile(norm):
            return
        key = os.path.normcase(os.path.abspath(norm))
        if key not in seen:
            seen.add(key)
            found.append(os.path.abspath(norm))

    # 1. Explicit @[path] mentions
    for m in re.finditer(r'@\[([^\]]+)\]', raw_content):
        _add(m.group(1))

    # 2. <ADDITIONAL_METADATA> lines like: `@[path] is a [File]:\n<absolute_path>`
    meta_match = re.search(r'<ADDITIONAL_METADATA>(.*?)</ADDITIONAL_METADATA>', raw_content, flags=re.DOTALL | re.I)
    if meta_match:
        meta_body = meta_match.group(1)
        for m in re.finditer(r'is a \[File\]:\s*\n\s*([^\r\n]+)', meta_body):
            _add(m.group(1))
        for m in re.finditer(r'(?:[A-Za-z]:[/\\]|/)[^\r\n"\'<>]+?\.(?:txt|md|markdown|xml)', meta_body, re.I):
            _add(m.group(0))

    return found


def has_image_in_raw(raw_content, media_list=None):
    if media_list:
        for item in media_list:
            if isinstance(item, dict):
                mime = (item.get('mime_type') or '').lower()
                uri = (item.get('uri') or item.get('path') or '').lower()
                if mime.startswith('image/') or any(uri.endswith(e) for e in IMAGE_EXTS):
                    return True
    if not raw_content:
        return False
    if 'uploaded' in raw_content.lower() and 'image' in raw_content.lower():
        return True
    if re.search(r'\[插图\s*[:：]|!\[[^\]]*\]\([^\)]+\)', raw_content):
        return True
    if re.search(r'\.(?:png|jpg|jpeg|webp|gif|bmp)\b', raw_content, re.I):
        return True
    return False


def _extract_turn1_uploaded_text_files(conv_id, turn1_ts_str):
    """Check brain/<conv_id>/.user_uploaded for text files uploaded right around Turn 1."""
    upload_dir = os.path.join(BRAIN_DIR, conv_id, '.user_uploaded')
    if not os.path.isdir(upload_dir):
        return []
    t1_ts = None
    if turn1_ts_str:
        try:
            t1_ts = datetime.datetime.fromisoformat(turn1_ts_str[:19]).timestamp()
        except Exception:
            t1_ts = None
    found = []
    for fn in sorted(os.listdir(upload_dir)):
        if not any(fn.lower().endswith(e) for e in TEXT_EXTS):
            continue
        fp = os.path.abspath(os.path.join(upload_dir, fn))
        if not os.path.isfile(fp):
            continue
        if t1_ts is not None:
            try:
                if abs(os.path.getmtime(fp) - t1_ts) > 600:
                    continue
            except Exception:
                pass
        found.append(fp)
    return found


def _extract_db_message(payload_bytes, step_type):
    fields = parse_protobuf(payload_bytes)
    try:
        if step_type == 14 and 19 in fields:
            for f19 in fields[19]:
                sub = parse_protobuf(f19)
                if 2 in sub:
                    return sub[2][0].decode('utf-8', errors='ignore')
                if 3 in sub:
                    sub3 = parse_protobuf(sub[3][0])
                    if 1 in sub3:
                        return sub3[1][0].decode('utf-8', errors='ignore')
        elif step_type == 15 and 20 in fields:
            for f20 in fields[20]:
                sub = parse_protobuf(f20)
                text = ""
                if 1 in sub:
                    text = sub[1][0].decode('utf-8', errors='ignore')
                elif 8 in sub:
                    text = sub[8][0].decode('utf-8', errors='ignore')
                if text.strip():
                    return text.strip()
    except Exception:
        pass
    return None


def _read_native_jsonl(log_path):
    """Read Antigravity transcript_full.jsonl / transcript.jsonl preserving Turn-1 raw refs."""
    if not os.path.isfile(log_path):
        return [], []
    turns = []
    turn1_refs = []
    saw_first_user = False

    with open(log_path, 'r', encoding='utf-8', errors='replace') as f:
        for line in f:
            if not line.strip():
                continue
            try:
                data = json.loads(line)
            except Exception:
                continue
            tp = data.get('type')
            src = data.get('source')
            ts = data.get('created_at', '')

            if tp == 'USER_INPUT' and src == 'USER_EXPLICIT':
                raw_content = data.get('content', '') or ''
                media = data.get('media') or []
                if not saw_first_user:
                    saw_first_user = True
                    turn1_refs = extract_referenced_files_from_raw(raw_content)

                has_img = has_image_in_raw(raw_content, media)
                # Extract inner USER_REQUEST before general cleaning
                m = re.search(r'<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>', raw_content, flags=re.DOTALL)
                req = m.group(1).strip() if m else raw_content
                cleaned = clean_message_content(req, strip_think=True)
                if cleaned or has_img:
                    turns.append({
                        'role': 'user',
                        'content': cleaned,
                        'timestamp': ts,
                        'has_images': has_img,
                    })
            elif tp == 'PLANNER_RESPONSE' and src == 'MODEL':
                raw_resp = data.get('content', '') or ''
                cleaned = clean_message_content(raw_resp, strip_think=True)
                if cleaned:
                    turns.append({
                        'role': 'assistant',
                        'content': cleaned,
                        'timestamp': ts,
                        'has_images': False,
                    })
    return turns, turn1_refs


def _read_native_db(db_path):
    if not os.path.isfile(db_path):
        return [], []
    conn = sqlite3.connect(db_path)
    cur = conn.cursor()
    cur.execute("SELECT idx, step_type, step_payload FROM steps ORDER BY CAST(idx AS INTEGER) ASC")
    rows = cur.fetchall()
    conn.close()

    turns = []
    turn1_refs = []
    saw_first_user = False

    for _, stype, payload in rows:
        if not payload:
            continue
        stype = int(stype)
        raw_decoded = payload.decode('utf-8', errors='ignore')
        ts_m = re.search(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}', raw_decoded)
        ts = ts_m.group(0) if ts_m else ''

        if stype == 14:
            utxt = _extract_db_message(payload, 14) or ''
            if not saw_first_user:
                saw_first_user = True
                turn1_refs = extract_referenced_files_from_raw(raw_decoded)
            has_img = has_image_in_raw(raw_decoded)
            cleaned = clean_message_content(utxt, strip_think=True)
            if cleaned or has_img:
                if not turns or turns[-1]['role'] != 'user' or turns[-1]['content'] != cleaned:
                    turns.append({
                        'role': 'user',
                        'content': cleaned,
                        'timestamp': ts,
                        'has_images': has_img,
                    })
        elif stype == 15:
            rtxt = _extract_db_message(payload, 15) or ''
            cleaned = clean_message_content(rtxt, strip_think=True)
            if cleaned:
                if not turns or turns[-1]['role'] != 'assistant' or turns[-1]['content'] != cleaned:
                    turns.append({
                        'role': 'assistant',
                        'content': cleaned,
                        'timestamp': ts,
                        'has_images': False,
                    })
    return turns, turn1_refs


def load_native_conversation(conv_id):
    """
    Mode 1 loader: directly read Antigravity local conversation (preferring transcript_full.jsonl),
    and inspect ONLY Turn 1 for referenced assets / previous XML pack / chaotic inline settings.
    """
    cid = conv_id.strip().lower()
    _, pb_summaries = load_pb_summaries()
    title = (pb_summaries.get(cid, {}).get('title') or '').strip() or cid[:8]

    full_jsonl = os.path.join(BRAIN_DIR, cid, '.system_generated', 'logs', 'transcript_full.jsonl')
    compact_jsonl = os.path.join(BRAIN_DIR, cid, '.system_generated', 'logs', 'transcript.jsonl')
    db_path = os.path.join(CONV_DIR, f"{cid}.db")

    jsonl_path = full_jsonl if os.path.isfile(full_jsonl) else compact_jsonl
    jsonl_turns, jsonl_refs = _read_native_jsonl(jsonl_path)
    db_turns, db_refs = _read_native_db(db_path)

    # Prefer transcript_full.jsonl when available & comparable; merge Turn-1 refs from both
    if jsonl_turns and (os.path.isfile(full_jsonl) or len(jsonl_turns) >= len(db_turns)):
        turns = jsonl_turns
        secondary = db_turns
    else:
        turns = db_turns
        secondary = jsonl_turns

    # Propagate image flags if secondary source detected them on matching turns
    if len(turns) == len(secondary):
        for t, s in zip(turns, secondary):
            if t['role'] == s['role'] and s.get('has_images'):
                t['has_images'] = True

    first_user_turn = next((t for t in turns if t['role'] == 'user'), None)
    turn1_ts = first_user_turn['timestamp'] if first_user_turn else ''
    uploaded_t1 = _extract_turn1_uploaded_text_files(cid, turn1_ts)

    all_t1_refs = []
    seen = set()
    for p in jsonl_refs + db_refs + uploaded_t1:
        k = os.path.normcase(os.path.abspath(p))
        if k not in seen:
            seen.add(k)
            all_t1_refs.append(os.path.abspath(p))

    user_name, char_name = infer_names_from_turns(turns, title=title)
    return {
        'mode': 'native',
        'source_id': cid,
        'title': title,
        'format': 'antigravity_native',
        'speaker_style': 'bracket',
        'user_name': user_name,
        'char_name': char_name,
        'turns': turns,
        'turn1_referenced_files': all_t1_refs,
    }


# ---------------------------------------------------------------------------
# Mode 2: External .txt / .md multi-format adapter
# ---------------------------------------------------------------------------

def _parse_bracket_novel_txt(text):
    """Parse Antigravity novel export format: 【Speaker】 blocks with optional chapter headers."""
    header_user = None
    header_char = None
    m_roles = re.search(r'^角色[：:]\s*([^\r\n/／]+?)\s*[/／]\s*([^\r\n]+)$', text[:600], re.M)
    if m_roles:
        header_user = m_roles.group(1).strip()
        header_char = m_roles.group(2).strip()

    pat = re.compile(r'^【([^】\r\n]{1,24})】\s*$', re.M)
    matches = list(pat.finditer(text))
    if len(matches) < 2:
        return None

    raw_turns = []
    for i, m in enumerate(matches):
        speaker = m.group(1).strip()
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        body = text[start:end].strip()
        has_img = has_image_in_raw(body)
        # Strip [插图: ...] markers from clean text while retaining has_img flag
        cleaned = re.sub(r'\[插图\s*[:：][^\]]*\]', '', body)
        cleaned = clean_message_content(cleaned, strip_think=True)
        if cleaned or has_img:
            raw_turns.append({
                'speaker': speaker,
                'content': cleaned,
                'timestamp': '',
                'has_images': has_img,
            })

    if len(raw_turns) < 2:
        return None
    return {
        'format': 'antigravity_novel_txt',
        'speaker_style': 'bracket',
        'raw_turns': raw_turns,
        'hint_user': header_user,
        'hint_char': header_char,
    }


def _parse_markdown_headings(text):
    """Parse Markdown chat logs using ## / ### Speaker headings."""
    pat = re.compile(
        r'^#{2,4}\s+(?:(?:👤|🤖|🧑|💬)\s*)?([^\r\n#]{1,30}?)\s*$',
        re.M,
    )
    matches = list(pat.finditer(text))
    if len(matches) < 2:
        return None

    # Check if top 2 heading texts cover most matches (avoid splitting normal markdown docs)
    counts = Counter(m.group(1).strip() for m in matches)
    top2 = [name for name, _ in counts.most_common(2)]
    if len(top2) < 2:
        return None
    top2_total = sum(counts[n] for n in top2)
    if top2_total < max(2, int(len(matches) * 0.65)):
        return None

    valid_matches = [m for m in matches if m.group(1).strip() in top2]
    raw_turns = []
    for i, m in enumerate(valid_matches):
        speaker = m.group(1).strip()
        start = m.end()
        end = valid_matches[i + 1].start() if i + 1 < len(valid_matches) else len(text)
        body = text[start:end].strip()
        has_img = has_image_in_raw(body)
        cleaned = clean_message_content(body, strip_think=True)
        if cleaned or has_img:
            raw_turns.append({
                'speaker': speaker,
                'content': cleaned,
                'timestamp': '',
                'has_images': has_img,
            })
    if len(raw_turns) < 2:
        return None
    return {
        'format': 'markdown_chat',
        'speaker_style': 'bracket',
        'raw_turns': raw_turns,
        'hint_user': None,
        'hint_char': None,
    }


def _parse_colon_prefix_txt(text, manual_user=None, manual_char=None):
    """
    Parse SillyTavern TXT and generic colon-prefixed chat logs:
      Alice Smith: After school in the clubroom...
      Player: Hey there...
    Supports spaces inside speaker names and ignores narrative colons at end-of-line
    (like 'She whispered:') via Top-2 frequency clustering.
    """
    # Optional leading bold markdown (**Name**: text) or plain (Name: text)
    cand_pat = re.compile(r'^(?:\*\*)?([^\r\n:：]{1,28}?)(?:\*\*)?\s*([:：])\s+(\S.*)$', re.M)
    candidates = []
    for m in cand_pat.finditer(text):
        name = m.group(1).strip()
        # Reject lines that look like dialogue/narration/timestamps/markdown bullets
        if not name or name[0] in '“”"\'「」『』（）()-*#>0123456789':
            continue
        if any(ch in name for ch in '，。！？…；、()（）“”"\'[]【】'):
            continue
        candidates.append((m.start(), m.end(), name, m.group(3)))

    if len(candidates) < 2:
        return None

    counts = Counter(c[2] for c in candidates)
    norm_to_actual = {}
    for actual_name, _ in counts.most_common():
        nk = normalize_speaker_key(actual_name)
        norm_to_actual.setdefault(nk, actual_name)

    def _resolve_manual(m_name):
        if not m_name:
            return None
        nk = normalize_speaker_key(m_name)
        if nk in norm_to_actual:
            return norm_to_actual[nk]
        # Substring fallback if one side has an extra surname/nickname space variant
        for k_norm, actual in norm_to_actual.items():
            if nk and k_norm and (nk in k_norm or k_norm in nk):
                return actual
        return None

    resolved_u = _resolve_manual(manual_user)
    resolved_c = _resolve_manual(manual_char)

    allowed = set()
    if resolved_u:
        allowed.add(resolved_u)
    if resolved_c:
        allowed.add(resolved_c)

    # Always ensure we have top-2 real speakers even if a manual hint didn't match verbatim
    for actual_name, _ in counts.most_common(4):
        if len(allowed) >= 2:
            break
        allowed.add(actual_name)

    turn_starts = [c for c in candidates if c[2] in allowed]
    if len(turn_starts) < 2:
        return None

    raw_turns = []
    for i, (start_pos, first_line_end, speaker, first_rest) in enumerate(turn_starts):
        next_start = turn_starts[i + 1][0] if i + 1 < len(turn_starts) else len(text)
        tail = text[first_line_end:next_start]
        body = (first_rest + tail).strip()
        has_img = has_image_in_raw(body)
        cleaned = clean_message_content(body, strip_think=True)
        if cleaned or has_img:
            raw_turns.append({
                'speaker': speaker,
                'content': cleaned,
                'timestamp': '',
                'has_images': has_img,
            })

    if len(raw_turns) < 2:
        return None
    return {
        'format': 'sillytavern_colon_txt',
        'speaker_style': 'colon',
        'raw_turns': raw_turns,
        'hint_user': manual_user,
        'hint_char': manual_char,
    }


def _assign_roles_to_raw_turns(parsed, manual_user=None, manual_char=None):
    """Map speaker names to canonical 'user' and 'assistant' roles."""
    raw_turns = parsed['raw_turns']
    speakers = list(dict.fromkeys(t['speaker'] for t in raw_turns))

    hint_user = manual_user or parsed.get('hint_user')
    hint_char = manual_char or parsed.get('hint_char')

    user_aliases = {'user', '用户', '玩家', '我', 'me', 'human'}
    ai_aliases = {'antigravity', 'assistant', 'model', 'ai', 'bot'}

    user_name = None
    char_name = None

    def _match_speaker(hint):
        if not hint:
            return None
        if hint in speakers:
            return hint
        hn = normalize_speaker_key(hint)
        for sp in speakers:
            if normalize_speaker_key(sp) == hn:
                return sp
        for sp in speakers:
            sn = normalize_speaker_key(sp)
            if hn and sn and (hn in sn or sn in hn):
                return sp
        return None

    matched_u = _match_speaker(hint_user)
    matched_c = _match_speaker(hint_char)
    if matched_u:
        user_name = matched_u
    if matched_c and matched_c != user_name:
        char_name = matched_c

    for sp in speakers:
        low = sp.lower()
        if not user_name and low in user_aliases:
            user_name = sp
        elif not char_name and low in ai_aliases:
            char_name = sp

    # If still undecided and we have 2 speakers:
    # In RP logs, the AI Character almost always has a significantly longer median reply length
    # (excluding a giant Turn-1 setup prompt).
    remaining = [s for s in speakers if s not in (user_name, char_name)]
    if len(speakers) == 2 and (not user_name or not char_name):
        if user_name and remaining:
            char_name = remaining[0]
        elif char_name and remaining:
            user_name = remaining[0]
        else:
            s0, s1 = speakers[0], speakers[1]
            # Exclude index 0 if it looks like a huge system prompt (>1200 chars with '# ')
            lens0 = [len(t['content']) for idx, t in enumerate(raw_turns) if t['speaker'] == s0 and not (idx == 0 and '# ' in t['content'])]
            lens1 = [len(t['content']) for idx, t in enumerate(raw_turns) if t['speaker'] == s1 and not (idx == 0 and '# ' in t['content'])]
            med0 = sorted(lens0)[len(lens0) // 2] if lens0 else 0
            med1 = sorted(lens1)[len(lens1) // 2] if lens1 else 0
            if med0 >= med1:
                char_name, user_name = s0, s1
            else:
                user_name, char_name = s0, s1

    user_name = user_name or hint_user or 'User'
    char_name = char_name or hint_char or 'Character'

    normalized = []
    for t in raw_turns:
        role = 'user' if t['speaker'] == user_name else 'assistant'
        normalized.append({
            'role': role,
            'speaker': t['speaker'],
            'content': t['content'],
            'timestamp': t.get('timestamp', ''),
            'has_images': t.get('has_images', False),
        })
    return normalized, user_name, char_name


def infer_names_from_turns(turns, title=''):
    """Best-effort inference of (user_name, char_name) for Antigravity native logs."""
    user_name = None
    char_name = None

    first_user = next((t['content'] for t in turns if t['role'] == 'user' and t['content']), '')
    # Check standard XML startup pack header line first:
    # "Write {char_name}'s next reply in a fictional chat between {char_name} and {user_name}."
    m_hdr = re.search(
        r"^\s*Write\s+(.{1,40}?)'s\s+next\s+reply\s+in\s+a\s+fictional\s+(?:chat|roleplay|story|conversation)\s+between\s+.{1,40}?\s+and\s+([^\r\n.。]+)[.。]?",
        first_user[:300],
        flags=re.I,
    )
    if m_hdr:
        c_cand = m_hdr.group(1).strip()
        u_cand = m_hdr.group(2).strip()
        if c_cand and c_cand.lower() not in NAME_STOPWORDS:
            char_name = c_cand
        if u_cand and u_cand.lower() not in NAME_STOPWORDS:
            user_name = u_cand
    # Look for "# 角色名称\nXXX" or "扮演XXX"
    if not char_name:
        m = re.search(r'#\s*角色名称\s*\n+\s*([^\r\n(（]+)', first_user)
        if m:
            cand = m.group(1).strip()
            if cand and cand.lower() not in NAME_STOPWORDS:
                char_name = cand
    if not char_name:
        m = re.search(r'扮演\s*([^\s，。,（(：:\n]{2,12})', first_user)
        if m:
            cand = m.group(1).strip()
            if cand and cand.lower() not in NAME_STOPWORDS:
                char_name = cand
    if not user_name:
        m = re.search(r'与我[（(]([^）)\r\n]{1,12})[）)]|与\s*([^\s，。,（(]{1,10})\s*的关系', first_user)
        if m:
            cand = (m.group(1) or m.group(2) or '').strip()
            if cand and cand.lower() not in NAME_STOPWORDS:
                user_name = cand
    if not user_name and title:
        pass
    return user_name or '用户', char_name or '角色'


def load_external_corpus(file_path, manual_user=None, manual_char=None):
    """Mode 2 loader: load external .txt or .md chat log into unified normalized turns."""
    abs_path = os.path.abspath(file_path)
    text = read_text_auto(abs_path)
    if not text.strip():
        raise ValueError(f"Empty or unreadable input file: {abs_path}")

    parsed = None
    # Try formats from most structured to most general
    for parser in (
        lambda s: _parse_bracket_novel_txt(s),
        lambda s: _parse_colon_prefix_txt(s, manual_user=manual_user, manual_char=manual_char),
        lambda s: _parse_markdown_headings(s),
    ):
        parsed = parser(text)
        if parsed:
            break

    if not parsed:
        raise ValueError(
            "Unable to detect speaker turns in file. Supported formats: "
            "Antigravity novel TXT (【Name】), SillyTavern TXT (Name: ...), or Markdown headings (## Name)."
        )

    turns, user_name, char_name = _assign_roles_to_raw_turns(
        parsed, manual_user=manual_user, manual_char=manual_char
    )

    # Check Turn 1 (first user message) for any inline @ references
    first_user = next((t['content'] for t in turns if t['role'] == 'user'), '')
    t1_refs = extract_referenced_files_from_raw(first_user)

    base_title = os.path.splitext(os.path.basename(abs_path))[0]
    base_title = re.sub(r'^\d{4}-\d{2}-\d{2}[_\-\s]+', '', base_title).strip() or base_title

    return {
        'mode': 'external',
        'source_id': abs_path,
        'title': base_title,
        'format': parsed['format'],
        'speaker_style': parsed['speaker_style'],
        'user_name': user_name,
        'char_name': char_name,
        'turns': turns,
        'turn1_referenced_files': t1_refs,
    }
