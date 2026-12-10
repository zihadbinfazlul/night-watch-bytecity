# NIGHT WATCH — Production Deployment & Operations Guide

This guide covers deploying the NIGHT WATCH backend as a persistent HTTPS service on **Railway**, hosting the optional static frontend console over HTTPS, verifying CORS and healthchecks, and monitoring 10–15 day continuous availability.

---

## 1. Architecture

```text
Static Frontend (Vercel / Netlify / Cloudflare Pages / GitHub Pages, HTTPS)
        │  fetch() over HTTPS with CORS
        ▼
Railway Public HTTPS Edge
        │  reverse proxy -> $PORT
        ▼
Docker Container (non-root appuser, single Uvicorn worker)
        │
        ▼
FastAPI (app/main.py) -> NightOrchestrator -> Pipeline & Rule Engine
```

- **Backend endpoints**: `GET /health` and `POST /decide` only (`ENABLE_DOCS=false` in production).
- **Single-worker design**: `uvicorn ... --workers 1` is required because `SessionStore` holds active night ledgers, holds, freezes, and out-of-order buffers in process memory.

---

## 2. State & Data Persistence

Per `Problem Statement §2` and `§6`:
- Every simulated night has a distinct `session_id` and is strictly isolated; nothing carries over between nights.
- The backend stores sessions, balances, holds, freezes, history, idempotency responses, and compiled rulesets **in memory** inside `SessionStore`.
- **Restart / redeploy limitation**: Any container restart, crash recovery, or new deployment clears in-memory session state. Do not redeploy while an active grading night or evaluation window is running.
- `SessionStore` caps total retained sessions (`NIGHT_WATCH_MAX_SESSIONS`, default `5000`), evicting the oldest `SESSION_END`-completed sessions first so long-running deployments (10–15 days) do not grow memory without bound.

---

## 3. Deploying Backend to Railway (Persistent Service)

> **Important**: Never commit `.env` files or secrets to Git. Configure environment variables in the Railway Service Variables tab.

### Step-by-step Railway Setup

1. **Push repository to GitHub** (if not already connected):
   - Create a GitHub repository and push the `master` branch (`git remote add origin <URL> && git push -u origin master`).
2. **Create a Railway Project**:
   - Log in at https://railway.com and click **New Project -> Deploy from GitHub repo**.
   - Select your NIGHT WATCH repository and branch (`master`).
3. **Verify Build & Deploy Settings** (matching `railway.toml`):
   - **Builder**: `Dockerfile` (`dockerfilePath = "Dockerfile"`).
   - **Healthcheck Path**: `/health`.
   - **Healthcheck Timeout**: `90` seconds.
   - **Restart Policy**: `ON_FAILURE` (max retries `10`).
   - **Replicas**: `1` (keep strictly 1 replica because state is in-memory).
   - **Serverless / App Sleeping**: **Disabled** (`Sleep Application = OFF`) so the service stays continuously warm and never scales to zero.
   - **Auto-deploy**: Enabled on your selected production branch, with Railway's healthcheck gate ensuring failed builds do not replace the healthy live deployment.
4. **Configure Environment Variables** in Railway **Variables**:
   - `APP_ENV=production`
   - `CORS_ORIGINS=https://YOUR-FRONTEND-DOMAIN` (omit if no browser frontend is used; never use `*` with credentials or `localhost` in production)
   - `ENABLE_DOCS=false`
   - `LOG_LEVEL=INFO`
   - `MAX_REQUEST_BYTES=2097152`
   - `NIGHT_WATCH_MAX_SESSIONS=5000`
   - *(Do not hardcode `PORT`; Railway injects `PORT` automatically and `Dockerfile` reads `${PORT:-8000}`.)*
5. **Generate Public HTTPS Domain**:
   - Open **Settings -> Networking -> Public Networking -> Generate Domain** to obtain `https://<your-service>.up.railway.app`.
6. **Verify Deployment**:
   ```bash
   curl -i https://<your-service>.up.railway.app/health
   python tests/live_smoke.py https://<your-service>.up.railway.app
   ```

---

## 4. Hosting the Static Frontend (Optional)

Per `Problem Statement §2`, a frontend is not required and is not judged by the automated grader. If you want to share the interactive status/demo console in `frontend/`:

1. Edit `frontend/config.js`:
   - Set `productionApiBaseUrl` to your deployed Railway HTTPS URL (e.g. `"https://night-watch.up.railway.app"`).
   - Never set `localhost` as `productionApiBaseUrl`.
2. Deploy the `frontend/` directory to any static HTTPS host:
   - **Vercel** (`vercel --prod` with root `frontend/`)
   - **Netlify** (drag-and-drop or Git deploy of `frontend/`)
   - **Cloudflare Pages** (publish directory `frontend/`)
   - **GitHub Pages** (serve `frontend/`)
3. Set `CORS_ORIGINS` on Railway to your exact frontend HTTPS origin (for example `https://night-watch-ui.vercel.app`) and redeploy once.

---

## 5. Continuous Availability (10–15 Days) & Monitoring

### Plan & Infrastructure Notes
- Railway **Trial** accounts have limited credits/runtime hours; for uninterrupted 10–15 day persistent execution without idle shutdown, verify your Railway workspace billing tier/credits (Hobby/Pro plan as needed).
- A persistent service still does not guarantee 100% zero downtime: platform maintenance, host migrations, regional outages, or manual redeployments can briefly restart the container and reset in-memory sessions.

### Health Monitor Script

Run `scripts/monitor_health.py` from an independent machine or CI runner to record availability over the 10–15 day window:

```bash
python scripts/monitor_health.py \
  --url https://<your-service>.up.railway.app/health \
  --interval 60 \
  --log-file logs/health_monitor.jsonl
```

Each JSONL line logs: `timestamp`, `status`, `response_time_ms`, `healthy`, `error`, `consecutive_failures`, and `event` (`OK`, `FAILURE`, or `RECOVERED`).

