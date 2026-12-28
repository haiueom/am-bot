"""Telegram bot: downloads Apple Music songs/albums/playlists with gamdl.

Run: uv run python bot.py   (needs .env with AM_BOT_TOKEN; gamdl auth done once via `uv run gamdl auth`)
"""

import json
import mimetypes
import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

BASE = Path(__file__).resolve().parent
WORK = Path(os.environ.get("AM_BOT_WORKDIR") or BASE / ".downloads")
MAX_UPLOAD = 49 * 1024 * 1024  # Bot API cloud upload cap is 50MB
URL_RE = re.compile(r"https?://music\.apple\.com/\S+")
AUDIO_EXT = {".m4a", ".mp3", ".flac", ".wav", ".aac", ".ogg", ".opus"}
VIDEO_EXT = {".m4v", ".mp4", ".mov", ".mkv", ".webm"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT
LYRIC_EXT = {".lrc", ".srt", ".ttml"}


def load_env() -> None:
    p = BASE / ".env"
    if not p.exists():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip("'\""))


load_env()
TOKEN = os.environ.get("AM_BOT_TOKEN", "").strip()
ALLOW = {int(x) for x in os.environ.get("AM_BOT_ALLOW", "").replace(" ", "").split(",") if x}
API = f"https://api.telegram.org/bot{TOKEN}"

