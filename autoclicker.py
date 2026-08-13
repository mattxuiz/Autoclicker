"""
Sleek autoclicker: delay, repeat count, hotkey, visible countdown.
Clicks at current mouse position. Python + tkinter + pyautogui + pynput.
"""
import json
import tkinter as tk
from tkinter import font as tkfont
from pathlib import Path
import pyautogui
import threading
import time

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0

try:
    from pynput import keyboard
    HAS_PYNPUT = True
except ImportError:
    HAS_PYNPUT = False

CONFIG_PATH = Path(__file__).resolve().parent / "autoclicker_config.json"

# Shared state
running = False
time_until_next = 0.0
delay_sec = 1.0
repeat_count = 0
repeat_limit = -1
stop_requested = False
global_hotkey_thread = None
global_hotkey_stop = False
_APP = {"app": None}  # for global toggle hotkey thread
capture_listener = None
capture_stop = False
capture_active = False  # ignore global hotkey while recording a new one

# Modifier key sets (canonical Key / KeyCode from pynput)
if HAS_PYNPUT:
    _CTRL = {
        keyboard.Key.ctrl,
        keyboard.Key.ctrl_l,
        keyboard.Key.ctrl_r,
    }
    _ALT = {
        keyboard.Key.alt,
        keyboard.Key.alt_l,
        keyboard.Key.alt_r,
        keyboard.Key.alt_gr,
    }
    _SHIFT = {
        keyboard.Key.shift,
        keyboard.Key.shift_l,
        keyboard.Key.shift_r,
    }
    _CMD = {
        keyboard.Key.cmd,
        keyboard.Key.cmd_l,
        keyboard.Key.cmd_r,
    }
else:
    _CTRL = _ALT = _SHIFT = _CMD = set()


def _is_modifier(k):
    if not HAS_PYNPUT:
        return False
    return k in _CTRL or k in _ALT or k in _SHIFT or k in _CMD


def split_hotkey_parts(s):
    """Split on '+' only outside <...> so keys like '+' can be written as <43> or 'plus'."""
    if not s:
        return []
    s = s.strip()
    parts = []
    cur = []
    depth = 0
    for c in s:
        if c == "<":
            depth += 1
            cur.append(c)
        elif c == ">":
            depth = max(0, depth - 1)
            cur.append(c)
        elif c == "+" and depth == 0:
            part = "".join(cur).strip()
            if part:
                parts.append(part)
            cur = []
        else:
            cur.append(c)
    tail = "".join(cur).strip()
    if tail:
        parts.append(tail)
    return parts


# Friendly names -> pynput Key attribute name (inside <name>)
_KEY_ALIASES = {
    "escape": "esc",
    "esc": "esc",
    "return": "enter",
    "enter": "enter",
    "del": "delete",
    "ins": "insert",
    "pgup": "page_up",
    "pgdn": "page_down",
    "pageup": "page_up",
    "pagedown": "page_down",
    "win": "cmd",
    "windows": "cmd",
    "space": "space",
    "tab": "tab",
    "comma": ",",
    "period": ".",
    "slash": "/",
    "semicolon": ";",
    "quote": "'",
    "backslash": "\\",
    "lbracket": "[",
    "rbracket": "]",
    "minus": "-",
    "equal": "=",
    "grave": "`",
}


def _numpad_alias(part):
    """num0..num9 -> VK 96-105 for HotKey.parse."""
    p = part.strip().lower()
    if len(p) == 4 and p.startswith("num") and p[3].isdigit():
        n = int(p[3])
        if 0 <= n <= 9:
            return f"<{96 + n}>"
    return None


def to_pynput_hotkey(s):
    """Convert typed 'f6', 'ctrl+f6', ',', 'up' to HotKey.parse format."""
    if not s or not str(s).strip():
        return None
    s = str(s).strip()
    # Already looks like full parse string with angle brackets only
    parts = split_hotkey_parts(s)
    if not parts:
        return None
    mods = []
    key = None
    for p in parts:
        pl = p.strip().lower()
        if pl in ("ctrl", "control"):
            mods.append("<ctrl>")
        elif pl == "alt":
            mods.append("<alt>")
        elif pl == "shift":
            mods.append("<shift>")
        elif pl in ("win", "cmd", "windows"):
            mods.append("<cmd>")
        else:
            key = p.strip()
    if not key:
        return None
    kl = key.lower()
    kl = _KEY_ALIASES.get(kl, kl)
    np = _numpad_alias(kl)
    if np:
        key_part = np
    elif len(kl) == 1:
        key_part = kl.lower() if kl.isalpha() else kl
    elif key.startswith("<") and key.endswith(">"):
        key_part = key
    else:
        key_part = f"<{kl}>"
    return "+".join(mods + [key_part]) if mods else key_part


