# Changelog

## [0.13.1] - 2026-12-29

- Queue limits: default global `MAX_QUEUE` raised to 25, new per-user cap `MAX_PER_USER = 5` (queued + running), bulk message cap `MAX_BULK = 5`; notice sent when links are truncated or user limit reached.

## [0.13.0] - 2026-12-29

- Added bulk download: multiple Apple Music links in one message (or `/bulk <links>`), deduped and capped at 10 per message.
- Added `dploy.config.yml` example for dploy + PM2 deployment.

## [0.12.2] - 2026-12-29

- Added `example.env` (renamed from `.env.example`) and `ecosystem.config.js` deployment example (dploy + PM2, placeholders for site user/domain).

## [0.12.1] - 2026-12-29

- Download work dir defaults to `/tmp/am-bot` (`$TMPDIR/am-bot`, overridable via `AM_BOT_WORKDIR`) instead of `<bot-dir>/.downloads`; isolated subdir keeps startup stale-job cleanup from touching other `/tmp` content.

## [0.12.0] - 2026-12-29

- Optional MySQL/MariaDB backend via `pymysql`: set `AM_BOT_DB_HOST`, `AM_BOT_DB_PORT`, `AM_BOT_DB_NAME`, `AM_BOT_DB_USER`, `AM_BOT_DB_PASSWORD` (env or `.env`); without a db name it falls back to SQLite `state/state.db`. Tables `settings(chat, lyrics, lang)` and `kv(k, v)` are created automatically. `.env` is now loaded before state/work paths so `.env` can configure them.

## [0.11.0] - 2026-12-29

- State moved from `settings.json` + `offset.txt` to SQLite (`state/state.db`, tables `settings` and `kv`); `AM_BOT_STATE_DIR` overrides the directory. Old JSON/text files are no longer read.

## [0.10.1] - 2026-12-29

- Blank line between search query header and numbered list (`pick` template, en + id).

## [0.10.0] - 2026-12-29

Numbered search results:

- Search replies are now an HTML numbered list of up to 10 items (`itunes_search(..., limit=10)` via new `search_items`) instead of inline buttons.
- Per-chat `PENDING` holds the last list; reply `1`, `1,3,5`, `1-7`, `4-9` (`parse_selection`) queues those items; out-of-range reply `❌ pick numbers between 1 and N` (localized).
- Removed `RESULTS` tokens, `search_keyboard`, the `am:` callback branch and the `expired` string.

## [0.9.1] - 2026-12-29

- Lyrics toggled only via `/lyric`: removed per-message `lyrics` / `no lyrics` keyword override (`split_query` now returns `(query, entity)` only) and help text mention.

## [0.9.0] - 2026-12-29

Remove inline menu:

- Dropped the 2×2 button menu (`menu_keyboard`) — help/start now show plain text; all actions live in commands (`/start`, `/help`, `/lyric`, `/lang`).
- Removed dead callbacks `toggle:lyrics`, `ask:search`, `ask:help`, `ask:lang` and unused `search_btn`/`help_btn`/`lang_btn` strings.
- Language picker keyboard stays (needed for first-run choice / `/lang`).

## [0.8.0] - 2026-12-29

Command menu rework:

- `setMyCommands` now lists `/start` (Start this bot), `/help` (Show help menu), `/lyric` (Toggle lyrics on/off), `/lang` (Change language).
- New handlers: `/lyric` flips the per-chat lyrics setting and replies with the updated menu; `/lang` resends the language picker; `/start` and `/help` send the help card with menu.
- Command matching strips `@botname` and lowercases; unknown `/commands` show help instead of searching.
- `/search` still works but is no longer listed; help footer updated to `/start · /help · /lyric · /lang`.

## [0.7.0] - 2026-12-29

UI polish (`rapikan tampilan`):

- Messages now use Telegram `parse_mode: HTML`: bold title, `<code>` examples instead of literal backticks, no link previews.
- All dynamic values (`url`, `query`, error text, filenames) HTML-escaped at call sites; buttons unaffected.
- Help text rewritten shorter/structured for en + id; new `lang_btn` label (`🌐 Language` / `🌐 Bahasa`).
- Menu keyboard is now a 2×2 grid: `[Search | Language]` / `[Lyrics toggle | Help]`.
- Search pick prompt no longer appends `(songs)`/`(albums)`; `<b>` around query.

## [0.6.0] - 2026-12-29

Security / robustness audit pass:

- Queue cap `MAX_QUEUE = 10` with localized "queue is full" reply (public bot spam / disk DoS guard).
- Job dir always removed in `finally`; stale `.downloads/*/*` cleaned at startup; oversized files no longer report server paths.
- `redact()` replaces the old `scrub()`: masks the bot token as well as the underlying tool name in all stdout logs and chat errors.
- `offset.txt` persists the getUpdates offset across restarts (no replay of old links); `edited_message` updates ignored.
- Search results validated to `https://music.apple.com/` before being stored for download.
- `AM_BOT_ALLOW` parse skips non-numeric entries instead of crashing.

## [0.5.0] - 2026-12-29

- Language select (🇮🇩 Indonesia / 🇬🇧 English) shown on first user contact; choice stored per chat in `settings.json` (`lang`), required before any command runs.
- All user-facing strings localized (`STRINGS` en/id): help, menu buttons, statuses, search, errors. `🌐 Language / Bahasa` button added to `/menu` and updates the help message in place.

## [0.4.0] - 2026-12-29

- Lyrics default ON. Per-chat toggle button `💬 Lyrics: ON/OFF` in /menu keyboard (callback `toggle:lyrics`, label edited in place), persisted in `settings.json` (gitignored).
- `no lyrics` / `lyrics` in a message overrides the setting for that request.

## [0.3.0] - 2026-12-29

- Menu: bot command list (`/search`, `/help`), `/start` help with inline keyboard, `/menu`.
- Search: `/search <name>` or plain text → iTunes Search API (songs; `album <name>` for albums) → inline keyboard of results, tap to download. `lyrics` word still honored.
- Callback query handling for result selection and menu buttons.

## [0.2.2] - 2026-12-29

- Status message stays static `⏳ downloading <url>` during download; removed the elapsed-seconds progress edits.

## [0.2.1] - 2026-12-29

- Hide gamdl branding from chat output: progress edits now show `⏳ downloading… Ns` instead of raw gamdl lines; error output scrubbed (`gamdl` → `bot`); help text updated.

## [0.2.0] - 2026-12-29

- Lyrics option: include the word `lyrics` in the message with the link to also upload lyric sidecars (`.lrc`/`.srt`/`.ttml`). Without it, `--no-lyrics-file` is still passed.

## [0.1.1] - 2026-12-29

- Bot left public: `AM_BOT_ALLOW` empty in `.env` (whitelist code kept, off by default).

## [0.1.0] - 2026-12-29

- Initial: Telegram bot wrapping `gamdl rip` — downloads Apple Music song/album/playlist/video links, uploads files to chat (sendAudio/sendVideo/sendDocument), 50MB cap, optional user whitelist, single-worker queue, per-job temp dirs.
- Self-check `check_bot.py` (multipart + upload routing vs local fake Bot API).
