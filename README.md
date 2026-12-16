<p align="center">
  <img src="assets/banner.png" alt="Spine - personal game collection tracker" width="100%">
</p>

# Spine

A personal game collection, backlog, and purchase tracker. Single-user, SQLite-backed, and designed to run locally or on a small home server and be reached over Tailscale.

## Features

- Backlog and Completed lists with capsule and table views, search, sorting, bulk actions, statistics, and inline editing of status, platform, play device, and time to beat.
- Libraries with collections, Purchases with spending statistics, Wishlists, and a Cart with a budget and checkout flow.
- Cover art from SteamGridDB, Steam, or IGDB; descriptions from Steam with a Wikipedia fallback.
- Steam wishlist sync (no Steam API key required).
- Time-to-beat lookup from HowLongToBeat in the game modal, plus a **Check HLTB** action on the Backlog that fills missing times for all backlog games while skipping ones already set.
- Long-running actions (Check HLTB, Sync Steam, Refresh prices) run as background jobs with a live progress modal showing step counts and status.
- Random game picker on Backlog and Libraries: animated spin, title, cover art, HLTB time, and Spin again.
- Cached best-price comparisons across Steam and GG.deals retail/keyshop prices on Steam-linked wishlist items, with a dedicated wishlist item modal.
- Installable PWA with Android/iOS icons, standalone display, and an offline fallback page.
- Responsive mobile layout, including capsule columns controlled by a slider.
- Sortable lists: Backlog and Completed by title, system, play device, status, or time to beat; Libraries by collection, system, status, or time; Purchases by title, price, store, purchase date, or time to beat; Wishlists by title, platform, status, best price, time, or added order; Cart by title, price, or platform.
- Wishlists have both capsule and table views, with sortable headers and bulk select actions.
- Cart has capsule and table views with a view toggle, capsule column slider, and bulk select.
- Purchases support multi-select in both capsule and table views, with a bulk Add to Backlog action.
- Wishlists include a Waitlist section; Steam items can be moved there from the item menu, modal, or bulk actions, and Waitlist rows are preserved by Steam sync. Games removed from the Steam wishlist are automatically moved to Waitlist during sync instead of being deleted, and reappearing Steam games are moved back out of Waitlist to Steam without duplication.
- Cart game count in the navigation tab, cart page title/header, checkout button, cart summary, and installed-PWA app badge.
- Cart queue and bundle add: queue several titles with individual prices/platforms before posting, or enter one bundle price and split it exactly across the listed games by cents.
- Self-hosted Nerd Font typography (Caskaydia Cove NF, Latin subset).
- Single SQLite database; no external services required to run.

## Requirements