def key_to_parse_fragment(key_obj):
    """Turn a key from the listener into a HotKey.parse fragment."""
    if not HAS_PYNPUT:
        return None
    k = key_obj
    if hasattr(k, "char") and k.char is not None:
        ch = k.char
        if len(ch) == 1:
            return ch.lower() if ch.isalpha() else ch
    if hasattr(k, "vk") and k.vk is not None:
        for name in dir(keyboard.Key):
            if name.startswith("_"):
                continue
            try:
                member = getattr(keyboard.Key, name)
                if hasattr(member, "value") and getattr(member.value, "vk", None) == k.vk:
                    return f"<{name}>"
            except Exception:
                pass
        return f"<{k.vk}>"
    return None


def combo_to_strings(held_set):
    """Build display (ctrl+f6) and parse (<ctrl>+<f6>) from a set of canonical keys."""
    if not HAS_PYNPUT:
        return None, None
    mods_parse = []
    mods_disp = []
    if any(x in held_set for x in _CTRL):
        mods_parse.append("<ctrl>")
        mods_disp.append("ctrl")
    if any(x in held_set for x in _ALT):
        mods_parse.append("<alt>")
        mods_disp.append("alt")
    if any(x in held_set for x in _SHIFT):
        mods_parse.append("<shift>")
        mods_disp.append("shift")
    if any(x in held_set for x in _CMD):
        mods_parse.append("<cmd>")
        mods_disp.append("cmd")
    mains = [x for x in held_set if not _is_modifier(x)]
    if len(mains) != 1:
        return None, None
    m = mains[0]
    pf = key_to_parse_fragment(m)
    if not pf:
        return None, None
    if pf.startswith("<") and pf.endswith(">"):
        inner = pf[1:-1]
        if inner.isdigit():
            vk = int(inner)
            if 96 <= vk <= 105:
                disp = f"num{vk - 96}"
            else:
                disp = inner
        else:
            disp = inner
    else:
        disp = pf
    if disp == " ":
        disp = "space"
    _DISP_FIX = {"space": "space", "tab": "tab"}
    disp = _DISP_FIX.get(disp, disp)
    parse_str = "+".join(mods_parse + [pf])
    display_str = "+".join(mods_disp + [disp]) if mods_disp else disp
    return display_str, parse_str


def stop_global_toggle_hotkey():
    """Stop the background start/stop hotkey listener (e.g. before capture or shutdown)."""
    global global_hotkey_thread, global_hotkey_stop
    global_hotkey_stop = True
    t = global_hotkey_thread
    if t and t.is_alive():
        t.join(timeout=2.5)
    global_hotkey_thread = None


def start_global_toggle_hotkey(app):
    """Run hotkey in background: press = Start if stopped, Stop if running. Restarts when hotkey text changes."""
    global global_hotkey_thread, global_hotkey_stop
    if not HAS_PYNPUT:
        return
    _APP["app"] = app
    stop_global_toggle_hotkey()
    global_hotkey_stop = False
    global_hotkey_thread = threading.Thread(target=run_global_toggle_hotkey_listener, daemon=True)
    global_hotkey_thread.start()


def run_global_toggle_hotkey_listener():
    """Single listener: hotkey toggles clicking on/off (same as Start / Stop buttons)."""
    global global_hotkey_stop
    app = _APP.get("app")
    if not app:
        return
    hotkey_str = to_pynput_hotkey(app.hotkey_entry.get())
    if not hotkey_str:
        return
    try:
        parsed = keyboard.HotKey.parse(hotkey_str)
    except ValueError:
        return

    def on_activate():
        a = _APP.get("app")
        if not a:
            return

        def do_toggle():
            global running, stop_requested, capture_active
            if capture_active:
                return
            if running:
                stop_requested = True
            else:
                a.on_start()

        try:
            a.root.after(0, do_toggle)
        except tk.TclError:
            pass

    hotkey_obj = keyboard.HotKey(parsed, on_activate)
    state = {"listener": None}

    def on_press(key):
        if global_hotkey_stop:
            return False
        try:
            hotkey_obj.press(state["listener"].canonical(key))
        except Exception:
            pass

    def on_release(key):
        if global_hotkey_stop:
            return False
        try:
            hotkey_obj.release(state["listener"].canonical(key))
        except Exception:
            pass

    state["listener"] = keyboard.Listener(on_press=on_press, on_release=on_release)
    state["listener"].start()
    while not global_hotkey_stop:
        time.sleep(0.12)
    try:
        state["listener"].stop()
    except Exception:
        pass


