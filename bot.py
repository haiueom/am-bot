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
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from contextlib import closing
from pathlib import Path

import pymysql

BASE = Path(__file__).resolve().parent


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

WORK = Path(os.environ.get("AM_BOT_WORKDIR") or Path(tempfile.gettempdir()) / "am-bot")
MAX_UPLOAD = 49 * 1024 * 1024  # Bot API cloud upload cap is 50MB
URL_RE = re.compile(r"https?://music\.apple\.com/\S+")
AUDIO_EXT = {".m4a", ".mp3", ".flac", ".wav", ".aac", ".ogg", ".opus"}
VIDEO_EXT = {".m4v", ".mp4", ".mov", ".mkv", ".webm"}
MEDIA_EXT = AUDIO_EXT | VIDEO_EXT
LYRIC_EXT = {".lrc", ".srt", ".ttml"}
ITUNES_API = "https://itunes.apple.com/search"
MAX_QUEUE = 25
MAX_BULK = 5
MAX_PER_USER = 5
PENDING: dict[int, list[tuple[str, str]]] = {}  # chat -> [(label, apple music url)] from last search
STATE_DIR = Path(os.environ.get("AM_BOT_STATE_DIR") or BASE / "state")
DB_FILE = STATE_DIR / "state.db"
DB_HOST = os.environ.get("AM_BOT_DB_HOST", "127.0.0.1").strip() or "127.0.0.1"
DB_PORT = int(os.environ.get("AM_BOT_DB_PORT") or 3306)
DB_NAME = os.environ.get("AM_BOT_DB_NAME", "").strip()
DB_USER = os.environ.get("AM_BOT_DB_USER", "").strip()
DB_PASSWORD = os.environ.get("AM_BOT_DB_PASSWORD", "")
USE_MYSQL = bool(DB_NAME)


def db():
    if USE_MYSQL:
        con = pymysql.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=DB_PASSWORD,
            database=DB_NAME,
            charset="utf8mb4",
            autocommit=True,
        )
        with con.cursor() as cur:
            cur.execute("CREATE TABLE IF NOT EXISTS settings (chat BIGINT PRIMARY KEY, lyrics TINYINT NOT NULL DEFAULT 1, lang VARCHAR(8))")
            cur.execute("CREATE TABLE IF NOT EXISTS kv (k VARCHAR(64) PRIMARY KEY, v TEXT NOT NULL)")
        return con
    DB_FILE.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_FILE, timeout=5, isolation_level=None)
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("CREATE TABLE IF NOT EXISTS settings (chat INTEGER PRIMARY KEY, lyrics INTEGER NOT NULL DEFAULT 1, lang TEXT)")
    con.execute("CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT NOT NULL)")
    return con


def _q(sql: str) -> str:
    return sql.replace("?", "%s") if USE_MYSQL else sql


def fetchone(sql: str, params: tuple = ()):
    with closing(db()) as con:
        if USE_MYSQL:
            with con.cursor() as cur:
                cur.execute(_q(sql), params)
                return cur.fetchone()
        return con.execute(_q(sql), params).fetchone()


def execute(sql: str, params: tuple = ()) -> None:
    with closing(db()) as con:
        if USE_MYSQL:
            with con.cursor() as cur:
                cur.execute(_q(sql), params)
        else:
            con.execute(_q(sql), params)


def get_lyrics(chat: int) -> bool:
    row = fetchone("SELECT lyrics FROM settings WHERE chat = ?", (chat,))
    return True if row is None else bool(row[0])


def set_lyrics(chat: int, value: bool) -> None:
    if USE_MYSQL:
        execute(
            "INSERT INTO settings (chat, lyrics) VALUES (?, ?) "
            "ON DUPLICATE KEY UPDATE lyrics = VALUES(lyrics)",
            (chat, int(value)),
        )
    else:
        execute(
            "INSERT INTO settings (chat, lyrics) VALUES (?, ?) "
            "ON CONFLICT(chat) DO UPDATE SET lyrics = excluded.lyrics",
            (chat, int(value)),
        )


def get_lang(chat: int) -> str | None:
    row = fetchone("SELECT lang FROM settings WHERE chat = ?", (chat,))
    return row[0] if row else None


