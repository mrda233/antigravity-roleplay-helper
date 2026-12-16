# -*- coding: utf-8 -*-
"""
Style analyzer, adaptive compact brief generator, and clean recent-turn selector
for antigravity-chat-remake.

Pure Python standard library.
"""

import re
from collections import Counter

DIALOGUE_RE = re.compile(r'[“「『][^”」』]*[”」』]')
PAREN_RE = re.compile(r'[（(][^）)\n]{4,}[）)]')
ASTERISK_RE = re.compile(r'(?<!\*)\*[^*\n]{4,}\*(?!\*)')

TERM_STOPWORDS = {
    '呵呵呵', '啊哈哈哈哈', '呜呜呜', '对不起', '没关系', '不知道', '怎么可能',
    '什么意思', '好不好', '不可以', '为什么', '真的吗', '就这样', '不要紧',
    '太好了', '好舒服', '不行了', '好可爱', '好喜欢', '最爱你了', '晚安',
}


def _percentile(sorted_vals, p):
    if not sorted_vals:
        return 0
    idx = min(len(sorted_vals) - 1, max(0, int(len(sorted_vals) * p)))
    return sorted_vals[idx]


def is_likely_truncated_ai(text, median_len=0):
    """Detect aborted / mid-sentence truncated AI replies."""
    s = (text or '').strip()
    if not s:
        return True
    if median_len >= 600 and len(s) < min(260, int(median_len * 0.25)):
        return True
    # Check unclosed Chinese parentheses or quotes at very end
    if s.count('（') > s.count('）') and len(s) < max(600, int(median_len * 0.6)):
        return True
    if s.count('“') > s.count('”') and len(s) < max(600, int(median_len * 0.6)):
        return True
    # Ends abruptly mid-word without terminal punctuation or emoji/heart
    if len(s) < 500 and s[-1] not in '。！？!?.…~”」』）)♡❤♥♪★☆':
        return True
    return False


def analyze_style(turns, user_name='用户', char_name='角色'):
    """
    Robustly detect length distribution, paragraph cadence, POV (1st vs 3rd person),
    narration wrapper style (parentheses / asterisks / plain prose), and pronoun style.
    """
    ai_texts = [t['content'] for t in turns if t['role'] == 'assistant' and t.get('content', '').strip()]
    if not ai_texts:
        return {
            'ai_turn_count': 0,
            'clean_ai_count': 0,
            'char_median': 1200,
            'char_p25': 900,
            'char_p75': 1500,
            'target_min': 700,
            'target_max': 1400,
            'para_median': 12,
            'para_p25': 9,
            'para_p75': 15,
            'dialogue_ratio': 0.35,
            'narration_ratio': 0.65,
            'pov': 'first_person',
            'narration_format': 'plain_prose',
            'address_pronoun': '你',
        }

    raw_lens = sorted(len(c) for c in ai_texts)
    raw_med = _percentile(raw_lens, 0.5)
    clean_ai = [c for c in ai_texts if not is_likely_truncated_ai(c, median_len=raw_med)]
    if not clean_ai:
        clean_ai = ai_texts

    lens = sorted(len(c) for c in clean_ai)
    char_med = _percentile(lens, 0.5)
    char_p25 = _percentile(lens, 0.25)
    char_p75 = _percentile(lens, 0.75)

    # Round elastic target range (60%-115% of median) to nearest 50 with a safe floor
    t_min = max(250, int(round((char_med * 0.60) / 50.0) * 50))
    t_max = max(t_min + 200, int(round((char_med * 1.15) / 50.0) * 50))

    paras = sorted(len([p for p in c.split('\n') if p.strip()]) for c in clean_ai)
    para_med = _percentile(paras, 0.5)
    para_p25 = _percentile(paras, 0.25)
    para_p75 = _percentile(paras, 0.75)

    dial_ratios = []
    paren_ratios = []
    asterisk_ratios = []

    narration_wo = 0
    narration_ta = 0
    nin_count = 0
    ni_count = 0

    for c in clean_ai:
        clen = max(1, len(c))
        dial_chars = sum(len(m.group(0)) for m in DIALOGUE_RE.finditer(c))
        paren_chars = sum(len(m.group(0)) for m in PAREN_RE.finditer(c))
        ast_chars = sum(len(m.group(0)) for m in ASTERISK_RE.finditer(c))

        dial_ratios.append(dial_chars / clen)
        paren_ratios.append(paren_chars / clen)
        asterisk_ratios.append(ast_chars / clen)

        # Strip dialogue before detecting narration POV so in-dialogue "我" doesn't skew 3rd-person logs
        narration_only = DIALOGUE_RE.sub(' ', c)
        narration_wo += narration_only.count('我')
        narration_ta += narration_only.count('她') + narration_only.count('他')

        nin_count += c.count('您')
        ni_count += c.count('你')

    dial_ratio = round(sum(dial_ratios) / len(dial_ratios), 2)
    narr_ratio = round(max(0.0, 1.0 - dial_ratio), 2)
    avg_paren = sum(paren_ratios) / len(paren_ratios)
    avg_ast = sum(asterisk_ratios) / len(asterisk_ratios)

    if avg_paren >= 0.35:
        narr_fmt = 'parentheses'
    elif avg_ast >= 0.25:
        narr_fmt = 'asterisks'
    else:
        narr_fmt = 'plain_prose'

    pov = 'first_person' if narration_wo >= narration_ta * 1.15 else 'third_person'
    address_pronoun = '您' if nin_count >= ni_count * 0.7 and nin_count >= 5 else '你'

    return {
        'ai_turn_count': len(ai_texts),
        'clean_ai_count': len(clean_ai),
        'char_median': char_med,
        'char_p25': char_p25,
        'char_p75': char_p75,
        'target_min': t_min,
        'target_max': t_max,
        'para_median': para_med,
        'para_p25': para_p25,
        'para_p75': para_p75,
        'dialogue_ratio': dial_ratio,
        'narration_ratio': narr_ratio,
        'pov': pov,
        'narration_format': narr_fmt,
        'address_pronoun': address_pronoun,
    }


