"""Full-screen kiosk (FEAT-004, FEAT-008).

Runs in the user's desktop session (started by the service, see service.py).
Shows the exercise screen while locked, a small countdown while allowed, and a
"time is up" screen when the daily quota is used. Parent and child may share
the account: the parent enters the password on the lock screen to add time or
to switch to parent mode (free use for a while, nothing counted).
"""
from __future__ import annotations

import sys
from pathlib import Path

from .app_blocking import DENIED, SAVED, request_app_blocking
from .config import ConfigCorrupt, ConfigError, app_blocking_enabled, load_config
from .controller import (
    DEFAULT_PARENT_MINUTES, MAX_PARENT_MINUTES, KioskController, View, parse_minutes,
)
from .timer import AccessState, UsageTracker

CONFIG_RELOAD_EVERY = 10   # ticks (seconds)
BG = "#1e2a3a"
FG = "#ffffff"


SUBJECT_NAMES = {"math": "Toán", "english": "Tiếng Anh"}


def progress_text(view: View) -> str:
    """e.g. 'Toán 1/3  ·  Tiếng Anh 0/2' (subjects with no questions are hidden)."""
    parts = [f"{SUBJECT_NAMES[s]} {done}/{total}"
             for s, (done, total) in view.progress.items() if total > 0]
    return "  ·  ".join(parts) or f"Đã đúng {view.correct}/{view.required}"


def format_mmss(seconds: float) -> str:
    seconds = max(0, int(seconds))
    return f"{seconds // 60:02d}:{seconds % 60:02d}"


