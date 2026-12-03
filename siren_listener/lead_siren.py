"""
Bark Leads Team Siren Listener (Windows)

Runs silently in the Windows background / system tray, listens to the team's
ntfy broadcast stream, and triggers a loud siren + popup whenever a verified
lead is added to the shared Google Sheet.
"""

import argparse
from collections import deque
import ctypes
from datetime import datetime
import json
from pathlib import Path
import queue
import sys
import threading
import time
import tkinter as tk
import urllib.error
import urllib.request
import webbrowser
import winreg
import winsound

try:
    from PIL import Image, ImageDraw
    import pystray

    HAS_TRAY = True
except ImportError:
    HAS_TRAY = False


APP_NAME = "BarkLeadSiren"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
MUTEX_NAME = "Local\\BarkLeadSirenSingleInstanceMutex"

DEFAULT_CONFIG = {
    "ntfy_topic": "bark-leads-siren-9d4e2a7f1c8b3065",
    "sheet_url": "",
    "max_siren_seconds": 25,
    "auto_startup": True,
}


def get_app_dir() -> Path:
    """Return directory containing the running .exe or script."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def get_resource_path(filename: str) -> Path:
    """Resolve an asset path: prefer file next to .exe/script, fallback to PyInstaller bundle."""
    external = get_app_dir() / filename
    if external.exists():
        return external
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        bundled = Path(meipass) / filename
        if bundled.exists():
            return bundled
    return Path(__file__).resolve().parent / filename


def load_config() -> dict:
    """Load config from siren_config.json (external or bundled), merged with defaults."""
    cfg = dict(DEFAULT_CONFIG)
    cfg_path = get_resource_path("siren_config.json")
    if cfg_path.exists():
        try:
            loaded = json.loads(cfg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                cfg.update(loaded)
        except Exception:
            pass
    return cfg


def get_startup_command() -> str:
    """Return the Windows Run registry command string for this listener."""
    if getattr(sys, "frozen", False):
        return f'"{Path(sys.executable).resolve()}"'
    pythonw = Path(sys.executable).resolve().parent / "pythonw.exe"
    exe = pythonw if pythonw.exists() else Path(sys.executable).resolve()
    script = Path(__file__).resolve()
    return f'"{exe}" "{script}"'


def is_startup_enabled() -> bool:
    """Check whether auto-startup is registered in HKCU Run."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            winreg.QueryValueEx(key, APP_NAME)
            return True
    except OSError:
        return False


def set_startup_enabled(enabled: bool) -> bool:
    """Register or remove auto-startup in HKCU Run (no admin required)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


def acquire_single_instance_mutex():
    """Prevent duplicate background listeners using a Windows named mutex."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    last_error = kernel32.GetLastError()
    # ERROR_ALREADY_EXISTS = 183
    if last_error == 183:
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle


def create_tray_icon_image(muted: bool = False):
    """Draw a crisp 64x64 beacon/siren icon in memory for the Windows system tray."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    bg_color = (120, 120, 130, 255) if muted else (220, 38, 38, 255)
    draw.ellipse((4, 4, 60, 60), fill=bg_color, outline=(255, 255, 255, 255), width=3)
    # Siren dome
    draw.pieslice((16, 14, 48, 46), start=180, end=360, fill=(255, 255, 255, 255))
    draw.rectangle((14, 30, 50, 46), fill=(255, 255, 255, 255))
    draw.rectangle((10, 44, 54, 51), fill=(254, 202, 202, 255) if not muted else (200, 200, 205, 255))
    if muted:
        draw.line((12, 12, 52, 52), fill=(239, 68, 68, 255), width=6)
    return img


class SirenApp:
    """Manages audio playback, alert popups, system tray controls, and ntfy stream."""

    def __init__(self, config: dict, test_mode: bool = False):
        self.config = config
        self.test_mode = test_mode
        self.topic = str(config.get("ntfy_topic", "")).strip()
        self.sheet_url = str(config.get("sheet_url", "")).strip()
        self.max_siren_seconds = max(5, int(config.get("max_siren_seconds", 25)))
        self.wav_path = get_resource_path("siren.wav")

        self.alert_queue: queue.Queue = queue.Queue()
        self.stop_event = threading.Event()
        self.muted = False
        self.siren_active = False
        self.siren_timer_id = None
        self.active_popup = None
        self.tray_icon = None

        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("Bark Lead Siren")

    def start_siren_sound(self):
        """Begin looping siren.wav asynchronously."""
        if self.muted:
            return
        self.stop_siren_sound()
        if self.wav_path.exists():
            try:
                winsound.PlaySound(
                    str(self.wav_path),
                    winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_LOOP,
                )
                self.siren_active = True
            except Exception:
                self._fallback_beep()
        else:
            self._fallback_beep()

        if self.siren_timer_id is not None:
            try:
                self.root.after_cancel(self.siren_timer_id)
            except Exception:
                pass
        self.siren_timer_id = self.root.after(
            self.max_siren_seconds * 1000, self.stop_siren_sound
        )

    def _fallback_beep(self):
        """Play an urgent fallback beep if siren.wav is missing."""
        def _beep_seq():
            for _ in range(4):
                if not self.siren_active:
                    break
                try:
                    winsound.Beep(1200, 250)
                    winsound.Beep(800, 250)
                except Exception:
                    break

        self.siren_active = True
        threading.Thread(target=_beep_seq, daemon=True).start()

    def stop_siren_sound(self):
        """Immediately silence any active siren playback."""
        self.siren_active = False
        if self.siren_timer_id is not None:
            try:
                self.root.after_cancel(self.siren_timer_id)
            except Exception:
                pass
            self.siren_timer_id = None
        try:
            winsound.PlaySound(None, winsound.SND_PURGE)
        except Exception:
            pass

    def show_lead_popup(self, title: str, message: str):
        """Display a topmost Windows alert dialog with a Stop Siren button."""
        self.start_siren_sound()

        if self.active_popup is not None:
            try:
                self.active_popup.destroy()
            except Exception:
                pass

        popup = tk.Toplevel(self.root)
        self.active_popup = popup
        popup.title("NEW BARK LEAD")
        popup.attributes("-topmost", True)
        popup.configure(bg="#18181b")
        popup.resizable(False, False)

        width, height = 460, 250
        screen_w = popup.winfo_screenwidth()
        screen_h = popup.winfo_screenheight()
        pos_x = max(20, screen_w - width - 30)
        pos_y = max(20, screen_h - height - 70)
        popup.geometry(f"{width}x{height}+{pos_x}+{pos_y}")

        banner = tk.Frame(popup, bg="#dc2626", height=48)
        banner.pack(fill="x")
        banner.pack_propagate(False)
        tk.Label(
            banner,
            text=f"  {title}",
            bg="#dc2626",
            fg="#ffffff",
            font=("Segoe UI", 13, "bold"),
            anchor="w",
        ).pack(fill="both", expand=True, padx=10)

        body = tk.Frame(popup, bg="#18181b", padx=18, pady=14)
        body.pack(fill="both", expand=True)

        now_str = datetime.now().strftime("%I:%M:%S %p")
        tk.Label(
            body,
            text=f"Received at {now_str}",
            bg="#18181b",
            fg="#a1a1aa",
            font=("Segoe UI", 9),
            anchor="w",
        ).pack(fill="x")

        tk.Label(
            body,
            text=message,
            bg="#18181b",
            fg="#f4f4f5",
            font=("Segoe UI", 11, "bold"),
            wraplength=420,
            justify="left",
            anchor="w",
        ).pack(fill="x", pady=(8, 16))

        btn_row = tk.Frame(body, bg="#18181b")
        btn_row.pack(fill="x", side="bottom")

        def dismiss():
            self.stop_siren_sound()
            if self.active_popup is popup:
                self.active_popup = None
            popup.destroy()
            if self.test_mode:
                self.quit_app()

        stop_btn = tk.Button(
            btn_row,
            text="STOP SIREN",
            command=dismiss,
            bg="#ef4444",
            fg="#ffffff",
            activebackground="#b91c1c",
            activeforeground="#ffffff",
            font=("Segoe UI", 11, "bold"),
            relief="flat",
            padx=18,
            pady=8,
            cursor="hand2",
        )
        stop_btn.pack(side="left")

        if self.sheet_url:
            def open_sheet():
                dismiss()
                webbrowser.open(self.sheet_url)

            sheet_btn = tk.Button(
                btn_row,
                text="Open Google Sheet",
                command=open_sheet,
                bg="#2563eb",
                fg="#ffffff",
                activebackground="#1d4ed8",
                activeforeground="#ffffff",
                font=("Segoe UI", 10, "bold"),
                relief="flat",
                padx=14,
                pady=8,
                cursor="hand2",
            )
            sheet_btn.pack(side="right")

        popup.protocol("WM_DELETE_WINDOW", dismiss)
        popup.lift()
        popup.focus_force()

    def _poll_alert_queue(self):
        """Process incoming alerts on the tkinter UI thread."""
        try:
            while True:
                title, msg = self.alert_queue.get_nowait()
                self.show_lead_popup(title, msg)
        except queue.Empty:
            pass
        if not self.stop_event.is_set():
            self.root.after(200, self._poll_alert_queue)

    def _ntfy_stream_worker(self):
        """Maintain a persistent SSE connection to ntfy.sh with auto-reconnect."""
        if not self.topic:
            return

        startup_epoch = int(time.time())
        seen_ids: deque = deque(maxlen=200)
        last_seen_id = None
        backoff = 3

        while not self.stop_event.is_set():
            url = f"https://ntfy.sh/{self.topic}/sse"
            if last_seen_id:
                url += f"?since={last_seen_id}"

            req = urllib.request.Request(
                url,
                headers={"User-Agent": f"{APP_NAME}/1.0"},
            )
            try:
                with urllib.request.urlopen(req, timeout=90) as resp:
                    backoff = 3
                    for raw_line in resp:
                        if self.stop_event.is_set():
                            break
                        line = raw_line.decode("utf-8", errors="ignore").strip()
                        if not line.startswith("data:"):
                            continue
                        payload_str = line[5:].strip()
                        if not payload_str:
                            continue
                        try:
                            event_data = json.loads(payload_str)
                        except json.JSONDecodeError:
                            continue

                        if event_data.get("event") != "message":
                            continue

                        msg_id = event_data.get("id")
                        msg_time = int(event_data.get("time", 0) or 0)
                        if msg_id:
                            if msg_id in seen_ids:
                                continue
                            seen_ids.append(msg_id)
                            last_seen_id = msg_id

                        # Ignore stale history from before listener launched
                        if msg_time and msg_time < startup_epoch - 5:
                            continue

                        title = event_data.get("title") or "NEW BARK LEAD!"
                        message = event_data.get("message") or "A new lead has been added to Google Sheets."
                        self.alert_queue.put((title, message))
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                pass

            if not self.stop_event.is_set():
                time.sleep(backoff)
                backoff = min(30, backoff * 2)

    def _setup_tray(self):
        """Attach a Windows system tray icon for mute, test, startup toggle, and quit."""
        if not HAS_TRAY:
            return

        def on_test(icon, item):
            self.alert_queue.put(("TEST SIREN", "Siren test triggered from system tray."))

        def on_toggle_mute(icon, item):
            self.muted = not self.muted
            if self.muted:
                self.root.after(0, self.stop_siren_sound)
            icon.icon = create_tray_icon_image(self.muted)
            icon.title = f"Bark Lead Siren ({'Muted' if self.muted else 'Armed'})"

        def on_toggle_startup(icon, item):
            set_startup_enabled(not is_startup_enabled())

        def on_open_sheet(icon, item):
            if self.sheet_url:
                webbrowser.open(self.sheet_url)

        def on_quit(icon, item):
            self.root.after(0, self.quit_app)

        menu_items = [
            pystray.MenuItem("Test Siren", on_test),
            pystray.MenuItem(
                "Mute Siren",
                on_toggle_mute,
                checked=lambda item: self.muted,
            ),
            pystray.MenuItem(
                "Start with Windows",
                on_toggle_startup,
                checked=lambda item: is_startup_enabled(),
            ),
        ]
        if self.sheet_url:
            menu_items.append(pystray.MenuItem("Open Google Sheet", on_open_sheet))
        menu_items.append(pystray.MenuItem("Quit", on_quit))

        self.tray_icon = pystray.Icon(
            APP_NAME,
            create_tray_icon_image(False),
            "Bark Lead Siren (Armed)",
            pystray.Menu(*menu_items),
        )
        self.tray_icon.run_detached()

    def quit_app(self):
        """Cleanly shut down audio, tray icon, stream thread, and UI."""
        self.stop_event.set()
        self.stop_siren_sound()
        if self.tray_icon is not None:
            try:
                self.tray_icon.stop()
            except Exception:
                pass
        try:
            self.root.quit()
            self.root.destroy()
        except Exception:
            pass

    def run(self):
        if self.test_mode:
            self.alert_queue.put(("TEST SIREN", "Sample Lead: Acme Plumbing Ltd - London (Web Design)"))
        else:
            if self.config.get("auto_startup", True) and getattr(sys, "frozen", False):
                if not is_startup_enabled():
                    set_startup_enabled(True)
            self._setup_tray()
            threading.Thread(target=self._ntfy_stream_worker, daemon=True).start()

        self.root.after(200, self._poll_alert_queue)
        self.root.mainloop()


def parse_args():
    parser = argparse.ArgumentParser(description="Bark Leads Windows Siren Listener")
    parser.add_argument("--test", action="store_true", help="Play the siren and show a test alert popup immediately")
    parser.add_argument("--install-startup", action="store_true", help="Add listener to Windows Startup and exit")
    parser.add_argument("--remove-startup", action="store_true", help="Remove listener from Windows Startup and exit")
    return parser.parse_args()


def main():
    args = parse_args()

    if args.install_startup:
        ok = set_startup_enabled(True)
        print("Added to Windows Startup." if ok else "Failed to register startup entry.")
        return
    if args.remove_startup:
        ok = set_startup_enabled(False)
        print("Removed from Windows Startup." if ok else "Failed to remove startup entry.")
        return

    config = load_config()
    if not args.test:
        mutex_handle = acquire_single_instance_mutex()
        if mutex_handle is None:
            return
    else:
        mutex_handle = None

    app = SirenApp(config=config, test_mode=args.test)
    try:
        app.run()
    finally:
        if mutex_handle:
            ctypes.windll.kernel32.CloseHandle(mutex_handle)


if __name__ == "__main__":
    main()