def generate_style_rules_text(stats, char_name='角色', user_name='用户'):
    """Build dynamic <style_and_length_rules> tailored strictly to the detected log style."""
    if stats['pov'] == 'first_person':
        pov_desc = f"始终保持{char_name}的**第一人称“我”**视角，对用户（{user_name}）的称呼与敬语习惯严格延续前文（主用“{stats['address_pronoun']}”及角色专属爱称）。"
    else:
        pov_desc = f"始终保持**第三人称（“她/他”+角色名）**视角描写{char_name}，称呼用户（{user_name}）为第二人称“{stats['address_pronoun']}”，严禁擅自切回第一人称。"

    if stats['narration_format'] == 'parentheses':
        fmt_desc = "动作、神态、感官与内心独白统一使用**全角括号 `（……）` 独立成段**；人物台词统一使用**中文双引号 `“……”` 独立成段**，严禁混写在同一段。"
    elif stats['narration_format'] == 'asterisks':
        fmt_desc = "动作与心理描写延续前文的 `*……*` 排版风格，与台词 `“……”` 分段交替推进。"
    else:
        fmt_desc = "动作、神态与心理描写采用**自然白描段落（不套括号、不套星号）**，台词使用**中文双引号 `“……”` 独立成段**，与叙述段落自然交替。"

    dial_pct = int(round(stats['dialogue_ratio'] * 100))
    narr_pct = max(0, 100 - dial_pct)

    return (
        "# 叙事风格与排版规范（自动对齐原对话真实文风）\n"
        f"1. **视角与排版（硬性格式要求）**：{pov_desc}{fmt_desc}\n"
        f"2. **篇幅基准与节奏弹性**：延续前文叙事密度，单轮回复的参考篇幅约为 **{stats['target_min']}–{stats['target_max']} 汉字**"
        f"（叙述描写约占 **{narr_pct}%**，台词约占 **{dial_pct}%**），以保持长对话的质感稳定、避免后期篇幅萎缩。"
        "具体字数随当下场景张力自然伸缩：轻松日常或简短过渡回合可贴近下限保持利落，无需硬凑注水；核心情感推进或高张力场景可顺势充分展开、自然超出上限。\n"
        "3. **防复读与去机械化**：严禁在回复开头原样照抄或大段复述用户的整句输入来凑篇幅；"
        "微表情、标志性外貌特征与肢体细节应贴合当下情绪自然流露，避免每轮机械盘点全部特征，也避免连续多轮复用完全相同的拟声词、比喻或句式模板。\n"
        "4. **记忆与梗的克制回调**：仅当当前场景、物品或话题自然触发联想时，按需点缀 **0–1 处**最贴切的 `<current_story_status>` 专属梗或 `<story_memory>` 里程碑事件，无需每轮硬塞；"
        "严禁单轮串联盘点多条设定，也不要连续两轮重复同一段回忆。一旦提及，请落到具体画面或感受，避免笼统地写“就像之前那样”。\n"
        "5. **自然收尾与留白**：视剧情氛围自然结束本轮回复，可顺势推进动作、抛出话题，也可以安静接住情绪、适度留白，无需每轮末尾刻意制造钩子或强行发起邀请。"
    )


