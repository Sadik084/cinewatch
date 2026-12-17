# CineWatch

CineWatch is a small self-hosted seat watcher I made for Avengers: Doomsday at Star Cineplex, Bashundhara City in Dhaka. It keeps an eye on the public kichole.com seat map, scores every seat based on where it actually sits in the hall, shows everything on a live web dashboard, and sends alerts to Discord, Telegram or ntfy when a decent block of seats opens up.

The default watch is Avengers: Doomsday at Bashundhara City on 18 and 19 December 2026 for 3 adjacent seats. All of that can be changed from the dashboard.

CineWatch is read-only. It only calls public GET endpoints on kichole.com and never signs in, holds or books anything. Holding a seat needs a signed in kichole account and a Turnstile token anyway, so the app just watches and pings you. You open the seat page and grab the tickets yourself.

## What it does

- Polls the movie's full schedule, not just the next two days, so shows for 19 December are picked up as soon as kichole creates them.
- Looks for adjacent seat blocks in the same row, with an optional gap limit and a required number of seats.
- Scores every seat and every candidate block from 0 to 100 using the hall geometry.
- Predicts "almost there" moments: if a seat next to your open seats is locked and its hold is about to expire, you get a heads up first.
- Watches the virtual waiting room and tells you when it opens or closes.
- Sends alerts to Discord, Telegram and ntfy. Each channel can pick which event types it wants.
- Has a password protected dashboard with a live seat map, activity feed, delivery log and settings.
- Shows every time on a 12-hour clock in Bangladesh time (Asia/Dhaka, GMT+6), no matter where the browser or server is.

## How seats are scored

The analyzer in `core/analyzer.py` scores every seat and candidate block from 0 to 100 using the layout of the hall:

- Rows are read in the venue's screen-to-back order, with row A closest to the screen. Special bands such as the Semi Recliner row E remain in their actual position on the map.
- Depth is weighted heavily. The sweet spot is roughly 55 to 78 percent of the way back from the screen, which corresponds to rows H, J and K in a 13 row hall. Rows near the screen carry notes such as "too close to the screen" or "near the front of the hall", and rows at the very back receive a small penalty.
- Centring is measured from the full hall's centre column rather than the middle of each row. A seat is labelled "hall center" only when it is on the screen's centre line, and "near hall center" when it is within about a quarter of the hall's half width. Seats well off to the sides carry a warning.
- Aisle seats receive a small bonus. Preferred rows and preferred seat categories add a bonus as well. A preferred row overrides the depth penalty.
- Wheelchair spaces are excluded from regular adjacent blocks.
- Every seat on the map has a quality score and short notes in its tooltip. The open seats list, best block, near-miss predictions and hit alerts all use the same scores and notes.

A front row centre block scores low and includes warnings. It ranks higher only when that row is marked as preferred or when no better option exists.

## Setting it up

You need Python 3.14 and the three packages in `requirements.txt`:

```
pip install -r requirements.txt
```

Then run it on Windows:

```
py -3.14 main.py
```

or double click `start.bat`, which starts the server and opens the dashboard in your browser.

Open <http://127.0.0.1:26050> on the same PC. From a phone or another machine on your network use `http://<your-pc-ip>:26050`. The server listens on `0.0.0.0` by default, so you may need to allow Python through Windows Firewall the first time.

Optional environment variables:

- `CINEWATCH_HOST` (default `0.0.0.0`)
- `CINEWATCH_PORT` (default `26050`)
- `CINEWATCH_PASSWORD` (used only when there is no `data/auth.json` yet)

## Login

The first run creates the dashboard password `changeme`. Change it in Watch Config under Dashboard password, or set `CINEWATCH_PASSWORD` before the first run.

"Remember me" is on by default on the login screen and keeps that browser signed in for 30 days with an HttpOnly cookie. Leave it unchecked if you would rather be signed out when the browser closes. The Log out button in the top bar ends the session.

