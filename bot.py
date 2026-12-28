"""Telegram bot: downloads Apple Music songs/albums/playlists with gamdl.

Run: uv run python bot.py   (needs .env with AM_BOT_TOKEN; gamdl auth done once via `uv run gamdl auth`)
"""

import html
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
import urllib.parse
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
ITUNES_API = "https://itunes.apple.com/search"
MAX_QUEUE = 10
OFFSET_FILE = BASE / "offset.txt"
RESULTS: dict[str, tuple[str, bool]] = {}  # token -> (apple music url, lyrics)
SETTINGS_FILE = BASE / "settings.json"
SETTINGS: dict = {}
if SETTINGS_FILE.exists():
    try:
        SETTINGS = json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        SETTINGS = {}


def get_lyrics(chat: int) -> bool:
    return bool(SETTINGS.get(str(chat), {}).get("lyrics", True))


def set_lyrics(chat: int, value: bool) -> None:
    SETTINGS.setdefault(str(chat), {})["lyrics"] = value
    SETTINGS_FILE.write_text(json.dumps(SETTINGS, indent=1), encoding="utf-8")


def get_lang(chat: int) -> str | None:
    return SETTINGS.get(str(chat), {}).get("lang")


def set_lang(chat: int, lang: str) -> None:
    SETTINGS.setdefault(str(chat), {})["lang"] = lang
    SETTINGS_FILE.write_text(json.dumps(SETTINGS, indent=1), encoding="utf-8")


STRINGS = {
    "en": {
        "help": (
            "<b>Apple Music downloader</b>\n"
            "\n"
            "🔗 Send a link — song, album, playlist or music video\n"
            "🔎 Or send a song name: <code>About You 1975</code> · album: <code>album Random Access Memories</code>\n"
            "💬 Lyrics (.lrc) are on — toggle with the button below or write <code>no lyrics</code> / <code>lyrics</code>\n"
            "\n"
            "/start · /help · /lyric · /lang"
        ),
        "search_btn": "🔍 Search songs",
        "lyrics_on": "💬 Lyrics: ON ✅",
        "lyrics_off": "💬 Lyrics: OFF ❌",
        "help_btn": "ℹ️ Help",
        "lang_btn": "🌐 Language",
        "choose_lang": "🌐 Choose language:",
        "queued": "⏳ queued ({n} ahead): {url}",
        "downloading": "⏳ downloading {url}",
        "uploading": "📤 uploading {n} file(s)",
        "done": "✅ done ({n} file(s))",
        "issues": "⚠️ done with issues:\n{text}",
        "failed": "❌ download failed (exit {code})\n{out}",
        "search_failed": "❌ search failed: {e}",
        "no_results": "no {entity} results for: {q}",
        "pick": "🔍 <b>{q}</b> — tap a result to download:",
        "ask_search": "🔍 Send a song name, e.g. <code>About You 1975</code>, or <code>album Random Access Memories</code>",
        "expired": "⌛ expired — search again",
        "not_authorized": "🚫 not authorized",
        "busy": "⏳ queue is full ({n} jobs) — try again in a few minutes",
    },
    "id": {
        "help": (
            "<b>Pengunduh Apple Music</b>\n"
            "\n"
            "🔗 Kirim link — lagu, album, playlist, atau video musik\n"
            "🔎 Atau kirim judul lagu: <code>About You 1975</code> · album: <code>album Random Access Memories</code>\n"
            "💬 Lirik (.lrc) aktif — ubah lewat tombol di bawah atau tulis <code>no lyrics</code> / <code>lyrics</code>\n"
            "\n"
            "/start · /help · /lyric · /lang"
        ),
        "search_btn": "🔍 Cari lagu",
        "lyrics_on": "💬 Lirik: AKTIF ✅",
        "lyrics_off": "💬 Lirik: NONAKTIF ❌",
        "help_btn": "ℹ️ Bantuan",
        "lang_btn": "🌐 Bahasa",
        "choose_lang": "🌐 Pilih bahasa:",
        "queued": "⏳ antre ({n} di depan): {url}",
        "downloading": "⏳ mengunduh {url}",
        "uploading": "📤 mengunggah {n} file",
        "done": "✅ selesai ({n} file)",
        "issues": "⚠️ selesai dengan masalah:\n{text}",
        "failed": "❌ unduhan gagal (exit {code})\n{out}",
        "search_failed": "❌ pencarian gagal: {e}",
        "no_results": "tidak ada hasil {entity} untuk: {q}",
        "pick": "🔍 <b>{q}</b> — pilih untuk mengunduh:",
        "ask_search": "🔍 Kirim judul lagu, mis. <code>About You 1975</code>, atau <code>album Random Access Memories</code>",
        "expired": "⌛ kedaluwarsa — cari lagi",
        "not_authorized": "🚫 tidak diizinkan",
        "busy": "⏳ antrean penuh ({n} job) — coba lagi beberapa menit",
    },
}
LANG_KEYBOARD = [
    [{"text": "🇮🇩 Indonesia", "callback_data": "lang:id"}, {"text": "🇬🇧 English", "callback_data": "lang:en"}]
]