def run_hotkey_capture(root, hotkey_entry, status_var, set_btn_state):
    """Listen for the next key chord; write display text to entry. Runs listener in bg."""
    global capture_listener, capture_stop

    if not HAS_PYNPUT:
        status_var.set("Install pynput for hotkey capture")
        return

    global capture_active
    capture_active = True

    capture_stop = True
    if capture_listener:
        try:
            capture_listener.stop()
        except Exception:
            pass
        capture_stop = False

    held = set()
    state = {"listener": None}
    app = getattr(root, "_app", None)

    def on_press(key):
        global capture_stop
        if capture_stop:
            return False
        try:
            c = state["listener"].canonical(key)
        except Exception:
            c = key
        held.add(c)
        if _is_modifier(c):
            return
        display_str, parse_str = combo_to_strings(held)
        if not parse_str:

            def _clear_capture():
                global capture_active
                capture_active = False

            root.after(0, _clear_capture)
            return
        capture_stop = True
        try:
            state["listener"].stop()
        except Exception:
            pass

        def _apply():
            global capture_active
            try:
                try:
                    keyboard.HotKey.parse(parse_str)
                except ValueError:
                    status_var.set("Could not use that key — try another")
                    set_btn_state(True)
                    return
                hotkey_entry.delete(0, tk.END)
                hotkey_entry.insert(0, display_str)
                if app:
                    try:
                        save_config(
                            delay=float(app.delay_entry.get() or 1.0),
                            repeat=int(app.repeat_entry.get() or -1),
                            hotkey=display_str.strip(),
                        )
                    except Exception:
                        pass
                status_var.set("Hotkey saved — press it to start/stop")
                set_btn_state(True)
                if app:
                    start_global_toggle_hotkey(app)
            finally:
                capture_active = False

        root.after(0, _apply)
        return False

    def on_release(key):
        if capture_stop:
            return False
        try:
            c = state["listener"].canonical(key)
            if c in held:
                held.discard(c)
        except Exception:
            pass

    capture_stop = False
    status_var.set("Press key or combo (e.g. F8, comma, arrows, Ctrl+Shift+E)…")
    set_btn_state(False)
    state["listener"] = keyboard.Listener(on_press=on_press, on_release=on_release)
    state["listener"].start()
    capture_listener = state["listener"]


def load_config():
    if not CONFIG_PATH.is_file():
        return {}
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_config(delay=None, repeat=None, hotkey=None):
    data = load_config()
    if delay is not None:
        data["delay"] = delay
    if repeat is not None:
        data["repeat"] = repeat
    if hotkey is not None:
        data["hotkey"] = hotkey
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception:
        pass


def tick(app):
    global running, time_until_next, delay_sec, repeat_count, repeat_limit, stop_requested

    if stop_requested:
        stop_requested = False
        running = False
        app.set_status("Stopped")
        app.set_countdown("—")
        app.set_running(False)
        return

    if not running:
        return

    time_until_next -= 0.05
    if time_until_next <= 0:
        try:
            pyautogui.click()
        except Exception:
            pass
        time_until_next = delay_sec
        repeat_count += 1
        max_clicks = None if repeat_limit == -1 else (1 if repeat_limit == 0 else repeat_limit)
        if max_clicks is not None and repeat_count >= max_clicks:
            running = False
            app.set_status("Finished")
            app.set_countdown("—")
            app.set_running(False)
            return

    app.set_countdown(f"{max(0, time_until_next):.2f}s")
    app.root.after(50, lambda: tick(app))


class AutoclickerApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("Autoclicker")
        self.root.resizable(False, False)
        self.root.configure(bg="#1a1a1a")
        self.root._app = self

        self.countdown_var = tk.StringVar(value="—")
        self.status_var = tk.StringVar(value="Stopped")

        self._build_ui()
        self._apply_config()
        self._center_window()
        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        # Hotkey works anytime: press = Start (if idle) or Stop (if running) — no need to click Start first
        self.root.after(150, lambda: start_global_toggle_hotkey(self))

    def _apply_config(self):
        cfg = load_config()
        if "delay" in cfg:
            self.delay_entry.delete(0, tk.END)
            self.delay_entry.insert(0, str(cfg["delay"]))
        if "repeat" in cfg:
            self.repeat_entry.delete(0, tk.END)
            self.repeat_entry.insert(0, str(cfg["repeat"]))
        if "hotkey" in cfg and cfg["hotkey"]:
            self.hotkey_entry.delete(0, tk.END)
            self.hotkey_entry.insert(0, str(cfg["hotkey"]))

    def _on_close(self):
        try:
            save_config(
                delay=float(self.delay_entry.get() or 1.0),
                repeat=int(self.repeat_entry.get() or -1),
                hotkey=self.hotkey_entry.get().strip(),
            )
        except Exception:
            pass
        stop_global_toggle_hotkey()
        self.root.destroy()

    def _build_ui(self):
        pad = 20
        font_lbl = tkfont.Font(family="Segoe UI", size=10)
        font_ent = tkfont.Font(family="Consolas", size=11)
        font_big = tkfont.Font(family="Segoe UI", size=28, weight="bold")
        font_small = tkfont.Font(family="Segoe UI", size=8)

        f = tk.Frame(self.root, bg="#1a1a1a", padx=pad, pady=pad)
        f.pack(fill=tk.BOTH, expand=True)

        # Delay
        tk.Label(f, text="Delay (seconds)", font=font_lbl, fg="#94a3b8", bg="#1a1a1a").grid(row=0, column=0, sticky=tk.W, pady=(0, 4))
        self.delay_entry = tk.Entry(f, font=font_ent, width=14, bg="#2d2d2d", fg="#f1f5f9", insertbackground="#f1f5f9", relief=tk.FLAT, bd=6)
        self.delay_entry.insert(0, "1.0")
        self.delay_entry.grid(row=1, column=0, sticky=tk.W, pady=(0, 14))

        # Repeats
        repeat_help = "Repeats (-1 = infinite, 0 = once, 1+ = that many)"
        self.repeat_label = tk.Label(
            f,
            text=repeat_help,
            font=font_lbl,
            fg="#94a3b8",
            bg="#1a1a1a",
            justify=tk.LEFT,
            anchor=tk.W,
        )
        self.repeat_label.grid(row=2, column=0, sticky=tk.W, pady=(0, 4))
        self.repeat_entry = tk.Entry(f, font=font_ent, width=14, bg="#2d2d2d", fg="#f1f5f9", insertbackground="#f1f5f9", relief=tk.FLAT, bd=6)
        self.repeat_entry.insert(0, "-1")
        self.repeat_entry.grid(row=3, column=0, sticky=tk.W, pady=(0, 14))
        f.update_idletasks()
        entry_w = self.repeat_entry.winfo_reqwidth()
        self.repeat_label.configure(wraplength=max(40, entry_w - 3))

        # Hotkey row: entry + buttons
        tk.Label(f, text="Hotkey — press anytime to Start or Stop", font=font_lbl, fg="#94a3b8", bg="#1a1a1a").grid(row=4, column=0, sticky=tk.W, pady=(0, 4))
        hk_row = tk.Frame(f, bg="#1a1a1a")
        hk_row.grid(row=5, column=0, sticky=tk.W, pady=(0, 6))
        self.hotkey_entry = tk.Entry(hk_row, font=font_ent, width=14, bg="#2d2d2d", fg="#f1f5f9", insertbackground="#f1f5f9", relief=tk.FLAT, bd=6)
        self.hotkey_entry.insert(0, "f6")
        self.hotkey_entry.pack(side=tk.LEFT)
        self._capture_btn_state = True

        def set_cap_btn(ok):
            self._capture_btn_state = ok
            self.capture_btn.config(state=tk.NORMAL if ok else tk.DISABLED)

        self.capture_btn = tk.Button(
            hk_row,
            text="Set hotkey",
            font=font_lbl,
            bg="#3b82f6",
            fg="white",
            activebackground="#2563eb",
            activeforeground="white",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            command=lambda: run_hotkey_capture(self.root, self.hotkey_entry, self.status_var, set_cap_btn),
        )
        self.capture_btn.pack(side=tk.LEFT, padx=(8, 0))

        self.save_btn = tk.Button(
            hk_row,
            text="Save",
            font=font_lbl,
            bg="#475569",
            fg="white",
            activebackground="#334155",
            activeforeground="white",
            relief=tk.FLAT,
            padx=10,
            pady=4,
            cursor="hand2",
            command=self._save_clicked,
        )
        self.save_btn.pack(side=tk.LEFT, padx=(6, 0))

        tk.Label(
            f,
            text="No need to click Start — your hotkey starts & stops clicking. Set hotkey or Save reloads it.",
            font=font_small,
            fg="#64748b",
            bg="#1a1a1a",
            wraplength=max(40, entry_w - 3),
            justify=tk.LEFT,
        ).grid(row=6, column=0, sticky=tk.W, pady=(0, 16))

        # Countdown
        countdown_frame = tk.Frame(f, bg="#1a1a1a")
        countdown_frame.grid(row=7, column=0, pady=(0, 4))
        tk.Label(countdown_frame, textvariable=self.countdown_var, font=font_big, fg="#34d399", bg="#1a1a1a").pack()
        tk.Label(countdown_frame, text="next click in", font=font_lbl, fg="#64748b", bg="#1a1a1a").pack()

        # Status
        tk.Label(f, textvariable=self.status_var, font=font_lbl, fg="#64748b", bg="#1a1a1a").grid(row=8, column=0, pady=(0, 16))

        # Buttons
        btn_f = tk.Frame(f, bg="#1a1a1a")
        btn_f.grid(row=9, column=0)
        self.start_btn = tk.Button(btn_f, text="Start", font=font_lbl, bg="#10b981", fg="white", activebackground="#059669", activeforeground="white",
                                  relief=tk.FLAT, padx=24, pady=10, cursor="hand2", command=self.on_start)
        self.start_btn.pack(side=tk.LEFT, padx=5)
        self.stop_btn = tk.Button(btn_f, text="Stop", font=font_lbl, bg="#f43f5e", fg="white", activebackground="#e11d48", activeforeground="white",
                                  relief=tk.FLAT, padx=24, pady=10, cursor="hand2", state=tk.DISABLED, command=self.on_stop)
        self.stop_btn.pack(side=tk.LEFT, padx=5)

        if not HAS_PYNPUT:
            self.status_var.set("Install pynput for hotkey support")

    def _save_clicked(self):
        try:
            d = float(self.delay_entry.get() or 1.0)
            r = int(self.repeat_entry.get() or -1)
            h = self.hotkey_entry.get().strip()
            save_config(delay=d, repeat=r, hotkey=h)
            self.status_var.set("Settings saved — hotkey active")
            start_global_toggle_hotkey(self)
        except Exception:
            self.status_var.set("Save failed")

    def _center_window(self):
        self.root.update_idletasks()
        w, h = self.root.winfo_width(), self.root.winfo_height()
        x = (self.root.winfo_screenwidth() // 2) - (w // 2)
        y = (self.root.winfo_screenheight() // 2) - (h // 2)
        self.root.geometry(f"+{x}+{y}")

    def set_countdown(self, text):
        self.countdown_var.set(text)

    def set_status(self, text):
        self.status_var.set(text)

    def set_running(self, is_running):
        self.start_btn.config(state=tk.NORMAL if not is_running else tk.DISABLED)
        self.stop_btn.config(state=tk.DISABLED if not is_running else tk.NORMAL)

    def on_start(self):
        global running, time_until_next, delay_sec, repeat_count, repeat_limit

        if running:
            return

        try:
            delay_sec = float(self.delay_entry.get().strip())
            if delay_sec <= 0:
                delay_sec = 0.1
        except Exception:
            delay_sec = 1.0
        self.delay_entry.delete(0, tk.END)
        self.delay_entry.insert(0, str(delay_sec))

        try:
            repeat_limit = int(self.repeat_entry.get().strip())
            if repeat_limit < -1:
                repeat_limit = -1
        except Exception:
            repeat_limit = -1
        self.repeat_entry.delete(0, tk.END)
        self.repeat_entry.insert(0, str(repeat_limit))

        hotkey_str = to_pynput_hotkey(self.hotkey_entry.get())
        if HAS_PYNPUT:
            if not hotkey_str:
                self.set_status("Enter a hotkey or use Set hotkey")
                return
            try:
                keyboard.HotKey.parse(hotkey_str)
            except ValueError:
                self.set_status("Invalid hotkey — use Set hotkey or e.g. f8, ctrl+alt+up")
                return

        repeat_count = 0
        time_until_next = delay_sec
        running = True

        self.set_status("Running — move mouse where to click")
        self.set_countdown(f"{time_until_next:.2f}s")
        self.set_running(True)
        self.root.after(50, lambda: tick(self))

    def on_stop(self):
        global stop_requested
        stop_requested = True

    def run(self):
        self.root.mainloop()


if __name__ == "__main__":
    AutoclickerApp().run()
