# Secretari backend

Shared FastAPI backend for the iOS app in this repository and the Android app in
`Seretari-kt`. All existing `/secretari` HTTP endpoints and the WebSocket envelope
remain available. The backend was imported from `FastAPI-Langchain-OpenAPI`, branch
`Secretari`, commit `2bbd8a413991fc140eef9df2dfbf4b08747334c7`.

## Structure

- `fastapi_app.py`: application factory, startup/shutdown, health and readiness.
- `routes/api.py`, `routes/websocket.py`: mobile HTTP and WebSocket transports.
- `routes/dependencies.py`, `services/auth.py`: account/JWT authentication.
- `runtime_config.py`: validated settings and process-only credentials.
- `services/runtime.py`: owned resources, settings refresh, serialized storage work.
- `services/llm.py`: LiteLLM streaming, text splitting, allowances and accounting.
- `services/usage.py`, `manage.py`: private usage ledger and read-only summaries.
- `services/apple_notifications.py`: shared Apple production/sandbox verification.
- `leither_api.py`, `leither_detector.py`: existing storage schema and RPC discovery.
- `utilities.py`, `pet_hash.py`: compatible account models and password hash format.
- `public/`, `CA/`: web pages and Apple public root certificates.

Imports do not read credentials, open private signing keys, connect to Leither,
or start scheduler threads. A single ASGI lifespan initializes and closes resources.
Blocking Leither calls and SQLite writes share one dedicated worker thread, keeping
the event loop available and avoiding concurrent access to the same RPC client.
Run **one API worker**: account request locks and lifecycle ownership are per process.

## Local setup

Use Python 3.12 or a compatible supported Python version. Recreate the virtual
environment if its interpreter is removed or replaced; virtual environments are
not portable across Python installations or server upgrades.

```bash
cd server
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp env.example .env
```

Keep existing non-secret `.env` values if already configured. Product IDs, prices,
signup credit and the billing multiplier must match production.

Supply `OPENAI_API_KEY` and `JWT_SECRET_KEY` through the process environment. They
are never loaded from `.env`. For interactive zsh/bash startup, read the OpenAI key
without echo or shell-history exposure:

```bash
printf 'OpenAI API key: '
read -rs OPENAI_API_KEY
printf '\n'
export OPENAI_API_KEY
export JWT_SECRET_KEY="$(openssl rand -hex 32)"
python app.py
```

A new JWT signing key invalidates existing tokens: clients must sign in again.
The previously embedded JWT secret has been removed from source. To retain existing
sessions during a controlled migration, use the current production signing value
in the service environment instead of generating a new one. The token format and
480-week lifetime are retained for compatibility.

The launcher listens on **127.0.0.1:8057**. Direct ASGI startup is also supported:

```bash
python -m uvicorn fastapi_app:app --host 127.0.0.1 --port 8057 --workers 1 --no-proxy-headers --no-access-log
```

Access logging is disabled because the published clients send JWTs in WebSocket
query strings. Application logs contain request IDs and error classes, not tokens,
API keys, passwords, account objects, transcripts or generated text.

Leither must expose its Hprose `/webapi/` endpoint locally. The default is
**`LEITHER_PORT=auto`**: every server startup inspects local TCP listeners using
`ss` or `netstat`, prioritizes processes named Leither, and verifies the required
Leither RPC methods. There is no fixed port or port-range assumption. The current
production endpoint was discovered on port 8088; that value is not pinned.
The backend checks connectivity every minute and rediscovers the service if its
port changes. An explicit numeric `LEITHER_PORT` remains available for hosts with
multiple Leither instances and must point to a healthy compatible RPC service.
Apple notification verification uses public certificates in `CA/`; it does not
need the private App Store API signing key just to verify incoming notifications.

## Model configuration without restarts