def tr(chat: int, key: str, **kw) -> str:
    lang = get_lang(chat) or "en"
    template = STRINGS.get(lang, STRINGS["en"]).get(key) or STRINGS["en"][key]
    return template.format(**kw) if kw else template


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
ALLOW: set[int] = set()
for _x in os.environ.get("AM_BOT_ALLOW", "").replace(" ", "").split(","):
    if _x.isdigit():
        ALLOW.add(int(_x))
API = f"https://api.telegram.org/bot{TOKEN}"


def redact(text: str) -> str:
    """Mask the bot token and the underlying tool name in any text leaving stdout/chat."""
    if TOKEN:
        text = text.replace(TOKEN, "***")
    return re.sub(r"gamdl", "bot", text, flags=re.I)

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


def send_text(chat: int, text: str, markup: list | None = None) -> dict:
    r = {}
    for i in range(0, max(len(text), 1), 4000):
        params = {"chat_id": chat, "text": text[i : i + 4000], "parse_mode": "HTML", "disable_web_page_preview": True}
        if markup and i == 0:
            params["reply_markup"] = {"inline_keyboard": markup}
        r = api("sendMessage", params)
    return r


def edit_text(chat: int, msg_id: int, text: str, markup: list | None = None) -> None:
    params = {"chat_id": chat, "message_id": msg_id, "text": text[:4000], "parse_mode": "HTML",
              "disable_web_page_preview": True}
    if markup:
        params["reply_markup"] = {"inline_keyboard": markup}
    api("editMessageText", params)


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


def run_download(chat: int, url: str, jobdir: Path, lyrics: bool = False) -> tuple[int, str]:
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
    return p.wait(), "\n".join(tail)


def send_file(chat: int, path: Path) -> str:
    size = path.stat().st_size
    if size > MAX_UPLOAD:
        return f"too big ({size // (1024 * 1024)}MB > 50MB), not sent"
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


def handle_job(chat: int, url: str, status_id: int, lyrics: bool = False) -> None:
    jobdir = WORK / str(chat) / uuid.uuid4().hex[:8]
    jobdir.mkdir(parents=True, exist_ok=True)
    try:
        edit_text(chat, status_id, tr(chat, "downloading", url=html.escape(url)))
        try:
            code, out = run_download(chat, url, jobdir, lyrics)
        except Exception as e:  # noqa: BLE001
            edit_text(chat, status_id, f"❌ {html.escape(redact(repr(e)))}")
            return

        allowed = MEDIA_EXT | LYRIC_EXT if lyrics else MEDIA_EXT
        files = sorted(f for f in jobdir.rglob("*") if f.is_file() and f.suffix.lower() in allowed)
        if not files:
            edit_text(chat, status_id, tr(chat, "failed", code=code, out=html.escape((redact(out) or "")[-1000:])))
            return

        edit_text(chat, status_id, tr(chat, "uploading", n=len(files)))
        problems = []
        for f in files:
            err = send_file(chat, f)
            if err:
                problems.append(f"{f.name}: {err}")
            time.sleep(0.4)
        if problems:
            edit_text(chat, status_id, tr(chat, "issues", text=html.escape("\n".join(problems)[-3000:])))
        else:
            edit_text(chat, status_id, tr(chat, "done", n=len(files)))
    finally:
        shutil.rmtree(jobdir, ignore_errors=True)


QUEUE: queue.Queue = queue.Queue()


