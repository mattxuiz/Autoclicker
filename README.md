# Autoclicker

Minimal GUI autoclicker: set delay, repeat count, and a start/stop hotkey. Shows a live countdown to the next click and clicks wherever your cursor is.

## Requirements

- Python 3.7+
- Windows (tested); may work on macOS/Linux with minor tweaks

## Setup

```bash
pip install -r requirements.txt
```

## Run

```bash
python autoclicker.py
```

## Usage

- **Delay (seconds)** — Time between each click (e.g. `1.0`, `0.5`).
- **Repeats** — `-1` = infinite, `0` = once, `1+` = that many clicks.
- **Hotkey** — Press **anytime** (even right after Save) to **Start** clicking if idle, or **Stop** if running — same as the green/red buttons. You don’t have to click Start first.  
  - **Set hotkey** — Press the real key or combo (F-keys, arrows, punctuation, numpad, etc.); it’s saved to the field and to `autoclicker_config.json`.  
  - Or type a shortcut (e.g. `f8`, `ctrl+alt+up`, `,`). Use `+` only between parts; inside `<…>` it’s not split (e.g. `<96>` for numpad 0).
- **Save** — Writes delay, repeats, and hotkey text to `autoclicker_config.json` and **reloads** the global hotkey (also saved on exit and after **Set hotkey**).
- The green **countdown** shows seconds until the next click.
- The mouse clicks at its **current position** each time — move the cursor where you want to click.

## Notes

- Run as administrator if the hotkey or clicks don’t work in some apps.
- PyAutoGUI’s fail-safe is disabled so moving the mouse doesn’t stop the clicker; use the hotkey or **Stop** to end.
