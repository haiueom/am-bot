# am-bot

Telegram bot that downloads Apple Music songs, albums, playlists and music videos with [gamdl](https://github.com/glomatico/gamdl).

## Setup

```sh
uv sync
cp .env.example .env          # fill AM_BOT_TOKEN from @BotFather (+ optional AM_BOT_ALLOW user IDs)
uv run gamdl auth             # one-time Apple Account sign-in (saved in ~/.gamdl)
```

## Run

```sh
uv run python bot.py
```

Send the bot any `https://music.apple.com/...` link (song, album, playlist, music video). Downloads go to a temp job dir (`.downloads/`), each file is uploaded to the chat, then the temp dir is deleted. Include the word `lyrics` in the message to get `.lrc` lyric files uploaded too.

## Notes

- gamdl config lives in `~/.gamdl/config.yml`; codec priority there (`aac` default, set `alac`/`atmos` for lossless).
- Files over 50MB (Bot API limit) are not uploaded; the path is reported and the file kept under `.downloads/`.
- Jobs run one at a time in a single worker thread.
- Check: `uv run python check_bot.py`

## Versioning

Bump `version` in `pyproject.toml` and add a dated entry to `CHANGELOG.md` on every change.