def extract_turn_keywords(text, max_terms=6):
    """Extract high-signal quoted/bolded/book-title motifs from an AI reply."""
    if not text:
        return []
    candidates = []
    # Book titles 《...》
    for m in re.finditer(r'《([^》\n]{2,18})》', text):
        candidates.append(f"《{m.group(1)}》")
    # Bolded phrases **...**
    for m in re.finditer(r'\*\*([^*\n]{2,14})\*\*', text):
        term = m.group(1).strip()
        if not any(ch in term for ch in '，。！？…'):
            candidates.append(term)
    # Single-quoted / corner-bracket / short double-quoted nicknames & props
    for m in re.finditer(r'[‘\'「『]([^’\'」』\n]{2,10})[’\'」』]', text):
        term = m.group(1).strip()
        if term not in TERM_STOPWORDS and not any(ch in term for ch in '，。！？…、'):
            candidates.append(term)
    for m in re.finditer(r'“([^”\n]{2,8})”', text):
        term = m.group(1).strip()
        if term not in TERM_STOPWORDS and not any(ch in term for ch in '，。！？…、~♡'):
            candidates.append(term)

    counts = Counter(candidates)
    out = []
    seen = set()
    for term, _ in counts.most_common(max_terms * 2):
        norm = term.strip()
        if not norm or norm in seen or norm in TERM_STOPWORDS:
            continue
        seen.add(norm)
        out.append(norm)
        if len(out) >= max_terms:
            break
    return out


def _utf8_len(text):
    return len((text or '').encode('utf-8'))


def _trim_single_line_utf8(line, max_bytes):
    """Trim a single line to at most max_bytes in UTF-8 without breaking multi-byte characters."""
    if _utf8_len(line) <= max_bytes:
        return line
    if max_bytes <= 4:
        return ''
    suffix = '…'
    suffix_bytes = _utf8_len(suffix)
    raw = line.encode('utf-8')[:max(0, max_bytes - suffix_bytes)]
    return raw.decode('utf-8', errors='ignore') + suffix


def _cap_lines_block(lines, max_bytes, max_lines, ellipsis_line='... [前序内容过长，已按行边界截断] ...'):
    """Cap a multi-line block strictly by UTF-8 byte budget and line count on line boundaries."""
    if not lines:
        return []
    text = '\n'.join(lines)
    if _utf8_len(text) <= max_bytes and len(lines) <= max_lines:
        return list(lines)

    out = []
    ell_bytes = _utf8_len(ellipsis_line) + 1
    budget_b = max(0, max_bytes - ell_bytes)
    budget_l = max(1, max_lines - 1)
    used_b = 0
    for ln in lines:
        ln_b = _utf8_len(ln) + (1 if out else 0)
        if len(out) >= budget_l or used_b + ln_b > budget_b:
            if not out and budget_b > 16:
                out.append(_trim_single_line_utf8(ln, budget_b))
            break
        out.append(ln)
        used_b += ln_b
    out.append(ellipsis_line)
    return out