if not TOKEN:
    sys.exit("AM_BOT_TOKEN missing: copy .env.example to .env and fill it")


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = "----ambot" + uuid.uuid4().hex
    out = bytearray()
    for k, v in fields.items():
        out += f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
    for k, (name, data) in files.items():
        ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
        out += (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"; filename="{name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode()
        out += data + b"\r\n"
    out += f"--{boundary}--\r\n".encode()
    return bytes(out), f"multipart/form-data; boundary={boundary}"


def api(method: str, params: dict | None = None, files: dict | None = None, timeout: int = 120) -> dict:
    params = params or {}
    if files:
        body, ctype = _multipart(params, files)
    else:
        body, ctype = json.dumps(params).encode(), "application/json"
    req = urllib.request.Request(f"{API}/{method}", data=body, headers={"Content-Type": ctype})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        try:
            return json.load(e)
        except Exception:
            return {"ok": False, "description": f"HTTP {e.code}"}
    except Exception as e:
        return {"ok": False, "description": repr(e)}


def send_text(chat: int, text: str) -> dict:
    r = {}
    for i in range(0, max(len(text), 1), 4000):
        r = api("sendMessage", {"chat_id": chat, "text": text[i : i + 4000], "disable_web_page_preview": True})
    return r


def edit_text(chat: int, msg_id: int, text: str) -> None:
    api("editMessageText", {"chat_id": chat, "message_id": msg_id, "text": text[:4000], "disable_web_page_preview": True})


def gamdl_cmd(*args: str) -> list[str]:
    exe = Path(sys.executable).parent / ("gamdl.exe" if os.name == "nt" else "gamdl")
    if exe.exists():
        return [str(exe), *args]
    return [sys.executable, "-m", "gamdl", *args]


def build_cmd(url: str, jobdir: Path, lyrics: bool = False) -> list[str]:
    cmd = gamdl_cmd(
        "rip", url,
        "--output-dir", str(jobdir),
        "--no-progress",
        "--no-database",
    )
    if not lyrics:
        cmd.append("--no-lyrics-file")
    return cmd


def run_download(chat: int, url: str, jobdir: Path, on_line, lyrics: bool = False) -> tuple[int, str]:
    cmd = build_cmd(url, jobdir, lyrics)
    env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
    p = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        text=True, encoding="utf-8", errors="replace", env=env,
    )
    tail: list[str] = []
    for line in p.stdout:
        line = line.rstrip()
        if line:
            tail.append(line)
            tail[:] = tail[-15:]
            on_line(line)
    return p.wait(), "\n".join(tail)


def send_file(chat: int, path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_UPLOAD:
        return f"too big ({size // (1024 * 1024)}MB > 50MB), kept at {path}"
    data = path.read_bytes()
    ext = path.suffix.lower()
    method, field = "sendDocument", "document"
    if ext in AUDIO_EXT:
        method, field = "sendAudio", "audio"
    elif ext in VIDEO_EXT:
        method, field = "sendVideo", "video"
    r = api(method, {"chat_id": chat, "caption": path.stem[:1000]}, {field: (path.name, data)}, timeout=600)
    if not r.get("ok"):
        r = api("sendDocument", {"chat_id": chat, "caption": path.stem[:1000]}, {"document": (path.name, data)}, timeout=600)
    return "" if r.get("ok") else f"upload failed: {r.get('description')}"


def scrub(text: str) -> str:
    return re.sub(r"gamdl", "bot", text, flags=re.I)


def handle_job(chat: int, url: str, status_id: int, lyrics: bool = False) -> None:
    jobdir = WORK / str(chat) / uuid.uuid4().hex[:8]
    jobdir.mkdir(parents=True, exist_ok=True)
    started = time.time()
    state = {"last": 0.0, "label": ""}

    def on_line(line: str) -> None:
        now = time.time()
        if now - state["last"] > 8:
            state["last"] = now
            edit_text(chat, status_id, f"⏳ downloading… {int(now - started)}s")

    edit_text(chat, status_id, f"⏳ downloading {url}")
    try:
        code, out = run_download(chat, url, jobdir, on_line, lyrics)
    except Exception as e:  # noqa: BLE001
        edit_text(chat, status_id, f"❌ {e!r}")
        return

    allowed = MEDIA_EXT | LYRIC_EXT if lyrics else MEDIA_EXT
    files = sorted(f for f in jobdir.rglob("*") if f.is_file() and f.suffix.lower() in allowed)
    if not files:
        edit_text(chat, status_id, f"❌ download failed (exit {code})\n{(scrub(out) or '')[-1000:]}")
        shutil.rmtree(jobdir, ignore_errors=True)
        return

    edit_text(chat, status_id, f"📤 uploading {len(files)} file(s)")
    problems = []
    for f in files:
        err = send_file(chat, f)
        if err:
            problems.append(f"{f.name}: {err}")
        time.sleep(0.4)
    if problems:
        edit_text(chat, status_id, "⚠️ done with issues:\n" + "\n".join(problems)[-3000:])
    else:
        edit_text(chat, status_id, f"✅ done ({len(files)} file(s))")
        shutil.rmtree(jobdir, ignore_errors=True)


QUEUE: queue.Queue = queue.Queue()


def worker() -> None:
    while True:
        chat, url, status_id, lyrics = QUEUE.get()
        try:
            handle_job(chat, url, status_id, lyrics)
        except Exception as e:  # noqa: BLE001
            edit_text(chat, status_id, f"❌ {e!r}")
        finally:
            QUEUE.task_done()


HELP = (
    "Send an Apple Music link (song, album, playlist, music video) and I'll download it.\n"
    "Add the word `lyrics` to the message to also get .lrc lyric files.\n"
    "/start /help — this message"
)


def handle_update(u: dict, offset_box: list[int]) -> None:
    m = u.get("message") or u.get("edited_message")
    if not m:
        return
    chat = m["chat"]["id"]
    text = (m.get("text") or "").strip()
    if not text:
        return
    uid = m.get("from", {}).get("id")
    if ALLOW and uid not in ALLOW:
        send_text(chat, "not authorized")
        return
    if text.startswith(("/start", "/help")):
        send_text(chat, HELP)
        return
    match = URL_RE.search(text)
    if not match:
        send_text(chat, HELP)
        return
    url = match.group(0).rstrip(").,;")
    lyrics = bool(re.search(r"\blyric", text.replace(url, " "), re.I))
    r = send_text(chat, f"⏳ queued ({QUEUE.qsize()} ahead): {url}" + (" +lyrics" if lyrics else ""))
    if r.get("ok"):
        QUEUE.put((chat, url, r["result"]["message_id"], lyrics))


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    threading.Thread(target=worker, daemon=True).start()
    offset_box = [0]
    print("am-bot running", flush=True)
    while True:
        r = api("getUpdates", {"offset": offset_box[0], "timeout": 25}, timeout=45)
        if not r.get("ok"):
            print("poll error:", r.get("description"), flush=True)
            time.sleep(3)
            continue
        for u in r.get("result", []):
            offset_box[0] = u["update_id"] + 1
            try:
                handle_update(u, offset_box)
            except Exception as e:  # noqa: BLE001
                print("update error:", repr(e), flush=True)


if __name__ == "__main__":
    main()
