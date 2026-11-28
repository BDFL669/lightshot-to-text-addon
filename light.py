import hashlib
import os
import re
import shutil
import subprocess
import threading

import pyperclip
import pystray
from google import genai
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageGrab
from winotify import Notification

API_KEY = os.getenv("GEMINI_API_KEY")
client = genai.Client(api_key=API_KEY)
MODEL = "gemini-3.1-flash-lite"  # Fallback free-tier option: "gemini-3.8-flash"

client = genai.Client(api_key=API_KEY)
MODEL = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")  # override with the GEMINI_MODEL env var

PROMPT = (
    "Extract the exact TypeScript/React code from this cropped screenshot. "
    "Preserve all syntax, symbols, and structure accurately. "
    "Return ONLY the raw code. Do NOT include markdown code blocks (```) or explanations."
)

# Shared state, safe to touch from both the tray and the watcher thread
active = threading.Event()
active.set()
stop = threading.Event()


def notify(title: str, msg: str) -> None:
    try:
        Notification(app_id="Lightshot2Code", title=title, msg=msg).show()
    except Exception as e:
        print(f"Notification failed: {e}")


def create_tray_icon(is_active: bool) -> Image.Image:
    """64x64 status icon: green when active, gray when paused."""
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((8, 8, 56, 56), fill="#10b981" if is_active else "#6b7280")
    draw.rectangle((24, 24, 40, 40), fill="#ffffff")
    return img


def get_image_hash(img: Image.Image) -> str:
    return hashlib.md5(img.tobytes()).hexdigest()


def strip_fences(text: str) -> str:
    text = text.strip()
    match = re.match(r"^```[\w-]*\n(.*?)\n?```$", text, re.DOTALL)
    return match.group(1) if match else text


def format_with_prettier(code: str) -> str:
    npx = shutil.which("npx")
    if not npx:
        return code
    try:
        result = subprocess.run(
            [npx, "--yes", "prettier", "--stdin-filepath", "snippet.tsx"],
            input=code,
            text=True,
            encoding="utf-8",
            capture_output=True,
            timeout=30,
            creationflags=subprocess.CREATE_NO_WINDOW,  # no console flash
        )
        if result.returncode == 0 and result.stdout.strip():
            return result.stdout
    except Exception as e:
        print(f"Prettier skipped: {e}")
    return code  # OCR errors can make code unparseable; fall back to raw text


def extract_code(img: Image.Image) -> str:
    response = client.models.generate_content(model=MODEL, contents=[img, PROMPT])
    if not response.text:
        raise RuntimeError("The model returned no text.")
    return format_with_prettier(strip_fences(response.text))


def watch_clipboard() -> None:
    last_hash = None

    while not stop.is_set():
        if not active.is_set():
            # Reset while paused so an image copied just before resuming isn't skipped
            last_hash = None
            stop.wait(0.5)
            continue

        try:
            clip = ImageGrab.grabclipboard()

            if isinstance(clip, Image.Image):
                current = get_image_hash(clip)
                if current != last_hash:
                    last_hash = current
                    print("New image detected, extracting...")
                    code = extract_code(clip)

                    # Don't overwrite the clipboard if the user paused or quit mid-request
                    if active.is_set() and not stop.is_set():
                        pyperclip.copy(code)
                        notify("Code ready to paste", "Clipboard updated with formatted code.")
                        print("Done. Press Ctrl+V to paste.\n")
            else:
                last_hash = None  # lets you re-capture the same area later

        except Exception as e:
            print(f"Error: {e}")
            notify("Extraction failed", str(e)[:200])

        stop.wait(0.5)


def toggle_active(icon, item) -> None:
    if active.is_set():
        active.clear()
    else:
        active.set()
    icon.icon = create_tray_icon(active.is_set())
    icon.title = f"Lightshot2Code ({'Active' if active.is_set() else 'Paused'})"


def quit_app(icon, item) -> None:
    stop.set()
    icon.stop()


if __name__ == "__main__":
    threading.Thread(target=watch_clipboard, daemon=True).start()

    menu = pystray.Menu(
        pystray.MenuItem(
            "Active (Auto-Extract)",
            toggle_active,
            checked=lambda item: active.is_set(),
            default=True,  # double-click the tray icon to toggle
        ),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", quit_app),
    )

    pystray.Icon(
        name="Lightshot2Code",
        icon=create_tray_icon(True),
        title="Lightshot2Code (Active)",
        menu=menu,
    ).run()