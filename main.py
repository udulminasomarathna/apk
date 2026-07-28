import base64
import json
import mimetypes
import os
import re
import shutil
import sqlite3
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

from groq import Groq
from kivy.app import App
from kivy.clock import Clock
from kivy.core.clipboard import Clipboard
from kivy.core.window import Window
from kivy.graphics import Color, RoundedRectangle
from kivy.metrics import dp
from kivy.properties import ListProperty
from kivy.uix.anchorlayout import AnchorLayout
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.button import Button
from kivy.uix.filechooser import FileChooserIconView
from kivy.uix.image import Image
from kivy.uix.label import Label
from kivy.uix.popup import Popup
from kivy.uix.scrollview import ScrollView
from kivy.uix.textinput import TextInput
from kivy.uix.widget import Widget

try:
    import speech_recognition as sr  # optional desktop feature
except Exception:
    sr = None

try:
    import pyttsx3  # optional desktop feature
except Exception:
    pyttsx3 = None

import platform
import subprocess

PREFERRED_FAST_MODELS = [
    "llama-3.1-8b-instant",
    "openai/gpt-oss-20b",
    "gemma2-9b-it",
]
PREFERRED_BALANCED_MODELS = [
    "llama-3.3-70b-versatile",
    "openai/gpt-oss-120b",
    "qwen/qwen3.6-27b",
]
PREFERRED_THINKING_MODELS = [
    "qwen/qwen3.6-27b",
    "openai/gpt-oss-120b",
    "openai/gpt-oss-20b",
    "llama-3.3-70b-versatile",
]
VALID_MESSAGE_ROLES = {"system", "user", "assistant"}

NORMAL_SYSTEM_PROMPT = (
    "You are a helpful, friendly ChatGPT-like assistant. Remember the current chat history as memory. "
    "Answer clearly and naturally. Ask follow-up questions only when needed."
)

CODING_SYSTEM_PROMPT = (
    "You are a senior coding assistant. In coding mode, prioritize correctness, debugging, practical steps, "
    "and production-ready code. Prefer complete examples when useful."
)

APP_BG = (0.07, 0.08, 0.10, 1)
PANEL = (0.10, 0.11, 0.13, 1)
PANEL_2 = (0.13, 0.14, 0.17, 1)
PANEL_3 = (0.16, 0.17, 0.21, 1)
TEXT = (0.95, 0.96, 0.98, 1)
MUTED = (0.70, 0.73, 0.78, 1)
ACCENT = (0.46, 0.66, 0.98, 1)
SUCCESS = (0.16, 0.30, 0.20, 1)
ERROR = (0.36, 0.18, 0.18, 1)
USER_BUBBLE = (0.18, 0.27, 0.44, 1)
AI_BUBBLE = (0.15, 0.16, 0.19, 1)
SYS_BUBBLE = (0.18, 0.20, 0.24, 1)

Window.clearcolor = APP_BG
Window.softinput_mode = "below_target"


def now_ts() -> float:
    return time.time()


def new_id(prefix: str) -> str:
    return f"{prefix}{uuid.uuid4().hex}"


def safe_json_load(path: Path, default):
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        pass
    return default


