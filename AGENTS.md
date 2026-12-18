# AGENTS.md — ComfyParty AI Assistant Setup & Deployment Guide

> This file is specifically written for AI coding agents (Antigravity, Claude Code, Cursor, Codex, etc.)
> when a user pastes this repository URL and asks you to either:
> 1. **Connect their local GPU / ComfyUI as a Worker**, OR
> 2. **Deploy ComfyParty Hub (standalone or mounted behind an existing portal)**.

---

## Safety & Privacy Rules (MUST FOLLOW)

1. **NEVER expose personal face / private LoRAs**: Before starting a Worker, inspect the user's ComfyUI `LoraLoader` list (`GET http://127.0.0.1:8188/object_info/LoraLoader`), identify any custom/private person LoRAs, confirm with the user, and put those keywords into `exclude_loras` in `worker.local.json` (which is gitignored).
2. **NEVER commit secrets or local configs**: `.env`, `worker/worker.json`, `worker/worker.local.json`, and `data/` are gitignored. Never hardcode private domains, IPs, tokens, or personal LoRA names into tracked files.
3. **NEVER touch the user's system proxy or ComfyUI core PyTorch**: `worker/comfy_worker.py` uses Python 3.9+ standard library ONLY (`pip install` is NOT required). Always bypass proxies for `127.0.0.1` (already built into `comfy_worker.py`).
4. **Respect low-VRAM cards**: Do not override `--max-loras` above hardware limits (`<10 GB VRAM -> 4`, `10–15.9 GB -> 12`, `>=16 GB -> 16`) unless the user explicitly asks.

---

## Workflow A: Connect a User's PC as a GPU Worker

Follow these exact steps:

1. **Verify local services**:
   - Check ComfyUI: `GET http://127.0.0.1:8188/system_stats`
   - Check Ollama (optional): `GET http://127.0.0.1:11434/api/tags`
2. **Run zero-dependency model check** (no packages needed):
   ```bash
   python worker/comfy_worker.py --check-models
   ```
   - If the user has a spare GPU with freshly installed ComfyUI and **zero models yet**, run the built-in open-source starter downloader (automatically downloads verified public HuggingFace models + exports native reference workflows, zero third-party plugins needed):
     ```bash
     python worker/setup_models.py --preset z_image_starter --mirror https://hf-mirror.com --yes
     ```
3. **Import downloaded config OR create `worker/worker.local.json`**:
   - If the user already downloaded `comfyparty-node.json` from the Hub's "贡献算力" page, they can upload/drag-drop it straight into `http://127.0.0.1:18289/` (which auto-fills Hub URL, key, local ports, while preserving any existing local `exclude_loras`).
3. **Audit private LoRAs with the user**:
   - Query `http://127.0.0.1:8188/object_info/LoraLoader`.
   - Ask the user if any personal/private LoRAs should be hidden via `exclude_loras`.
4. **Create `worker/worker.local.json`** (based on `worker/worker.example.json`):
   ```json
   {
     "hub": "<HUB_URL_INCLUDING_SUBPATH>",
     "key": "<USER_CPW_KEY>",
     "name": "<DISPLAY_NAME>",
     "comfy_url": "http://127.0.0.1:8188",
     "ollama_url": "http://127.0.0.1:11434",
     "no_ollama": false,
     "allow_nsfw": false,
     "owner_guard": true,
     "max_gpu_util": 65,
     "min_free_vram_gb": 2.5,
     "max_loras": 0,
     "allowed_recipes": [],
     "exclude_loras": ["<PRIVATE_KEYWORDS>"],
     "exclude_unets": []
   }
   ```
5. **Test & verify**:
   - Run `python worker/comfy_worker.py --config worker/worker.local.json`.
   - Confirm stdout prints `[Worker] 上线成功！` and check the Hub's `/api/nodes` page to ensure:
     - Expected recipes are lit up,
     - Excluded private LoRAs do NOT appear anywhere in `/api/nodes`,
     - Ollama shows up (if enabled).
6. **Optional background autostart**:
   - Windows: launch silently via `pythonw.exe worker/comfy_worker.py --config worker/worker.local.json` (e.g. Task Scheduler on logon).
   - Linux/macOS: create a `systemd` user service or `launchd` plist.

