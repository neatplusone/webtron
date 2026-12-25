# Webtron

Webtron watches product pages for you: paste a URL, **Auto-detect** finds the price, and when it
drops you get a push notification through ntfy, an email or a webhook. It also tracks content
changes on any page. Self-hosted: a Python backend (FastAPI + async SQLite) with a plain
HTML/CSS/JS frontend and no build step.

[![Webtron walkthrough video](docs/assets/walkthrough.jpg)](https://vidd.la/v/iwydWnxeYb)

▶ [Watch the walkthrough](https://vidd.la/v/iwydWnxeYb)

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# For Playwright (browser-based fetching):
playwright install chromium
# On a minimal server the browser also needs system libraries:
playwright install-deps chromium
```

## Configuration

```bash
cp .env.example .env
# Edit .env with your SMTP credentials, ntfy server, etc.
```

Key settings:
- `DATABASE_PATH` — SQLite database file (default: `data/tracker.db`)
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASS`, `SMTP_FROM` — email alerts
- `NTFY_SERVER` — ntfy push notification server (default: `https://ntfy.sh`)
- `WEBTRON_PASSWORD` — UI/API password; required, the server won't start without it
- `WEBTRON_AUTH_DISABLED=1` — run with no authentication instead (local, single-user use only)
- `WEBTRON_API_KEY` — optional `x-api-key` for scripts
- `WEBTRON_CORS_ORIGINS` — optional comma-separated origins allowed to call the API from other sites

### Fetching rules

Tracked URLs must be `http(s)` and resolve to public addresses: loopback, private LAN,
link-local and cloud-metadata addresses are refused, including via redirects, DNS
rebinding and anything a page loads in the headless browser. Alert targets (webhook,
ntfy, apprise) are not restricted, so self-hosted notification servers keep working.

A per-item proxy (`http://` or `socks5://`, optionally with `user:pass@`) may be on
your LAN or localhost. Webtron resolves the target itself, checks it, and asks the proxy
to connect to that IP, so `socks5h://` is treated like `socks5://` (names are resolved
locally, not by the proxy). Plain `http://` pages go through an HTTP proxy as a
`CONNECT` tunnel to port 80, which some proxies refuse by default.

## Running

```bash
uvicorn api:app --reload
```

Open http://localhost:8000 in your browser.

## Adding your first item

### Via the web UI

1. Click **+ Add Item**
2. Enter the product URL
3. Click **Auto-detect** to find the best fetcher/extractor
4. Set a check schedule (e.g. "Every hour")
5. Optionally add alert rules (ntfy, email, webhook)
6. Click **Create**
7. Click **Check now** to trigger the first check

### Via the API

```bash
# Create an item
curl -X POST http://localhost:8000/items \
  -H 'Content-Type: application/json' \
  -d '{"url": "https://example.com/product", "name": "My Product", "check_schedule": "0 */6 * * *"}'

# Trigger a check
curl -X POST http://localhost:8000/items/1/check

# View snapshots
curl http://localhost:8000/items/1/snapshots

# View price summary
curl http://localhost:8000/items/1/price-summary
```

## Automatic checks

An item is re-checked automatically only while it is active and has a schedule (a
5-field cron expression, evaluated in the server's timezone). Days of the week use
standard cron numbering: `0` and `7` are Sunday, `1` is Monday, so `0 9 * * 1-5` means
weekdays at 09:00. Schedules are saved with day names (`mon-fri`), so their meaning
can't shift. Earlier versions read weekday numbers APScheduler's way (`0` = Monday): on
first start after upgrading, those saved schedules keep running on the days they always
did, and the **Auto-refresh** page asks you per item whether to keep the old days or
switch to the standard reading. JSON exports from older versions are treated the same way
on import. Items without a schedule, including everything added through bulk URL
import, are only checked when you press **Check now**. After 10 failed checks in a row
(per-item `error_pause_threshold`), an item is paused automatically.

The **Auto-refresh** page lists what is on a schedule and when it runs next, what needs
attention (failing, auto-paused, invalid schedule) and what is manual only, with bulk
actions to set a schedule, pause, resume or check.

## Architecture

```
tracker/               Python package (core engine, standalone)
  core.py              Tracker facade — fetch → extract → diff → save
  db.py                All database access (async SQLite, WAL mode)
  models.py            Dataclasses: Item, Snapshot, FetchResult, etc.
  diff.py              Price and content comparison
  scheduler.py         APScheduler cron jobs
  digest.py            Weekly/monthly summary reports
  config.py            Centralized .env loading
  fetchers/            HTTP, Playwright, Shopify fetchers
  extractors/          LD+JSON, CSS selector, JSON path, Shopify
  alerts/              Rule evaluation, queue, delivery worker
    backends/          Webhook, ntfy, SMTP

api.py                 FastAPI thin wrapper over tracker/
frontend/              Plain HTML/CSS/JS (no build step)
  index.html           SPA shell with hash routing
  app.js               Views, forms, API integration
  chart.js             Reusable canvas price chart
  selector-picker.js   Visual CSS selector picker
  style.css            Styles
```

The engine (`tracker/`) is importable standalone:

```python
from tracker import Tracker

tracker = Tracker()
await tracker.start()
result = await tracker.check_item(1)
```

## API Endpoints

| Method | Path | Description |
|--------|------|-------------|
| GET | `/items` | List all items |
| POST | `/items` | Create item |
| GET | `/items/{id}` | Get item |
| PATCH | `/items/{id}` | Update item |
| DELETE | `/items/{id}` | Delete item |
| POST | `/items/{id}/check` | Trigger immediate check |
| POST | `/items/{id}/detect` | Auto-detect extractor |
| GET | `/items/{id}/snapshots` | Paginated snapshot history |
| GET | `/items/{id}/diff` | Last two snapshots diff |
| GET | `/items/{id}/price-summary` | Price range stats |
| POST | `/schedule/preview` | Preview cron schedule |
| GET | `/schedule/status` | Per-item auto-refresh state and next run |
| GET/PUT | `/items/{id}/alerts` | Alert rules |
| GET/PUT | `/items/{id}/digest` | Digest config |
| GET | `/alerts` | Alert history |
| POST | `/alerts/{id}/acknowledge` | Acknowledge alert |
| GET | `/queue` | Alert queue |
| GET | `/backends` | Available alert backends |
| GET | `/proxy?url=...` | Proxy for selector picker |

## Deploying

`ansible-deployment/` installs Webtron into a Debian LXC container (optionally creating it on
Proxmox first), with systemd, nginx in front and daily SQLite backups. See its
[README](ansible-deployment/README.md). The addresses in it are examples.

## License

MIT, see [LICENSE](LICENSE).
