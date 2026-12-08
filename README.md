# Spine

A personal game collection, backlog, and purchase tracker.

## Commands to use

Git:
git status
git add .
git commit -m "Describe the change"
git push

Running Spine:
uv run app.py
uv run --python 3.14 python -m uvicorn app:app --host 127.0.0.1 --port 3000
http://127.0.0.1:3000
uv run --python 3.14 python -m uvicorn app:app --host localhost --port 3000
http://localhost:3000

Cover art uses SteamGridDB first, then Steam CDN capsules, then IGDB. Put
the credentials in `.env` in the project root:

STEAMGRIDDB_API_KEY=your-key
TWITCH_CLIENT_ID=your-twitch-client-id
TWITCH_CLIENT_SECRET=your-twitch-client-secret

The `.env` file is gitignored. Existing environment variables take precedence.

Game descriptions use Steam when available and fall back to Wikipedia for non-Steam titles.