def build_compact_brief(
    turns,
    user_name,
    char_name,
    stats,
    prev_xml=None,
    rolling=True,
    chaotic_turn1_text='',
    budget_chars=None,
    max_bytes=42000,
    max_lines=760,
):
    """
    Build a compact analysis brief guaranteed to fit inside a single read_file call:
      - Dual hard cap: UTF-8 <= max_bytes (default 42,000 B < 46,080 B) AND <= max_lines (default 760 < 800)
      - Separate budgets for inherited prefix vs. current-volume timeline
      - Message/line-boundary truncation (never slices mid-line or mid-UTF-8 char)
    """
    total_turns = len(turns)
    # Adaptive scaling for very long chats (>120 messages)
    if total_turns <= 120:
        ai_head_len = 150
        ai_tail_len = 130
        ai_img_head_len = 420
        user_cap = 500
    elif total_turns <= 240:
        ai_head_len = 100
        ai_tail_len = 90
        ai_img_head_len = 300
        user_cap = 320
    else:
        ai_head_len = 70
        ai_tail_len = 65
        ai_img_head_len = 220
        user_cap = 220

    header_lines = [
        f"# 对话分析压缩简报（{user_name} × {char_name}）",
        (
            f"- 总消息数：{total_turns} 条 | AI有效回复：{stats['clean_ai_count']}/{stats['ai_turn_count']} 轮 | "
            f"中位字数：{stats['char_median']} 字 | 中位段数：{stats['para_median']} 段 | "
            f"视角：{stats['pov']} | 排版：{stats['narration_format']} | 无限滚动：{'开启' if rolling else '关闭'}"
        ),
        "",
    ]

    # Separate budget for inherited prefix (prev_xml + optional chaotic turn 1)
    prefix_raw_lines = []
    if rolling and prev_xml:
        prefix_raw_lines.append("## 【上卷继承记忆（供增量合并与分层里程碑压缩）】")
        if prev_xml.get('current_story_status'):
            prefix_raw_lines.append("### 上卷 `<current_story_status>`（合并旧梗时去重并只更新演变内容与最新状态；输出标题请用自然措辞如「按需自然调用」，切勿写入 Upsert 等工程术语）：")
            prefix_raw_lines.extend(str(prev_xml['current_story_status']).replace('\r\n', '\n').replace('\r', '\n').split('\n'))
            prefix_raw_lines.append("")
        if prev_xml.get('story_memory'):
            prefix_raw_lines.append("### 上卷 `<story_memory>`（请对更早的卷压缩为 ≤300–500 字里程碑，保留本卷高价值里程碑并去流水账）：")
            prefix_raw_lines.extend(str(prev_xml['story_memory']).replace('\r\n', '\n').replace('\r', '\n').split('\n'))
            prefix_raw_lines.append("")

    if chaotic_turn1_text:
        prefix_raw_lines.append("## 【待剥离的混沌首轮文本（内含旧开场剧情 + 内嵌角色设定）】")
        prefix_raw_lines.append("请从中剥离掉旧开场剧情/动作指令，仅提纯出干净的纯角色设定（写入 cleaned_character_card）：")
        prefix_raw_lines.extend(str(chaotic_turn1_text[:5000]).replace('\r\n', '\n').replace('\r', '\n').split('\n'))
        prefix_raw_lines.append("")

    prefix_max_bytes = min(16000, max(2000, int(max_bytes * 0.40)))
    prefix_max_lines = min(220, max(30, int(max_lines * 0.32)))
    prefix_lines = _cap_lines_block(
        prefix_raw_lines,
        max_bytes=prefix_max_bytes,
        max_lines=prefix_max_lines,
        ellipsis_line='... [上卷继承文本超出前置区预算，已按行边界截断] ...',
    )

    timeline_heading = ["## 【本卷对话压缩时间线（全量用户输入 + AI头尾摘要 + 插图轮加长 + 中段高频梗）】"]

    timeline_entries = []
    prev_had_image = False
    u_no = 0
    a_no = 0
    for idx, t in enumerate(turns):
        role = t['role']
        content = (t.get('content') or '').strip()
        has_img = bool(t.get('has_images'))

        if role == 'user':
            u_no += 1
            prev_had_image = has_img
            # Skip dumping giant XML startup pack / Turn-1 card verbatim inside timeline
            has_xml_pack = any(
                tag in content
                for tag in ('<worldbook', '<character_card', '<chat_lorebook', '<character_lorebook')
            )
            if idx == 0 and (has_xml_pack or (len(content) > 800 and '# 角色名称' in content)):
                preview = re.sub(
                    r'(?im)^[ \t]*<worldbook(?:\s+[^>\n]*)?>[ \t]*\n.*?\n[ \t]*</worldbook>[ \t]*$',
                    '[世界书已剥离]',
                    content,
                    flags=re.DOTALL,
                )
                preview = re.sub(
                    r'(?im)^[ \t]*<character_card(?:\s+[^>\n]*)?>[ \t]*\n.*?\n[ \t]*</character_card>[ \t]*$',
                    '[角色卡已剥离]',
                    preview,
                    flags=re.DOTALL,
                )
                preview = re.sub(r'\s+', ' ', preview).strip()[:180]
                img_tag = ' [含插图]' if has_img else ''
                timeline_entries.append(f"[U{u_no}]{img_tag} (首轮长设定启动，开头：{preview}...)")
            else:
                compact_u = re.sub(r'\s+', ' ', content)
                if len(compact_u) > user_cap:
                    compact_u = compact_u[:user_cap] + '…'
                img_tag = ' [含插图]' if has_img else ''
                timeline_entries.append(f"[U{u_no}]{img_tag} {compact_u}")
        else:
            a_no += 1
            paras = [p.strip() for p in content.split('\n') if p.strip()]
            flat_head = re.sub(r'\s+', ' ', ' '.join(paras[:3]))
            flat_tail = re.sub(r'\s+', ' ', paras[-1]) if paras else ''
            head_limit = ai_img_head_len if prev_had_image else ai_head_len
            head_snip = flat_head[:head_limit] + ('…' if len(flat_head) > head_limit else '')
            tail_snip = flat_tail[-ai_tail_len:] if len(flat_tail) > ai_tail_len else flat_tail
            kws = extract_turn_keywords(content, max_terms=5)
            kw_str = f" | 关键词:{','.join(kws)}" if kws else ''
            img_note = ' [承接插图外观]' if prev_had_image else ''
            timeline_entries.append(
                f"  -> [AI{a_no}] ({len(content)}字){img_note} 头:{head_snip} | 尾:{tail_snip}{kw_str}"
            )
            prev_had_image = False

    fixed_lines = header_lines + prefix_lines + timeline_heading
    fixed_bytes = _utf8_len('\n'.join(fixed_lines)) + 1
    rem_bytes = max(512, max_bytes - fixed_bytes)
    rem_lines = max(4, max_lines - len(fixed_lines))

    # Optional legacy budget_chars support if explicitly passed by a caller
    effective_rem_chars = None
    if budget_chars is not None and budget_chars > 0:
        fixed_chars = len('\n'.join(fixed_lines)) + 1
        effective_rem_chars = max(256, budget_chars - fixed_chars)

    def _fits_timeline(entries):
        joined = '\n'.join(entries)
        if len(entries) > rem_lines:
            return False
        if _utf8_len(joined) > rem_bytes:
            return False
        if effective_rem_chars is not None and len(joined) > effective_rem_chars:
            return False
        return True

    if _fits_timeline(timeline_entries):
        selected_timeline = timeline_entries
    else:
        # Message/line-boundary head + tail selection (30% head opening, 70% recent climax)
        marker_tpl = "... [中段 {omitted} 条消息已按预算截断，优先保留开端、转折与近期高潮] ..."
        marker_reserve_bytes = _utf8_len(marker_tpl.format(omitted=99999)) + 2
        marker_reserve_chars = len(marker_tpl.format(omitted=99999)) + 2
        avail_bytes = max(256, rem_bytes - marker_reserve_bytes)
        avail_lines = max(2, rem_lines - 1)
        avail_chars = (
            max(200, effective_rem_chars - marker_reserve_chars)
            if effective_rem_chars is not None
            else None
        )

        head_byte_budget = int(avail_bytes * 0.30)
        head_line_budget = max(1, int(avail_lines * 0.30))
        head_char_budget = int(avail_chars * 0.30) if avail_chars is not None else None

        head_sel = []
        hb = 0
        hc = 0
        for entry in timeline_entries:
            eb = _utf8_len(entry) + (1 if head_sel else 0)
            ec = len(entry) + (1 if head_sel else 0)
            if len(head_sel) >= head_line_budget or hb + eb > head_byte_budget:
                break
            if head_char_budget is not None and hc + ec > head_char_budget:
                break
            head_sel.append(entry)
            hb += eb
            hc += ec

        tail_byte_budget = max(128, avail_bytes - hb)
        tail_line_budget = max(1, avail_lines - len(head_sel))
        tail_char_budget = max(128, avail_chars - hc) if avail_chars is not None else None

        tail_rev = []
        tb = 0
        tc = 0
        min_tail_idx = len(head_sel)
        for idx in range(len(timeline_entries) - 1, min_tail_idx - 1, -1):
            entry = timeline_entries[idx]
            eb = _utf8_len(entry) + (1 if tail_rev else 0)
            ec = len(entry) + (1 if tail_rev else 0)
            if len(tail_rev) >= tail_line_budget or tb + eb > tail_byte_budget:
                break
            if tail_char_budget is not None and tc + ec > tail_char_budget:
                break
            tail_rev.append(entry)
            tb += eb
            tc += ec

        tail_sel = list(reversed(tail_rev))
        omitted = max(0, len(timeline_entries) - len(head_sel) - len(tail_sel))
        if omitted > 0:
            marker = marker_tpl.format(omitted=omitted)
            selected_timeline = head_sel + [marker] + tail_sel
        else:
            selected_timeline = head_sel + tail_sel

    all_lines = fixed_lines + selected_timeline
    # Final hard-cap safety net on line boundaries (guaranteed <= max_bytes & <= max_lines)
    if len(all_lines) > max_lines or _utf8_len('\n'.join(all_lines)) > max_bytes:
        all_lines = _cap_lines_block(
            all_lines,
            max_bytes=max_bytes,
            max_lines=max_lines,
            ellipsis_line='... [简报达到单次读取上限，尾部已按行边界收口] ...',
        )

    return '\n'.join(all_lines)