def worker() -> None:
    while True:
        chat, url, status_id, lyrics = QUEUE.get()
        try:
            handle_job(chat, url, status_id, lyrics)
        except Exception as e:  # noqa: BLE001
            edit_text(chat, status_id, f"❌ {html.escape(redact(repr(e)))}")
        finally:
            QUEUE.task_done()


def enqueue(chat: int, url: str, lyrics: bool = False) -> None:
    if QUEUE.qsize() >= MAX_QUEUE:
        send_text(chat, tr(chat, "busy", n=MAX_QUEUE))
        return
    r = send_text(chat, tr(chat, "queued", n=QUEUE.qsize(), url=html.escape(url)) + (" +lyrics" if lyrics else ""))
    if r.get("ok"):
        QUEUE.put((chat, url, r["result"]["message_id"], lyrics))


def split_query(text: str) -> tuple[str, str, bool | None]:
    """('about you', 'song', None) — `album <name>`; `lyrics`/`no lyrics` override the toggle (True/False, else None)."""
    q = text.strip()
    lyrics: bool | None = None
    if re.search(r"\bno\s+lyrics?\b", q, re.I):
        lyrics = False
        q = re.sub(r"\bno\s+lyrics?\b", "", q, flags=re.I).strip()
    elif re.search(r"\blyrics?\b", q, re.I):
        lyrics = True
        q = re.sub(r"\blyrics?\b", "", q, flags=re.I).strip()
    entity = "song"
    if q.lower().startswith("album "):
        entity, q = "album", q[6:].strip()
    return q, entity, lyrics


def itunes_search(query: str, entity: str = "song", limit: int = 8) -> list[dict]:
    qs = urllib.parse.urlencode({"term": query, "media": "music", "entity": entity, "limit": limit, "country": "US"})
    req = urllib.request.Request(f"{ITUNES_API}?{qs}", headers={"User-Agent": "am-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r).get("results", [])


def search_keyboard(results: list[dict], entity: str, lyrics: bool) -> list[list[dict]]:
    rows = []
    for it in results:
        url = it.get("trackViewUrl") or it.get("collectionViewUrl")
        if not url:
            continue
        label = it.get("trackName") if entity == "song" else it.get("collectionName")
        artist = it.get("artistName", "")
        if not label:
            continue
        url = url.split("&")[0]
        if not url.startswith("https://music.apple.com/"):
            continue
        if len(RESULTS) > 2000:
            RESULTS.clear()
        tok = uuid.uuid4().hex[:10]
        RESULTS[tok] = (url, lyrics)
        rows.append([{"text": f"{label} — {artist}"[:60], "callback_data": f"am:{tok}"}])
    return rows


def do_search(chat: int, text: str) -> None:
    query, entity, lyrics_kw = split_query(text)
    lyrics = get_lyrics(chat) if lyrics_kw is None else lyrics_kw
    if not query:
        send_text(chat, tr(chat, "ask_search"))
        return
    try:
        results = itunes_search(query, entity)
    except Exception as e:  # noqa: BLE001
        send_text(chat, tr(chat, "search_failed", e=html.escape(repr(e))))
        return
    rows = search_keyboard(results, entity, lyrics)
    if not rows:
        send_text(chat, tr(chat, "no_results", entity=entity, q=html.escape(query)))
        return
    send_text(chat, tr(chat, "pick", q=html.escape(query)), markup=rows)


def menu_keyboard(chat: int) -> list[list[dict]]:
    on = get_lyrics(chat)
    return [
        [{"text": tr(chat, "search_btn"), "callback_data": "ask:search"},
         {"text": tr(chat, "lang_btn"), "callback_data": "ask:lang"}],
        [{"text": tr(chat, "lyrics_on" if on else "lyrics_off"), "callback_data": "toggle:lyrics"},
         {"text": tr(chat, "help_btn"), "callback_data": "ask:help"}],
    ]


COMMANDS = [
    {"command": "start", "description": "Start this bot"},
    {"command": "help", "description": "Show help menu"},
    {"command": "lyric", "description": "Toggle lyrics on/off"},
    {"command": "lang", "description": "Change language"},
]


def handle_callback(cb: dict) -> None:
    m = cb.get("message") or {}
    chat = m.get("chat", {}).get("id")
    uid = cb.get("from", {}).get("id")
    data = cb.get("data", "")
    if chat is None:
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        return
    if ALLOW and uid not in ALLOW:
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        send_text(chat, "not authorized")
        return
    if data.startswith("lang:"):
        lang = data[5:]
        if lang not in STRINGS:
            lang = "en"
        set_lang(chat, lang)
        api("answerCallbackQuery", {"callback_query_id": cb["id"], "text": "Bahasa: Indonesia" if lang == "id" else "Language: English"})
        edit_text(chat, m.get("message_id"), tr(chat, "help"), markup=menu_keyboard(chat))
    elif data.startswith("am:"):
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        entry = RESULTS.pop(data[3:], None)
        if not entry:
            send_text(chat, tr(chat, "expired"))
            return
        url, lyrics = entry
        enqueue(chat, url, lyrics)
    elif data == "toggle:lyrics":
        new = not get_lyrics(chat)
        set_lyrics(chat, new)
        api("answerCallbackQuery", {"callback_query_id": cb["id"], "text": tr(chat, "lyrics_on" if new else "lyrics_off")})
        api("editMessageReplyMarkup", {"chat_id": chat, "message_id": m.get("message_id"),
                                       "reply_markup": {"inline_keyboard": menu_keyboard(chat)}})
    elif data == "ask:search":
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        send_text(chat, tr(chat, "ask_search"))
    elif data == "ask:help":
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        send_text(chat, tr(chat, "help"), markup=menu_keyboard(chat))
    elif data == "ask:lang":
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})
        send_text(chat, tr(chat, "choose_lang"), markup=LANG_KEYBOARD)
    else:
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})


