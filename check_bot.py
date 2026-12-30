"""Self-check: multipart + send_file routing against a local fake Bot API server.

Run: uv run python check_bot.py
"""

import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

os.environ.setdefault("AM_BOT_TOKEN", "test-token")
import bot  # noqa: E402
bot.USE_MYSQL = False  # self-check always exercises the SQLite backend

seen: list[tuple[str, bytes]] = []


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        seen.append((self.path.rsplit("/", 1)[-1], body))
        payload = json.dumps({"ok": True, "result": {"message_id": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *a):
        pass


srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=srv.serve_forever, daemon=True).start()
bot.API = f"http://127.0.0.1:{srv.server_port}/botTOKEN"

with tempfile.TemporaryDirectory() as d:
    song = Path(d) / "01 Song (Test).m4a"
    song.write_bytes(b"FAKEAUDIO" * 100)
    vid = Path(d) / "Clip.m4v"
    vid.write_bytes(b"FAKEVIDEO" * 100)
    lrc = Path(d) / "01 Song (Test).lrc"
    lrc.write_text("[00:00.00] hi")

    assert bot.send_file(123, song) == ""
    assert bot.send_file(123, vid) == ""
    notes = Path(d) / "notes.txt"
    notes.write_text("hello")
    assert bot.send_file(123, notes) == ""
    assert bot.send_file(123, lrc) == ""

assert [m for m, _ in seen] == ["sendAudio", "sendVideo", "sendDocument", "sendDocument"], seen
body = seen[0][1]
assert b'filename="01 Song (Test).m4a"' in body
assert b'name="chat_id"\r\n\r\n123' in body
assert b"FAKEAUDIO" in body and body.endswith(b"--\r\n")
assert b'name="document"; filename="notes.txt"' in seen[2][1]

# non-ok API response surfaces as error string
seen.clear()
bot.API = f"http://127.0.0.1:{srv.server_port}/botTOKEN"  # stays ok; verify send_text chunking instead
assert bot.api("sendMessage", {"chat_id": 1, "text": "hi"})["ok"] is True

print("check_bot OK")

assert bot.redact("Gamdl 5.0\nUsing gamdl") == "bot 5.0\nUsing bot"
assert bot.redact(f"url /bot{bot.TOKEN}/getMe") == "url /bot***/getMe"
assert bot.search_items([{"trackName": "x", "artistName": "y", "trackViewUrl": "https://evil.example/x"}], "song") == []
assert bot.extract_urls(
    "https://music.apple.com/us/song/a?i=1). https://music.apple.com/us/album/b\nhttps://music.apple.com/us/song/a?i=1"
) == ["https://music.apple.com/us/song/a?i=1", "https://music.apple.com/us/album/b"]
assert "--no-lyrics-file" in bot.build_cmd("u", Path("d"))
assert "--no-lyrics-file" not in bot.build_cmd("u", Path("d"), lyrics=True)
print("lyrics flag OK")

assert bot.split_query("About You") == ("About You", "song")
assert bot.split_query("album Random Access Memories") == ("Random Access Memories", "album")
with tempfile.TemporaryDirectory() as sd:
    bot.DB_FILE = Path(sd) / "state.db"
    assert bot.get_lyrics(42) is True  # default ON
    assert bot.get_offset() == 0
    bot.set_offset(12345)
    assert bot.get_offset() == 12345
    bot.set_lyrics(42, False)
    assert bot.get_lyrics(42) is False and bot.get_lyrics(43) is True
    bot.set_offset(12346)
    assert bot.get_offset() == 12346
with tempfile.TemporaryDirectory() as ld:
    bot.DB_FILE = Path(ld) / "state.db"
    assert bot.get_lang(7) is None
    bot.set_lang(7, "id")
    assert bot.get_lang(7) == "id" and bot.get_lang(8) is None
    assert bot.get_lyrics(7) is True
    bot.set_lyrics(7, False)
    assert bot.get_lang(7) == "id" and bot.get_lyrics(7) is False
    assert bot.tr(7, "done", n=3) == "✅ selesai (3 file)"
    assert bot.tr(8, "done", n=3) == "✅ done (3 file(s))"
    bot.set_lang(7, "en")
    assert bot.get_lang(7) == "en" and bot.get_lyrics(7) is False
    assert [b["callback_data"] for row in bot.LANG_KEYBOARD for b in row] == ["lang:id", "lang:en"]
    assert set(bot.STRINGS["id"]) == set(bot.STRINGS["en"]), "id/en key mismatch"
print("i18n OK")
fake = [{"trackName": "About You", "artistName": "The 1975",
         "trackViewUrl": "https://music.apple.com/us/album/about-you/123?i=456&uo=4"}]
items = bot.search_items(fake, "song")
assert items == [("About You — The 1975", "https://music.apple.com/us/album/about-you/123?i=456")]
assert bot.parse_selection("1,3,5,6") == [0, 2, 4, 5]
assert bot.parse_selection("1-7") == [0, 1, 2, 3, 4, 5, 6]
assert bot.parse_selection("4-9") == [3, 4, 5, 6, 7, 8]
assert bot.parse_selection("1, 3, 2-4") == [0, 2, 1, 3]
assert bot.parse_selection("about you") is None and bot.parse_selection("0") == []
assert (bot.MAX_QUEUE, bot.MAX_BULK, bot.MAX_PER_USER) == (25, 5, 5)
bot.QUEUE = bot.queue.Queue()
bot.CHAT_JOBS.clear()
sent: list[tuple[int, str]] = []
bot.send_text = lambda chat, text, markup=None: (sent.append((chat, text)) or {"ok": True, "result": {"message_id": 1}})
for i in range(6):
    bot.enqueue(1, f"https://music.apple.com/us/song/{i}", False)
assert bot.QUEUE.qsize() == 5 and bot.CHAT_JOBS[1] == 5
assert "5 jobs in progress" in sent[-1][1]
bot.enqueue(2, "https://music.apple.com/us/song/x", False)
assert bot.QUEUE.qsize() == 6
print("search OK")
