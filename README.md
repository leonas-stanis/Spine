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
- Time-to-beat lookup from HowLongToBeat in the game modal.
- Cached best-price comparisons across Steam and GG.deals retail/keyshop prices on Steam-linked wishlist items, with a dedicated wishlist item modal.
- Installable PWA with Android/iOS icons, standalone display, and an offline fallback page.
- Responsive mobile layout, including capsule columns controlled by a slider.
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

### Covers and descriptions

- Covers: SteamGridDB first (when `STEAMGRIDDB_API_KEY` is set), then Steam CDN capsules, then IGDB (when `TWITCH_CLIENT_ID` and `TWITCH_CLIENT_SECRET` are set).
- Descriptions: Steam when available, with Wikipedia as a fallback for non-Steam titles.
- Missing keys do not stop the app; only the related integration is unavailable.

### Steam wishlist sync

Set `STEAM_ID` to a 17-digit SteamID64 or a custom profile name, and make the Steam wishlist public. Restart the app; a **Sync Steam** button appears on the Wishlists page.

The sync:

- Adds new Steam wishlist items and links them to existing games when titles match.
- Matches existing manual Steam wishlist entries by title and stores their Steam app id.
- Removes only items that have a stored Steam app id and are no longer on the wishlist. Manual entries and the Switch 2 list are left alone.
- Refuses to remove anything when Steam returns an empty or private wishlist.
- Uses Steam's official, keyless wishlist and store-browse endpoints in batches of 100, so large wishlists sync in a few seconds.
- Loads synced covers from the exact Steam app id when the cover is requested.

The sync is idempotent; running it repeatedly is safe.

### HowLongToBeat

Open a game's detail modal, and use **Fetch HLTB** next to **Time to beat**. It searches HowLongToBeat for the canonical title, fills the main story time, and offers main story, main + extra, completionist, and all-styles options as clickable values. Save the form to store the chosen time. No API key is needed, but the Pi needs internet access to reach HowLongToBeat; lookups time out after 20 seconds.

### Wishlist prices (Steam + GG.deals)

Only Steam-linked wishlist items can have prices, so run **Sync Steam** first. Then use **Refresh prices** on the Wishlists page.

- **Steam is checked on every refresh** using Steam's store-browse endpoint; no key is needed for this.
- **GG.deals is optional.** Set `GGDEALS_API_KEY` to add official-retail, keyshop, and historical-low prices. `GGDEALS_REGION` is optional and defaults to `eu`; valid regions are `au, be, br, ca, ch, de, dk, es, eu, fi, fr, gb, ie, it, nl, no, pl, se, us`. It also selects the Steam country/currency for the comparison.
- The capsule shows the lowest current price across Steam, GG.deals retail, and GG.deals keyshops. `ST` marks a Steam-best price, `KS` marks a keyshop-best price, and the badge links to the winning store.
- Hovering shows every current source plus historical lows.
- Clicking a wishlist capsule opens a **wishlist item modal** with the cover, platform, Steam app link, price breakdown, historical lows, last update, and edit/move-to-cart actions. Linked games also get an "Open game details" button.
- Prices are cached in `wishlist_prices`; refresh is manual so page loads never hit the APIs.
- Each refresh checks at most 100 IDs. GG.deals allows 100 records per minute and 1000 per hour, so with more than 100 Steam-linked items, wait a minute and refresh the next batch.
- Steam and GG.deals attribution is shown on the Wishlists page and in the item modal.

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
- **Tailscale shows 502:** the app is not running. Check `systemctl status spine` and `journalctl -u spine -n 50`.
- **HTTPS/certificate errors:** enable MagicDNS and HTTPS certificates in Tailscale, or use `tailscale serve --bg --http=80 3000`.
- **Old PWA icon:** remove the home-screen shortcut, reload the site, and add it again.
- **Port 3000 already in use:** change the Uvicorn port and the `tailscale serve` target together.
- **Permission errors on data or `.env`:** ensure they are owned by the service user and `.env` is mode 600.

## Security notes

There is no authentication in the app. Keep it on your tailnet behind `tailscale serve` (or a trusted reverse proxy with auth) and never publish it with `tailscale funnel`. Treat the database and CSV exports as personal data.

## Credits

Cover art and metadata from SteamGridDB, Steam, IGDB, and Wikipedia; completion times from HowLongToBeat; prices from Steam and GG.deals. Built with Starlette, Uvicorn, Jinja, and SQLite. Typography: Caskaydia Cove Nerd Font (SIL OFL 1.1), subset for the web.