def set_lang(chat: int, lang: str) -> None:
    if USE_MYSQL:
        execute(
            "INSERT INTO settings (chat, lang) VALUES (?, ?) "
            "ON DUPLICATE KEY UPDATE lang = VALUES(lang)",
            (chat, lang),
        )
    else:
        execute(
            "INSERT INTO settings (chat, lang) VALUES (?, ?) "
            "ON CONFLICT(chat) DO UPDATE SET lang = excluded.lang",
            (chat, lang),
        )


def get_offset() -> int:
    row = fetchone("SELECT v FROM kv WHERE k = 'offset'")
    return int(row[0]) if row and row[0].isdigit() else 0


def set_offset(value: int) -> None:
    if USE_MYSQL:
        execute(
            "INSERT INTO kv (k, v) VALUES ('offset', ?) "
            "ON DUPLICATE KEY UPDATE v = VALUES(v)",
            (str(value),),
        )
    else:
        execute(
            "INSERT INTO kv (k, v) VALUES ('offset', ?) "
            "ON CONFLICT(k) DO UPDATE SET v = excluded.v",
            (str(value),),
        )


STRINGS = {
    "en": {
        "help": (
            "<b>Apple Music downloader</b>\n"
            "\n"
            "🔗 Send a link — song, album, playlist or music video\n"
            "🔎 Or send a song name: <code>About You 1975</code> · album: <code>album Random Access Memories</code>\n"
            "💬 Lyrics (.lrc) on/off — use /lyric\n"
            "\n"
            "/start · /help · /lyric · /lang · /bulk"
        ),
        "lyrics_on": "💬 Lyrics: ON ✅",
        "lyrics_off": "💬 Lyrics: OFF ❌",
        "choose_lang": "🌐 Choose language:",
        "queued": "⏳ queued ({n} ahead): {url}",
        "downloading": "⏳ downloading {url}",
        "uploading": "📤 uploading {n} file(s)",
        "done": "✅ done ({n} file(s))",
        "issues": "⚠️ done with issues:\n{text}",
        "failed": "❌ download failed (exit {code})\n{out}",
        "search_failed": "❌ search failed: {e}",
        "no_results": "no {entity} results for: {q}",
        "pick": "🔍 <b>{q}</b>\n\n{items}\n\nReply with numbers — e.g. <code>1</code>, <code>1,3,5</code>, <code>1-4</code>",
        "bad_pick": "❌ pick numbers between 1 and {n}",
        "ask_search": "🔍 Send a song name, e.g. <code>About You 1975</code>, or <code>album Random Access Memories</code>",
        "not_authorized": "🚫 not authorized",
        "busy": "⏳ queue is full ({n} jobs) — try again in a few minutes",
        "user_busy": "⏳ you already have {n} jobs in progress — wait for one to finish",
        "bulk_cap": "⚠️ only the first {n} links are processed (max {n} per message)",
    },
    "id": {
        "help": (
            "<b>Pengunduh Apple Music</b>\n"
            "\n"
            "🔗 Kirim link — lagu, album, playlist, atau video musik\n"
            "🔎 Atau kirim judul lagu: <code>About You 1975</code> · album: <code>album Random Access Memories</code>\n"
            "💬 Lirik (.lrc) on/off — pakai /lyric\n"
            "\n"
            "/start · /help · /lyric · /lang · /bulk"
        ),
        "lyrics_on": "💬 Lirik: AKTIF ✅",
        "lyrics_off": "💬 Lirik: NONAKTIF ❌",
        "choose_lang": "🌐 Pilih bahasa:",
        "queued": "⏳ antre ({n} di depan): {url}",
        "downloading": "⏳ mengunduh {url}",
        "uploading": "📤 mengunggah {n} file",
        "done": "✅ selesai ({n} file)",
        "issues": "⚠️ selesai dengan masalah:\n{text}",
        "failed": "❌ unduhan gagal (exit {code})\n{out}",
        "search_failed": "❌ pencarian gagal: {e}",
        "no_results": "tidak ada hasil {entity} untuk: {q}",
        "pick": "🔍 <b>{q}</b>\n\n{items}\n\nBalas dengan nomor — mis. <code>1</code>, <code>1,3,5</code>, <code>1-4</code>",
        "bad_pick": "❌ pilih nomor antara 1 dan {n}",
        "ask_search": "🔍 Kirim judul lagu, mis. <code>About You 1975</code>, atau <code>album Random Access Memories</code>",
        "not_authorized": "🚫 tidak diizinkan",
        "busy": "⏳ antrean penuh ({n} job) — coba lagi beberapa menit",
        "user_busy": "⏳ kamu sudah punya {n} job berjalan — tunggu salah satu selesai",
        "bulk_cap": "⚠️ hanya {n} link pertama diproses (maks {n} per pesan)",
    },
}
LANG_KEYBOARD = [
    [{"text": "🇮🇩 Indonesia", "callback_data": "lang:id"}, {"text": "🇬🇧 English", "callback_data": "lang:en"}]
]


