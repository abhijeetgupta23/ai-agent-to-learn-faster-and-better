# Deploying the demo (Fly.io)

The image is portable — nothing below is Fly-specific beyond the `flyctl`
commands. Any container host (Railway, Render, a VM) runs the same
`Dockerfile`; `railway.json` and `Procfile` are kept for those hosts.

## 1. What ships

- `Dockerfile` — `python:3.12-slim`, installs `requirements.txt`, serves
  `uvicorn src.server.app:app` on `$PORT` (defaults to 8000; Fly talks to it
  on 8000 directly).
- `fly.toml` — app config: Dockerfile build, `/health` check, a volume at
  `/data`, scale-to-zero machines (`min_machines_running = 0`).
- `railway.json` / `Procfile` — equivalent config for Railway / buildpack
  hosts, unused on Fly.

## 2. Required environment variables

Set secrets with `fly secrets set` (step 4 below). See `.env.example` for the
full annotated list.

| Variable | Required | Purpose |
|---|---|---|
| `ANTHROPIC_API_KEY` | **yes** | Model access. Set a hard spend limit on this key in the Anthropic console. |
| `OPENROUTER_API_KEY` | **yes**, while the teacher provider is `openrouter` (the default) | Teacher model access through LangChain. The default model is free (`:free`), so it costs $0; a missing key stops the call with a clear error. |
| `ADAPTIVE_LEARNING_TEACHER_PROVIDER` | no (default `openrouter`) | `openrouter` or `anthropic`. `anthropic` needs `ANTHROPIC_API_KEY`. |
| `ADAPTIVE_LEARNING_TEACHER_MODEL` | no (default `z-ai/glm-5.3:free`, a placeholder) | Teacher model id. Upgrades follow the #106 evals. The live site uses `claude-haiku-5-5` with the `anthropic` provider (owner, 22 Dec 2026): free models' hosts kept refusing calls. |
| `DEMO_TOKEN` | recommended | If set, session endpoints require `X-Demo-Token`. Leave unset only for a fully open demo. |
| `OPS_CHECK_TOKEN` | recommended | Unlocks `GET /ops/llm-check` for the 6-hourly uptime job (header `X-Ops-Token`); set the same value as the GitHub Actions secret `OPS_CHECK_TOKEN`. Unset: the route answers 404 and the job's model check fails. |
| `ADMIN_TOKEN` | no | Signs you in at `/admin`, the private panel. Use a long random value (`openssl rand -hex 32`); changing it signs everyone out. Unset: every `/admin` route answers 404. |
| `DISCORD_WEBHOOK_URL` | recommended | Where the site tells you that a learner hit an error (#235). In Discord: Server Settings > Integrations > Create Webhook > Copy Webhook URL. Anyone with the address can post there, so treat it as a password. The first start says "Alerts are connected". Unset: nothing is sent. |
| `LOGFIRE_PROJECT_URL` | no | The Logfire project page (`https://...`) the panel links a request's trace to. Unset: no link. |
| `LANGSMITH_PROJECT_URL` | no | The LangSmith project page (`https://...`) the panel links a request's agent run to. Unset: no link. |
| `DEEPSEEK_API_KEY` | yes, while `ADAPTIVE_LEARNING_EXTRACT_MODEL` is `deepseek-chat` | Graph extraction model access. |
| `DEMO_SESSION_USD_CAP` | no (default 1.00) | Per-session cost cap; the session ends gracefully when crossed. |
| `DEMO_DAILY_USD_CAP` | no (default 20.00) | Daily global spend cap; session endpoints return "budget exhausted" when crossed. |
| `DEMO_RATE_LIMIT_PER_HOUR` | no (default 5) | Per-IP new-session limit. |
| `MODAL_TOKEN_ID` + `MODAL_TOKEN_SECRET` | yes, before Runs go live | Modal API token for the per-Run sandbox (#103). Create it in Modal under Settings > API tokens, then `fly secrets set MODAL_TOKEN_ID=... MODAL_TOKEN_SECRET=...`. Only the web app holds it; the box gets no secrets. For the manual escape test, put the same two names in the GitHub environment `sandbox-escape` (Settings > Environments), not in repo secrets, and limit that environment to the `main` branch. Without it a Run answers "Run unavailable". |
| `ADAPTIVE_LEARNING_RUNNER` | no (default `modal`) | `local` runs pytest on the web machine for offline tests only; it is refused when `FLY_APP_NAME` is set. |
| `ADAPTIVE_LEARNING_GATEWAY_URL` | no (falls back to `https://$FLY_APP_NAME.fly.dev`) | Public address the Run box uses to reach the model gateway (#162). Without it and without `FLY_APP_NAME`, a model-calling Run answers "Run unavailable". |
| `GATEWAY_RUN_USD_CAP` | no (default 0.05) | Most a single Run may spend through the gateway; placeholder, unmeasured. |
| `GATEWAY_RUN_MAX_CALLS` | no (default 20) | Most model calls a single Run may make; placeholder, unmeasured. |
| `GATEWAY_MODELS` | no | Models a Run may ask for through the gateway; others are refused. |
| `ADAPTIVE_LEARNING_MAX_STEPS` | no (default 10) | Agent-loop iteration cap. |
| `LOGFIRE_TOKEN` | no | Sends every step of every request to Logfire: names, ids, timings, tokens, cost, outcome and error class, no text. A token starting `pylf_v1_eu_` goes to the EU region, any other to the US one. Unset or blank: nothing is sent. |
| `LANGSMITH_API_KEY` | no | Sends the two agent loops (teacher and lesson building) to LangSmith, with redacted prompts and replies. Unset or blank: nothing is sent. |
| `LANGSMITH_ENDPOINT` | no (default `https://api.smith.langchain.com`) | Only for another LangSmith region. |

### Key check

Before each deploy the job lists the secret names on Fly and stops if a required one is missing
(`scripts/check_secrets.py`). A missing optional one is a warning. Code that reads a new secret
must add its name to that file, or a test fails.

### Traces

Set the keys with `fly secrets set LOGFIRE_TOKEN=... LANGSMITH_API_KEY=...`. Do not set
`LANGSMITH_TRACING`: the server forces LangChain's own tracing off, because that would send
unredacted text.

Keep LangSmith Engine off: it is billed per run.

## 3. Persistence

The learner/graph store and the daily-spend counter live under
`ADAPTIVE_LEARNING_STORE_DIR` (default `/data/store` in the image).
`fly.toml` mounts a Fly **volume** named `data` at `/data` so learner progress
and the day's spend survive restarts and deploys. Without the volume the demo
still runs, but state resets on every deploy.

## 4. Deploy steps

```bash
fly auth login                                   # one-time
fly apps create adaptive-learning-2
fly volumes create data --region ord --size 1 --app adaptive-learning-2
fly secrets set --app adaptive-learning-2 \
  ANTHROPIC_API_KEY=sk-ant-... \
  OPENROUTER_API_KEY=sk-or-... \
  DEMO_TOKEN=<generate one: openssl rand -hex 16> \
  DEEPSEEK_API_KEY=... \
  OPS_CHECK_TOKEN=<generate one: openssl rand -hex 32>   # also add as a GitHub Actions secret
fly deploy
```

Smoke-test:

```bash
curl https://adaptive-learning-2.fly.dev/health       # {"status":"ok"}, open
curl -X POST https://adaptive-learning-2.fly.dev/sessions/start \
  -H "Content-Type: application/json" \
  -H "X-Demo-Token: <DEMO_TOKEN>" \
  -d '{"user_id":"demo","domain_id":"cognitive_biases"}'
```

Visit `/visual` for the live walkthrough page (open, no token).

Machines scale to zero when idle (`auto_stop_machines = 'stop'`), so the first
request after a quiet period takes a few seconds while a machine boots.

### Automatic deploys (CD)

`.github/workflows/deploy.yml` deploys `main` by itself: when the **CI** workflow passes on a push
to `main`, it runs `flyctl deploy --remote-only` on the newest commit of `main` that has passed CI
(never an older one, so a slow run can't roll the site back), then checks `/health`
(with retries, because machines scale to zero).

After that it smoke-tests the live site, without calling the model:
- `scripts/smoke_live.py`: the home page, its fonts, `/graphs`, `/evals`, and that the lesson
  route is mounted.
- `scripts/smoke_screens.mjs`: opens the home page in a real browser at 1280px and 390px, and
  fails on any JS error, missing file, hidden heading or Start button, or sideways scroll.
  When a check fails, that size's screenshot gets a red banner naming each failure and numbered
  red boxes around the culprits (element sticking out, broken image, hidden heading or button).
  Passing screenshots stay clean.

The two screenshots are attached to every deploy run (Actions → Deploy → the run → Artifacts),
so you can see what visitors saw.

Between deploys, `.github/workflows/uptime.yml` runs the same HTTP smoke test every 6 hours
(no model calls), plus `--errors`: the app logs every server error (time, path, status and error
class only) to `errors.jsonl` on the Fly volume, `/health` reports `errors_6h`, and any error in
the last 6 hours fails the run. `errors_6h` also counts failures that looked like normal replies
(#196): each is a row in `events.sqlite` on the volume and a JSON line in `fly logs`, with the
real reason and the request's `X-Trace-Id`. Then it checks the model itself: `scripts/llm_check_live.py` calls
`GET /ops/llm-check` with the `OPS_CHECK_TOKEN` secret, and the app says "hi" to every model ID it
is configured to use, with its own keys (thinking off, a few output tokens, counted in the daily
spend). It also asks Jev one tiny question (listed as `jev`) and says "hi" to the teacher's main
model, never the backup. A missing key shows as `missing_key`. A failure is retried once after 60 s; a second one fails the run and names the model and an
error class (`auth`, `credit`, `model_not_found`, `rate_limited`, `outage`, `empty_reply`). The
route takes at most one call per 30 s and 6 an hour. A failed run is the alert: GitHub emails you.
Run the checks by hand against any URL:
`python3 scripts/smoke_live.py https://adaptive-learning-2.fly.dev` and
`OPS_CHECK_TOKEN=... python3 scripts/llm_check_live.py https://adaptive-learning-2.fly.dev`.

The **Run workflow** button on the Deploy
workflow in the Actions tab re-deploys `main` by hand, from a phone too.

One-time setup: create a deploy-only token (`fly tokens create deploy --app adaptive-learning-2`,
or fly.io → the app → Tokens) and add it as the repository secret `FLY_API_TOKEN`
(Settings → Secrets and variables → Actions). Without it the job skips with a notice.

It runs no live agent evals (they cost money). Roll back with `fly releases` and
`fly deploy --image <previous image>`.

## 5. Guard behaviour at a glance

- **No token** on a protected endpoint when `DEMO_TOKEN` is set → `401` with a
  friendly message. `/health` and `/visual` are always open.
- **Daily cap reached** → session endpoints return `429 demo_budget_exhausted`
  until 00:00 UTC.
- **Per-IP limit reached** → `429 rate_limited`.
- **Per-session cap reached** → the next `respond` returns
  `status: session_budget_reached` instead of generating another artifact.
