# AGENTS.md

- Use `uv` for everything (`uv sync`, `uv run python ...`, `uv run gamdl ...`). Never system python/pip.
- Version lives in `pyproject.toml`; bump it and add a dated `CHANGELOG.md` entry on every change.
- Keep the bot stdlib-only (raw Bot API) beyond the `gamdl` and `pymysql` dependencies.
- Check: `uv run python check_bot.py`.