class KioskApp:
    def __init__(self, base: Path | None = None) -> None:
        import tkinter as tk
        self.tk = tk
        self.base = base
        try:
            config = load_config(base)
        except ConfigCorrupt:
            config = None   # fail closed: stay locked until the config is fixed
        self.controller = KioskController(config, UsageTracker(base))
        self._ticks = 0
        self._shown_question = None
        self._feedback = ""
        self._overlay_visible = False
        self._hud_visible = False
        self._hud_state = None
        self.answer_entry = None
        self.apps_enabled = True

        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = self._build_overlay()
        self._refresh_app_blocking()
        self.hud = self._build_hud()

    # --- construction ---------------------------------------------------
    def _build_overlay(self):
        tk = self.tk
        win = tk.Toplevel(self.root, bg=BG)
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.protocol("WM_DELETE_WINDOW", lambda: None)
        win.bind("<Alt-F4>", lambda e: "break")
        win.withdraw()
        self.body = tk.Frame(win, bg=BG)
        self.body.place(relx=0.5, rely=0.45, anchor="center")
        self.footer = tk.Frame(win, bg=BG)
        self.footer.place(relx=0.5, rely=0.95, anchor="s")
        tk.Label(self.footer, text="Phụ huynh:", bg=BG, fg="#9fb3c8").pack(side="left")
        self.pw_entry = tk.Entry(self.footer, show="*", width=14)
        self.pw_entry.pack(side="left", padx=6)
        tk.Label(self.footer, text="Số phút:", bg=BG, fg="#9fb3c8").pack(side="left", padx=(8, 0))
        self.minutes_var = tk.StringVar(value=str(DEFAULT_PARENT_MINUTES))
        tk.Spinbox(self.footer, from_=1, to=MAX_PARENT_MINUTES, increment=5, width=5,
                   textvariable=self.minutes_var).pack(side="left", padx=6)
        tk.Button(self.footer, text="Thêm giờ cho con",
                  command=self._on_override).pack(side="left")
        tk.Button(self.footer, text="Bố mẹ dùng máy",
                  command=self._on_parent_mode).pack(side="left", padx=6)
        self.app_block_button = tk.Button(self.footer, command=self._on_app_blocking)
        self.app_block_button.pack(side="left")
        self.override_msg = tk.Label(win, text="", bg=BG, fg="#ffcf80")
        self.override_msg.place(relx=0.5, rely=0.99, anchor="s")
        return win

    def _build_hud(self):
        tk = self.tk
        win = tk.Toplevel(self.root, bg="#000000")
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        win.withdraw()
        self.hud_label = tk.Label(win, text="", bg="#000000", fg="#7CFC00",
                                  font=("Segoe UI", 14, "bold"), padx=10, pady=4)
        self.hud_label.pack(side="left")
        self.hud_button = tk.Button(win, text="Kết thúc", command=self._on_end_parent)
        return win

    # --- rendering ------------------------------------------------------
    def _clear_body(self) -> None:
        self.answer_entry = None
        for child in self.body.winfo_children():
            child.destroy()

    def _label(self, text, size=20, color=FG, **kw):
        lbl = self.tk.Label(self.body, text=text, bg=BG, fg=color,
                            font=("Segoe UI", size), wraplength=900, **kw)
        lbl.pack(pady=8)
        return lbl

    def _render_exercise(self, view: View) -> None:
        question = view.question
        if question is self._shown_question:
            return
        self._shown_question = question
        self._clear_body()
        tk = self.tk
        self._label("Làm bài để mở máy", 32, "#ffd54f")
        self._label(progress_text(view), 16, "#9fb3c8")
        self._label(question.prompt, 28)
        if question.choices:
            for choice in question.choices:
                tk.Button(self.body, text=choice, font=("Segoe UI", 18), width=28,
                          command=lambda c=choice: self._on_answer(c)).pack(pady=4)
        else:
            self.answer_entry = tk.Entry(self.body, font=("Segoe UI", 24), width=12,
                                         justify="center")
            self.answer_entry.pack(pady=8)
            self.answer_entry.bind(
                "<Return>", lambda e: self._on_answer(self.answer_entry.get()))
            tk.Button(self.body, text="Trả lời", font=("Segoe UI", 18),
                      command=lambda: self._on_answer(self.answer_entry.get())).pack()
            self.answer_entry.focus_set()
        self._label(self._feedback, 16, "#ff8a80")

    def _render_time_up(self) -> None:
        if self._shown_question == "time_up":   # already drawn: don't rebuild
            return
        self._shown_question = "time_up"
        self._clear_body()
        self._label("Hết giờ dùng máy hôm nay", 36, "#ffd54f")
        self._label("Hẹn con ngày mai nhé!", 22)

    def _render_config_error(self) -> None:
        if self._shown_question == "config_error":
            return
        self._shown_question = "config_error"
        self._clear_body()
        self._label("Máy đang bị khoá", 36, "#ff8a80")
        self._label("Không đọc được cài đặt. Nhờ bố mẹ kiểm tra giúp con nhé.", 22)

    def _show_overlay(self) -> None:
        """Show the lock screen. This runs every second, so it must not grab
        focus or move anything after the first time: that used to pull the text
        cursor out of the answer box while the child was typing."""
        win = self.overlay
        if not self._overlay_visible:
            self._overlay_visible = True
            win.geometry(f"{win.winfo_screenwidth()}x{win.winfo_screenheight()}+0+0")
            win.deiconify()
            win.lift()
            win.focus_force()
            return
        win.lift()                      # stay on top, but leave focus alone
        if win.focus_displayof() is None:   # lost focus to another window
            win.focus_force()
            self._focus_answer()

    def _hide_overlay(self) -> None:
        if self._overlay_visible:
            self._overlay_visible = False
            self.overlay.withdraw()
        self._shown_question = None
        self._feedback = ""

    def _hide_hud(self) -> None:
        if self._hud_visible:
            self._hud_visible = False
            self.hud.withdraw()

    def _focus_answer(self) -> None:
        if self.answer_entry is not None:
            try:
                self.answer_entry.focus_set()
            except self.tk.TclError:
                pass

    def _render(self, view: View) -> None:
        if view.state is AccessState.NEED_EXERCISE and view.question is not None:
            self._show_overlay()
            self._render_exercise(view)
            self._hide_hud()
        elif view.state is AccessState.NO_QUOTA:
            self._show_overlay()
            self._render_time_up()
            self._hide_hud()
        elif view.state is AccessState.CONFIG_ERROR:
            self._show_overlay()
            self._render_config_error()
            self._hide_hud()
        else:
            self._hide_overlay()
            self._show_hud(view)

    def _show_hud(self, view: View) -> None:
        if view.state is AccessState.STUDY_OPEN:
            self._hide_hud()
            return
        color = {"5min": "#ffd54f", "1min": "#ff5252"}.get(view.warning, "#7CFC00")
        if view.state is AccessState.NOT_SET_UP:
            text = "BabyControl chưa thiết lập: mở 'BabyControl - Phu huynh'"
            color = "#ffd54f"
            self.hud_button.pack_forget()
        elif view.state is AccessState.PARENT_MODE:
            text = f"Chế độ bố mẹ: còn {format_mmss(view.remaining_seconds)}"
            self.hud_button.pack(side="left", padx=4)
        else:
            text = f"Còn {format_mmss(view.remaining_seconds)}"
            self.hud_button.pack_forget()
        if (text, color) != self._hud_state:   # only touch the window on change
            self._hud_state = (text, color)
            self.hud_label.config(text=text, fg=color)
            self.hud.update_idletasks()
            width = self.hud.winfo_reqwidth()
            self.hud.geometry(f"+{self.hud.winfo_screenwidth() - width - 12}+8")
        if not self._hud_visible:
            self._hud_visible = True
            self.hud.deiconify()
        self.hud.lift()

    # --- events ---------------------------------------------------------
    def _on_answer(self, response: str) -> None:
        ok = self.controller.submit(response)
        self._feedback = "" if ok or ok is None else "Chưa đúng, thử câu khác nhé!"
        self._shown_question = None   # force redraw (new question or unlocked)
        self._tick(reschedule=False)

    def _on_override(self) -> None:
        self._parent_action(self.controller.parent_override)

    def _on_parent_mode(self) -> None:
        self._parent_action(self.controller.parent_pause)

    def _refresh_app_blocking(self) -> None:
        try:
            self.apps_enabled = app_blocking_enabled(self.base)
            config = self.controller.config
            available = config is not None and bool(config.password_hash)
        except OSError:
            available = False
        self.app_block_button.config(
            text="Tắt chặn game / ứng dụng" if self.apps_enabled else "Bật chặn game / ứng dụng",
            state="normal" if available and sys.platform == "win32" else "disabled",
        )

    def _on_app_blocking(self) -> None:
        enabled = not self.apps_enabled
        password = self.pw_entry.get()
        self.pw_entry.delete(0, "end")
        result = request_app_blocking(enabled, password)
        self._refresh_app_blocking()
        if result == SAVED:
            message = "Đã bật chặn game / ứng dụng" if enabled else "Đã tắt chặn game / ứng dụng"
        elif result == DENIED:
            message = "Sai mật khẩu"
        else:
            message = "Không cập nhật được chế độ chặn"
        self.override_msg.config(text=message)

    def _on_end_parent(self) -> None:
        self.controller.end_parent_mode()
        self._tick(reschedule=False)

    def _parent_action(self, action) -> None:
        minutes = parse_minutes(self.minutes_var.get())
        if minutes is None:
            self.override_msg.config(text=f"Số phút phải từ 1 đến {MAX_PARENT_MINUTES}")
            return
        if action(self.pw_entry.get(), minutes):
            self.override_msg.config(text="")
        else:
            self.override_msg.config(text="Sai mật khẩu")
        self.pw_entry.delete(0, "end")
        self._tick(reschedule=False)

    def _tick(self, reschedule: bool = True) -> None:
        self._ticks += 1
        if self._ticks % CONFIG_RELOAD_EVERY == 0:
            try:
                self.controller.set_config(load_config(self.base))
            except ConfigCorrupt:
                self.controller.set_config(None)   # tampered/deleted: lock
            except (ConfigError, OSError, ValueError):
                pass   # transient read problem: keep the last good config
            self._refresh_app_blocking()
        self._render(self.controller.update())
        if reschedule:
            self.root.after(1000, self._tick)

    def run(self) -> None:
        self._tick()
        self.root.mainloop()


def main() -> int:
    KioskApp().run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