def safe_json_dump(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def escape_markup(text: str) -> str:
    return text.replace("&", "&amp;").replace("[", "&#91;").replace("]", "&#93;")


def tiny_markdown(text: str) -> str:
    if not text:
        return ""
    t = text.replace("\r\n", "\n").replace("\r", "\n")
    t = escape_markup(t)
    t = re.sub(r"```(?:\w+)?\n(.*?)\n```", lambda m: "[color=#AAB2C7]" + m.group(1) + "[/color]", t, flags=re.S)
    t = re.sub(r"`([^`]+)`", r"[color=#9CDCFE]\1[/color]", t)
    t = re.sub(r"\*\*([^*]+)\*\*", r"[b]\1[/b]", t)
    t = re.sub(r"\*([^*]+)\*", r"[i]\1[/i]", t)
    return t


def image_to_data_uri(path: str) -> str:
    mime = mimetypes.guess_type(path)[0] or "image/jpeg"
    with open(path, "rb") as f:
        encoded = base64.b64encode(f.read()).decode("utf-8")
    return f"data:{mime};base64,{encoded}"


def is_image_model_usable(model_id: str) -> bool:
    mid = model_id.lower()
    return any(key in mid for key in ("vision", "llava", "gpt-oss", "qwen", "llama", "gemma", "mixtral", "mistral"))


def preferred_model(models: List[str], preferred: List[str], fallback_prefixes: tuple[str, ...] = ()) -> str:
    available = [m for m in models if isinstance(m, str) and m]
    if not available:
        return ""
    lower = {m.lower(): m for m in available}
    for candidate in preferred:
        found = lower.get(candidate.lower())
        if found:
            return found
    for prefix in fallback_prefixes:
        for m in available:
            if m.lower().startswith(prefix.lower()):
                return m
    return available[0]


def desktop_supports_voice() -> bool:
    return sr is not None and platform.system() in {"Windows", "Linux", "Darwin"}


def desktop_supports_tts() -> bool:
    return pyttsx3 is not None and platform.system() in {"Windows", "Linux", "Darwin"}


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        self.attachments = self.root / "attachments"
        self.attachments.mkdir(parents=True, exist_ok=True)
        self.db_path = self.root / "chat.db"
        self.conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self._init_db()

    def _init_db(self):
        cur = self.conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS chats (
                id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                mode TEXT NOT NULL,
                profile TEXT NOT NULL,
                pinned INTEGER NOT NULL DEFAULT 0,
                archived INTEGER NOT NULL DEFAULT 0,
                created_at REAL NOT NULL,
                updated_at REAL NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                chat_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                image_path TEXT,
                created_at REAL NOT NULL,
                FOREIGN KEY(chat_id) REFERENCES chats(id) ON DELETE CASCADE
            )
            """
        )
        self.conn.commit()
        self.conn.execute("UPDATE messages SET role='system' WHERE role NOT IN ('system', 'user', 'assistant')")
        self.conn.commit()

    def get_setting(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_setting(self, key: str, value: str) -> None:
        self.conn.execute(
            "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, value),
        )
        self.conn.commit()
        self.conn.execute("UPDATE messages SET role='system' WHERE role NOT IN ('system', 'user', 'assistant')")
        self.conn.commit()

    def list_chats(self) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM chats WHERE archived=0 ORDER BY pinned DESC, updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]

    def get_chat(self, chat_id: str) -> Optional[Dict[str, Any]]:
        row = self.conn.execute("SELECT * FROM chats WHERE id=?", (chat_id,)).fetchone()
        return dict(row) if row else None

    def create_chat(self, title: str = "New chat", mode: str = "chat", profile: str = "fast") -> str:
        chat_id = new_id("chat_")
        ts = now_ts()
        self.conn.execute(
            """
            INSERT INTO chats(id, title, mode, profile, pinned, archived, created_at, updated_at)
            VALUES(?, ?, ?, ?, 0, 0, ?, ?)
            """,
            (chat_id, title, mode, profile, ts, ts),
        )
        self.conn.commit()
        self.conn.execute("UPDATE messages SET role='system' WHERE role NOT IN ('system', 'user', 'assistant')")
        self.conn.commit()
        return chat_id

    def update_chat(self, chat_id: str, **fields) -> None:
        if not fields:
            return
        fields["updated_at"] = now_ts()
        cols = ", ".join([f"{k}=?" for k in fields.keys()])
        vals = list(fields.values()) + [chat_id]
        self.conn.execute(f"UPDATE chats SET {cols} WHERE id=?", vals)
        self.conn.commit()

    def rename_chat(self, chat_id: str, title: str):
        self.update_chat(chat_id, title=title)

    def delete_chat(self, chat_id: str):
        self.conn.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        self.conn.execute("DELETE FROM chats WHERE id=?", (chat_id,))
        self.conn.commit()

    def clear_messages(self, chat_id: str):
        self.conn.execute("DELETE FROM messages WHERE chat_id=?", (chat_id,))
        self.conn.commit()
        self.update_chat(chat_id)

    def toggle_pin(self, chat_id: str):
        chat = self.get_chat(chat_id)
        if chat:
            self.update_chat(chat_id, pinned=0 if chat["pinned"] else 1)

    def list_messages(self, chat_id: str) -> List[Dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM messages WHERE chat_id=? ORDER BY created_at ASC",
            (chat_id,),
        ).fetchall()
        out: List[Dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            if item.get("role") not in VALID_MESSAGE_ROLES:
                item["role"] = "system"
            out.append(item)
        return out

    def add_message(self, chat_id: str, role: str, content: str, image_path: Optional[str] = None):
        msg_id = new_id("msg_")
        ts = now_ts()
        role = role if role in VALID_MESSAGE_ROLES else "system"
        self.conn.execute(
            """
            INSERT INTO messages(id, chat_id, role, content, image_path, created_at)
            VALUES(?, ?, ?, ?, ?, ?)
            """,
            (msg_id, chat_id, role, content, image_path, ts),
        )
        self.conn.commit()
        self.conn.execute("UPDATE messages SET role='system' WHERE role NOT IN ('system', 'user', 'assistant')")
        self.conn.commit()
        self.update_chat(chat_id)

    def edit_last_assistant(self, chat_id: str, content: str):
        row = self.conn.execute(
            """
            SELECT id FROM messages
            WHERE chat_id=? AND role IN ('assistant','error')
            ORDER BY created_at DESC LIMIT 1
            """,
            (chat_id,),
        ).fetchone()
        if row:
            self.conn.execute("UPDATE messages SET content=? WHERE id=?", (content, row[0]))
            self.conn.commit()
            self.update_chat(chat_id)

    def count_messages(self, chat_id: str) -> int:
        row = self.conn.execute("SELECT COUNT(*) FROM messages WHERE chat_id=?", (chat_id,)).fetchone()
        return int(row[0] if row else 0)

    def copy_attachment(self, src: str) -> str:
        src_path = Path(src)
        dst = self.attachments / f"{uuid.uuid4().hex}_{src_path.name}"
        shutil.copy2(src_path, dst)
        return str(dst)


class RoundedButton(Button):
    fill = ListProperty(PANEL_2)

    def __init__(self, **kwargs):
        self.fill = kwargs.pop("fill", PANEL_2)
        super().__init__(**kwargs)
        self.background_normal = ""
        self.background_down = ""
        self.background_color = (0, 0, 0, 0)
        self.border = (0, 0, 0, 0)
        with self.canvas.before:
            Color(*self.fill)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(18)])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size


class Panel(BoxLayout):
    fill = ListProperty(PANEL)

    def __init__(self, **kwargs):
        self.fill = kwargs.pop("fill", PANEL)
        super().__init__(**kwargs)
        with self.canvas.before:
            Color(*self.fill)
            self._rect = RoundedRectangle(pos=self.pos, size=self.size, radius=[dp(26)])
        self.bind(pos=self._sync, size=self._sync)

    def _sync(self, *_):
        self._rect.pos = self.pos
        self._rect.size = self.size


class Bubble(AnchorLayout):
    def __init__(self, role: str, text: str = "", image_path: Optional[str] = None, thinking: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.anchor_y = "top"
        self.anchor_x = "right" if role == "user" else "left"
        self.size_hint_y = None
        self.padding = (dp(8), dp(4), dp(8), dp(4))

        if role == "user":
            fill = USER_BUBBLE
            heading = "You"
        elif role == "assistant":
            fill = AI_BUBBLE
            heading = "AI"
        elif role == "system":
            fill = SYS_BUBBLE
            heading = "System"
        else:
            fill = ERROR
            heading = "Error"

        self.card = Panel(orientation="vertical", fill=fill, spacing=dp(8), padding=(dp(14), dp(12), dp(14), dp(12)), size_hint=(None, None))
        self.card.width = min(Window.width * 0.82, dp(620))
        self.card.bind(width=self._sync_width)

        header = BoxLayout(size_hint_y=None, height=dp(22))
        title = Label(text=f"[b]{heading}[/b]", markup=True, color=TEXT, halign="left", valign="middle", font_size="12sp")
        title.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        header.add_widget(title)
        if role == "assistant":
            copy_btn = RoundedButton(text="Copy", fill=PANEL_3, color=TEXT, size_hint=(None, None), size=(dp(62), dp(24)), font_size="11sp")
            copy_btn.bind(on_release=lambda *_: Clipboard.copy(text))
            header.add_widget(copy_btn)
        else:
            header.add_widget(Widget())
        self.card.add_widget(header)

        if text:
            body = Label(
                text=tiny_markdown(text),
                markup=True,
                color=TEXT,
                halign="left",
                valign="top",
                font_size="15sp",
                size_hint_y=None,
            )
            body.bind(size=self._sync_body)
            self.body = body
            self.card.add_widget(body)
        elif thinking:
            body = Label(text="Thinking…", color=MUTED, halign="left", valign="middle", font_size="15sp", size_hint_y=None)
            body.bind(size=self._sync_body)
            self.body = body
            self.card.add_widget(body)
        else:
            self.body = None

        if image_path:
            preview = Image(source=image_path, allow_stretch=True, keep_ratio=True, size_hint_y=None, height=dp(220))
            self.card.add_widget(preview)

        self.add_widget(self.card)
        Clock.schedule_once(self._finalize, 0)

    def _sync_width(self, *_):
        self.card.width = min(Window.width * 0.82, dp(620))
        if self.body:
            self.body.text_size = (self.card.width - dp(28), None)

    def _sync_body(self, *_):
        if self.body:
            self.body.text_size = (self.card.width - dp(28), None)
            self.body.texture_update()
            self.body.height = self.body.texture_size[1] + dp(4)
        self._finalize()

    def _finalize(self, *_):
        total = self.card.padding[1] + self.card.padding[3]
        for child in self.card.children:
            total += getattr(child, "height", dp(24))
        if len(self.card.children) > 1:
            total += (len(self.card.children) - 1) * self.card.spacing
        self.card.height = max(dp(58), total)
        self.height = self.card.height + self.padding[1] + self.padding[3]


class ApiDialog(Popup):
    def __init__(self, app: "ChatApp", **kwargs):
        super().__init__(**kwargs)
        self.app = app
        self.title = "Groq API key"
        self.size_hint = (0.94, 0.72)
        self.auto_dismiss = False

        root = BoxLayout(orientation="vertical", spacing=dp(12), padding=dp(16))
        info = Label(
            text=(
                "Paste your Groq API key once. The app saves it locally in its private data folder, "
                "so you do not need to hard-code it in the source."
            ),
            color=MUTED,
            halign="left",
            valign="middle",
            size_hint_y=None,
            height=dp(56),
        )
        info.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        root.add_widget(info)

        self.key_input = TextInput(
            text=app.api_key or "",
            hint_text="gsk_...",
            multiline=False,
            password=True,
            foreground_color=TEXT,
            hint_text_color=MUTED,
            background_normal="",
            background_active="",
            background_color=PANEL_2,
            cursor_color=ACCENT,
            padding=(dp(12), dp(12)),
            font_size="16sp",
            size_hint_y=None,
            height=dp(52),
        )
        root.add_widget(self.key_input)

        self.status = Label(text="", color=MUTED, halign="left", valign="middle", size_hint_y=None, height=dp(24))
        self.status.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        root.add_widget(self.status)

        row1 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        self.eye_btn = RoundedButton(text="Show", fill=PANEL_3, color=TEXT, size_hint_x=None, width=dp(78), font_size="13sp")
        self.eye_btn.bind(on_release=lambda *_: self.toggle_password())
        row1.add_widget(self.eye_btn)

        paste_btn = RoundedButton(text="Paste", fill=PANEL_3, color=TEXT, size_hint_x=None, width=dp(78), font_size="13sp")
        paste_btn.bind(on_release=lambda *_: self.paste_clipboard())
        row1.add_widget(paste_btn)

        env_btn = RoundedButton(text="Use env", fill=PANEL_3, color=TEXT, size_hint_x=None, width=dp(90), font_size="13sp")
        env_btn.bind(on_release=lambda *_: self.use_env())
        row1.add_widget(env_btn)

        row1.add_widget(Widget())
        save_btn = RoundedButton(text="Save", fill=ACCENT, color=(0.07, 0.08, 0.10, 1), bold=True, size_hint_x=None, width=dp(90), font_size="13sp")
        save_btn.bind(on_release=lambda *_: self.save())
        row1.add_widget(save_btn)
        root.add_widget(row1)

        row2 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        test_btn = RoundedButton(text="Test connection", fill=PANEL_2, color=TEXT, font_size="13sp")
        test_btn.bind(on_release=lambda *_: self.test_and_save())
        row2.add_widget(test_btn)
        cancel_btn = RoundedButton(text="Cancel", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(90), font_size="13sp")
        cancel_btn.bind(on_release=lambda *_: self.dismiss())
        row2.add_widget(cancel_btn)
        root.add_widget(row2)

        self.content = root

    def toggle_password(self):
        self.key_input.password = not self.key_input.password
        self.eye_btn.text = "Hide" if not self.key_input.password else "Show"

    def paste_clipboard(self):
        text = (Clipboard.paste() or "").strip()
        if text:
            self.key_input.text = text
            self.status.text = "Pasted from clipboard."
            self.status.color = MUTED
        else:
            self.status.text = "Clipboard is empty."
            self.status.color = ERROR

    def use_env(self):
        text = os.environ.get("GROQ_API_KEY", "").strip()
        if not text:
            self.status.text = "GROQ_API_KEY is not set."
            self.status.color = ERROR
            return
        self.key_input.text = text
        self.status.text = "Loaded from environment."
        self.status.color = MUTED

    def save(self):
        key = self.key_input.text.strip()
        if not key:
            self.status.text = "Paste a valid key first."
            self.status.color = ERROR
            return
        self.app.save_api_key(key)
        self.dismiss()

    def test_and_save(self):
        key = self.key_input.text.strip()
        if not key:
            self.status.text = "Paste a valid key first."
            self.status.color = ERROR
            return
        self.app.save_api_key(key, test=True, dialog=self)


class ConfirmDialog(Popup):
    def __init__(self, title: str, message: str, on_yes, **kwargs):
        super().__init__(**kwargs)
        self.title = title
        self.size_hint = (0.92, 0.38)
        self.auto_dismiss = False
        self.on_yes = on_yes
        root = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        lbl = Label(text=message, color=MUTED, halign="left", valign="middle", size_hint_y=None, height=dp(72))
        lbl.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        root.add_widget(lbl)
        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        yes = RoundedButton(text="Yes", fill=SUCCESS, color=TEXT)
        yes.bind(on_release=lambda *_: self._yes())
        no = RoundedButton(text="No", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(90))
        no.bind(on_release=lambda *_: self.dismiss())
        row.add_widget(yes)
        row.add_widget(no)
        root.add_widget(row)
        self.content = root

    def _yes(self):
        try:
            self.on_yes()
        finally:
            self.dismiss()


class RenameDialog(Popup):
    def __init__(self, app: "ChatApp", chat_id: str, **kwargs):
        super().__init__(**kwargs)
        self.app = app
        self.chat_id = chat_id
        self.title = "Rename chat"
        self.size_hint = (0.92, 0.36)
        self.auto_dismiss = False
        root = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        current = app.store.get_chat(chat_id)["title"]
        self.input = TextInput(
            text=current,
            multiline=False,
            foreground_color=TEXT,
            hint_text_color=MUTED,
            background_normal="",
            background_active="",
            background_color=PANEL_2,
            cursor_color=ACCENT,
            font_size="16sp",
            padding=(dp(12), dp(12)),
            size_hint_y=None,
            height=dp(52),
        )
        root.add_widget(self.input)
        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        ok = RoundedButton(text="Rename", fill=ACCENT, color=(0.07, 0.08, 0.10, 1), bold=True)
        ok.bind(on_release=lambda *_: self.save())
        cancel = RoundedButton(text="Cancel", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(90))
        cancel.bind(on_release=lambda *_: self.dismiss())
        row.add_widget(ok)
        row.add_widget(cancel)
        root.add_widget(row)
        self.content = root

    def save(self):
        title = self.input.text.strip() or "New chat"
        self.app.store.rename_chat(self.chat_id, title)
        self.app.refresh_everything()
        self.dismiss()


class ChatActions(Popup):
    def __init__(self, app: "ChatApp", chat_id: str, **kwargs):
        super().__init__(**kwargs)
        self.app = app
        self.chat_id = chat_id
        self.title = "Chat actions"
        self.size_hint = (0.92, 0.55)
        self.auto_dismiss = True
        root = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        for label, cb, fill in [
            ("Rename", self.rename, PANEL_2),
            ("Pin / unpin", self.pin, PANEL_2),
            ("Clear messages", self.clear, PANEL_2),
            ("Delete chat", self.delete, ERROR),
        ]:
            btn = RoundedButton(text=label, fill=fill, color=TEXT, size_hint_y=None, height=dp(46))
            btn.bind(on_release=lambda _btn, fn=cb: fn())
            root.add_widget(btn)
        close = RoundedButton(text="Close", fill=PANEL_3, color=TEXT, size_hint_y=None, height=dp(46))
        close.bind(on_release=lambda *_: self.dismiss())
        root.add_widget(close)
        self.content = root

    def rename(self):
        self.dismiss()
        RenameDialog(self.app, self.chat_id).open()

    def pin(self):
        self.dismiss()
        self.app.store.toggle_pin(self.chat_id)
        self.app.refresh_everything()

    def clear(self):
        self.dismiss()
        self.app.store.clear_messages(self.chat_id)
        self.app.refresh_everything()

    def delete(self):
        self.dismiss()
        ConfirmDialog("Delete chat", "Delete this chat permanently?", lambda: self.app.delete_chat(self.chat_id)).open()


class PickerPopup(Popup):
    def __init__(self, title: str, items: List[tuple], on_pick, active_key: str, **kwargs):
        super().__init__(**kwargs)
        self.title = title
        self.size_hint = (0.92, 0.60)
        self.auto_dismiss = True
        root = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(16))
        for key, label, desc in items:
            active = key == active_key
            txt = f"{label}\n{desc}"
            btn = RoundedButton(
                text=txt,
                fill=(0.22, 0.28, 0.36, 1) if active else PANEL_2,
                color=TEXT,
                size_hint_y=None,
                height=dp(78),
                halign="left",
                valign="middle",
            )
            btn.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width - dp(18), inst.height)))
            btn.bind(on_release=lambda _btn, choice=key: self._pick(on_pick, choice))
            root.add_widget(btn)
        close = RoundedButton(text="Close", fill=PANEL_3, color=TEXT, size_hint_y=None, height=dp(46))
        close.bind(on_release=lambda *_: self.dismiss())
        root.add_widget(close)
        self.content = root

    def _pick(self, on_pick, choice):
        on_pick(choice)
        self.dismiss()


class ChatApp(App):
    title = "Kivy AI Chat"

    def build(self):
        self.base_dir = Path(self.user_data_dir)
        self.store = Store(self.base_dir)
        self.api_key = (self.store.get_setting("groq_api_key", "") or os.environ.get("GROQ_API_KEY", "")).strip()
        self.client = self._make_client(self.api_key)

        chats = self.store.list_chats()
        if not chats:
            self.current_chat_id = self.store.create_chat()
        else:
            self.current_chat_id = chats[0]["id"]

        self._model_map = {"fast": "", "balanced": "", "thinking": "", "all": []}
        self._load_chat_state()
        self.busy = False
        self.pending_image: Optional[str] = None
        self.thinking_row = None

        self.root_box = BoxLayout(orientation="vertical", spacing=dp(10), padding=dp(10))
        self._build_header()
        self._build_body()
        Window.bind(on_resize=self._on_resize)
        Clock.schedule_once(lambda _dt: self._after_build(), 0)
        threading.Thread(target=self._refresh_model_map, daemon=True).start()
        return self.root_box

    def _make_client(self, key: str):
        if not key:
            return None
        try:
            return Groq(api_key=key)
        except Exception:
            return None

    def _model_setting_key(self, profile: str) -> str:
        return f"model_{profile}_id"

    def _discover_models(self) -> List[str]:
        if self.client is None:
            return []
        try:
            response = self.client.models.list()
            items = getattr(response, "data", response)
            ids: List[str] = []
            for item in items:
                model_id = getattr(item, "id", None) or (item.get("id") if isinstance(item, dict) else None)
                if model_id and model_id not in ids:
                    ids.append(model_id)
            return ids
        except Exception:
            return []

    def _refresh_model_map(self, silent: bool = False):
        def worker():
            discovered = self._discover_models()
            if not discovered:
                discovered = [
                    "llama-3.1-8b-instant",
                    "llama-3.3-70b-versatile",
                    "openai/gpt-oss-20b",
                    "openai/gpt-oss-120b",
                    "qwen/qwen3.6-27b",
                ]
            fast = preferred_model(discovered, PREFERRED_FAST_MODELS, ("llama-3.1", "openai/gpt-oss-20b", "gemma"))
            balanced = preferred_model(discovered, PREFERRED_BALANCED_MODELS, ("llama-3.3", "openai/gpt-oss-120b"))
            thinking = preferred_model(discovered, PREFERRED_THINKING_MODELS, ("qwen/", "openai/gpt-oss-120b", "llama-3.3"))
            model_map = {"fast": fast, "balanced": balanced, "thinking": thinking, "all": discovered}
            self.store.set_setting("model_map", json.dumps(model_map, ensure_ascii=False))
            self._model_map = model_map
            for profile in ("fast", "balanced", "thinking"):
                key = self._model_setting_key(profile)
                saved = self.store.get_setting(key, "").strip()
                if saved not in discovered:
                    self.store.set_setting(key, model_map[profile])
            Clock.schedule_once(lambda _dt: self._refresh_model_ui(), 0)
        threading.Thread(target=worker, daemon=True).start()

    def _refresh_model_ui(self):
        self.refresh_everything()
        if not self.api_key and not getattr(self, "_showed_api_dialog", False):
            self._showed_api_dialog = True
            self.open_api_dialog()

    def _load_chat_state(self):
        chat = self.current_chat()
        self.chat_mode = chat.get("mode", "chat")
        self.model_profile = chat.get("profile", "fast")
        self._load_model_map()

    def _load_model_map(self):
        try:
            raw = self.store.get_setting("model_map", "")
            model_map = json.loads(raw) if raw else {}
        except Exception:
            model_map = {}
        if not isinstance(model_map, dict):
            model_map = {}
        self._model_map = {
            "fast": model_map.get("fast", ""),
            "balanced": model_map.get("balanced", ""),
            "thinking": model_map.get("thinking", ""),
            "all": list(model_map.get("all", [])) if isinstance(model_map.get("all"), list) else [],
        }

    def _first_available_model(self) -> str:
        models = (self._model_map or {}).get("all", [])
        if isinstance(models, list) and models:
            return models[0]
        return preferred_model([], PREFERRED_THINKING_MODELS)

    def current_chat(self) -> Dict[str, Any]:
        chat = self.store.get_chat(self.current_chat_id)
        if not chat:
            self.current_chat_id = self.store.create_chat()
            chat = self.store.get_chat(self.current_chat_id)
        return chat

    def all_chats(self) -> List[Dict[str, Any]]:
        return self.store.list_chats()

    def _after_build(self):
        self.compact_mode = Window.width < dp(860)
        self._apply_layout()
        self.refresh_everything()
        if not self.api_key:
            self.open_api_dialog()

    def _build_header(self):
        self.header = BoxLayout(size_hint_y=None, height=dp(68), spacing=dp(10))
        self.menu_button = RoundedButton(text="☰", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(52), font_size="20sp")
        self.menu_button.bind(on_release=lambda *_: self.open_drawer())
        self.header.add_widget(self.menu_button)

        title_col = BoxLayout(orientation="vertical", spacing=dp(2))
        self.title_label = Label(text="[b]Kivy AI Chat[/b]", markup=True, color=TEXT, halign="left", valign="middle", font_size="18sp")
        self.title_label.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        self.subtitle_label = Label(text="memory · chats · images · coding mode", color=MUTED, halign="left", valign="middle", font_size="12sp")
        self.subtitle_label.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        title_col.add_widget(self.title_label)
        title_col.add_widget(self.subtitle_label)
        self.header.add_widget(title_col)

        self.status_pill = RoundedButton(text="", fill=PANEL_3, color=TEXT, size_hint_x=None, width=dp(130), font_size="12sp")
        self.status_pill.disabled = True
        self.header.add_widget(self.status_pill)

        self.actions_button = RoundedButton(text="⋮", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(52), font_size="22sp")
        self.actions_button.bind(on_release=lambda *_: self.open_chat_actions())
        self.header.add_widget(self.actions_button)

        self.api_button = RoundedButton(text="⚙", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(52), font_size="19sp")
        self.api_button.bind(on_release=lambda *_: self.open_api_dialog())
        self.header.add_widget(self.api_button)
        self.root_box.add_widget(self.header)

    def _build_body(self):
        self.body_row = BoxLayout(orientation="horizontal", spacing=dp(10))

        self.sidebar = Panel(orientation="vertical", fill=PANEL, spacing=dp(10), padding=dp(12), size_hint_x=None, width=dp(330))
        top = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(74), spacing=dp(2))
        a = Label(text="[b]Chats[/b]", markup=True, color=TEXT, halign="left", valign="middle", font_size="17sp")
        a.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        b = Label(text="switch, pin, rename, delete", color=MUTED, halign="left", valign="middle", font_size="12sp")
        b.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        top.add_widget(a)
        top.add_widget(b)
        self.sidebar.add_widget(top)

        self.new_chat_btn = RoundedButton(text="＋ New chat", fill=ACCENT, color=(0.07, 0.08, 0.10, 1), bold=True, size_hint_y=None, height=dp(46))
        self.new_chat_btn.bind(on_release=lambda *_: self.create_chat())
        self.sidebar.add_widget(self.new_chat_btn)

        self.mode_chip = RoundedButton(text="Mode: Chat", fill=PANEL_2, color=TEXT, size_hint_y=None, height=dp(46))
        self.mode_chip.bind(on_release=lambda *_: self.open_mode_picker())
        self.sidebar.add_widget(self.mode_chip)

        self.model_chip = RoundedButton(text="Model: Fast", fill=PANEL_2, color=TEXT, size_hint_y=None, height=dp(46))
        self.model_chip.bind(on_release=lambda *_: self.open_model_picker())
        self.sidebar.add_widget(self.model_chip)

        self.clear_btn = RoundedButton(text="Clear current chat", fill=ERROR, color=TEXT, size_hint_y=None, height=dp(46))
        self.clear_btn.bind(on_release=lambda *_: self.clear_current_chat())
        self.sidebar.add_widget(self.clear_btn)

        self.chat_list_scroll = ScrollView(do_scroll_x=False)
        self.chat_list = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        self.chat_list.bind(minimum_height=self.chat_list.setter("height"))
        self.chat_list_scroll.add_widget(self.chat_list)
        self.sidebar.add_widget(self.chat_list_scroll)

        self.sidebar_info = Label(text="", color=MUTED, halign="left", valign="middle", font_size="11sp", size_hint_y=None, height=dp(54))
        self.sidebar_info.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        self.sidebar.add_widget(self.sidebar_info)

        self.main = BoxLayout(orientation="vertical", spacing=dp(10))
        self.message_scroll = ScrollView(do_scroll_x=False, do_scroll_y=True, bar_width=dp(4))
        self.message_area = BoxLayout(orientation="vertical", spacing=dp(10), size_hint_y=None, padding=(0, dp(4)))
        self.message_area.bind(minimum_height=self.message_area.setter("height"))
        self.message_scroll.add_widget(self.message_area)
        self.main.add_widget(self.message_scroll)

        self.preview_holder = BoxLayout(size_hint_y=None, height=0)
        self.composer_wrap = BoxLayout(orientation="vertical", size_hint_y=None, height=dp(230), spacing=dp(10))
        self.composer_wrap.add_widget(self.preview_holder)

        composer = Panel(orientation="vertical", fill=PANEL, spacing=dp(10), padding=dp(12), size_hint_y=None, height=dp(136))
        self.input_box = TextInput(
            hint_text="Message…",
            multiline=True,
            foreground_color=TEXT,
            hint_text_color=MUTED,
            background_normal="",
            background_active="",
            background_color=(0, 0, 0, 0),
            cursor_color=ACCENT,
            padding=(dp(12), dp(12)),
            font_size="16sp",
            size_hint_y=None,
            height=dp(62),
        )
        composer.add_widget(self.input_box)

        actions = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))

        self.mic_btn = RoundedButton(
            text="🎤",
            fill=PANEL_2,
            color=TEXT,
            size_hint_x=None,
            width=dp(48),
            font_size="18sp",
        )
        self.mic_btn.disabled = not desktop_supports_voice()
        self.mic_btn.bind(on_release=lambda *_: self.listen_and_send())
        actions.add_widget(self.mic_btn)

        self.speak_btn = RoundedButton(
            text="🔊",
            fill=PANEL_2,
            color=TEXT,
            size_hint_x=None,
            width=dp(48),
            font_size="18sp",
        )
        self.speak_btn.disabled = not desktop_supports_tts()
        self.speak_btn.bind(on_release=lambda *_: self.speak_last_message())
        actions.add_widget(self.speak_btn)

        self.attach_btn = RoundedButton(text="Attach image", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(126), font_size="13sp")
        self.attach_btn.bind(on_release=lambda *_: self.open_image_picker())
        actions.add_widget(self.attach_btn)

        self.remove_image_btn = RoundedButton(text="Remove", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(90), font_size="13sp")
        self.remove_image_btn.bind(on_release=lambda *_: self.clear_image())
        actions.add_widget(self.remove_image_btn)

        actions.add_widget(Widget())

        self.send_btn = RoundedButton(text="Send", fill=ACCENT, color=(0.07, 0.08, 0.10, 1), bold=True, size_hint_x=None, width=dp(98), font_size="14sp")
        self.send_btn.bind(on_release=lambda *_: self.send_message())
        actions.add_widget(self.send_btn)

        composer.add_widget(actions)
        self.composer_wrap.add_widget(composer)
        self.main.add_widget(self.composer_wrap)

        self.body_row.add_widget(self.sidebar)
        self.body_row.add_widget(self.main)
        self.root_box.add_widget(self.body_row)

    def _on_resize(self, *_):
        self.compact_mode = Window.width < dp(860)
        self._apply_layout()

    def _apply_layout(self):
        if self.compact_mode:
            self.sidebar.width = 0
            self.sidebar.opacity = 0
            self.sidebar.disabled = True
            self.menu_button.opacity = 1
            self.menu_button.disabled = False
        else:
            self.sidebar.width = dp(330)
            self.sidebar.opacity = 1
            self.sidebar.disabled = False
            self.menu_button.opacity = 0
            self.menu_button.disabled = True

    def save_api_key(self, key: str, test: bool = False, dialog: Optional[ApiDialog] = None):
        self.store.set_setting("groq_api_key", key.strip())
        self.api_key = key.strip()
        self.client = self._make_client(self.api_key)
        self.refresh_everything()
        self._refresh_model_map()

        if not test:
            return

        if dialog is not None:
            dialog.status.text = "Testing connection…"
            dialog.status.color = MUTED

        def worker():
            ok = False
            error_text = ""
            try:
                if self.client is None:
                    raise RuntimeError("Could not initialize the Groq client")
                model = self._selected_model() or self._first_available_model()
                if not model:
                    raise RuntimeError("No model available yet. Tap Refresh models in the menu after the API key is saved.")
                self.client.chat.completions.create(
                    model=model,
                    messages=[
                        {"role": "system", "content": "You are a helpful assistant."},
                        {"role": "user", "content": "Reply with OK."},
                    ],
                    temperature=0,
                    max_tokens=8,
                )
                ok = True
            except Exception as e:
                error_text = str(e)

            def finish(_dt):
                if dialog is None:
                    return
                if ok:
                    dialog.status.text = "Key saved and connection looks good."
                    dialog.status.color = SUCCESS
                else:
                    dialog.status.text = f"Saved, but test failed: {error_text}"
                    dialog.status.color = ERROR

            Clock.schedule_once(finish, 0)

        threading.Thread(target=worker, daemon=True).start()

    def set_mode(self, mode: str):
        mode = mode.lower()
        if mode not in ("chat", "coding"):
            mode = "chat"
        self.chat_mode = mode
        self.store.update_chat(self.current_chat_id, mode=mode)
        self.refresh_everything()

    def set_profile(self, profile: str):
        profile = profile.lower()
        if profile not in ("fast", "balanced", "thinking"):
            profile = "fast"
        self.model_profile = profile
        self.store.update_chat(self.current_chat_id, profile=profile)
        self.refresh_everything()

    def refresh_everything(self):
        self._load_chat_state()
        self.refresh_chat_list()
        self.render_current_chat()
        self._sync_header()
        self._refresh_info()

    def _sync_header(self):
        chat = self.current_chat()
        title = chat.get("title") or "New chat"
        self.title_label.text = f"[b]{escape_markup(title)}[/b]"
        self.subtitle_label.text = (
            f"{self.chat_mode.title()} mode · "
            f"{self.model_profile.title()} profile · "
            f"{self._selected_model() or 'no model'}"
        )
        self.mode_chip.text = f"Mode: {self.chat_mode.title()}"
        self.model_chip.text = f"Model: {self.model_profile.title()}"
        self.status_pill.text = "API connected" if self.api_key else "API missing"
        self.status_pill.fill = PANEL_3 if self.api_key else ERROR
        self.status_pill.canvas.before.clear()
        with self.status_pill.canvas.before:
            Color(*self.status_pill.fill)
            self.status_pill._rect = RoundedRectangle(pos=self.status_pill.pos, size=self.status_pill.size, radius=[dp(18)])
        self.status_pill.bind(pos=self.status_pill._sync, size=self.status_pill._sync)

    def _refresh_info(self):
        chat = self.current_chat()
        count = self.store.count_messages(chat["id"])
        self.sidebar_info.text = (
            f"Chat: {chat.get('title')}\n"
            f"Mode: {chat.get('mode')} · Model: {chat.get('profile')}\n"
            f"Messages: {count} · Key: {'saved locally' if self.api_key else 'missing'}"
        )
        self.sidebar_info.color = MUTED if self.api_key else ERROR

    def refresh_chat_list(self):
        self.chat_list.clear_widgets()
        for chat in self.all_chats():
            active = chat["id"] == self.current_chat_id
            title = chat.get("title") or "New chat"
            subtitle = f"{chat.get('mode', 'chat').title()} · {chat.get('profile', 'fast').title()}"
            item = RoundedButton(
                text=f"{title}\n{subtitle}",
                fill=(0.22, 0.28, 0.36, 1) if active else PANEL_2,
                color=TEXT,
                size_hint_y=None,
                height=dp(62),
                halign="left",
                valign="middle",
                font_size="13sp",
            )
            item.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width - dp(18), inst.height)))
            item.bind(on_release=lambda _btn, cid=chat["id"]: self.load_chat(cid))
            self.chat_list.add_widget(item)

    def load_chat(self, chat_id: str):
        self.current_chat_id = chat_id
        self._load_chat_state()
        self.refresh_everything()
        if self.compact_mode and hasattr(self, "drawer_popup") and self.drawer_popup:
            self.drawer_popup.dismiss()

    def create_chat(self):
        self.current_chat_id = self.store.create_chat()
        self._load_chat_state()
        self.refresh_everything()
        if self.compact_mode and hasattr(self, "drawer_popup") and self.drawer_popup:
            self.drawer_popup.dismiss()

    def delete_chat(self, chat_id: str):
        self.store.delete_chat(chat_id)
        chats = self.all_chats()
        if not chats:
            self.current_chat_id = self.store.create_chat()
        elif self.current_chat_id == chat_id:
            self.current_chat_id = chats[0]["id"]
        self._load_chat_state()
        self.refresh_everything()

    def clear_current_chat(self):
        self.store.clear_messages(self.current_chat_id)
        self.refresh_everything()

    def open_api_dialog(self):
        if hasattr(self, "api_popup") and self.api_popup:
            try:
                self.api_popup.dismiss()
            except Exception:
                pass
        self.api_popup = ApiDialog(self)
        self.api_popup.open()

    def open_model_picker(self):
        items = []
        discovered = self._model_map.get("all", []) if isinstance(self._model_map, dict) else []
        active = {
            "fast": self._model_map.get("fast", ""),
            "balanced": self._model_map.get("balanced", ""),
            "thinking": self._model_map.get("thinking", ""),
        }
        for profile, label, desc in [
            ("fast", "Fast", "Best for short, quick replies"),
            ("balanced", "Balanced", "Good quality for normal chats"),
            ("thinking", "Thinking", "Best for hard reasoning and coding"),
        ]:
            model_id = active.get(profile) or "Not available"
            items.append((profile, label, f"{model_id} · {desc}"))
        if discovered:
            items.append(("__refresh__", "Refresh models", f"{len(discovered)} models currently available from Groq"))
        PickerPopup("Choose model profile", items, self._pick_profile_or_refresh, self.model_profile).open()

    def _pick_profile_or_refresh(self, choice: str):
        if choice == "__refresh__":
            self._refresh_model_map()
            return
        self.set_profile(choice)

    def open_mode_picker(self):
        items = [
            ("chat", "Chat", "Normal assistant behavior"),
            ("coding", "Coding", "Different system prompt for code work"),
        ]
        PickerPopup("Choose chat mode", items, self.set_mode, self.chat_mode).open()

    def open_drawer(self):
        if not self.compact_mode:
            return
        panel = Panel(orientation="vertical", fill=PANEL, spacing=dp(10), padding=dp(14))
        row = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        new_btn = RoundedButton(text="＋ New", fill=ACCENT, color=(0.07, 0.08, 0.10, 1), bold=True)
        new_btn.bind(on_release=lambda *_: (self.create_chat(), self.drawer_popup.dismiss()))
        row.add_widget(new_btn)
        close_btn = RoundedButton(text="Close", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(100))
        close_btn.bind(on_release=lambda *_: self.drawer_popup.dismiss())
        row.add_widget(close_btn)
        panel.add_widget(row)

        row2 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        mode_btn = RoundedButton(text=self.mode_chip.text, fill=PANEL_2, color=TEXT)
        mode_btn.bind(on_release=lambda *_: (self.open_mode_picker(), self.drawer_popup.dismiss()))
        row2.add_widget(mode_btn)
        model_btn = RoundedButton(text=self.model_chip.text, fill=PANEL_2, color=TEXT)
        model_btn.bind(on_release=lambda *_: (self.open_model_picker(), self.drawer_popup.dismiss()))
        row2.add_widget(model_btn)
        panel.add_widget(row2)

        row3 = BoxLayout(size_hint_y=None, height=dp(46), spacing=dp(8))
        refresh_btn = RoundedButton(text="Refresh models", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(120))
        refresh_btn.bind(on_release=lambda *_: (self._refresh_model_map(), self.drawer_popup.dismiss()))
        row3.add_widget(refresh_btn)
        clear_btn = RoundedButton(text="Clear chat", fill=ERROR, color=TEXT)
        clear_btn.bind(on_release=lambda *_: (self.clear_current_chat(), self.drawer_popup.dismiss()))
        row3.add_widget(clear_btn)
        api_btn = RoundedButton(text="API key", fill=PANEL_2, color=TEXT, size_hint_x=None, width=dp(92))
        api_btn.bind(on_release=lambda *_: (self.open_api_dialog(), self.drawer_popup.dismiss()))
        row3.add_widget(api_btn)
        panel.add_widget(row3)

        label = Label(text="[b]Chats[/b]", markup=True, color=TEXT, halign="left", valign="middle", size_hint_y=None, height=dp(24))
        label.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        panel.add_widget(label)

        scroll = ScrollView(do_scroll_x=False)
        box = BoxLayout(orientation="vertical", spacing=dp(8), size_hint_y=None)
        box.bind(minimum_height=box.setter("height"))
        for chat in self.all_chats():
            active = chat["id"] == self.current_chat_id
            title = chat.get("title") or "New chat"
            subtitle = f"{chat.get('mode', 'chat').title()} · {chat.get('profile', 'fast').title()}"
            item = RoundedButton(
                text=f"{title}\n{subtitle}",
                fill=(0.22, 0.28, 0.36, 1) if active else PANEL_2,
                color=TEXT,
                size_hint_y=None,
                height=dp(58),
                halign="left",
                valign="middle",
                font_size="13sp",
            )
            item.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width - dp(18), inst.height)))
            item.bind(on_release=lambda _btn, cid=chat["id"]: self._select_chat_from_drawer(cid))
            box.add_widget(item)
        scroll.add_widget(box)
        panel.add_widget(scroll)
        self.drawer_popup = Popup(title="Chats", content=panel, size_hint=(0.95, 0.90), auto_dismiss=True)
        self.drawer_popup.open()

    def _select_chat_from_drawer(self, chat_id: str):
        self.load_chat(chat_id)
        if hasattr(self, "drawer_popup") and self.drawer_popup:
            self.drawer_popup.dismiss()

    def open_chat_actions(self):
        ChatActions(self, self.current_chat_id).open()

    def open_image_picker(self):
        chooser = FileChooserIconView(filters=["*.png", "*.jpg", "*.jpeg", "*.webp", "*.bmp"], path=str(Path.home()))
        popup = Popup(title="Choose an image", content=chooser, size_hint=(0.96, 0.92), auto_dismiss=True)
        chooser.bind(on_selection=lambda inst, sel: self._image_selected(sel, popup))
        popup.open()

    def _image_selected(self, selection, popup):
        if not selection:
            return
        src = selection[0]
        if not os.path.isfile(src):
            return
        try:
            self.pending_image = self.store.copy_attachment(src)
            self._render_preview()
            popup.dismiss()
        except Exception as e:
            popup.dismiss()
            self._system_message(f"Could not attach image: {e}", error=True)

    def clear_image(self):
        self.pending_image = None
        self._render_preview()

    def _render_preview(self):
        self.preview_holder.clear_widgets()
        self.preview_holder.height = 0
        if not self.pending_image:
            return
        panel = Panel(orientation="horizontal", fill=PANEL_2, spacing=dp(10), padding=dp(10), size_hint_y=None, height=dp(96))
        thumb = Image(source=self.pending_image, allow_stretch=True, keep_ratio=True, size_hint=(None, None), size=(dp(76), dp(76)))
        panel.add_widget(thumb)
        col = BoxLayout(orientation="vertical")
        name = Label(text=Path(self.pending_image).name, color=TEXT, halign="left", valign="middle", font_size="13sp")
        name.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        hint = Label(text="Will be sent with the next message.", color=MUTED, halign="left", valign="middle", font_size="12sp")
        hint.bind(size=lambda inst, *_: setattr(inst, "text_size", (inst.width, inst.height)))
        col.add_widget(name)
        col.add_widget(hint)
        panel.add_widget(col)
        self.preview_holder.add_widget(panel)
        self.preview_holder.height = dp(96)

    def render_current_chat(self):
        self.message_area.clear_widgets()
        for msg in self.store.list_messages(self.current_chat_id):
            role = msg["role"]
            bubble_role = "error" if role == "system" and str(msg.get("content", "")).startswith("[Error]") else ("assistant" if role == "assistant" else ("system" if role == "system" else "user"))
            bubble = Bubble(bubble_role, text=msg["content"], image_path=msg["image_path"])
            row = BoxLayout(size_hint_y=None, height=bubble.height + dp(6))
            if role == "user":
                row.add_widget(Widget())
                row.add_widget(bubble)
            else:
                row.add_widget(bubble)
                row.add_widget(Widget())
            self.message_area.add_widget(row)
        Clock.schedule_once(lambda _dt: setattr(self.message_scroll, "scroll_y", 0), 0)
        self._render_preview()

    def _add_thinking(self):
        self.remove_thinking()
        bubble = Bubble("assistant", thinking=True)
        row = BoxLayout(size_hint_y=None, height=bubble.height + dp(6))
        row.add_widget(bubble)
        row.add_widget(Widget())
        self.message_area.add_widget(row)
        self.thinking_row = row

    def remove_thinking(self):
        if self.thinking_row and self.thinking_row.parent:
            try:
                self.message_area.remove_widget(self.thinking_row)
            except Exception:
                pass
        self.thinking_row = None

    def _system_message(self, text: str, error: bool = False):
        prefix = "[Error] " if error and not text.startswith("[Error]") else ""
        self.store.add_message(self.current_chat_id, "system", f"{prefix}{text}")
        self.render_current_chat()

    def _system_prompt(self) -> str:
        return CODING_SYSTEM_PROMPT if self.chat_mode == "coding" else NORMAL_SYSTEM_PROMPT

    def _selected_model(self, has_image: bool = False) -> str:
        profile = "thinking" if (self.chat_mode == "coding" or self.model_profile == "thinking") else self.model_profile
        model = (self._model_map or {}).get(profile, "")
        if model:
            return model
        all_models = (self._model_map or {}).get("all", [])
        return preferred_model(all_models, PREFERRED_THINKING_MODELS if profile == "thinking" else (PREFERRED_BALANCED_MODELS if profile == "balanced" else PREFERRED_FAST_MODELS))

    def _build_messages(self) -> List[Dict[str, Any]]:
        out = [{"role": "system", "content": self._system_prompt()}]
        for msg in self.store.list_messages(self.current_chat_id):
            role = msg.get("role")
            if role == "system":
                continue
            if role == "user" and msg.get("image_path"):
                content = [{"type": "text", "text": msg["content"]}]
                try:
                    content.append({"type": "image_url", "image_url": {"url": image_to_data_uri(msg["image_path"])}})
                except Exception:
                    content = msg["content"]
                out.append({"role": "user", "content": content})
            else:
                if role in ("user", "assistant"):
                    out.append({"role": role, "content": msg["content"]})
        return out

    def send_message(self):
        if not self.api_key or self.client is None:
            self.open_api_dialog()
            return

        user_text = self.input_box.text.strip()
        if not user_text and not self.pending_image:
            return

        if user_text and self._handle_local_command(user_text):
            self.input_box.text = ""
            return

        model = self._selected_model(has_image=bool(self.pending_image))
        if not model:
            self._system_message("No Groq model is available yet. Tap the menu and choose Refresh models.", error=True)
            return

        chat = self.current_chat()
        self.store.add_message(self.current_chat_id, "user", user_text or "Image attached.", image_path=self.pending_image)
        if chat["title"] == "New chat":
            title = (user_text.strip() or "Image chat").splitlines()[0].strip()
            title = title[:30] + ("…" if len(title) > 30 else "")
            self.store.rename_chat(self.current_chat_id, title)

        self.input_box.text = ""
        self.pending_image = None
        self._render_preview()
        self.refresh_everything()

        self.busy = True
        self._add_thinking()
        self.send_btn.disabled = True
        threading.Thread(target=self._call_model_thread, daemon=True).start()

    def _call_model_thread(self):
        chat_id = self.current_chat_id
        messages = self._build_messages()
        model = self._selected_model(has_image=any(m.get("role") == "user" and isinstance(m.get("content"), list) for m in messages)) or self._first_available_model()
        temperature = 0.2 if self.chat_mode == "coding" or self.model_profile == "thinking" else 0.7
        reply = ""
        err = None
        try:
            response = self.client.chat.completions.create(
                model=model,
                messages=messages,
                temperature=temperature,
                max_tokens=2048,
            )
            reply = (response.choices[0].message.content or "").strip()
        except Exception as e:
            err = str(e)
            reply = f"[Error] {err}"

        def finish(_dt):
            self.remove_thinking()
            if err is None:
                self.store.add_message(chat_id, "assistant", reply)
            else:
                self.store.add_message(chat_id, "system", f"[Error] {reply}")
            self.busy = False
            self.send_btn.disabled = False
            self.refresh_everything()
            if err:
                self.sidebar_info.text = f"Error: {err}"
                self.sidebar_info.color = ERROR

        Clock.schedule_once(finish, 0)

    def _handle_local_command(self, text: str) -> bool:
        cleaned = (text or "").strip()
        if not cleaned:
            return False
        lowered = cleaned.lower()
        if lowered.startswith(("open ", "launch ")):
            app_name = cleaned.split(None, 1)[1].strip() if len(cleaned.split(None, 1)) > 1 else ""
            if app_name:
                self.open_application(app_name)
            return True
        return False

    def open_application(self, app_name: str):
        system_os = platform.system()
        app_map = {
            "word": "winword", "microsoft word": "winword",
            "excel": "excel", "microsoft excel": "excel",
            "powerpoint": "powerpnt", "microsoft powerpoint": "powerpnt",
            "chrome": "chrome", "google chrome": "chrome",
            "notepad": "notepad",
            "calculator": "calc",
        }
        executable = app_map.get(app_name.lower().strip(), app_name.strip())
        try:
            if system_os == "Windows":
                subprocess.Popen(f'start "" "{executable}"', shell=True)
                self._system_message(f"Opened {app_name}.")
            elif system_os == "Darwin":
                subprocess.Popen(["open", "-a", app_name])
                self._system_message(f"Opened {app_name}.")
            else:
                subprocess.Popen([executable])
                self._system_message(f"Opened {app_name}.")
        except Exception as e:
            self._system_message(f"Could not open '{app_name}': {e}", error=True)

    def listen_and_send(self):
        if not desktop_supports_voice():
            self._system_message("Voice input is unavailable in this build.", error=True)
            return

        def worker():
            recognizer = sr.Recognizer()
            try:
                with sr.Microphone() as source:
                    recognizer.adjust_for_ambient_noise(source, duration=0.5)
                    audio = recognizer.listen(source, timeout=6, phrase_time_limit=14)
                text = recognizer.recognize_google(audio)
            except Exception as e:
                Clock.schedule_once(lambda _dt: self._system_message(f"Voice input failed: {e}", error=True), 0)
                return

            def finish(_dt):
                self.input_box.text = text
                self.send_message()

            Clock.schedule_once(finish, 0)

        threading.Thread(target=worker, daemon=True).start()

    def speak_last_message(self):
        if not desktop_supports_tts():
            self._system_message("Text-to-speech is unavailable in this build.", error=True)
            return

        last = None
        for msg in reversed(self.store.list_messages(self.current_chat_id)):
            if msg.get("role") == "assistant" and msg.get("content"):
                last = msg.get("content")
                break
        if not last:
            self._system_message("No assistant message to speak yet.", error=True)
            return

        def worker():
            try:
                engine = pyttsx3.init()
                engine.say(last)
                engine.runAndWait()
            except Exception as e:
                Clock.schedule_once(lambda _dt: self._system_message(f"TTS failed: {e}", error=True), 0)

        threading.Thread(target=worker, daemon=True).start()

    def on_pause(self):
        return True


if __name__ == "__main__":
    ChatApp().run()
