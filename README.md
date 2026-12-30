# am-bot

Telegram bot that downloads Apple Music songs, albums, playlists and music videos with [gamdl](https://github.com/glomatico/gamdl).

## Setup

```sh
uv sync
cp example.env .env          # fill AM_BOT_TOKEN from @BotFather (+ optional AM_BOT_ALLOW user IDs)
uv run gamdl auth             # one-time Apple Account sign-in (saved in ~/.gamdl)
```

## Run

```sh
uv run python bot.py
```

Send the bot any `https://music.apple.com/...` link (song, album, playlist, music video). Downloads go to a temp job dir under `/tmp/am-bot/` (`$TMPDIR/am-bot`, overridable via `AM_BOT_WORKDIR`), each file is uploaded to the chat, then the temp dir is deleted. `.lrc` lyric files are included by default; toggle per chat with `/lyric`. **Bulk:** paste multiple Apple Music links in one message, or use `/bulk <links>`; up to 5 links per message, duplicates ignored. Queue limits: 25 jobs globally, 5 per user (queued + running).

No link? Send a song name (`About You 1975`) or `/search <name>` — bot queries the iTunes Search API and replies with a numbered list (up to 10); reply with `1`, `1,3,5` or `1-4` to download the picked items. Prefix `album ` to search albums instead (`album Random Access Memories`).

First contact shows a language picker (🇮🇩 Indonesia / 🇬🇧 English), saved per chat; change it later with `/lang`.

## Notes

- gamdl config lives in `~/.gamdl/config.yml`; codec priority there (`aac` default, set `alac`/`atmos` for lossless).
- Files over 50MB (Bot API limit) are not uploaded; job dirs are always deleted after the job.
- Jobs run one at a time in a single worker thread; queue is capped at 25 pending jobs globally and 5 per user (queued + running).
- `.env` holds the bot token and is gitignored — never commit it. Per-chat settings and poll offset live in SQLite at `state/state.db` by default (`AM_BOT_STATE_DIR` overrides the directory), or in MySQL/MariaDB when `AM_BOT_DB_NAME` plus `AM_BOT_DB_HOST`/`AM_BOT_DB_PORT`/`AM_BOT_DB_USER`/`AM_BOT_DB_PASSWORD` are set (tables auto-created).
- Check: `uv run python check_bot.py`

## Versioning

Bump `version` in `pyproject.toml` and add a dated entry to `CHANGELOG.md` on every change.