def tr(chat: int, key: str, **kw) -> str:
    lang = get_lang(chat) or "en"
    template = STRINGS.get(lang, STRINGS["en"]).get(key) or STRINGS["en"][key]
    return template.format(**kw) if kw else template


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
    sys.exit("AM_BOT_TOKEN missing: copy example.env to .env and fill it")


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
CHAT_JOBS: dict[int, int] = {}  # chat -> queued + currently running jobs
CHAT_JOBS_LOCK = threading.Lock()


def worker() -> None:
    while True:
        chat, url, status_id, lyrics = QUEUE.get()
        try:
            handle_job(chat, url, status_id, lyrics)
        except Exception as e:  # noqa: BLE001
            edit_text(chat, status_id, f"❌ {html.escape(redact(repr(e)))}")
        finally:
            with CHAT_JOBS_LOCK:
                n = CHAT_JOBS.get(chat, 1) - 1
                if n > 0:
                    CHAT_JOBS[chat] = n
                else:
                    CHAT_JOBS.pop(chat, None)
            QUEUE.task_done()


def enqueue(chat: int, url: str, lyrics: bool = False) -> bool:
    with CHAT_JOBS_LOCK:
        user_full = CHAT_JOBS.get(chat, 0) >= MAX_PER_USER
        queue_full = QUEUE.qsize() >= MAX_QUEUE
    if user_full:
        send_text(chat, tr(chat, "user_busy", n=MAX_PER_USER))
        return False
    if queue_full:
        send_text(chat, tr(chat, "busy", n=MAX_QUEUE))
        return False
    r = send_text(chat, tr(chat, "queued", n=QUEUE.qsize(), url=html.escape(url)) + (" +lyrics" if lyrics else ""))
    if not r.get("ok"):
        return False
    with CHAT_JOBS_LOCK:
        CHAT_JOBS[chat] = CHAT_JOBS.get(chat, 0) + 1
    QUEUE.put((chat, url, r["result"]["message_id"], lyrics))
    return True


def enqueue_bulk(chat: int, urls: list[str]) -> None:
    if len(urls) > MAX_BULK:
        send_text(chat, tr(chat, "bulk_cap", n=MAX_BULK))
        urls = urls[:MAX_BULK]
    lyrics = get_lyrics(chat)
    for url in urls:
        enqueue(chat, url, lyrics)


def split_query(text: str) -> tuple[str, str]:
    """('about you', 'song') — `album <name>` searched as an album instead."""
    q = text.strip()
    entity = "song"
    if q.lower().startswith("album "):
        entity, q = "album", q[6:].strip()
    return q, entity


