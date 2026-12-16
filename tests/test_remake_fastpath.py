# -*- coding: utf-8 -*-
"""
Unit tests + live stdio MCP server smoke test for roleplay-remake fast-path optimization.
Pure Python standard library (unittest).
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import adapters  # noqa: E402
import analyzer  # noqa: E402
import remake_chat  # noqa: E402
import xml_builder  # noqa: E402


def _find_forbidden_schema_keys(obj, path=""):
    hits = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            cur = f"{path}.{k}" if path else k
            if k in ("default", "additionalProperties"):
                hits.append(cur)
            hits.extend(_find_forbidden_schema_keys(v, cur))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_find_forbidden_schema_keys(item, f"{path}[{idx}]"))
    return hits


class TestXmlAndGuardrails(unittest.TestCase):
    def test_extract_xml_blocks_immune_to_inline_backticks(self):
        pack = (
            "Write Alice's next reply in a fictional chat between Alice and Bob.\n"
            "请严格遵循以下各 XML 模块设定，并无缝承接文件最末尾 `<recent_dialogue>` 中的最新现场继续回复。\n"
            "\n"
            "<worldbook>\n"
            "# 世界观、性格深层机制与背景设定集\n"
            "【模块使用规则】：\n"
            "1. 防文风污染：以下内容仅为客观背景与设定底座。\n\n"
            "<character_lorebook>\n"
            "这里提到 `<character_card character_id=\"fake_id\">` 只是说明，不应误提取。\n"
            "</character_lorebook>\n\n"
            "<chat_lorebook id=\"lb_storm\" title=\"雨夜番外\" priority=\"override\">\n"
            "<!-- 本局专属世界书 -->\n"
            "今晚全城停电。\n"
            "</chat_lorebook>\n"
            "</worldbook>\n\n"
            "<user_persona>\n"
            "# 用户角色设定：Bob\n"
            "【仅供理解Bob的外貌、能力与性格底色】\n\n"
            "普通侦探，随身带怀表。\n"
            "</user_persona>\n\n"
            "<character_card character_id=\"alice_real\">\n"
            "# 扮演角色完整设定：Alice\n"
            "【用户角色（Bob）交互边界：严禁替Bob生成台词、心理描写或决定下一步行动；严禁开启全知读心视角！】\n\n"
            "古董店店主，擅长修表。\n"
            "</character_card>\n\n"
            "<current_story_status>\n"
            "## 1. 当前最新状态\n雨夜停电，两人在柜台后点蜡烛。\n"
            "</current_story_status>\n\n"
            "<story_memory>\n"
            "第一卷在钟楼相识。\n"
            "</story_memory>\n\n"
            "<style_and_length_rules>\n"
            "按需点缀 0–1 处最贴切的 `<current_story_status>` 专属梗或 `<story_memory>` 里程碑。\n"
            "</style_and_length_rules>\n\n"
            "<recent_dialogue>\n"
            "【Bob】\n蜡烛快烧完了。\n\n"
            "【Alice】\n别动，我抽屉里还有半截。\n"
            "</recent_dialogue>\n"
        )

        blocks = adapters.extract_xml_blocks(pack)
        self.assertEqual(set(blocks.keys()), {
            "worldbook", "user_persona", "character_card",
            "current_story_status", "story_memory",
            "style_and_length_rules", "recent_dialogue",
        })
        # recent_dialogue must NOT swallow earlier blocks starting from line 2's `<recent_dialogue>`
        self.assertNotIn("<worldbook>", blocks["recent_dialogue"])
        self.assertNotIn("<character_card", blocks["recent_dialogue"])
        self.assertIn("蜡烛快烧完了", blocks["recent_dialogue"])
        self.assertIn("第一卷在钟楼相识", blocks["story_memory"])
        self.assertEqual(adapters.extract_character_id_attr(pack), "alice_real")

        # Single-line block fallback still works
        single = "说明里提到 `<story_memory>` 标签。\n<story_memory>单行摘要内容</story_memory>\n"
        single_blocks = adapters.extract_xml_blocks(single)
        self.assertEqual(single_blocks.get("story_memory"), "单行摘要内容")

    def test_strip_embedded_guardrails_legacy_and_new(self):
        legacy_up = (
            "# 用户角色设定：Bob\n"
            "【使用边界：仅供理解Bob的外貌、能力与性格底色。严禁替Bob生成台词、心理描写或决定下一步行动；严禁开启全知读心视角！】\n\n"
            "真实用户正文"
        )
        new_up = (
            "# 用户角色设定：Bob\n"
            "【仅供理解Bob的外貌、能力与性格底色】\n\n"
            "真实用户正文"
        )
        doubled_up = (
            "# 用户角色设定：Bob\n"
            "【仅供理解Bob的外貌、能力与性格底色】\n\n"
            + legacy_up
        )
        self.assertEqual(adapters.strip_embedded_guardrails("user_persona", legacy_up), "真实用户正文")
        self.assertEqual(adapters.strip_embedded_guardrails("user_persona", new_up), "真实用户正文")
        self.assertEqual(adapters.strip_embedded_guardrails("user_persona", doubled_up), "真实用户正文")

        # Confirm xml_builder no longer duplicates the forbidden-action sentence inside <user_persona>
        static = xml_builder._build_static_sections(
            char_name="Alice",
            user_name="Bob",
            user_persona_body="真实用户正文",
            character_card_body="真实角色正文",
            character_id="alice_real",
        )
        self.assertNotIn("严禁替Bob生成台词", static["user_persona_section"])
        self.assertIn("严禁替Bob生成台词", static["character_card_section"])


class TestAnalyzerCaps(unittest.TestCase):
    def _dummy_stats(self):
        return {
            "ai_turn_count": 100,
            "clean_ai_count": 100,
            "char_median": 800,
            "para_median": 6,
            "pov": "first_person",
            "narration_format": "plain_prose",
            "dialogue_ratio": 0.4,
            "narration_ratio": 0.6,
            "target_min": 500,
            "target_max": 900,
            "address_pronoun": "你",
        }

    def test_brief_dual_cap_high_lines_and_high_bytes(self):
        # Case A: 900 messages (high line count) + 250-line inherited memory
        turns_many = []
        for i in range(450):
            turns_many.append({"role": "user", "content": f"第{i}轮用户发言测试内容。"})
            turns_many.append({"role": "assistant", "content": f"第{i}轮角色回复内容，情节推进与日常互动。" * 4})

        big_prev = {
            "current_story_status": "\n".join(f"- 状态条目 {i}：保留细节说明。" for i in range(180)),
            "story_memory": "\n".join(f"- 里程碑 {i}：重要剧情记录与伏笔说明。" * 4 for i in range(180)),
        }

        brief_a = analyzer.build_compact_brief(
            turns_many, "Bob", "Alice", self._dummy_stats(), prev_xml=big_prev, rolling=True
        )
        self.assertLessEqual(len(brief_a.encode("utf-8")), 42000)
        self.assertLessEqual(brief_a.count("\n") + 1, 760)
        self.assertIn("按预算截断", brief_a)
        # Timeline tail (recent climax) must be preserved on message boundary
        self.assertIn("[AI450]", brief_a)

        # Case B: heavy UTF-8 multi-byte Chinese content exceeding 42KB with fewer lines
        turns_heavy = []
        for i in range(120):
            turns_heavy.append({"role": "user", "content": f"用户长输入{i}：" + ("汉字测试文本" * 90)})
            turns_heavy.append({"role": "assistant", "content": f"角色长回复{i}：" + ("细腻描写文本“核心梗”" * 120)})
        brief_b = analyzer.build_compact_brief(
            turns_heavy, "Bob", "Alice", self._dummy_stats(), prev_xml=big_prev, rolling=True
        )
        self.assertLessEqual(len(brief_b.encode("utf-8")), 42000)
        self.assertLessEqual(brief_b.count("\n") + 1, 760)
        self.assertIn("[AI120]", brief_b)

    def test_recent_dialogue_soft_cap_fallback_to_full_final_pair(self):
        # 2 long pairs (> 6000 chars total) -> step down to complete final 1 pair without cutting AI body
        long_ai_1 = "第一段长回复结尾。" + ("这是一段很长的前轮细腻描写。" * 210) + "前轮收尾。"
        long_ai_2 = "最新一轮开头。" + ("这是最新一轮极其重要的高潮描写。" * 200) + "最新一轮完整收尾。"
        turns = [
            {"role": "user", "content": "前轮用户输入。"},
            {"role": "assistant", "content": long_ai_1},
            {"role": "user", "content": "最新用户输入。"},
            {"role": "assistant", "content": long_ai_2},
        ]
        recent = analyzer.select_recent_dialogue(turns, "Bob", "Alice", recent_pairs=2, max_chars=4200)
        self.assertNotIn("前轮用户输入", recent)
        self.assertIn("最新用户输入", recent)
        self.assertIn("最新一轮完整收尾。", recent)
        self.assertIn(long_ai_2, recent)

        # Even if final 1 pair alone exceeds max_chars, never truncate final AI reply body
        huge_ai = "超长单轮起点。" + ("高张力场景展开。" * 700) + "超长单轮终点。"
        turns_huge = [
            {"role": "user", "content": "上一轮。"},
            {"role": "assistant", "content": "上一轮回复。" * 100},
            {"role": "user", "content": "最后一轮触发。"},
            {"role": "assistant", "content": huge_ai},
        ]
        recent_huge = analyzer.select_recent_dialogue(turns_huge, "Bob", "Alice", recent_pairs=2, max_chars=4200)
        self.assertIn("超长单轮终点。", recent_huge)
        self.assertNotIn("上一轮回复", recent_huge)

        # Short pairs (< 1800 chars) auto-expand when still <= max_chars
        short_turns = [
            {"role": "user", "content": "早安。"},
            {"role": "assistant", "content": "早安，今天天气不错，我们去吃早饭吧。" * 6},
            {"role": "user", "content": "好呀。"},
            {"role": "assistant", "content": "那我先去拿外套和钥匙。" * 6},
            {"role": "user", "content": "走吧。"},
            {"role": "assistant", "content": "嗯，牵着我的手，别走散了。" * 6},
        ]
        recent_short = analyzer.select_recent_dialogue(short_turns, "Bob", "Alice", recent_pairs=2, min_chars=1800, max_chars=4200)
        self.assertIn("早安。", recent_short)
        self.assertIn("走吧。", recent_short)


class TestRemakeEndToEndAndMcpSmoke(unittest.TestCase):
    def _create_sample_chat_and_prev_pack(self, root: Path):
        prev_pack_path = root / "vol1_startup_pack.txt"
        prev_pack_path.write_text(
            "Write Alice's next reply in a fictional chat between Alice and Bob.\n"
            "请无缝承接文件最末尾 `<recent_dialogue>` 继续回复。\n\n"
            "<worldbook>\n"
            "# 世界观、性格深层机制与背景设定集\n"
            "【模块使用规则】：\n"
            "1. 防文风污染：客观背景。\n\n"
            "<character_lorebook>\n"
            "雾都古董街常驻背景设定。\n"
            "</character_lorebook>\n\n"
            "<chat_lorebook id=\"lb_clock\" title=\"钟楼夜巡\" priority=\"override\">\n"
            "<!-- 本局世界书 -->\n"
            "午夜钟声敲响三次后会起雾。\n"
            "</chat_lorebook>\n"
            "</worldbook>\n\n"
            "<character_card character_id=\"alice_test\">\n"
            "# 扮演角色完整设定：Alice\n"
            "【用户角色（Bob）交互边界：严禁替Bob生成台词、心理描写或决定下一步行动；严禁开启全知读心视角！】\n\n"
            "冷静温柔的修表师。\n"
            "</character_card>\n\n"
            "<current_story_status>\n"
            "## 1. 当前最新状态\n第一卷结尾，两人在店里喝红茶。\n"
            "</current_story_status>\n\n"
            "<story_memory>\n"
            "第一卷里程碑：在钟楼下修好了旧怀表。\n"
            "</story_memory>\n\n"
            "<recent_dialogue>\n"
            "【Bob】\n茶凉了。\n\n"
            "【Alice】\n我再去续一点热水。\n"
            "</recent_dialogue>\n",
            encoding="utf-8",
        )

        chat_path = root / "vol2_chat.txt"
        lines = []
        for i in range(1, 7):
            lines.append(f"Bob: 第{i}回合对话，我们检查怀表里的暗格吧。")
            lines.append(
                f"Alice: （我轻轻拧开铜质表盖，指尖拂过微凉的齿轮。）\n"
                f"“你看，第{i}道刻度下面刻着《星图密码》。”\n"
                f"（烛光在柜台上晃了晃，我抬眼看向你，把铜钥匙递到你掌心。）"
            )
        chat_path.write_text("\n\n".join(lines), encoding="utf-8")
        return chat_path, prev_pack_path

    def test_pure_functions_split_inherited_assets_and_soft_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "plugin_data"
            workdir = root / "work"
            out_dir = root / "out"
            chat_path, prev_pack_path = self._create_sample_chat_and_prev_pack(root)

            # Prepare must emit zero stdout
            stdout_buf = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf):
                prep = remake_chat.prepare_remake(
                    input_path=str(chat_path),
                    prev_pack=str(prev_pack_path),
                    data_dir=str(data_dir),
                    workdir=str(workdir),
                )
            self.assertEqual(stdout_buf.getvalue(), "")

            manifest = json.loads(Path(prep["manifest_path"]).read_text(encoding="utf-8"))
            self.assertNotIn("inherited_xml", manifest)
            self.assertNotIn("inherited_chat_lorebooks", manifest)
            inherited_file = Path(prep["inherited_assets_path"])
            self.assertTrue(inherited_file.is_file())
            inherited_data = json.loads(inherited_file.read_text(encoding="utf-8"))
            self.assertIn("worldbook", inherited_data["inherited_xml"])
            self.assertEqual(len(inherited_data["inherited_chat_lorebooks"]), 1)

            # Assemble with JSON-string summary (wrapped in markdown fence) + soft warning triggers
            fenced_summary = "```json\n" + json.dumps({
                "current_story_status": "## 1. 当前最新状态\n拿到铜钥匙。\n## 2. 专属梗（Upsert）\n- 《星图密码》",
                "story_memory": "第一卷与第二卷合并总结。" * 260,  # > 3500 chars + bloat vs prev
                "worldbook_note": "",
                "cleaned_character_card": "",
            }, ensure_ascii=False) + "\n```"

            stdout_buf2 = io.StringIO()
            with contextlib.redirect_stdout(stdout_buf2):
                asm = remake_chat.assemble_remake(
                    workdir=str(workdir),
                    summary=fenced_summary,
                    data_dir=str(data_dir),
                    out_dir=str(out_dir),
                    volume="第三卷启动包",
                )
            self.assertEqual(stdout_buf2.getvalue(), "")
            self.assertTrue(Path(asm["output_path"]).is_file())
            # Soft warnings recorded without blocking write
            self.assertGreaterEqual(len(asm["warnings"]), 2)
            out_text = Path(asm["output_path"]).read_text(encoding="utf-8")
            self.assertIn("雾都古董街常驻背景设定", out_text)
            self.assertIn("钟楼夜巡", out_text)
            self.assertIn('character_id="alice_test"', out_text)

            # Missing required field must raise ValueError
            with self.assertRaises(ValueError):
                remake_chat.assemble_remake(
                    workdir=str(workdir),
                    summary={"current_story_status": "ok", "story_memory": ""},
                    data_dir=str(data_dir),
                    out_dir=str(out_dir),
                )

    def test_unclassified_previews_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            paths = []
            for i in range(5):
                p = root / f"note_{i}.txt"
                p.write_text(("这是一段很长的未知文件预览内容测试。" * 40) + "\n第二行", encoding="utf-8")
                paths.append(str(p))
            previews = remake_chat.build_unclassified_previews(paths, max_files=3, max_lines=10, max_bytes=300)
            self.assertEqual(len(previews), 3)
            for item in previews:
                self.assertLessEqual(len(item["preview"].encode("utf-8")), 300)

    def test_live_mcp_server_stdio_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data_dir = root / "plugin_data"
            out_dir = root / "out"
            chat_path, prev_pack_path = self._create_sample_chat_and_prev_pack(root)

            proc = subprocess.Popen(
                [
                    sys.executable,
                    "-u",
                    str(SCRIPTS_DIR / "mcp_server.py"),
                    "--plugin-root",
                    str(REPO_ROOT),
                    "--data-dir",
                    str(data_dir),
                ],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )

            def rpc(req_id, method, params=None):
                frame = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
                proc.stdin.write(json.dumps(frame, ensure_ascii=False) + "\n")
                proc.stdin.flush()
                raw_line = proc.stdout.readline()
                self.assertTrue(raw_line, f"EOF waiting for response to {method}")
                return json.loads(raw_line)

            try:
                # 1. initialize handshake
                init_resp = rpc(1, "initialize", {"protocolVersion": "2025-03-26"})
                self.assertEqual(init_resp["id"], 1)
                self.assertIn("serverInfo", init_resp["result"])

                # 2. tools/list schema compliance
                list_resp = rpc(2, "tools/list")
                tools = {t["name"]: t for t in list_resp["result"]["tools"]}
                self.assertIn("open_rp_portrait", tools)
                self.assertIn("rp_remake_run", tools)
                remake_tool = tools["rp_remake_run"]
                full_tool_name = f"mcp_antigravity-roleplay-helper_rp_{remake_tool['name']}"
                self.assertLessEqual(len(full_tool_name), 64)
                self.assertNotIn("_meta", remake_tool)
                forbidden = _find_forbidden_schema_keys(remake_tool["inputSchema"])
                self.assertEqual(forbidden, [], f"Forbidden schema keys found: {forbidden}")

                # 3. Empty-chat _meta UUID guard
                empty_meta_resp = rpc(3, "tools/call", {
                    "name": "rp_remake_run",
                    "arguments": {"action": "prepare"},
                    "_meta": {"conversationId": "00000000-0000-4000-8000-000000000000"},
                })
                empty_text = empty_meta_resp["result"]["content"][0]["text"]
                empty_data = json.loads(empty_text)
                self.assertEqual(empty_data["status"], "needs_target")
                self.assertLessEqual(len(empty_text.encode("utf-8")), 3072)

                # 4. Prepare external chat + prev_pack
                prep_resp = rpc(4, "tools/call", {
                    "name": "rp_remake_run",
                    "arguments": {
                        "action": "prepare",
                        "input_path": str(chat_path),
                        "prev_pack": str(prev_pack_path),
                    },
                })
                self.assertFalse(prep_resp["result"].get("isError"))
                prep_text = prep_resp["result"]["content"][0]["text"]
                self.assertLessEqual(len(prep_text.encode("utf-8")), 3072)
                prep_data = json.loads(prep_text)
                self.assertEqual(prep_data["status"], "prepared")
                self.assertLessEqual(prep_data["brief_bytes"], 42000)
                self.assertLessEqual(prep_data["brief_lines"], 760)

                # 5. Assemble with JSON-string summary tolerance
                asm_resp = rpc(5, "tools/call", {
                    "name": "rp_remake_run",
                    "arguments": {
                        "action": "assemble",
                        "workdir": prep_data["workdir"],
                        "out_dir": str(out_dir),
                        "volume": "第三卷启动包",
                        "summary": json.dumps({
                            "current_story_status": "## 1. 当前最新状态\n找到《星图密码》与铜钥匙。\n## 2. 专属梗、暗语、敏感带与道具服饰词典（按需自然调用）\n- 《星图密码》",
                            "story_memory": "第一卷修好怀表；第二卷在暗格中发现《星图密码》与铜钥匙。",
                            "worldbook_note": "",
                            "cleaned_character_card": "",
                        }, ensure_ascii=False),
                    },
                })
                self.assertFalse(asm_resp["result"].get("isError"))
                asm_text = asm_resp["result"]["content"][0]["text"]
                self.assertLessEqual(len(asm_text.encode("utf-8")), 1024)
                asm_data = json.loads(asm_text)
                self.assertEqual(asm_data["status"], "assembled")
                self.assertTrue(Path(asm_data["output_path"]).is_file())
            finally:
                proc.stdin.close()
                proc.wait(timeout=5)
                stderr_out = proc.stderr.read()
                proc.stdout.close()
                proc.stderr.close()
                self.assertEqual(proc.returncode, 0, f"mcp_server exited with {proc.returncode}, stderr={stderr_out}")


if __name__ == "__main__":
    unittest.main(verbosity=2)
