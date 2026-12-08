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
STEAM_ID=7656119xxxxxxxxxx

The `.env` file is gitignored. Existing environment variables take precedence.

Game descriptions use Steam when available and fall back to Wikipedia for non-Steam titles.

## Steam wishlist sync

Set `STEAM_ID` in `.env` to your 17-digit SteamID64 or your custom profile name. Your Steam wishlist must be public. A **Sync Steam** button then appears on the Wishlists page.

The sync adds new wishlist items, links existing Steam entries by game title, and removes items that were imported from Steam and later removed from the wishlist. It only deletes rows with a stored Steam app id, so manually added wishlist entries and the Switch 2 list are left alone.