The default is **`gpt-6.2-sol`**, with medium reasoning effort. GPT-6.2 Sol belongs
to OpenAI's latest model family and offers lower cost than Astra. See the official
[GPT-6.2 migration guide](https://developers.openai.com/api/docs/guides/latest-model).
Modern OpenAI models omit the old client `temperature` parameter when unsupported.

`CURRENT_LLM_MODEL` in the process environment supplies the startup default.
The file selected by `MODEL_CONFIG_FILE` is reread every **5 seconds** and its
`CURRENT_LLM_MODEL` overrides that default. Without `MODEL_CONFIG_FILE`, the watched
file is `server/.env`. A separate file keeps live model changes away from secrets:

```dotenv
CURRENT_LLM_MODEL=gpt-6.2-sol
LLM_REASONING_EFFORT=medium
```

Only these non-secret model settings are read from that file. Saving a valid edit
updates subsequent requests; in-flight requests finish using their initial model
and record that same model in the usage ledger. An invalid edit retains the last
valid settings and logs an error class. Set `SETTINGS_REFRESH_SECONDS` to change
the polling interval. Keep model pricing support current in LiteLLM when adopting
a model released after the installed library version.

Changing a systemd environment file does **not** modify an existing process's
environment. The watched model file is the path for automatic model changes;
changing API keys or startup paths still requires a service restart.

Other settings from optional `server/.env` retain process-environment precedence:

| Setting | Purpose |
| --- | --- |
| `OPENAI_API_KEY`, `JWT_SECRET_KEY` | Required credentials, process environment only |
| `OPENAI_KEY_LABEL` | Non-secret deployment/key label attached to usage records |
| `SETTINGS_FILE` | Optional application settings path; defaults to `server/.env` |
| `MODEL_CONFIG_FILE` | Non-secret model file, startup environment setting |
| `CURRENT_LLM_MODEL`, `LLM_REASONING_EFFORT` | Live model choice and reasoning effort |
| `SERVER_MAINTENANCE` | Live maintenance flag; legacy `SERVER_MAINTENCE` is accepted |
| `SECRETARI_PRODUCT_ID_IOS` | Published product JSON, including `ver0.productIDs` |
| `SIGNUP_BONUS`, `COST_EFFICIENCY` | Initial balance and billing multiplier |
| `MINIMUM_BALANCE`, `MONTHLY_USAGE_LIMIT` | Defaults: 0.1 and 15 USD |
| `NOTICE` | HTML returned to mobile clients |
| `LEITHER_PORT` | `auto` by default; optional numeric override |
| `USAGE_DATABASE` | Ledger path; defaults to `server/.data/usage.sqlite3` |
| `USAGE_STORE_CLIENT_IP` | Defaults to false; raw IP collection is opt-in |

## Usage visibility

Each authenticated AI request records a server request ID, UTC timestamps, account
and device identity, inferred client platform, provider/model, prompt type, input
length, status, error class, duration, provider token counts, provider completion
ID, key label, estimated provider cost, and billed cost. Partial streams are
accounted for when the provider supplies usable usage information. Account billing
is persisted before the final result is delivered. The ledger and Leither are
separate stores; a crash between their writes requires reconciliation rather than
an assumption of transactional consistency.

Country is recorded only when Cloudflare supplies `CF-IPCountry` through the local
proxy. Missing or untrusted location is stored as unknown; country is approximate
network geography, not proof of a person's location. Keep Uvicorn proxy-header
handling disabled so the metadata reader can verify the actual loopback peer.
Raw IP storage is off by default. Request metadata is retained for 90 days;
opt-in raw IP values are cleared after 7 days. No prompts, transcripts, responses,
credentials or raw user-agent strings are stored in this ledger.

Read summaries over SSH; there is no public analytics endpoint:

```bash
python manage.py usage --database /var/lib/secretari/usage.sqlite3
python manage.py usage --database /var/lib/secretari/usage.sqlite3 --since 2026-12-01
```

The command opens SQLite read-only and does not require credentials or start the
API. It reports account totals, request outcomes, platforms, countries, tokens,
and provider/billed costs. It cannot reconstruct events before collection started.
Anonymous device accounts do not establish a person's real identity. Requests
made directly with a leaked key outside this backend will not appear in its ledger;
compare provider usage for a dedicated Secretari key/project with backend totals.

The existing client subscription flag remains part of the legacy allowance flow.
Server-side entitlement verification and distributed billing transactions are
separate follow-up work; this refactor does not establish those guarantees.

## Production deployment

Cloudflare currently routes `secretari.leither.uk` through the `secretari` tunnel
on **minipc / 125.229.161.122**, forwarding to **http://localhost:8057**. Nginx access
logs do not capture that direct tunnel path. The existing multi-service
`nginx.conf` is retained for deployments that also use Nginx.

The systemd template assumes this repository is at `/home/pi/secretari`, backend
code is in its `server/` subdirectory, and its virtual environment is
`/home/pi/secretari/server/.venv`. Adjust paths to the actual checkout. Preserve
Leither data and the existing account index when migrating; do not reset storage.

Create `/etc/secretari/server.env` with process credentials and production settings:

```bash
sudo install -d -m 700 /etc/secretari
sudo install -m 600 server/env.example /etc/secretari/server.env
sudoedit /etc/secretari/server.env
```

Add `OPENAI_API_KEY` and `JWT_SECRET_KEY` in that server-only file; use `NAME=value`
without `export`. It is outside the repository. Keep `LEITHER_PORT=auto` for startup
discovery. If the file already exists, edit it instead of overwriting it.

The provided unit watches the existing `/home/pi/secretari/.env` for model changes
and also reads its non-secret application settings. Keep model changes there:

```dotenv
CURRENT_LLM_MODEL=gpt-6.2-sol
LLM_REASONING_EFFORT=medium
```

The unit stores the private ledger under `/var/lib/secretari` with restrictive
modes. It uses `python -m uvicorn`, a loopback listener, one worker, and no URL
access logging. An optional separate model file can be selected with the unit's
`MODEL_CONFIG_FILE` setting; `model.env.example` shows its format.

After the backend environment and files have been staged, install the service:

```bash
sudo bash /home/pi/secretari/server/install-service.sh
```

To replace an existing numeric port override with automatic discovery, run the
installer with `--auto-detect-leither`.

The installer keeps private rollback copies of the service and credentials under
`/etc/secretari/backups`, preserves the existing JWT signing value when available,
validates configuration without provider requests, and restarts the backend.
It never prints credentials. It can also run through a temporary systemd installer
unit on hosts that grant passwordless service management; that unit removes itself.
The legacy application files and storage data remain in place.

The previously inspected production service pointed at an old environment whose
`python3.12` interpreter was missing. A fresh environment using the server's
installed Python avoids the broken interpreter symlinks.