def handle_update(u: dict, offset_box: list[int]) -> None:
    if u.get("callback_query"):
        handle_callback(u["callback_query"])
        return
    m = u.get("message")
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
    if get_lang(chat) is None:
        send_text(chat, tr(chat, "choose_lang"), markup=LANG_KEYBOARD)
        return
    cmd = text.split()[0].split("@")[0].lower()
    if cmd in ("/start", "/help", "/menu"):
        send_text(chat, tr(chat, "help"), markup=menu_keyboard(chat))
        return
    if cmd == "/lyric":
        new = not get_lyrics(chat)
        set_lyrics(chat, new)
        send_text(chat, tr(chat, "lyrics_on" if new else "lyrics_off"), markup=menu_keyboard(chat))
        return
    if cmd == "/lang":
        send_text(chat, tr(chat, "choose_lang"), markup=LANG_KEYBOARD)
        return
    if cmd == "/search":
        do_search(chat, text[len(cmd) :])
        return
    if cmd.startswith("/"):
        send_text(chat, tr(chat, "help"), markup=menu_keyboard(chat))
        return
    match = URL_RE.search(text)
    if not match:
        do_search(chat, text)
        return
    url = match.group(0).rstrip(").,;")
    rest = text.replace(url, " ")
    lyrics_kw = split_query(rest)[2]
    lyrics = get_lyrics(chat) if lyrics_kw is None else lyrics_kw
    enqueue(chat, url, lyrics)


def main() -> None:
    WORK.mkdir(parents=True, exist_ok=True)
    for stale in WORK.glob("*/*"):  # leftover job dirs from a crashed run
        shutil.rmtree(stale, ignore_errors=True)
    api("setMyCommands", {"commands": COMMANDS})
    threading.Thread(target=worker, daemon=True).start()
    offset_box = [int(OFFSET_FILE.read_text().strip()) if OFFSET_FILE.exists() and OFFSET_FILE.read_text().strip().isdigit() else 0]
    print("am-bot running", flush=True)
    while True:
        r = api("getUpdates", {"offset": offset_box[0], "timeout": 25}, timeout=45)
        if not r.get("ok"):
            print("poll error:", redact(str(r.get("description"))), flush=True)
            time.sleep(3)
            continue
        for u in r.get("result", []):
            offset_box[0] = u["update_id"] + 1
            OFFSET_FILE.write_text(str(offset_box[0]))
            try:
                handle_update(u, offset_box)
            except Exception as e:  # noqa: BLE001
                print("update error:", redact(repr(e)), flush=True)


if __name__ == "__main__":
    main()