def _slice_tail_pairs(cleaned, pair_count):
    """Return the last `pair_count` pairs aligned to a natural User boundary when possible."""
    if not cleaned:
        return []
    target_msgs = max(2, int(pair_count) * 2)
    start_idx = max(0, len(cleaned) - target_msgs)
    if start_idx > 0 and cleaned[start_idx]['role'] == 'assistant' and cleaned[start_idx - 1]['role'] == 'user':
        start_idx -= 1
    return cleaned[start_idx:]


def select_recent_dialogue(
    turns,
    user_name,
    char_name,
    speaker_style='bracket',
    recent_pairs=2,
    min_chars=1800,
    max_chars=4200,
):
    """
    Pick the cleanest last N User+AI pairs as verbatim style/scene anchors.
    - Filters trailing truncated AI retries and consecutive duplicate User sends
    - Auto-expands by +1 pair if selected text is shorter than min_chars AND still fits max_chars
    - Soft-caps overly long multi-pair tails by stepping back to the full final 1 User+AI pair
      (never truncates the final AI reply body itself)
    """
    if not turns:
        return ""

    ai_lens = sorted(len(t['content']) for t in turns if t['role'] == 'assistant' and t.get('content'))
    med_ai = _percentile(ai_lens, 0.5) if ai_lens else 0

    # Clean out obviously aborted AI turns and superseded consecutive duplicate user turns
    cleaned = []
    for t in turns:
        if t['role'] == 'assistant' and is_likely_truncated_ai(t['content'], median_len=med_ai):
            continue
        if t['role'] == 'user' and cleaned and cleaned[-1]['role'] == 'user':
            # Keep the newer revised user message if user sent twice in a row
            cleaned[-1] = t
            continue
        cleaned.append(t)

    if not cleaned:
        cleaned = turns

    def _chars_of(msgs):
        return sum(len(m['content']) for m in msgs)

    pairs = max(1, int(recent_pairs))
    selected = _slice_tail_pairs(cleaned, pairs)

    # Step down gracefully toward the full final 1 pair if multi-pair tail exceeds max_chars
    if max_chars and max_chars > 0:
        while pairs > 1 and _chars_of(selected) > max_chars:
            pairs -= 1
            selected = _slice_tail_pairs(cleaned, pairs)

    # Auto-expand by +1 pair only when tail is unusually short AND expansion stays within max_chars
    if min_chars and _chars_of(selected) < min_chars:
        expanded = _slice_tail_pairs(cleaned, pairs + 1)
        if len(expanded) > len(selected):
            if not max_chars or max_chars <= 0 or _chars_of(expanded) <= max_chars:
                selected = expanded

    blocks = []
    for t in selected:
        sp = user_name if t['role'] == 'user' else char_name
        body = t['content'].strip()
        if speaker_style == 'colon':
            blocks.append(f"{sp}: {body}")
        else:
            blocks.append(f"【{sp}】\n{body}")
    return "\n\n".join(blocks)