def itunes_search(query: str, entity: str = "song", limit: int = 8) -> list[dict]:
    qs = urllib.parse.urlencode({"term": query, "media": "music", "entity": entity, "limit": limit, "country": "US"})
    req = urllib.request.Request(f"{ITUNES_API}?{qs}", headers={"User-Agent": "am-bot"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r).get("results", [])


def search_items(results: list[dict], entity: str, limit: int = 10) -> list[tuple[str, str]]:
    items = []
    for it in results:
        url = it.get("trackViewUrl") or it.get("collectionViewUrl")
        label = it.get("trackName") if entity == "song" else it.get("collectionName")
        artist = it.get("artistName", "")
        if not url or not label:
            continue
        url = url.split("&")[0]
        if not url.startswith("https://music.apple.com/"):
            continue
        items.append((f"{label} — {artist}"[:70], url))
        if len(items) == limit:
            break
    return items


def extract_urls(text: str) -> list[str]:
    """Apple Music links in message order, deduped; accepts multiple links per message."""
    urls: list[str] = []
    for raw in URL_RE.findall(text):
        url = raw.rstrip(").,;!\"'")
        if url and url not in urls:
            urls.append(url)
    return urls


def parse_selection(text: str) -> list[int] | None:
    """'1,3,5' / '1-7' / '4-9' -> 0-based indexes, ordered, deduped; None if not a selection."""
    t = text.strip()
    if not re.fullmatch(r"\d+(?:\s*[-,]\s*\d+)*", t):
        return None
    nums: list[int] = []
    for part in re.split(r"\s*,\s*", t):
        if "-" in part:
            a, b = sorted(int(x) for x in part.split("-"))
            nums.extend(range(a, b + 1))
        else:
            nums.append(int(part))
    return [n - 1 for n in dict.fromkeys(nums) if n >= 1]


def do_search(chat: int, text: str) -> None:
    query, entity = split_query(text)
    if not query:
        send_text(chat, tr(chat, "ask_search"))
        return
    try:
        results = itunes_search(query, entity, limit=10)
    except Exception as e:  # noqa: BLE001
        send_text(chat, tr(chat, "search_failed", e=html.escape(repr(e))))
        return
    items = search_items(results, entity)
    if not items:
        send_text(chat, tr(chat, "no_results", entity=entity, q=html.escape(query)))
        return
    PENDING[chat] = items
    lines = "\n".join(f"{i}. {html.escape(label)}" for i, (label, _) in enumerate(items, 1))
    send_text(chat, tr(chat, "pick", q=html.escape(query), items=lines))


COMMANDS = [
    {"command": "start", "description": "Start this bot"},
    {"command": "help", "description": "Show help menu"},
    {"command": "lyric", "description": "Toggle lyrics on/off"},
    {"command": "lang", "description": "Change language"},
    {"command": "bulk", "description": "Download multiple links"},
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
        edit_text(chat, m.get("message_id"), tr(chat, "help"))
    else:
        api("answerCallbackQuery", {"callback_query_id": cb["id"]})


def handle_update(u: dict) -> None:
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
        send_text(chat, tr(chat, "help"))
        return
    if cmd == "/lyric":
        new = not get_lyrics(chat)
        set_lyrics(chat, new)
        send_text(chat, tr(chat, "lyrics_on" if new else "lyrics_off"))
        return
    if cmd == "/lang":
        send_text(chat, tr(chat, "choose_lang"), markup=LANG_KEYBOARD)
        return
    if cmd == "/search":
        do_search(chat, text[len(cmd) :])
        return
    if cmd == "/bulk":
        urls = extract_urls(text)
        if not urls:
            send_text(chat, tr(chat, "help"))
            return
        enqueue_bulk(chat, urls)
        return
    if cmd.startswith("/"):
        send_text(chat, tr(chat, "help"))
        return
    urls = extract_urls(text)
    if urls:
        enqueue_bulk(chat, urls)
        return
    if chat in PENDING:
        sel = parse_selection(text)
        if sel is not None:
            items = PENDING[chat]
            picked = [i for i in sel if i < len(items)]
            if not picked or len(picked) != len(sel):
                send_text(chat, tr(chat, "bad_pick", n=len(items)))
                return
            lyrics = get_lyrics(chat)
            for i in picked:
                enqueue(chat, items[i][1], lyrics)
            PENDING.pop(chat, None)
            return
    do_search(chat, text)


def main() -> None:
    WORK.mkdir(mode=0o700, parents=True, exist_ok=True)
    for stale in WORK.glob("*/*"):  # leftover job dirs from a crashed run
        shutil.rmtree(stale, ignore_errors=True)
    api("setMyCommands", {"commands": COMMANDS})
    threading.Thread(target=worker, daemon=True).start()
    offset = get_offset()
    print("am-bot running", flush=True)
    while True:
        r = api("getUpdates", {"offset": offset, "timeout": 25}, timeout=45)
        if not r.get("ok"):
            print("poll error:", redact(str(r.get("description"))), flush=True)
            time.sleep(3)
            continue
        for u in r.get("result", []):
            offset = u["update_id"] + 1
            set_offset(offset)
            try:
                handle_update(u)
            except Exception as e:  # noqa: BLE001
                print("update error:", redact(repr(e)), flush=True)


if __name__ == "__main__":
    main()