---

## Workflow B: Deploy ComfyParty Hub on a Server

1. **Clone & configure `.env`**:
   ```bash
   git clone https://github.com/xzhouzhou758/comfy-party.git /opt/comfy-party
   cd /opt/comfy-party
   cp .env.example .env
   ```
2. **Choose authentication mode in `.env`**:
   - **Standalone invite-only**:
     ```env
     COMFYPARTY_AUTH_MODE=token
     COMFYPARTY_SESSION_SECRET=<random 64 hex>
     COMFYPARTY_INVITE_TOKEN=<member password>
     COMFYPARTY_ADMIN_TOKEN=<admin password>
     ```
   - **Mounted under an existing portal (shared login cookie, e.g. `/draw/`)**:
     ```env
     COMFYPARTY_BASE_PATH=/draw
     COMFYPARTY_AUTH_MODE=remote_cookie
     COMFYPARTY_AUTH_VERIFY_URL=http://<portal-internal-addr>/api/me
     COMFYPARTY_LOGIN_URL=/<portal-login-path>/
     COMFYPARTY_PORTAL_URL=/<portal-home-path>/
     COMFYPARTY_AUTH_ID_FIELD=user.id
     COMFYPARTY_AUTH_NAME_FIELD=user.username
     COMFYPARTY_AUTH_ADMIN_FIELD=user.isAdmin
     ```
     *Important*: Verify the exact JSON fields returned by the user's portal `/api/me` endpoint AND verify the portal session cookie's `Path` covers `COMFYPARTY_BASE_PATH` (for example, if the portal sets `Path=/xgf`, mount ComfyParty at `/xgf/draw` OR update cookie `Path=/`).
3. **Start with Docker Compose**:
   ```bash
   docker compose up -d --build
   curl -fsS http://127.0.0.1:18288/healthz
   ```
4. **Configure reverse proxy (Nginx / OpenResty)**:
   - Use `deploy/openresty-xgf-draw.conf` as template.
   - **Critical proxy settings**:
     - `/ws/` MUST set `proxy_http_version 1.1`, `Upgrade`, `Connection "upgrade"`, `proxy_read_timeout 3600s`.
     - `/api/events` (SSE) MUST set `proxy_buffering off`, `proxy_cache off`, `proxy_read_timeout 3600s`.
     - `/api/worker/` MUST allow `client_max_body_size 32m` (for PNG uploads).
     - `/draw/` MUST forward `Cookie $http_cookie` when using `remote_cookie`.
5. **Verification checklist**:
   - Unauthenticated `GET /draw/` returns `302` to login page; `GET /draw/api/bootstrap` returns `401`.
   - Authenticated browser loads `/draw/` with `200 OK` and displays user identity.
   - Worker connects to `wss://<domain>/draw/ws/worker` with a `cpw_` key generated in the Web UI.
   - End-to-end render succeeds and image loads from `/draw/api/images/<file>`.

---

## Repository Map

- `hub/app.py` — `aiohttp` async HTTP/WS/SSE server, per-worker FIFO queue, job cancellation, owner-priority waiting.
- `hub/auth.py` — Pluggable auth (`none`, `token`, `proxy_header`, `remote_cookie`).
- `hub/recipes.py` — 7 built-in model families, style presets, VRAM-aware `max_loras` cap, `SAFE_NODE_WHITELIST` workflow builder.
- `hub/storage.py` — Pluggable `ImageStorage` ABC + `LocalDiskStorage` (TTL & quota rolling cleanup).
- `hub/db.py` — SQLite WAL persistence (`worker_keys`, `gallery`, `favorites`).
- `hub/prompts.py` — Chinese/English prompt expansion & back-translation system prompts.
- `worker/comfy_worker.py` — Self-contained zero-dependency Worker + built-in `127.0.0.1:18289` local web dashboard (supports `comfyparty-node.json` upload/drag-drop import, one-click online/offline, interactive private LoRA exclusion).
- `worker/setup_models.py` — Zero-dependency starter model & native workflow installer for pure-sharing contributors with freshly installed ComfyUI.
- `web/` — `agy-ui` liquid glass SPA (all relative paths, light/dark theme, mobile-responsive).