- Python 3.10 or newer (the project is developed and deployed with 3.14).
- [uv](https://docs.astral.sh/uv/) for dependency and Python management.
- A `data/games.db` SQLite database. It is gitignored, so a fresh clone does not include it.

## Quick start

```bash
git clone https://github.com/leonas-stanis/Spine.git
cd Spine
uv sync --python 3.14
```

Put your database and optional alias files in `data/`:

```text
data/games.db            required
data/manual_aliases.csv  optional title aliases
data/source_aliases.csv  optional per-source aliases
```

Then create `.env` in the project root (gitignored):

```dotenv
# Optional: cover art
STEAMGRIDDB_API_KEY=your-steamgriddb-key
TWITCH_CLIENT_ID=your-twitch-client-id
TWITCH_CLIENT_SECRET=your-twitch-client-secret

# Optional: Steam wishlist sync (SteamID64 or custom profile name)
STEAM_ID=7656119xxxxxxxxxx

# Optional: GG.deals retail/keyshop prices (free personal-use API key)
GGDEALS_API_KEY=your-ggdeals-key
GGDEALS_REGION=eu
```

`env.py` loads `.env` with `setdefault`, so real environment variables take precedence.

Run the app:

```bash
uv run --python 3.14 python -m uvicorn app:app --host 127.0.0.1 --port 3000
```

Open http://127.0.0.1:3000.

For development, `uv run app.py` starts Uvicorn on port 8000 with reload enabled.

## Data, privacy, and backups

`data/`, `csv/`, and `.env` are gitignored. Keep them out of git; the repository is public and contains no personal data.

The SQLite database is the only place your collection lives. Back it up regularly:

```bash
mkdir -p ~/spine-backups
sqlite3 ~/Spine/data/games.db ".backup '$HOME/spine-backups/games-$(date +%F).db'"
```

Example daily backup script and cron entry:

```bash
mkdir -p ~/bin ~/spine-backups
cat > ~/bin/spine-backup.sh <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
mkdir -p "$HOME/spine-backups"
sqlite3 "$HOME/Spine/data/games.db" ".backup '$HOME/spine-backups/games-$(date +%F).db'"
find "$HOME/spine-backups" -name 'games-*.db' -mtime +30 -delete
EOF
chmod +x ~/bin/spine-backup.sh
crontab -e   # add: 15 3 * * * $HOME/bin/spine-backup.sh
```

SQLite is single-writer. Run one app process/worker; avoid `--workers` and never share the database over a network filesystem.

## Rebuilding the database from CSV exports

`scripts/import.py` rebuilds `data/games.db` from the CSV exports in `csv/` and `db/schema.sql`. It drops and recreates the tables, so back up the database first.

```bash
uv run --python 3.14 scripts/import.py
```

It expects `Backlog.csv`, `Completed.csv`, `Libraries.csv`, `Purchases.csv`, `Wishlists.csv`, and `Cart.csv` in `csv/`. The importer is tailored to this export format and validates known row counts; adjust `EXPECTED` and the mappings in the script when reusing it for different exports. It also writes `data/title-review.csv` with title-matching results for review.

## Integrations

All third-party requests happen server-side. API keys stay in `.env` and are never sent to the browser, and the app only sends the minimum data needed: game titles, Steam app ids, and your Steam id. Missing keys or network failures disable only the affected integration; the app keeps running. Changing a key or region requires a restart because `.env` is loaded at startup.

| Integration | Credentials | Used for | Limits and caching |
| --- | --- | --- | --- |
| SteamGridDB | `STEAMGRIDDB_API_KEY` | Preferred cover art and the cover picker | Bearer key; results cached in memory and saved covers in SQLite |
| Steam | None | Capsules, descriptions, wishlist sync, Steam prices | Keyless; 100 ids/request; 429 cooldown; TTL caches |
| IGDB via Twitch | `TWITCH_CLIENT_ID`, `TWITCH_CLIENT_SECRET` | Fallback covers | OAuth token cached; requests throttled to about 4/second |
| Wikipedia | None | Fallback descriptions | Direct page lookup, then search |
| HowLongToBeat | None | Time-to-beat lookup | `howlongtobeatpy`; 20-second timeout |
| GG.deals | `GGDEALS_API_KEY` | Retail, keyshop, and historical-low prices | 100 ids/request; 100 records/minute and 1000/hour |

### SteamGridDB

- Authenticates with `STEAMGRIDDB_API_KEY` as a Bearer token.
- Title lookup uses `/search/autocomplete/{title}` and picks the best fuzzy title match.
- Grids come from `/grids/game/{id}?types=static&nsfw=false&humor=false`, so only static, non-NSFW, non-humor images are considered.
- Portrait grids are preferred: height greater than width, at least 400 px wide, and an aspect ratio between 1.2 and 1.8. They are ranked by score, upvotes, downvotes, then resolution.
- The cover picker can search for a different SteamGridDB game and lists up to 48 portrait options.
- Selected covers are stored in `game_covers` or `wishlist_covers`, so the integration is not called again for that item.
- Results are also cached in memory per process. Clearing the cache requires a restart.
- Without the key, SteamGridDB is skipped and the Steam/IGDB fallbacks are used.

### Steam

Steam is used for more than covers:

- **Store search**: `/api/storesearch` resolves a title to a Steam app id.
- **Descriptions**: `/api/appdetails?appids={id}&l=english&cc=US` supplies the short or detailed description, stripped of HTML. Steam is tried first; Wikipedia is the fallback.
- **Title-based capsules**: store search resolves the app id, then the portrait capsule is tried from Steam's CDN: `library_600x900.jpg`, `library_600x900_2x.jpg`, then `header.jpg`. Each candidate is HEAD-checked before use.
- **App-id capsules**: synced wishlist items skip the title search and try the app-id capsule directly.
- **Wishlist**: `IWishlistService/GetWishlist/v1` returns app ids, priority, and date added. It is keyless but requires a public wishlist. Numeric 17-digit ids are used directly; custom profile names are resolved through `steamcommunity.com/id/{name}/?xml=1`.
- **Names and prices**: `IStoreBrowseService/GetItems/v1` accepts up to 100 app ids per request. It supplies names for wishlist sync and, when purchase options are requested, `best_purchase_option.final_price_in_cents`. Prices are converted to a decimal amount and paired with the region's currency.

Steam rate limiting is handled explicitly:

- A `429` response starts a Steam-wide cooldown that honors `Retry-After` (60 seconds if absent). Cached data still works during the cooldown; uncached Steam calls return a clear "try again in N seconds" error.
- Wishlist results are cached for 5 minutes, store-name lookups for 6 hours, and Steam prices for 1 minute. Repeated Sync Steam clicks and the Steam portion of price refreshes reuse those caches; GG.deals is still queried on each Refresh, subject to its limits.
- Descriptions and capsules are cached in memory per process. This means a wishlist change made on Steam may take up to 5 minutes to appear after a successful sync.

### IGDB via Twitch

- Exchanges `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` for an OAuth client-credentials token. The token is cached until shortly before expiry.
- Queries `POST /v4/games` with `search "{title}"; fields name,slug,cover.image_id; limit 5;`.
- Requests are throttled to roughly 4 per second (`0.26s` spacing).
- The best ranked match that has a cover is used; the image is requested at `t_cover_big_2x` with a `t_cover_big` thumbnail.
- IGDB is a fallback after SteamGridDB and Steam, not the primary source.
- Results are cached in memory per title.

### Wikipedia

- Tries `api/rest_v1/page/summary/{title}` first, rejecting disambiguation pages and articles whose description does not mention "game".
- If that fails, searches for `"{title} video game"` (8 results), ranks titles, and tries the top five summaries.
- HTML is stripped from the extract, and the article URL is returned alongside the description.
- Used only when Steam has no usable description. Results are cached in memory per title.

### HowLongToBeat

- Uses `howlongtobeatpy` (>=1.0.25; older versions fail HLTB's client challenge) and searches the canonical title asynchronously.
- Picks the highest-similarity result and exposes main story, main + extra, completionist, and all-styles times.
- Hours are converted to the nearest minute for storage; they are not rounded to whole hours.
- Fetches time out after 20 seconds, and successful lookups are cached in memory.
- No key is needed. The lookup is manual, from **Fetch HLTB** in the game modal.
- The Backlog **Check HLTB** button scans every backlog game with a missing time, skips already-filled entries, looks up missing titles sequentially with a short pause, stores the main-story time, and reports filled/already-set/not-found/error counts.
- HLTB is scraped by the library, so a markup change on the site can require a dependency update.

### GG.deals

- Requires `GGDEALS_API_KEY`, generated in the GG.deals account settings. The API is free for personal use with attribution.
- Calls `GET /v1/prices/by-steam-app-id/?ids=...&key=...&region=...` with at most 100 ids per request.
- `GGDEALS_REGION` defaults to `eu`. Valid values are `au, be, br, ca, ch, de, dk, es, eu, fi, fr, gb, ie, it, nl, no, pl, se, us`. The same region selects the Steam country/currency used for the comparison.
- Response fields used: `currentRetail`, `currentKeyshops`, `historicalRetail`, `historicalKeyshops`, and `currency`. A null entry means GG.deals has no listing for that app id.
- Limits are 100 records per minute and 1000 per hour; every requested id counts against the limit. A `429` surfaces GG.deals' message and leaves existing cached prices intact.
- Prices and timestamps are stored in `wishlist_prices`. Refreshes are manual, and the next refresh prioritizes items with no price or the oldest `fetched_at`.
- Without the key, Refresh prices still fetches Steam prices. Existing cached GG.deals fields remain visible until overwritten, but no new GG.deals data or attribution is added.
- Attribution is shown on the Wishlists page and in the wishlist item modal.

### Steam wishlist sync

1. Resolve `STEAM_ID` (SteamID64 or custom profile name).
2. Fetch the public wishlist from Steam (cached 5 minutes).
3. Resolve names for the app ids in batches of 100 (cached 6 hours).
4. Add new items, link matching games, and store the Steam app id on existing manual Steam entries.
5. Remove only rows that have a Steam app id and are no longer present on the wishlist. Manual entries and the Switch 2 list are untouched.
6. Refuse to remove anything if Steam returns an empty or private wishlist.

The sync is idempotent and safe to repeat. Cover lookups use the exact Steam app id when one is stored.

### Wishlist price flow

1. Sync Steam so wishlist items have app ids.
2. Refresh prices:
   - Steam's batch store endpoint supplies the current Steam price.
   - GG.deals supplies retail, keyshop, and historical lows when a key is configured.
3. The lowest current comparable price is displayed on the capsule: Steam-best gets `ST`, keyshop-best gets `KS`, and retail-best has no marker.
4. The wishlist item modal shows the full breakdown and links to the winning store.
5. Moving an item to the cart copies that lowest cached price into the cart and opens the Cart page.

Only the app ids and titles are sent to these services; collection status, notes, purchases, and the rest of the database stay local.

### Caching, limits, and failure behavior

- In-memory caches: SteamGridDB, IGDB, Steam capsules/descriptions, and HLTB results are cached per process. Steam wishlist (5 min), store names (6 h), and Steam prices (1 min) use TTL caches.
- Database caches: `game_covers`, `wishlist_covers`, and `wishlist_prices` persist across restarts.
- HTTP timeouts: general JSON requests use 12 seconds, Steam text/profile requests 15 seconds, GG.deals 15 seconds, and HowLongToBeat 20 seconds.
- A missing key returns a `missing-key` result for that feature and is rendered as an inline message; it never prevents the app from starting.
- Integration errors are reported inline on the relevant page or modal. A Steam `429` is reported with the cooldown time, a GG.deals `429` with its own message, and partial failures (for example, Steam succeeded but GG.deals failed) keep the successful data.
- The browser never calls these APIs directly. Service-worker/offline behavior only affects static assets and the offline shell.

## PWA and mobile

The app ships `static/manifest.webmanifest`, a service worker at `/sw.js`, maskable and monochrome Android icons, and an Apple touch icon.

- Install via Chrome/Edge **Install app** or Android/iOS **Add to Home screen**. Installation requires HTTPS (or localhost), so it works through Tailscale Serve.
- The app opens standalone at `/backlog`.
- Offline support is an app-shell fallback only: navigations are network-first, static assets are cached, and personal pages/data are not cached. Offline visitors see `static/offline.html`.
- After changing icons or the manifest, remove and re-add the home-screen shortcut; launchers cache shortcut icons.
- Service worker updates are applied automatically; if an asset looks stale, reload once.

## Typography

The UI uses a self-hosted, Latin-subset **Caskaydia Cove Nerd Font** (`static/fonts/`, about 42 KB per weight as WOFF2) with preloaded regular, semibold, and bold faces. Nerd Font icon glyphs are excluded because the web UI does not use them. The font is licensed under the SIL Open Font License; see `static/fonts/LICENSE-CaskaydiaCove.txt`.

The old UI used the system sans-serif stack, so the font can be swapped by editing the `@font-face` rules and `font-family` at the top of `static/style.css`.

## Self-hosting on a Raspberry Pi with Tailscale

These steps assume 64-bit Raspberry Pi OS and a user named `<user>` with a home directory at `/home/<user>`.

### 1. Install prerequisites

```bash
sudo apt update
sudo apt install -y git curl sqlite3 openssh-server
sudo systemctl enable --now ssh
curl -LsSf https://astral.sh/uv/install.sh | sh
curl -fsSL https://tailscale.com/install.sh | sh
```

Reopen the shell so `uv` is on `PATH`.

### 2. Clone and install

```bash
git clone https://github.com/leonas-stanis/Spine.git ~/Spine
cd ~/Spine
uv sync --python 3.14
```

### 3. Copy your private data

The clone has no database or `.env`. From the machine that has them:

```bash
scp -r ./data <user>@<pi-host>:~/Spine/
scp ./.env <user>@<pi-host>:~/Spine/.env
```

Then on the Pi:

```bash
chmod 600 ~/Spine/.env
ls -l ~/Spine/data/games.db
```

### 4. Smoke test

```bash
cd ~/Spine
uv run --python 3.14 python -m uvicorn app:app --host 127.0.0.1 --port 3000
curl -I http://127.0.0.1:3000/backlog
```

Stop the test with Ctrl+C.

### 5. Run it as a service

Create `/etc/systemd/system/spine.service`, replacing `<user>`:

```ini
[Unit]
Description=Spine
After=network-online.target
Wants=network-online.target

[Service]
User=<user>
WorkingDirectory=/home/<user>/Spine
ExecStart=/home/<user>/Spine/.venv/bin/python -m uvicorn app:app --host 127.0.0.1 --port 3000
Restart=on-failure
RestartSec=3

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now spine
sudo systemctl status spine --no-pager
```

### 6. Expose it on your tailnet

```bash
sudo tailscale up
sudo tailscale serve --bg 3000
tailscale serve status
```

Enable **MagicDNS** and **HTTPS Certificates** in the Tailscale admin console if prompted. The URL will look like `https://<host>.<tailnet>.ts.net`.

Use `serve`, not `funnel`: the app has no authentication and should stay tailnet-only. Binding Uvicorn to `127.0.0.1` also keeps it off the LAN.

If HTTPS is not available, serve plain HTTP on port 80 instead:

```bash
sudo tailscale serve --bg --http=80 3000
```

### 7. Verify

```bash
curl -I http://127.0.0.1:3000/backlog
curl -I https://<host>.<tailnet>.ts.net/backlog
```

Open the HTTPS URL from any device on the tailnet. Install the PWA from that URL.

### 8. Update

```bash
cd ~/Spine
git pull
uv sync --python 3.14
sudo systemctl restart spine
```

`data/` and `.env` are ignored, so updates do not overwrite them. Schema changes are applied automatically on the next database connection.

## Project layout

```text
app.py               Starlette app and routes
config.py            Paths, templates, enums, database location
database.py          Schema migrations, queries, form persistence
views_*.py           Page and API handlers
forms.py             Form context builders
integrations.py      SteamGridDB, Steam, IGDB, Wikipedia integrations
game_titles.py       Title normalization and platform/store mappings
web.py, validation.py, env.py
templates/           Jinja templates
static/              CSS, JS, fonts, icons, manifest, service worker, offline page
db/schema.sql        Base schema
scripts/import.py    CSV importer that rebuilds the database
data/                Database and aliases (gitignored)
csv/                 Source CSV exports (gitignored)
```

## Troubleshooting

- **App exits with a missing database:** `data/games.db` is required and gitignored. Restore a backup or run the importer with your CSVs.
- **No cover art or descriptions:** set `STEAMGRIDDB_API_KEY` and/or `TWITCH_CLIENT_ID` + `TWITCH_CLIENT_SECRET`, then restart.
- **No Sync Steam button:** set `STEAM_ID` in `.env` and restart. Make sure the Steam wishlist is public and not empty.
- **No wishlist prices:** run **Sync Steam** so items have Steam app ids, then **Refresh prices**. Steam prices work without a key; set `GGDEALS_API_KEY` for retail/keyshop comparisons. A `429` means the GG.deals 100-per-minute limit was reached; wait a minute and refresh the next batch.
- **Steam 429:** Steam is rate limiting requests. Wait a minute and retry; wishlist results (5 min), names (6 h), and prices (1 min) are cached, and a 429 starts a 60-second (or `Retry-After`) cooldown so repeated clicks do not hammer Steam.
- **Tailscale shows 502:** the app is not running. Check `systemctl status spine` and `journalctl -u spine -n 50`.
- **HTTPS/certificate errors:** enable MagicDNS and HTTPS certificates in Tailscale, or use `tailscale serve --bg --http=80 3000`.
- **Old PWA icon:** remove the home-screen shortcut, reload the site, and add it again.
- **Port 3000 already in use:** change the Uvicorn port and the `tailscale serve` target together.
- **Permission errors on data or `.env`:** ensure they are owned by the service user and `.env` is mode 600.

## Security notes

There is no authentication in the app. Keep it on your tailnet behind `tailscale serve` (or a trusted reverse proxy with auth) and never publish it with `tailscale funnel`. Treat the database and CSV exports as personal data.

## Credits

Cover art and metadata from SteamGridDB, Steam, IGDB, and Wikipedia; completion times from HowLongToBeat; prices from Steam and GG.deals. Built with Starlette, Uvicorn, Jinja, and SQLite. Typography: Caskaydia Cove Nerd Font (SIL OFL 1.1), subset for the web.
