# -*- coding: utf-8 -*-
"""
Zero-dependency stdio MCP Server for antigravity-roleplay-helper (SEP-1865 MCP App).

Serves the lightweight side-pane (aux_pane) RP portrait viewer with per-conversation
isolation, isolated PLUGIN_DATA storage, and zero model token overhead.
"""

import argparse
import base64
import contextlib
import ctypes
import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import adapters  # noqa: E402
import binding_store  # noqa: E402
import character_store  # noqa: E402
import detector  # noqa: E402
import lorebook_store  # noqa: E402
import remake_chat  # noqa: E402
import xml_builder  # noqa: E402

APP_URI = "ui://roleplay-helper/portrait.html"
SERVER_INFO = {"name": "antigravity-roleplay-helper", "version": "1.1.0"}


def _send(msg: Dict[str, Any]) -> None:
    line = json.dumps(msg, ensure_ascii=False)
    sys.stdout.write(line + "\n")
    sys.stdout.flush()


def _result(req_id: Any, result: Dict[str, Any]) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "result": result})


def _error(req_id: Any, code: int, message: str) -> None:
    _send({"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}})


def _copy_text_to_clipboard(text: str) -> Tuple[bool, str]:
    """
    Write UTF-8 text to the OS clipboard reliably without flashing console windows.
    - Windows: native Win32 CF_UNICODETEXT via ctypes (handles full Unicode & long text).
    - macOS: pbcopy; Linux: wl-copy / xclip / xsel.
    """
    if os.name == "nt":
        try:
            from ctypes import wintypes

            CF_UNICODETEXT = 13
            GMEM_MOVEABLE = 0x0002

            user32 = ctypes.windll.user32
            kernel32 = ctypes.windll.kernel32

            user32.OpenClipboard.argtypes = [wintypes.HWND]
            user32.OpenClipboard.restype = wintypes.BOOL
            user32.EmptyClipboard.argtypes = []
            user32.EmptyClipboard.restype = wintypes.BOOL
            user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
            user32.SetClipboardData.restype = wintypes.HANDLE
            user32.CloseClipboard.argtypes = []
            user32.CloseClipboard.restype = wintypes.BOOL

            kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
            kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
            kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
            kernel32.GlobalLock.restype = ctypes.c_void_p
            kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
            kernel32.GlobalUnlock.restype = wintypes.BOOL
            kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
            kernel32.GlobalFree.restype = wintypes.HGLOBAL

            # Normalize to CRLF for Windows clipboard friendliness
            norm = (text or "").replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\r\n")
            utf16_bytes = norm.encode("utf-16-le") + b"\x00\x00"

            opened = False
            for _ in range(5):
                if user32.OpenClipboard(None):
                    opened = True
                    break
                time.sleep(0.025)
            if not opened:
                raise OSError("OpenClipboard busy")

            h_mem = None
            try:
                user32.EmptyClipboard()
                h_mem = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(utf16_bytes))
                if not h_mem:
                    raise MemoryError("GlobalAlloc failed")
                ptr = kernel32.GlobalLock(h_mem)
                if not ptr:
                    kernel32.GlobalFree(h_mem)
                    h_mem = None
                    raise MemoryError("GlobalLock failed")
                try:
                    ctypes.memmove(ptr, utf16_bytes, len(utf16_bytes))
                finally:
                    kernel32.GlobalUnlock(h_mem)
                if not user32.SetClipboardData(CF_UNICODETEXT, h_mem):
                    kernel32.GlobalFree(h_mem)
                    h_mem = None
                    raise OSError("SetClipboardData failed")
                # Ownership transfers to OS after SetClipboardData succeeds
                h_mem = None
                return True, "win32"
            finally:
                user32.CloseClipboard()
                if h_mem:
                    kernel32.GlobalFree(h_mem)
        except Exception as e:
            return False, f"win32_error: {e}"

    # macOS / Linux fallback
    cmds = [["pbcopy"]] if sys.platform == "darwin" else [["wl-copy"], ["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]]
    for cmd in cmds:
        try:
            proc = subprocess.run(cmd, input=(text or "").encode("utf-8"), check=True, timeout=3)
            if proc.returncode == 0:
                return True, cmd[0]
        except Exception:
            continue
    return False, "no_clipboard_cmd"


class PortraitServer:
    _STORE_ERR_EN = {
        "character_id 不能为空": "character_id is required",
        "角色卡 JSON 必须为对象结构": "Character card JSON must be a JSON object",
        "文件不是有效的 PNG 图片": "File is not a valid PNG image",
        "PNG 数据块已截断或损坏": "PNG chunk is truncated or corrupted",
        "PNG 缺少 IHDR 文件头": "PNG is missing IHDR header",
        "空的酒馆元数据块": "Empty SillyTavern metadata chunk",
        "无法解码 PNG 中的酒馆角色卡 JSON 数据": "Failed to decode character card JSON from PNG",
        "该 PNG 图片不包含酒馆角色卡元数据（chara / ccv3）": "This PNG does not contain SillyTavern character metadata (chara / ccv3)",
        "角色名不能为空": "Character name is required",
        "lorebook_id 不能为空": "lorebook_id is required",
        "世界书标题不能为空": "Lorebook title cannot be empty",
        "世界书 JSON 顶层必须为对象": "Lorebook JSON root must be a JSON object",
        "世界书正文为空": "Lorebook content is empty",
        "未在 JSON 中找到有效的 entries 世界书条目列表": "No valid entries found in Lorebook JSON",
        "世界书中没有已启用的非空条目": "No enabled non-empty entries found in Lorebook JSON",
    }

    def __init__(self, plugin_root: Path, data_dir: Path) -> None:
        self.plugin_root = plugin_root
        self.data_dir = data_dir
        self.html_path = plugin_root / "ui" / "portrait_app.html"

    def _ui_settings(self) -> Dict[str, Any]:
        return detector.load_ui_settings(self.data_dir)

    def _ui_lang(self) -> str:
        return self._ui_settings()["ui_lang"]

    def _t(self, zh: str, en: str) -> str:
        return en if self._ui_lang() == "en" else zh

    def _localize_err(self, err: Any) -> str:
        msg = str(err)
        if self._ui_lang() == "en":
            return self._STORE_ERR_EN.get(msg, msg)
        return msg

    def _build_state(self, session_override: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        characters = detector.load_character_library(self.plugin_root, self.data_dir)
        if session_override is not None:
            active = dict(session_override)
        else:
            loaded = detector.load_active_session(self.data_dir)
            loaded_cid = (loaded.get("conversation_id") or "").strip().lower()
            if loaded_cid:
                active = detector.resolve_conversation_session(
                    conversation_id=loaded_cid,
                    transcript_path=None,
                    last_user_input=None,
                    plugin_root=self.plugin_root,
                    data_dir=self.data_dir,
                    write_active=False,
                )
            else:
                active = dict(loaded)

        conv_id = (active.get("conversation_id") or "").strip().lower() or None
        binding_view = detector.build_binding_view(self.data_dir, conv_id, characters) if conv_id else None
        if binding_view is not None:
            active["is_rp"] = True
            active["bound"] = True
            active["character_id"] = binding_view["character_id"]
            active["character_name"] = binding_view["character_name"]
            active["override_sprite"] = binding_view["override_sprite"]
            active["override_sprite_filename"] = binding_view["override_sprite_filename"]
            active["sprite_source"] = binding_view["sprite_source"]
        else:
            active.setdefault("bound", False)
            active.setdefault("override_sprite", None)
            active.setdefault("override_sprite_filename", None)

        prefs = detector.load_prefs(self.data_dir, conversation_id=conv_id)
        chat_lorebooks = lorebook_store.list_lorebooks(self.data_dir)
        ui_settings = self._ui_settings()
        return {
            "active_session": active,
            "binding": binding_view,
            "characters": characters,
            "chat_lorebooks": chat_lorebooks,
            "prefs": prefs,
            "ui_lang": ui_settings["ui_lang"],
            "ui_lang_pref": ui_settings["ui_lang_pref"],
            "system_lang": ui_settings["system_lang"],
            "portraits_root": str(self.data_dir / "portraits"),
        }

    def _find_character(self, char_id: str) -> Optional[Dict[str, Any]]:
        for ch in detector.load_character_library(self.plugin_root, self.data_dir):
            if ch["id"] == char_id or ch["name"] == char_id:
                return ch
        return None

    def _extract_conv_id(self, obj: Any) -> Optional[str]:
        if not obj:
            return None
        uuid_re = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
        if isinstance(obj, str):
            m = uuid_re.search(obj)
            return m.group(0).lower() if m else None
        if isinstance(obj, dict):
            for k in ("conversationId", "conversation_id", "cascadeId", "cascade_id", "sessionId", "session_id"):
                if k in obj:
                    found = self._extract_conv_id(obj[k])
                    if found:
                        return found
            for v in obj.values():
                found = self._extract_conv_id(v)
                if found:
                    return found
        elif isinstance(obj, list):
            for item in obj:
                found = self._extract_conv_id(item)
                if found:
                    return found
        return None

    def _resolve_session_from_context(self, meta: Any = None, host_context: Any = None) -> Optional[Dict[str, Any]]:
        try:
            conv_id = self._extract_conv_id(meta) or self._extract_conv_id(host_context)
            if conv_id:
                return detector.resolve_conversation_session(
                    conversation_id=conv_id,
                    transcript_path=None,
                    last_user_input=None,
                    plugin_root=self.plugin_root,
                    data_dir=self.data_dir,
                    write_active=False,
                )
        except Exception:
            pass
        return None

    def tool_open_rp_portrait(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        tab_session = self._resolve_session_from_context(meta=meta, host_context=args.get("hostContext"))
        state = self._build_state(session_override=tab_session)
        active = state["active_session"]
        if active.get("is_rp") and active.get("character_name"):
            summary = self._t(
                f"RP 立绘面板已就绪（当前识别角色：{active['character_name']}）。",
                f"RP portrait pane ready (detected character: {active['character_name']}).",
            )
        else:
            summary = self._t(
                "RP 立绘面板已就绪（当前为普通对话，立绘默认隐藏）。",
                "RP portrait pane ready (regular chat, portrait hidden by default).",
            )
        # Keep the entrypoint CallToolResult tiny (<1 KB) so Antigravity can reliably
        # persist/restore aux_pane tabs even when the library has many large V2 cards.
        # Full character cards are hydrated immediately via the app-only get_state tool.
        return {
            "content": [{"type": "text", "text": summary}],
            "structuredContent": {
                "ready": True,
                "active_session": active,
            },
        }

    def tool_get_state(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        tab_session = self._resolve_session_from_context(meta=meta, host_context=args.get("hostContext"))
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": "ok"}],
            "structuredContent": state,
        }

    def tool_get_portrait_image(self, args: Dict[str, Any]) -> Dict[str, Any]:
        char_id = str(args.get("character_id") or "").strip()
        filename = str(args.get("filename") or "").strip()
        ch = self._find_character(char_id)
        if not ch:
            return {
                "content": [{"type": "text", "text": "character_not_found"}],
                "structuredContent": {"dataUrl": None, "filename": None},
            }

        target = None
        norm_fn = Path(filename).name.lower() if filename else ""
        for item in ch["portraits"]:
            if (
                not filename
                or item["filename"] == filename
                or item.get("ref") == filename
                or item["filename"].lower() == norm_fn
            ):
                target = item
                break

        if not target or not os.path.isfile(target["path"]):
            return {
                "content": [{"type": "text", "text": "no_portrait"}],
                "structuredContent": {"dataUrl": None, "filename": None},
            }

        raw = Path(target["path"]).read_bytes()
        ext = Path(target["path"]).suffix.lower()
        if ext in (".jpg", ".jpeg", ".jfif"):
            mime = "image/jpeg"
        elif ext == ".webp":
            mime = "image/webp"
        elif ext == ".png":
            mime = "image/png"
        elif ext == ".gif":
            mime = "image/gif"
        elif ext == ".avif":
            mime = "image/avif"
        else:
            mime, _ = mimetypes.guess_type(target["path"])
            if not mime or not mime.startswith("image/"):
                mime = "image/png"

        b64 = base64.b64encode(raw).decode("ascii")
        return {
            "content": [{"type": "text", "text": target["filename"]}],
            "structuredContent": {
                "dataUrl": f"data:{mime};base64,{b64}",
                "filename": target["filename"],
                "label": target["label"],
                "size": len(raw),
            },
        }

    def tool_upload_portrait(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        char_id = str(args.get("character_id") or "").strip()
        filename = str(args.get("filename") or "portrait.png").strip()
        data_url = str(args.get("dataUrl") or "").strip()
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id(args.get("conversation_id"))

        ch = self._find_character(char_id)
        if not ch:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"未找到角色：{char_id}", f"Character not found: {char_id}")}],
            }

        m = re.match(r"^data:(image/[a-zA-Z0-9.+-]+);base64,(.+)$", data_url, re.S)
        if not m:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("无效的图片数据格式", "Invalid image data format")}],
            }

        mime, b64_body = m.group(1), m.group(2)
        raw = base64.b64decode(b64_body)
        if len(raw) > 8 * 1024 * 1024:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("图片超过 8MB 上限，请压缩后再导入", "Image exceeds 8MB limit; please compress it first")}],
            }

        safe_name = re.sub(r'[\\/:*?"<>|\r\n\t]+', "_", Path(filename).name).strip()
        if not safe_name:
            ext = mimetypes.guess_extension(mime) or ".png"
            safe_name = f"portrait{ext}"
        if Path(safe_name).suffix.lower() not in detector.IMAGE_EXTS:
            ext = mimetypes.guess_extension(mime) or ".png"
            if ext == ".jpe":
                ext = ".jpg"
            safe_name = f"{safe_name}{ext}"

        dest_dir = Path(ch["folder_path"])
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest_path = dest_dir / safe_name
        dest_path.write_bytes(raw)
        saved_ref = character_store.to_portable_sprite_ref(self.data_dir, str(dest_path))

        set_as = str(args.get("set_as") or "").strip().lower()
        if set_as in ("default_sprite", "avatar", "both"):
            update_kwargs: Dict[str, Any] = {"char_id": ch["id"], "name": ch["name"]}
            if set_as in ("default_sprite", "both"):
                update_kwargs["default_sprite"] = saved_ref
            if set_as in ("avatar", "both"):
                update_kwargs["avatar"] = saved_ref
            character_store.upsert_character_from_fields(data_dir=self.data_dir, **update_kwargs)

        if not args.get("skip_select_pref"):
            existing_binding = binding_store.get_binding(self.data_dir, conv_id) if conv_id else None
            if existing_binding and existing_binding.get("character_id") == ch["id"]:
                # Bound conversation: persist as per-conversation override_sprite without touching V2 default_sprite
                binding_store.set_override_sprite(self.data_dir, conv_id, saved_ref)
            else:
                detector.save_prefs(
                    self.data_dir,
                    {"selected_portrait": {ch["id"]: safe_name}},
                    conversation_id=conv_id,
                )
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        if tab_session is None and conv_id:
            tab_session = detector.resolve_conversation_session(
                conversation_id=conv_id,
                transcript_path=None,
                last_user_input=None,
                plugin_root=self.plugin_root,
                data_dir=self.data_dir,
                write_active=False,
            )
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t(f"已导入立绘：{safe_name}", f"Imported portrait: {safe_name}")}],
            "structuredContent": {
                "saved_filename": safe_name,
                "saved_ref": saved_ref,
                "saved_path": str(dest_path),
                "state": state,
            },
        }

    def tool_save_prefs(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id((args or {}).get("conversation_id"))
        prefs = detector.save_prefs(self.data_dir, args or {}, conversation_id=conv_id)
        return {
            "content": [{"type": "text", "text": "prefs_saved"}],
            "structuredContent": {"prefs": prefs},
        }

    def tool_set_ui_lang(self, args: Dict[str, Any]) -> Dict[str, Any]:
        ui_lang = str((args or {}).get("ui_lang") or "auto").strip().lower()
        ui_settings = detector.save_ui_lang(self.data_dir, ui_lang)
        # Notify MCP host so entrypoint titles (RP Library / RP Portrait) can refresh if supported
        try:
            _send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
            _send({"jsonrpc": "2.0", "method": "notifications/resources/list_changed"})
        except Exception:
            pass
        return {
            "content": [{"type": "text", "text": "ui_lang_saved"}],
            "structuredContent": ui_settings,
        }

    def tool_set_conversation_sprite(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        """
        Persist manual sprite switch for the active conversation.
        - Bound conversation: writes override_sprite to conversation_bindings.json ONLY
          (NEVER modifies character V2 JSON default_sprite or global prefs).
        - Unbound conversation (legacy auto/manual fallback): saves to conversation prefs.
        """
        payload = args or {}
        conv_id = (
            self._extract_conv_id(meta)
            or self._extract_conv_id(payload.get("conversation_id"))
            or self._extract_conv_id(payload.get("hostContext"))
        )
        if not conv_id:
            active_fallback = detector.load_active_session(self.data_dir)
            conv_id = (active_fallback.get("conversation_id") or "").strip().lower() or None

        char_id = str(payload.get("character_id") or "").strip()
        filename = str(payload.get("filename") or "").strip()
        reset_default = bool(payload.get("reset_default"))

        ch = self._find_character(char_id)
        if not ch:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"未找到角色：{char_id}", f"Character not found: {char_id}")}],
            }

        target_ref: Optional[str] = None
        target_filename: Optional[str] = None
        if not reset_default and filename:
            norm_fn = Path(filename).name.lower()
            for item in ch.get("portraits") or []:
                if (
                    item["filename"] == filename
                    or item.get("ref") == filename
                    or item["filename"].lower() == norm_fn
                ):
                    target_ref = item.get("ref") or item["filename"]
                    target_filename = item["filename"]
                    break
            if not target_filename:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t(f"未找到立绘文件：{filename}", f"Portrait file not found: {filename}")}],
                }

        persisted_to = "prefs"
        existing_binding = binding_store.get_binding(self.data_dir, conv_id) if conv_id else None
        if existing_binding and existing_binding.get("character_id") == ch["id"]:
            binding_store.set_override_sprite(self.data_dir, conv_id, target_ref)
            persisted_to = "conversation_binding"
        elif target_filename:
            detector.save_prefs(
                self.data_dir,
                {"selected_portrait": {ch["id"]: target_filename}},
                conversation_id=conv_id,
            )

        tab_session = None
        if conv_id:
            tab_session = detector.resolve_conversation_session(
                conversation_id=conv_id,
                transcript_path=None,
                last_user_input=None,
                plugin_root=self.plugin_root,
                data_dir=self.data_dir,
                write_active=False,
            )
        state = self._build_state(session_override=tab_session)
        return {
            "content": [
                {
                    "type": "text",
                    "text": self._t("已恢复默认立绘", "Restored default portrait")
                    if target_ref is None
                    else self._t(f"已切换当前对话立绘：{target_filename}", f"Switched portrait for this chat: {target_filename}"),
                }
            ],
            "structuredContent": {
                "persisted_to": persisted_to,
                "override_sprite": target_ref,
                "filename": target_filename,
                "binding": state.get("binding"),
                "state": state,
            },
        }

    def tool_add_character(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        name = str((args or {}).get("name") or "").strip()
        if not name:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("请输入角色简称", "Please enter a character short name")}],
            }
        raw_aliases = (args or {}).get("aliases")
        if isinstance(raw_aliases, str):
            aliases = [x.strip() for x in raw_aliases.replace("，", ",").split(",") if x.strip()]
        elif isinstance(raw_aliases, list):
            aliases = [str(x).strip() for x in raw_aliases if str(x).strip()]
        else:
            aliases = []

        extra_dir = str((args or {}).get("extra_dir") or "").strip()
        extra_dirs = [extra_dir] if extra_dir else []

        created = detector.upsert_character(
            data_dir=self.data_dir,
            name=name,
            full_name=str((args or {}).get("full_name") or "").strip(),
            aliases=aliases,
            subtitle=str((args or {}).get("subtitle") or "").strip(),
            accent=str((args or {}).get("accent") or "").strip(),
            extra_dirs=extra_dirs,
        )
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id((args or {}).get("conversation_id"))
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t(f"已添加角色：{created['name']}", f"Added character: {created['name']}")}],
            "structuredContent": {
                "character": created,
                "state": state,
            },
        }

    def tool_save_character_card(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        payload = args or {}
        name = str(payload.get("name") or "").strip()
        if not name:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("请输入角色简称", "Please enter a character short name")}],
            }

        raw_aliases = payload.get("aliases")
        if isinstance(raw_aliases, str):
            aliases = [x.strip() for x in raw_aliases.replace("，", ",").split(",") if x.strip()]
        elif isinstance(raw_aliases, list):
            aliases = [str(x).strip() for x in raw_aliases if str(x).strip()]
        else:
            aliases = None

        raw_extra = payload.get("extra_dirs")
        if isinstance(raw_extra, str):
            extra_dirs = [
                x.strip()
                for x in re.split(r"[\r\n,，]+", raw_extra)
                if x.strip()
            ]
        elif isinstance(raw_extra, list):
            extra_dirs = [str(x).strip() for x in raw_extra if str(x).strip()]
        else:
            extra_dirs = None

        greetings = payload.get("greetings")
        if not isinstance(greetings, list):
            greetings = None
        default_greeting_index = int(payload.get("default_greeting_index") or 0)

        saved = character_store.upsert_character_from_fields(
            data_dir=self.data_dir,
            char_id=(str(payload.get("character_id") or "").strip() or None),
            name=name,
            full_name=str(payload.get("full_name") or "").strip(),
            aliases=aliases,
            subtitle=str(payload.get("subtitle") or "").strip(),
            accent=str(payload.get("accent") or "").strip(),
            default_user_name=str(payload.get("default_user_name") or "").strip()
            if "default_user_name" in payload
            else None,
            folder=str(payload.get("folder") or "").strip(),
            extra_dirs=extra_dirs,
            avatar=str(payload.get("avatar") or "").strip() if "avatar" in payload else None,
            default_sprite=str(payload.get("default_sprite") or "").strip()
            if "default_sprite" in payload
            else None,
            description=str(payload.get("description") or "") if "description" in payload else None,
            worldbook=str(payload.get("worldbook") or "") if "worldbook" in payload else None,
            worldbook_name=str(payload.get("worldbook_name") or "").strip() or None,
            mes_example=str(payload.get("mes_example") or "") if "mes_example" in payload else None,
            system_prompt=str(payload.get("system_prompt") or "") if "system_prompt" in payload else None,
            greetings=greetings,
            default_greeting_index=default_greeting_index,
            merge_aliases=False,
            merge_extra_dirs=False,
        )
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id(payload.get("conversation_id"))
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t(f"已保存角色卡：{saved['name']}", f"Saved character card: {saved['name']}")}],
            "structuredContent": {
                "character": saved,
                "state": state,
            },
        }

    def tool_delete_character_card(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        payload = args or {}
        char_id = str(payload.get("character_id") or "").strip()
        if not char_id:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("缺少 character_id", "Missing character_id")}],
            }
        deleted = character_store.delete_character(self.data_dir, char_id)
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id(payload.get("conversation_id"))
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        state = self._build_state(session_override=tab_session)
        return {
            "content": [
                {
                    "type": "text",
                    "text": self._t("已删除角色卡", "Character card deleted")
                    if deleted
                    else self._t("未找到对应角色卡", "Character card not found"),
                }
            ],
            "structuredContent": {
                "deleted": deleted,
                "character_id": char_id,
                "state": state,
            },
        }

    def tool_import_character_json(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        payload = args or {}
        raw_obj = payload.get("card_json")
        if raw_obj is None:
            json_text = str(payload.get("json_text") or "").strip()
            if not json_text:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t("请提供有效的角色卡 JSON 内容", "Please provide valid character card JSON")}],
                }
            try:
                raw_obj = json.loads(json_text.lstrip("\ufeff"))
            except Exception as e:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t(f"JSON 解析失败：{e}", f"JSON parse error: {e}")}],
                }
        if not isinstance(raw_obj, dict):
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("角色卡 JSON 顶层必须为对象", "Character card JSON root must be an object")}],
            }

        target_id = str(payload.get("character_id") or "").strip() or None
        short_name = str(payload.get("short_name") or "").strip()
        imported_card = character_store.import_tavern_json(
            data_dir=self.data_dir,
            raw_json=raw_obj,
            char_id=target_id,
            short_name=short_name,
        )
        summary = character_store.build_ui_character_summary(
            imported_card, data_dir=self.data_dir, plugin_root=self.plugin_root
        )
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id(payload.get("conversation_id"))
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t(f"已导入角色卡：{summary['name']}", f"Imported character card: {summary['name']}")}],
            "structuredContent": {
                "character": summary,
                "state": state,
            },
        }

    def tool_import_character_png(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        payload = args or {}
        data_url = str(payload.get("png_data_url") or payload.get("dataUrl") or "").strip()
        raw_b64 = str(payload.get("png_base64") or "").strip()
        if data_url and "," in data_url:
            raw_b64 = data_url.split(",", 1)[1].strip()
        if not raw_b64:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("请提供有效的 PNG 角色卡文件", "Please provide a valid PNG character card")}],
            }
        try:
            png_bytes = base64.b64decode(raw_b64)
        except Exception as e:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"PNG 数据解码失败：{e}", f"PNG decode error: {e}")}],
            }

        target_id = str(payload.get("character_id") or "").strip() or None
        short_name = str(payload.get("short_name") or "").strip()
        filename = str(payload.get("filename") or "card.png").strip() or "card.png"
        try:
            imported_card, saved_sprite = character_store.import_tavern_png(
                data_dir=self.data_dir,
                png_bytes=png_bytes,
                filename=filename,
                char_id=target_id,
                short_name=short_name,
            )
        except Exception as e:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._localize_err(e)}],
            }

        summary = character_store.build_ui_character_summary(
            imported_card, data_dir=self.data_dir, plugin_root=self.plugin_root
        )
        conv_id = self._extract_conv_id(meta) or self._extract_conv_id(payload.get("conversation_id"))
        tab_session = self._resolve_session_from_context(meta=meta) if conv_id else None
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t(f"已导入 PNG 角色卡：{summary['name']}", f"Imported PNG character card: {summary['name']}")}],
            "structuredContent": {
                "character": summary,
                "saved_sprite": saved_sprite,
                "state": state,
            },
        }

    def tool_export_character_json(self, args: Dict[str, Any]) -> Dict[str, Any]:
        payload = args or {}
        char_id = str(payload.get("character_id") or "").strip()
        if not char_id:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("缺少 character_id", "Missing character_id")}],
            }

        fmt = str(payload.get("format") or "json").strip().lower()
        if fmt not in ("json", "png"):
            fmt = "json"

        exported = character_store.export_tavern_json(
            data_dir=self.data_dir,
            char_id=char_id,
            plugin_root=self.plugin_root,
        )
        if not exported:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"未找到角色卡：{char_id}", f"Character card not found: {char_id}")}],
            }

        suggested_name, export_obj = exported
        downloads_dir = Path.home() / "Downloads"
        if downloads_dir.is_dir():
            out_dir = downloads_dir
        else:
            out_dir = self.data_dir / "exports"
            out_dir.mkdir(parents=True, exist_ok=True)

        stem = Path(suggested_name).stem

        if fmt == "png":
            cover_data_url = str(payload.get("cover_png_data_url") or "").strip()
            png_bytes: Optional[bytes] = None
            if cover_data_url:
                b64_part = cover_data_url.split(",", 1)[1] if "," in cover_data_url else cover_data_url
                try:
                    png_bytes = base64.b64decode(b64_part)
                except Exception as e:
                    return {
                        "isError": True,
                        "content": [{"type": "text", "text": self._t(f"封面 PNG 解码失败：{e}", f"Cover PNG decode error: {e}")}],
                    }
            else:
                src_png = character_store.resolve_character_card_png_source(
                    data_dir=self.data_dir,
                    char_id=char_id,
                    plugin_root=self.plugin_root,
                )
                if src_png is not None:
                    png_bytes = src_png.read_bytes()

            if not png_bytes or not character_store.is_png_bytes(png_bytes):
                return {
                    "content": [{"type": "text", "text": self._t("需要封面 PNG 数据", "Cover PNG data required")}],
                    "structuredContent": {
                        "exported": False,
                        "need_cover_png": True,
                        "character_id": char_id,
                    },
                }

            try:
                out_bytes = character_store.embed_tavern_json_into_png(png_bytes, export_obj)
            except Exception as e:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t(f"生成 PNG 角色卡失败：{e}", f"Failed to build PNG card: {self._localize_err(e)}")}],
                }

            target = out_dir / f"{stem}.png"
            counter = 1
            while target.exists():
                target = out_dir / f"{stem} ({counter}).png"
                counter += 1

            tmp = target.with_suffix(".png.tmp")
            tmp.write_bytes(out_bytes)
            tmp.replace(target)
        else:
            suffix = Path(suggested_name).suffix or ".json"
            target = out_dir / f"{stem}{suffix}"
            counter = 1
            while target.exists():
                target = out_dir / f"{stem} ({counter}){suffix}"
                counter += 1

            json_text = json.dumps(export_obj, ensure_ascii=False, indent=4)
            tmp = target.with_suffix(target.suffix + ".tmp")
            tmp.write_text(json_text, encoding="utf-8")
            tmp.replace(target)

        reveal = payload.get("reveal_in_folder", True) is not False
        revealed = False
        if reveal:
            try:
                if os.name == "nt":
                    subprocess.Popen(["explorer", f"/select,{target}"])
                    revealed = True
                elif sys.platform == "darwin":
                    subprocess.Popen(["open", "-R", str(target)])
                    revealed = True
                else:
                    subprocess.Popen(["xdg-open", str(target.parent)])
                    revealed = True
            except Exception:
                revealed = False

        return {
            "content": [{"type": "text", "text": self._t(f"已导出角色卡：{target}", f"Exported character card: {target}")}],
            "structuredContent": {
                "exported": True,
                "format": fmt,
                "character_id": char_id,
                "filename": target.name,
                "saved_path": str(target),
                "revealed": revealed,
            },
        }

    def tool_list_chat_lorebooks(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Internal app tool: return lightweight metadata list only (never includes `content`)."""
        items = lorebook_store.list_lorebooks(self.data_dir)
        return {
            "content": [{"type": "text", "text": self._t(f"共 {len(items)} 本聊天世界书", f"{len(items)} chat lorebooks")}],
            "structuredContent": {
                "lorebooks": items,
            },
        }

    def tool_get_chat_lorebook(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Internal app tool: lazy-load a single chat lorebook including `content`."""
        payload = args or {}
        lid = str(payload.get("id") or payload.get("lorebook_id") or "").strip()
        if not lid:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("缺少世界书 ID", "Missing lorebook ID")}],
            }
        item = lorebook_store.get_lorebook(self.data_dir, lid)
        if not item:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"未找到聊天世界书：{lid}", f"Chat lorebook not found: {lid}")}],
            }
        return {
            "content": [{"type": "text", "text": self._t(f"已加载聊天世界书：{item['title']}", f"Loaded chat lorebook: {item['title']}")}],
            "structuredContent": {
                "lorebook": item,
            },
        }

    def tool_save_chat_lorebook(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Internal app tool: create or update a chat lorebook atomically."""
        payload = args or {}
        title = str(payload.get("title") or "").strip()
        if not title:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("世界书标题不能为空", "Lorebook title cannot be empty")}],
            }
        lid = str(payload.get("id") or payload.get("lorebook_id") or "").strip() or None
        content = str(payload.get("content") or "")
        tags = payload.get("tags")
        try:
            saved = lorebook_store.save_lorebook(
                data_dir=self.data_dir,
                title=title,
                content=content,
                tags=tags,
                lorebook_id=lid,
            )
        except Exception as e:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._localize_err(e)}],
            }
        items = lorebook_store.list_lorebooks(self.data_dir)
        return {
            "content": [{"type": "text", "text": self._t(f"已保存聊天世界书：{saved['title']}", f"Saved chat lorebook: {saved['title']}")}],
            "structuredContent": {
                "lorebook": saved,
                "lorebooks": items,
            },
        }

    def tool_delete_chat_lorebook(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Internal app tool: delete a chat lorebook file (bound conversations skip missing IDs safely)."""
        payload = args or {}
        lid = str(payload.get("id") or payload.get("lorebook_id") or "").strip()
        if not lid:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("缺少世界书 ID", "Missing lorebook ID")}],
            }
        deleted = lorebook_store.delete_lorebook(self.data_dir, lid)
        items = lorebook_store.list_lorebooks(self.data_dir)
        return {
            "content": [
                {
                    "type": "text",
                    "text": self._t("已删除聊天世界书", "Chat lorebook deleted")
                    if deleted
                    else self._t("未找到对应聊天世界书", "Chat lorebook not found"),
                }
            ],
            "structuredContent": {
                "deleted": deleted,
                "id": lid,
                "lorebooks": items,
            },
        }

    def tool_import_chat_lorebook_json(self, args: Dict[str, Any]) -> Dict[str, Any]:
        """Internal app tool: import a standalone SillyTavern World Info / Lorebook JSON."""
        payload = args or {}
        raw_obj = payload.get("lorebook_json")
        if raw_obj is None:
            json_text = str(payload.get("json_text") or "").strip()
            if not json_text:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t("请提供有效的世界书 JSON 内容", "Please provide valid lorebook JSON")}],
                }
            try:
                raw_obj = json.loads(json_text.lstrip("\ufeff"))
            except Exception as e:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": self._t(f"JSON 解析失败：{e}", f"JSON parse error: {e}")}],
                }
        filename = str(payload.get("filename") or "").strip()
        title_override = str(payload.get("title") or "").strip()
        target_id = str(payload.get("id") or payload.get("lorebook_id") or "").strip() or None
        try:
            saved = lorebook_store.import_tavern_lorebook_json(
                data_dir=self.data_dir,
                raw_obj=raw_obj,
                filename=filename,
                title_override=title_override,
                lorebook_id=target_id,
            )
        except Exception as e:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._localize_err(e)}],
            }
        items = lorebook_store.list_lorebooks(self.data_dir)
        entry_count = saved.get("imported_entry_count", 1)
        return {
            "content": [
                {
                    "type": "text",
                    "text": self._t(
                        f"已导入聊天世界书：{saved['title']}（合并 {entry_count} 条）",
                        f"Imported chat lorebook: {saved['title']} ({entry_count} entries merged)",
                    ),
                }
            ],
            "structuredContent": {
                "lorebook": saved,
                "entry_count": entry_count,
                "lorebooks": items,
            },
        }

    def tool_set_conversation_lorebooks(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        """Internal app tool: update chat_lorebook_ids on a single conversation binding."""
        payload = args or {}
        conv_id = (
            self._extract_conv_id(payload.get("conversation_id"))
            or self._extract_conv_id(meta)
            or self._extract_conv_id(payload.get("hostContext"))
        )
        if not conv_id:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("缺少 conversation_id", "Missing conversation_id")}],
            }
        raw_ids = payload.get("chat_lorebook_ids")
        lb_ids = [str(x).strip() for x in (raw_ids or []) if str(x).strip()] if isinstance(raw_ids, list) else []
        char_id = str(payload.get("character_id") or "").strip() or None
        rec = binding_store.set_chat_lorebooks(
            data_dir=self.data_dir,
            conversation_id=conv_id,
            chat_lorebook_ids=lb_ids,
            character_id=char_id,
        )
        if not rec:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("当前对话尚未绑定角色", "Current conversation is not bound to a character")}],
            }
        tab_session = self._resolve_session_from_context(meta=meta, host_context=payload.get("hostContext"))
        state = self._build_state(session_override=tab_session)
        return {
            "content": [{"type": "text", "text": self._t("已更新本对话聊天世界书绑定", "Updated chat lorebook bindings for this conversation")}],
            "structuredContent": {
                "binding": rec,
                "state": state,
            },
        }

    def tool_build_volume1_pack(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        """
        Assemble a Volume-1 6-layer XML startup pack for the chosen character,
        optional chat lorebooks, and greeting, copy it to the OS clipboard
        (never auto-sending!), and optionally sync chat_lorebook_ids to binding.
        """
        payload = args or {}
        char_id = str(payload.get("character_id") or "").strip()
        if not char_id:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t("请选择角色", "Please select a character")}],
            }

        card = character_store.load_card(self.data_dir, char_id)
        if not card:
            return {
                "isError": True,
                "content": [{"type": "text", "text": self._t(f"未找到角色卡：{char_id}", f"Character card not found: {char_id}")}],
            }

        greeting = payload.get("greeting")
        if greeting is not None:
            greeting = str(greeting)
        user_name = str(payload.get("user_name") or "").strip() or None
        include_mes_example = payload.get("include_mes_example", True) is not False

        raw_lb_ids = payload.get("chat_lorebook_ids")
        lb_ids = [str(x).strip() for x in (raw_lb_ids or []) if str(x).strip()] if isinstance(raw_lb_ids, list) else []
        chat_lorebooks = lorebook_store.resolve_lorebooks(self.data_dir, lb_ids)
        effective_lb_ids = [lb["id"] for lb in chat_lorebooks]

        xml_text = xml_builder.build_volume1_pack(
            card=card,
            greeting=greeting,
            user_name=user_name,
            include_mes_example=include_mes_example,
            chat_lorebooks=chat_lorebooks,
        )

        # Sync chat_lorebook_ids binding if conversation is already bound or explicit bind requested
        conv_id = (
            self._extract_conv_id(payload.get("conversation_id"))
            or self._extract_conv_id(meta)
            or self._extract_conv_id(payload.get("hostContext"))
        )
        bound_lorebooks = False
        if conv_id:
            existing_binding = binding_store.get_binding(self.data_dir, conv_id)
            if payload.get("bind_lorebooks") is True:
                binding_store.set_chat_lorebooks(
                    data_dir=self.data_dir,
                    conversation_id=conv_id,
                    chat_lorebook_ids=effective_lb_ids,
                    character_id=card["data"]["extensions"]["antigravity_rp"]["id"],
                )
                bound_lorebooks = True
            elif existing_binding is not None:
                binding_store.set_chat_lorebooks(
                    data_dir=self.data_dir,
                    conversation_id=conv_id,
                    chat_lorebook_ids=effective_lb_ids,
                )
                bound_lorebooks = True

        copy_to_clipboard = payload.get("copy_to_clipboard", True) is not False
        copied = False
        copy_method = "skipped"
        if copy_to_clipboard:
            copied, copy_method = _copy_text_to_clipboard(xml_text)

        summary = character_store.build_ui_character_summary(
            card, data_dir=self.data_dir, plugin_root=self.plugin_root
        )
        est_tokens = character_store.estimate_text_tokens(xml_text)

        return {
            "content": [
                {
                    "type": "text",
                    "text": self._t(
                        f"已拼装 {summary['name']} 第一卷六层 XML（~{est_tokens} tokens）",
                        f"Built Volume-1 6-layer XML for {summary['name']} (~{est_tokens} tokens)",
                    ),
                }
            ],
            "structuredContent": {
                "xml": xml_text,
                "copied": copied,
                "copy_method": copy_method,
                "character_id": summary["id"],
                "character_name": summary["name"],
                "default_sprite_filename": summary["default_sprite_filename"],
                "chat_lorebook_ids": effective_lb_ids,
                "bound_lorebooks": bound_lorebooks,
                "char_count": len(xml_text),
                "est_tokens": est_tokens,
            },
        }

    def tool_open_portraits_folder(self, args: Dict[str, Any]) -> Dict[str, Any]:
        char_id = str(args.get("character_id") or "").strip()
        ch = self._find_character(char_id) if char_id else None
        target_dir = Path(ch["folder_path"]) if ch else (self.data_dir / "portraits")
        target_dir.mkdir(parents=True, exist_ok=True)
        try:
            if os.name == "nt":
                os.startfile(str(target_dir))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(target_dir)])
            else:
                subprocess.Popen(["xdg-open", str(target_dir)])
            return {
                "content": [{"type": "text", "text": f"opened: {target_dir}"}],
                "structuredContent": {"opened": True, "path": str(target_dir)},
            }
        except Exception as e:
            return {
                "content": [{"type": "text", "text": str(e)}],
                "structuredContent": {"opened": False, "path": str(target_dir)},
            }

    @staticmethod
    def _as_str_list(val: Any) -> List[str]:
        if not val:
            return []
        if isinstance(val, str):
            s = val.strip()
            return [s] if s else []
        if isinstance(val, list):
            return [str(x).strip() for x in val if str(x or "").strip()]
        return []

    @staticmethod
    def _slim_candidates(rows: List[Dict[str, Any]], limit: int = 8) -> List[Dict[str, str]]:
        out: List[Dict[str, str]] = []
        for r in (rows or [])[:limit]:
            out.append({
                "id": str(r.get("id") or ""),
                "title": str(r.get("title") or "")[:64],
                "updated": str(r.get("updated") or ""),
                "project": str(r.get("project") or "")[:24],
            })
        return out

    @staticmethod
    def _cap_json_payload(payload: Dict[str, Any], max_bytes: int) -> str:
        """Serialize compact JSON and progressively shrink optional preview/warning fields to obey max_bytes."""
        def _dump(obj: Dict[str, Any]) -> str:
            return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))

        text = _dump(payload)
        if len(text.encode("utf-8")) <= max_bytes:
            return text

        data = dict(payload)
        # 1) Shrink unclassified_previews snippets first
        if isinstance(data.get("unclassified_previews"), list):
            shrunk = []
            for item in data["unclassified_previews"][:3]:
                if isinstance(item, dict):
                    shrunk.append({
                        "path": item.get("path", ""),
                        "name": item.get("name", ""),
                        "preview": remake_chat._trim_utf8_bytes(str(item.get("preview") or ""), 120),
                    })
            data["unclassified_previews"] = shrunk
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text

            # 2) Drop preview text, keep only paths
            data["unclassified_previews"] = [
                {"path": item.get("path", ""), "name": item.get("name", "")}
                for item in shrunk
            ]
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text

            data.pop("unclassified_previews", None)
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text

        # 3) Trim candidates list if present
        if isinstance(data.get("candidates"), list):
            cands = list(data["candidates"])
            while len(cands) > 1 and len(_dump({**data, "candidates": cands}).encode("utf-8")) > max_bytes:
                cands.pop()
            data["candidates"] = cands
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text

        # 4) Trim warnings list if present
        if isinstance(data.get("warnings"), list):
            warns = [str(w)[:120] for w in data["warnings"][:3]]
            data["warnings"] = warns
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text
            while warns and len(_dump({**data, "warnings": warns}).encode("utf-8")) > max_bytes:
                warns.pop()
            data["warnings"] = warns
            text = _dump(data)
            if len(text.encode("utf-8")) <= max_bytes:
                return text

        # 5) Final fallback: keep core routing fields only
        core_keys = (
            "status", "workdir", "brief_path", "brief_bytes", "brief_lines",
            "output_path", "total_chars", "est_tokens", "title", "error", "hint",
        )
        minimal = {k: data[k] for k in core_keys if k in data}
        return _dump(minimal)

    def _remake_prepare_action(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        input_path = str(args.get("input_path") or "").strip() or None
        conv_id = str(args.get("conv_id") or "").strip().lower() or None
        query = str(args.get("query") or "").strip() or None

        # Resolve Mode 1 target cleanly when input_path & conv_id are omitted
        if not input_path and not conv_id:
            if query:
                matches = remake_chat.search_conversations(query=query, limit=10)
                if not matches:
                    recent = remake_chat.search_conversations(query=None, limit=8)
                    payload = {
                        "status": "not_found",
                        "query": query,
                        "hint": "No conversation matched query; choose a conv_id from candidates or provide input_path.",
                        "candidates": self._slim_candidates(recent, limit=8),
                    }
                    return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2800)}]}
                exact = [m for m in matches if str(m.get("title") or "").strip().lower() == query.lower()]
                if len(matches) == 1:
                    conv_id = matches[0]["id"]
                elif len(exact) == 1:
                    conv_id = exact[0]["id"]
                else:
                    payload = {
                        "status": "multiple_matches",
                        "query": query,
                        "hint": "Multiple conversations matched; pass an exact conv_id to rp_remake_run(action='prepare').",
                        "candidates": self._slim_candidates(matches, limit=8),
                    }
                    return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2800)}]}
            else:
                meta_cid = self._extract_conv_id(meta)
                if meta_cid:
                    # Empty-conversation guard: avoid packaging a brand-new blank chat opened just to request a remake
                    try:
                        probe = adapters.load_native_conversation(meta_cid)
                        turn_count = len(probe.get("turns") or [])
                    except Exception:
                        turn_count = 0
                    if turn_count > 2:
                        conv_id = meta_cid
                    else:
                        recent = remake_chat.search_conversations(query=None, limit=8)
                        payload = {
                            "status": "needs_target",
                            "detected_conv_id": meta_cid,
                            "detected_turns": turn_count,
                            "hint": "Current chat has <=2 messages (likely a fresh chat). Specify conv_id, query, or input_path.",
                            "candidates": self._slim_candidates(recent, limit=8),
                        }
                        return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2800)}]}
                else:
                    recent = remake_chat.search_conversations(query=None, limit=8)
                    payload = {
                        "status": "needs_target",
                        "hint": "Specify conv_id, query, or input_path to prepare a remake.",
                        "candidates": self._slim_candidates(recent, limit=8),
                    }
                    return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2800)}]}

        rolling = True if args.get("rolling") is None else bool(args.get("rolling"))
        recent_turns = int(args.get("recent_turns") or 2)
        max_recent_chars = int(args.get("max_recent_chars") or 4200)

        res = remake_chat.prepare_remake(
            conv_id=conv_id,
            title=None,
            input_path=input_path,
            worldbook=self._as_str_list(args.get("worldbook")),
            chat_lorebook=self._as_str_list(args.get("chat_lorebook")),
            card=str(args.get("card") or "").strip() or None,
            user_persona=str(args.get("user_persona") or "").strip() or None,
            prev_pack=str(args.get("prev_pack") or "").strip() or None,
            character_id=str(args.get("character_id") or "").strip() or None,
            data_dir=str(self.data_dir),
            user=str(args.get("user_name") or "").strip() or None,
            char=str(args.get("char_name") or "").strip() or None,
            rolling=rolling,
            recent_turns=recent_turns,
            workdir=str(args.get("workdir") or "").strip() or None,
            max_recent_chars=max_recent_chars,
        )

        manifest = res["manifest"]
        stats = manifest["stats"]
        assets = manifest["assets"]
        unclassified_all = assets.get("unclassified_files") or []

        payload: Dict[str, Any] = {
            "status": "prepared",
            "workdir": res["workdir"],
            "brief_path": res["brief_path"],
            "brief_bytes": res["brief_bytes"],
            "brief_lines": res["brief_lines"],
            "mode": manifest["mode"],
            "title": manifest["title"],
            "source_id": manifest["source_id"],
            "speakers": {"user": manifest["user_name"], "char": manifest["char_name"]},
            "rolling": manifest["rolling"],
            "total_messages": manifest["total_messages"],
            "recent_dialogue_chars": res["recent_dialogue_chars"],
            "style": {
                "median": stats["char_median"],
                "target": [stats["target_min"], stats["target_max"]],
                "pov": stats["pov"],
                "fmt": stats["narration_format"],
                "dial_pct": int(round(stats["dialogue_ratio"] * 100)),
            },
            "assets": {
                "character_id": assets.get("character_id"),
                "bound_card": bool(assets.get("bound_card_has_content")),
                "worldbooks": len(assets.get("worldbook_files") or []),
                "chat_lorebooks": assets.get("chat_lorebook_ids") or assets.get("inherited_chat_lorebook_titles") or [],
                "has_card_file": bool(assets.get("card_file")),
                "has_user_persona": bool(assets.get("user_persona_file")),
                "inherited_keys": assets.get("inherited_xml_keys") or [],
                "ignored_count": len(assets.get("ignored_files") or []),
                "needs_chaotic_turn1_strip": bool(assets.get("needs_chaotic_turn1_strip")),
            },
        }
        if unclassified_all:
            payload["unclassified_count"] = len(unclassified_all)
            payload["unclassified_previews"] = (res.get("unclassified_previews") or [])[:3]

        return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2850)}]}

    def _remake_assemble_action(self, args: Dict[str, Any]) -> Dict[str, Any]:
        workdir = str(args.get("workdir") or "").strip() or None
        manifest_path = str(args.get("manifest_path") or "").strip() or None
        if not workdir and not manifest_path:
            return {
                "isError": True,
                "content": [{"type": "text", "text": "assemble requires workdir (from prepare) or manifest_path."}],
            }

        summary = args.get("summary")
        summary_path = str(args.get("summary_path") or "").strip() or None
        if summary is None and not summary_path:
            return {
                "isError": True,
                "content": [{"type": "text", "text": "assemble requires summary (object or JSON string) or summary_path."}],
            }

        res = remake_chat.assemble_remake(
            manifest_path=manifest_path,
            workdir=workdir,
            summary=summary,
            summary_json_path=summary_path,
            worldbook=self._as_str_list(args.get("worldbook")),
            chat_lorebook=self._as_str_list(args.get("chat_lorebook")),
            card=str(args.get("card") or "").strip() or None,
            user_persona=str(args.get("user_persona") or "").strip() or None,
            character_id=str(args.get("character_id") or "").strip() or None,
            data_dir=str(self.data_dir),
            out_dir=str(args.get("out_dir") or "").strip() or None,
            filename=str(args.get("filename") or "").strip() or None,
            volume=str(args.get("volume") or "").strip() or None,
            overwrite=bool(args.get("overwrite")),
        )

        stats = res.get("stats") or {}
        payload: Dict[str, Any] = {
            "status": "assembled",
            "output_path": res["output_path"],
            "total_chars": res["total_chars"],
            "est_tokens": res["est_tokens"],
            "character_id": res.get("character_id"),
            "rolling": res.get("rolling"),
            "style": {
                "pov": stats.get("pov"),
                "fmt": stats.get("narration_format"),
                "target": [stats.get("target_min"), stats.get("target_max")],
            },
            "metrics": res.get("metrics") or {},
            "sources": res.get("sources") or {},
            "warnings": res.get("warnings") or [],
        }
        return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 980)}]}

    def tool_rp_remake_run(self, args: Dict[str, Any], meta: Any = None) -> Dict[str, Any]:
        action = str((args or {}).get("action") or "").strip().lower()
        # Hard guard: redirect stdout so nothing inside remake pipeline can ever corrupt stdio JSON-RPC
        with contextlib.redirect_stdout(io.StringIO()):
            try:
                if action == "search":
                    query = str(args.get("query") or "").strip() or None
                    limit = int(args.get("limit") or 10)
                    rows = remake_chat.search_conversations(query=query, limit=min(max(1, limit), 20))
                    payload = {
                        "status": "ok",
                        "count": len(rows),
                        "candidates": self._slim_candidates(rows, limit=min(max(1, limit), 15)),
                    }
                    return {"content": [{"type": "text", "text": self._cap_json_payload(payload, 2400)}]}
                if action == "prepare":
                    return self._remake_prepare_action(args, meta=meta)
                if action == "assemble":
                    return self._remake_assemble_action(args)
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Unsupported action '{action}'. Use 'prepare', 'assemble', or 'search'."}],
                }
            except Exception as e:
                return {
                    "isError": True,
                    "content": [{"type": "text", "text": f"rp_remake_run({action}) error: {e}"}],
                }

    def handle_request(self, msg: Dict[str, Any]) -> None:
        req_id = msg.get("id")
        method = msg.get("method", "")
        params = msg.get("params") or {}

        if req_id is None:
            return

        if method == "initialize":
            proto = params.get("protocolVersion") or "2025-03-26"
            _result(req_id, {
                "protocolVersion": proto,
                "capabilities": {
                    "tools": {"listChanged": True},
                    "resources": {"listChanged": True},
                },
                "serverInfo": SERVER_INFO,
            })
            return

        if method == "ping":
            _result(req_id, {})
            return

        if method == "resources/list":
            _result(req_id, {
                "resources": [
                    {
                        "uri": APP_URI,
                        "name": self._t("RP 立绘看板", "RP Portrait Board"),
                        "description": "Lightweight side-pane character portrait display for roleplay chats.",
                        "mimeType": "text/html;profile=mcp-app",
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            })
            return

        if method == "resources/read":
            uri = params.get("uri")
            if uri != APP_URI:
                _error(req_id, -32602, f"Unknown resource URI: {uri}")
                return
            if not self.html_path.is_file():
                _error(req_id, -32603, f"UI HTML not found: {self.html_path}")
                return
            html_text = self.html_path.read_text(encoding="utf-8")
            _result(req_id, {
                "contents": [
                    {
                        "uri": APP_URI,
                        "mimeType": "text/html;profile=mcp-app",
                        "text": html_text,
                        "_meta": {"ui": {"prefersBorder": False}},
                    }
                ]
            })
            return

        if method == "tools/list":
            _result(req_id, {
                "tools": [
                    {
                        "name": "open_rp_portrait",
                        "title": self._t("RP 立绘", "RP Portrait"),
                        "description": "Open the RP character portrait side pane.",
                        "inputSchema": {"type": "object", "properties": {}},
                        "_meta": {
                            "ui": {"resourceUri": APP_URI},
                            "com.google.antigravity/ui": {
                                "entrypoints": [
                                    {"type": "aux_pane", "title": self._t("RP 立绘", "RP Portrait")},
                                    {"type": "global", "title": self._t("RP 角色库", "RP Library")},
                                ]
                            },
                        },
                    },
                    {
                        "name": "rp_remake_run",
                        "title": "Roleplay Remake Runner",
                        "description": "Low-token 2-call fast-path for roleplay continuation startup packs: prepare (locates chat, analyzes style, builds <=42KB/<=760-line brief.md, returns <=3KB metadata), assemble (accepts inline summary object/JSON string, validates with soft warnings, writes 6-layer XML .txt, returns <=1KB receipt), and search.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "action": {
                                    "type": "string",
                                    "enum": ["prepare", "assemble", "search"],
                                    "description": "Pipeline action to execute.",
                                },
                                "query": {
                                    "type": "string",
                                    "description": "Conversation title keyword for prepare or search.",
                                },
                                "conv_id": {
                                    "type": "string",
                                    "description": "Native Antigravity conversation UUID for prepare.",
                                },
                                "input_path": {
                                    "type": "string",
                                    "description": "External .txt/.md chat log path for prepare (Mode 2).",
                                },
                                "workdir": {
                                    "type": "string",
                                    "description": "Workdir path returned by prepare, passed into assemble.",
                                },
                                "manifest_path": {
                                    "type": "string",
                                    "description": "Optional explicit manifest.json path for assemble.",
                                },
                                "summary": {
                                    "type": "object",
                                    "description": "4-field summary object for assemble: current_story_status, story_memory, worldbook_note, cleaned_character_card.",
                                    "properties": {
                                        "current_story_status": {"type": "string"},
                                        "story_memory": {"type": "string"},
                                        "worldbook_note": {"type": "string"},
                                        "cleaned_character_card": {"type": "string"},
                                        "style_rules_override": {"type": "string"},
                                    },
                                },
                                "summary_path": {
                                    "type": "string",
                                    "description": "Optional path to an existing summary.json file for assemble.",
                                },
                                "volume": {
                                    "type": "string",
                                    "description": "Optional output filename volume suffix (e.g. 第二卷启动包).",
                                },
                                "out_dir": {
                                    "type": "string",
                                    "description": "Optional custom output directory for assemble.",
                                },
                                "filename": {
                                    "type": "string",
                                    "description": "Optional custom output filename for assemble.",
                                },
                                "overwrite": {
                                    "type": "boolean",
                                    "description": "Overwrite existing output file instead of auto-numbering.",
                                },
                                "rolling": {
                                    "type": "boolean",
                                    "description": "Merge and compress previous volume memory when available.",
                                },
                                "recent_turns": {
                                    "type": "integer",
                                    "description": "Target clean tail User+AI pairs for recent_dialogue.",
                                },
                                "max_recent_chars": {
                                    "type": "integer",
                                    "description": "Soft character cap for multi-pair recent_dialogue before stepping back to final 1 pair.",
                                },
                                "user_name": {
                                    "type": "string",
                                    "description": "Optional manual user/protagonist speaker name override.",
                                },
                                "char_name": {
                                    "type": "string",
                                    "description": "Optional manual AI character speaker name override.",
                                },
                                "worldbook": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "Optional explicit worldbook file paths.",
                                },
                                "chat_lorebook": {
                                    "type": "array",
                                    "items": {"type": "string"},
                                    "description": "Optional explicit chat lorebook IDs in PLUGIN_DATA.",
                                },
                                "card": {
                                    "type": "string",
                                    "description": "Optional explicit character card file path.",
                                },
                                "user_persona": {
                                    "type": "string",
                                    "description": "Optional explicit user persona file path.",
                                },
                                "prev_pack": {
                                    "type": "string",
                                    "description": "Optional explicit previous startup pack .txt path.",
                                },
                                "character_id": {
                                    "type": "string",
                                    "description": "Optional Chara Card V2 character_id in PLUGIN_DATA.",
                                },
                                "limit": {
                                    "type": "integer",
                                    "description": "Max candidate rows returned by search.",
                                },
                            },
                            "required": ["action"],
                        },
                    },
                    {
                        "name": "get_state",
                        "title": "Get Portrait State",
                        "description": "Internal app tool: fetch active RP detection state and character library.",
                        "inputSchema": {"type": "object", "properties": {}},
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "get_portrait_image",
                        "title": "Get Portrait Image",
                        "description": "Internal app tool: load a local portrait image as a data URI.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "filename": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "upload_portrait",
                        "title": "Upload Portrait Image",
                        "description": "Internal app tool: save an uploaded portrait image into the character folder.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "filename": {"type": "string"},
                                "dataUrl": {"type": "string"},
                                "conversation_id": {"type": "string"},
                                "set_as": {"type": "string"},
                                "skip_select_pref": {"type": "boolean"},
                            },
                            "required": ["character_id", "filename", "dataUrl"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "save_prefs",
                        "title": "Save Portrait Preferences",
                        "description": "Internal app tool: persist per-conversation display preferences.",
                        "inputSchema": {"type": "object", "properties": {}},
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "set_ui_lang",
                        "title": "Set UI Language",
                        "description": "Internal app tool: persist UI chrome language preference ('auto' | 'zh' | 'en') under PLUGIN_DATA.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "ui_lang": {"type": "string", "enum": ["auto", "zh", "en"]},
                            },
                            "required": ["ui_lang"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "set_conversation_sprite",
                        "title": "Set Conversation Override Sprite",
                        "description": "Internal app tool: persist per-conversation sprite override in conversation_bindings.json without touching character default_sprite.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "conversation_id": {"type": "string"},
                                "character_id": {"type": "string"},
                                "filename": {"type": "string"},
                                "reset_default": {"type": "boolean"},
                            },
                            "required": ["character_id"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "add_character",
                        "title": "Add Portrait Character",
                        "description": "Internal app tool: create or update a character in the local portrait library.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "full_name": {"type": "string"},
                                "aliases": {"type": "string"},
                                "subtitle": {"type": "string"},
                                "accent": {"type": "string"},
                                "extra_dir": {"type": "string"},
                                "conversation_id": {"type": "string"},
                            },
                            "required": ["name"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "save_character_card",
                        "title": "Save Character Card V2",
                        "description": "Internal app tool: create or update a full Chara Card V2 character JSON.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "name": {"type": "string"},
                                "full_name": {"type": "string"},
                                "aliases": {"type": "string"},
                                "subtitle": {"type": "string"},
                                "accent": {"type": "string"},
                                "default_user_name": {"type": "string"},
                                "folder": {"type": "string"},
                                "extra_dirs": {"type": "string"},
                                "avatar": {"type": "string"},
                                "default_sprite": {"type": "string"},
                                "description": {"type": "string"},
                                "worldbook": {"type": "string"},
                                "worldbook_name": {"type": "string"},
                                "mes_example": {"type": "string"},
                                "system_prompt": {"type": "string"},
                                "greetings": {"type": "array", "items": {"type": "string"}},
                                "default_greeting_index": {"type": "integer"},
                                "conversation_id": {"type": "string"},
                            },
                            "required": ["name"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "delete_character_card",
                        "title": "Delete Character Card V2",
                        "description": "Internal app tool: delete a character V2 JSON file without removing portrait images.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "conversation_id": {"type": "string"},
                            },
                            "required": ["character_id"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "import_character_json",
                        "title": "Import SillyTavern JSON Card",
                        "description": "Internal app tool: import a SillyTavern V2/V3 JSON character card.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "json_text": {"type": "string"},
                                "character_id": {"type": "string"},
                                "short_name": {"type": "string"},
                                "conversation_id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "import_character_png",
                        "title": "Import SillyTavern PNG Card",
                        "description": "Internal app tool: import a SillyTavern V2/V3 PNG character card (reading chara/ccv3 tEXt chunks and saving card artwork).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "png_data_url": {"type": "string"},
                                "filename": {"type": "string"},
                                "character_id": {"type": "string"},
                                "short_name": {"type": "string"},
                                "conversation_id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "export_character_json",
                        "title": "Export SillyTavern JSON/PNG Card",
                        "description": "Internal app tool: export a character card as a SillyTavern V3 JSON or PNG file (with single-entry consolidated worldbook).",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "format": {"type": "string", "enum": ["json", "png"]},
                                "cover_png_data_url": {"type": "string"},
                                "reveal_in_folder": {"type": "boolean"},
                            },
                            "required": ["character_id"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "list_chat_lorebooks",
                        "title": "List Chat Lorebooks",
                        "description": "Internal app tool: list lightweight chat lorebook metadata summaries (omitting content).",
                        "inputSchema": {"type": "object", "properties": {}},
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "get_chat_lorebook",
                        "title": "Get Chat Lorebook",
                        "description": "Internal app tool: lazy-load full content of a single chat lorebook by ID.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "lorebook_id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "save_chat_lorebook",
                        "title": "Save Chat Lorebook",
                        "description": "Internal app tool: create or update an independent chat lorebook JSON file.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "lorebook_id": {"type": "string"},
                                "title": {"type": "string"},
                                "tags": {"type": "array", "items": {"type": "string"}},
                                "content": {"type": "string"},
                            },
                            "required": ["title"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "delete_chat_lorebook",
                        "title": "Delete Chat Lorebook",
                        "description": "Internal app tool: delete an independent chat lorebook JSON file.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "lorebook_id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "import_chat_lorebook_json",
                        "title": "Import SillyTavern Lorebook JSON",
                        "description": "Internal app tool: import a standalone SillyTavern World Info / Lorebook JSON into Chat Lorebooks.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "json_text": {"type": "string"},
                                "filename": {"type": "string"},
                                "title": {"type": "string"},
                                "id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "set_conversation_lorebooks",
                        "title": "Set Conversation Chat Lorebooks",
                        "description": "Internal app tool: update chat_lorebook_ids on a single conversation binding.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "conversation_id": {"type": "string"},
                                "character_id": {"type": "string"},
                                "chat_lorebook_ids": {"type": "array", "items": {"type": "string"}},
                                "hostContext": {"type": "object"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "build_volume1_pack",
                        "title": "Build Volume-1 XML Startup Pack",
                        "description": "Internal app tool: assemble Volume-1 6-layer XML from a Chara Card V2 and optional chat lorebooks, copying to clipboard without auto-sending.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                                "greeting": {"type": "string"},
                                "user_name": {"type": "string"},
                                "chat_lorebook_ids": {"type": "array", "items": {"type": "string"}},
                                "conversation_id": {"type": "string"},
                                "bind_lorebooks": {"type": "boolean"},
                                "include_mes_example": {"type": "boolean"},
                                "copy_to_clipboard": {"type": "boolean"},
                                "hostContext": {"type": "object"},
                            },
                            "required": ["character_id"],
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                    {
                        "name": "open_portraits_folder",
                        "title": "Open Portraits Folder",
                        "description": "Internal app tool: open the local portraits folder in the OS file manager.",
                        "inputSchema": {
                            "type": "object",
                            "properties": {
                                "character_id": {"type": "string"},
                            },
                        },
                        "_meta": {"ui": {"visibility": ["app"]}},
                    },
                ]
            })
            return

        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            meta = params.get("_meta")
            dispatch = {
                "open_rp_portrait": lambda a: self.tool_open_rp_portrait(a, meta=meta),
                "rp_remake_run": lambda a: self.tool_rp_remake_run(a, meta=meta),
                "get_state": lambda a: self.tool_get_state(a, meta=meta),
                "get_portrait_image": self.tool_get_portrait_image,
                "upload_portrait": lambda a: self.tool_upload_portrait(a, meta=meta),
                "save_prefs": lambda a: self.tool_save_prefs(a, meta=meta),
                "set_ui_lang": self.tool_set_ui_lang,
                "set_conversation_sprite": lambda a: self.tool_set_conversation_sprite(a, meta=meta),
                "add_character": lambda a: self.tool_add_character(a, meta=meta),
                "save_character_card": lambda a: self.tool_save_character_card(a, meta=meta),
                "delete_character_card": lambda a: self.tool_delete_character_card(a, meta=meta),
                "import_character_json": lambda a: self.tool_import_character_json(a, meta=meta),
                "import_character_png": lambda a: self.tool_import_character_png(a, meta=meta),
                "export_character_json": self.tool_export_character_json,
                "list_chat_lorebooks": self.tool_list_chat_lorebooks,
                "get_chat_lorebook": self.tool_get_chat_lorebook,
                "save_chat_lorebook": self.tool_save_chat_lorebook,
                "delete_chat_lorebook": self.tool_delete_chat_lorebook,
                "import_chat_lorebook_json": self.tool_import_chat_lorebook_json,
                "set_conversation_lorebooks": lambda a: self.tool_set_conversation_lorebooks(a, meta=meta),
                "build_volume1_pack": lambda a: self.tool_build_volume1_pack(a, meta=meta),
                "open_portraits_folder": self.tool_open_portraits_folder,
            }
            handler = dispatch.get(name)
            if not handler:
                _error(req_id, -32601, f"Unknown tool: {name}")
                return
            try:
                res = handler(args)
                _result(req_id, res)
            except Exception as e:
                _result(req_id, {
                    "isError": True,
                    "content": [{"type": "text", "text": f"Tool error: {e}"}],
                })
            return

        _error(req_id, -32601, f"Method not found: {method}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-root", default=None)
    parser.add_argument("--data-dir", default=None)
    args, _ = parser.parse_known_args()

    plugin_root, data_dir = detector.get_paths(args.plugin_root, args.data_dir)
    server = PortraitServer(plugin_root, data_dir)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except Exception:
            continue
        server.handle_request(msg)


if __name__ == "__main__":
    main()