Only a salted PBKDF2 hash of the password is stored, in `data/auth.json`. Changing the password signs out other browsers and leaves the current one signed in. Five wrong tries from the same address trigger a temporary lockout that gets longer each time.

Forgot the password? Stop the server, delete `data/auth.json` and start it again. It will use `CINEWATCH_PASSWORD` if that is set, or fall back to `changeme`.

## Settings

Everything is edited in the dashboard and saved to `data/config.json`.

- Watch Config: movie and venues, target dates, seats needed, adjacency, max gap, formats, showtime window, preferred and avoided rows and categories, polling interval, confirmation scans, alert cooldown, look-ahead window, queue monitoring, new show alerts and the dashboard password.
- Notifications: Discord webhook URL and sender name, Telegram bot token and chat ID, ntfy server, topic, optional token, priority and tags.

The showtime window uses 12-hour pickers with AM/PM and stores the value internally as 24-hour time, so "4:50 PM" is saved as `16:50` for the API calls.

### Notifications

- Discord: Server Settings, Integrations, Webhooks, New Webhook, then copy the webhook URL.
- Telegram: create a bot with @BotFather, send it a message, get your chat ID from `getUpdates` or a bot like @userinfobot, then paste the token and chat ID.
- ntfy: subscribe to a topic in the ntfy app or on `https://ntfy.sh/<topic>`. Use a hard to guess topic name on the public server, or point it at your own ntfy server and add a token if the topic is protected.

Every channel has a "Send test" button that uses the values currently in the form, even if you have not saved yet.

## HTTP API

You can drive CineWatch from scripts if you want. Log in with `POST /api/auth/login` using `{ "password": "...", "remember": true }`. That sets the `cw_session` cookie which every other endpoint needs.

- `POST /api/auth/logout`
- `GET /api/auth/session`
- `POST /api/auth/change-password` with `{ "current_password": "...", "new_password": "..." }`
- `GET /api/dashboard`
- `GET /api/status`
- `GET /api/config` and `PUT /api/config`
- `POST /api/watch/start`, `/api/watch/stop`, `/api/watch/run-now`
- `POST /api/notifications/test`
- `POST /api/events/clear`
- `GET /api/events/stream` (server sent events for live updates)
- `GET /api/catalog/movies` and `/api/catalog/venues`

Interactive docs are at `/api/docs` once you are signed in.

## Project layout

```
main.py                FastAPI app, auth gate, static files, SSE, catalog proxy
core/auth.py           password hashing, signed session cookies, remember me, throttling
core/config.py         config models, defaults, JSON storage
core/api_client.py     async httpx client for the public kichole API
core/analyzer.py       seat scoring, hall geometry, blocks, near misses, seat grid
core/timefmt.py        12-hour Dhaka time helpers
core/monitor.py        polling loop, change detection, alerts, cooldowns, state
core/notifier.py       Discord, Telegram and ntfy payloads plus delivery
static/index.html      dashboard shell
static/login.html      login page
static/styles.css      styles
static/js/             util, overview, config, notify, activity, main
requirements.txt       fastapi, uvicorn, httpx
start.bat              Windows launcher
```

The `data` folder is created on first run and is not in git. It holds `config.json`, `auth.json` and `runtime.json` (events, delivery log, alert state), so treat it as private.

## Notes and limits

- Hold locking needs a signed in kichole account and a Cloudflare Turnstile token. Holds last about 2 minutes, so keep a signed in browser tab handy and act on the alert quickly.
- Seats flicker in and out as other people hold and release them. Alerts wait for a couple of confirm scans and then cool down per show so your channels do not get spammed.
- Prices come from kichole in paisa and are shown in BDT. "Blocked" seats are never counted as available.
- The dashboard is plain HTTP. It is fine on your own PC or a trusted LAN. If you expose it to the internet, put it behind HTTPS, for example with a reverse proxy.
- kichole's API is unofficial and can change without notice. If endpoints move, the base URLs are editable under Advanced in Watch Config.

Made using DeepSeek V4.1 Flash 1214.
