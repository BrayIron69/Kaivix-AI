# Kaivix Core

Backend for **Bray**, the Kaivix Labs AI sales agent. A FastAPI service that
answers website chat and Vapi voice calls, qualifies leads, books meetings on
Google Calendar, sends follow-up email through Gmail, and stores leads for an
admin dashboard. Each business is configured with YAML files in
`config/businesses/<business_id>/`.

## Quick start

Requires Python 3.11.

```bash
python -m venv .venv
.venv/Scripts/activate        # Windows; use .venv/bin/activate elsewhere
pip install -r requirements-dev.txt
cp .env.example .env          # then fill in at least GROQ_API_KEY
uvicorn api.main:app --reload
```

The API runs at http://localhost:8000 and the interactive docs at `/docs`.
`python app.py` starts a terminal chat with the agent instead.

## Tests

```bash
python -m pytest -q
```

Use pytest, not `python -m unittest`. `tests/conftest.py` holds a fixture
that keeps tests away from the real databases, and only pytest runs it. CI
runs the same command on every push (`.github/workflows/tests.yml`).

## Endpoints

| Route | Auth | Purpose |
|---|---|---|
| `POST /chat` | none (rate limited) | Website widget chat for the default business |
| `GET /chat/conversations`, `GET /chat/conversations/{id}` | `visitor_id` | The visitor's own past threads |
| `POST /chat/{business_id}` | `X-API-Key` | Chat for a specific business |
| `POST /voice/{business_id}/chat/completions` | `X-API-Key` | Vapi custom-LLM webhook |
| `/admin`, `/leads` | HTTP Basic (`ADMIN_USERNAME`/`ADMIN_PASSWORD`) | Lead dashboard and lead API |
| `GET /oauth/google/connect?business_id=…` | HTTP Basic | Connect a business's Google Calendar/Gmail |
| `GET /health` | none | Health check |

## Configuration

All settings are environment variables, documented in `.env.example`. The
important ones:

- `GROQ_API_KEY`, `MODEL`: the LLM.
- `DATABASE_URL`: Postgres. Without it, data goes to local SQLite files,
  which do not survive a Render deploy.
- `ADMIN_USERNAME`, `ADMIN_PASSWORD`: the admin dashboard is disabled until
  both are set.
- `BUSINESS_API_KEYS`: per-business API key hashes (see
  `scripts/generate_api_key.py`).
- `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `PUBLIC_BASE_URL`: calendar
  and Gmail OAuth.
- `CHAT_RATE_*`, `CHAT_MAX_MESSAGES_PER_CONVERSATION`, `TRUSTED_PROXY_HOPS`:
  abuse limits on the public chat.

## Layout

- `api/`: FastAPI app, routers, middleware, error handlers
- `core_ai/`: the conversation engine and the pieces it uses (intent, stage,
  planning, prompt building, and the deterministic guards that check every
  reply)
- `crm/`, `memory/`, `scheduling/`: storage, calendar and email integrations
- `config/businesses/`, `knowledge/`: per-business configuration and
  knowledge base
- `evals/`: live-LLM conversation evals (cost real tokens; see
  `evals/README.md`)
- `docs/`: architecture, decision log, status and roadmap

## Deployment

The `Dockerfile` builds the production image, which runs a single uvicorn
worker as a non-root user. Rate limits are kept in process memory, so
running more workers or instances gives each one its own budget.
