# Hotel & Resort AI Voice Receptionist

Phases 1 and 2 implementation for **Grand Horizon Resort** — a FastAPI + Gemini 2.5 Flash + Next.js AI receptionist.

## Project Structure

```text
hotel-voice-receptionist/
  backend/
    app/
      __init__.py
      main.py                  # FastAPI application entrypoint & lifespan
      config.py                # Environment-based configuration (Pydantic Settings)
      api/routes.py            # /api/health and /api/chat endpoints
      agent/
        hotel_knowledge.py     # Fictional demo knowledge base for Grand Horizon Resort
        prompts.py             # Receptionist system prompt
        schemas.py             # Request/response/structured output schemas
        memory.py              # Bounded, thread-safe per-session memory
        receptionist.py        # Gemini 2.5 Flash agent (google-genai SDK)
      tools/interfaces.py      # Operational hotel info tool + Phase 3 stubs
      database/session.py      # SQLAlchemy engine, session, and SQLite init
      models/                  # Reserved for Phase 3 ORM models
    tests/                     # Pytest test suite (Phase 1 & Phase 2)
    requirements.txt
    .env.example
  frontend/                    # Next.js (App Router), TypeScript, Tailwind CSS
  .gitignore
  README.md
```

## Prerequisites

- Python 3.11+
- Node.js 20+ and npm
- Google AI Studio API key (`GEMINI_API_KEY`) for live Gemini responses

## Setup & Startup

### Backend (FastAPI + Gemini 2.5 Flash + SQLite)

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
Copy-Item .env.example .env
# Set GEMINI_API_KEY in backend/.env
uvicorn app.main:app --reload --port 8000
```

Endpoints:
- `GET http://localhost:8000/api/health`
- `POST http://localhost:8000/api/chat`

Run backend tests:

```powershell
pytest -v
```

### Frontend (Next.js + TypeScript + Tailwind CSS)

```powershell
cd frontend
npm install
Copy-Item .env.example .env.local
npm run dev
```

Open `http://localhost:3000`.

TypeScript check & production build:

```powershell
npm run typecheck
npm run build
```

## Environment Variables

See `backend/.env.example`:

- `GEMINI_API_KEY` — Google AI Studio API key (server-side only; never exposed to frontend)
- `LLM_MODEL` — Defaults to `gemini-2.5-flash`
- `DATABASE_URL` — Defaults to `sqlite:///./hotel.db`
- `FRONTEND_URL` — Allowed CORS origin, defaults to `http://localhost:3000`
- `CHAT_HISTORY_LIMIT` — Max stored messages per session (default `20`)
- `MAX_CHAT_SESSIONS` — Max active sessions kept in memory (default `500`)
- `GEMINI_TIMEOUT_SECONDS` — Request timeout in seconds (default `20`)
- `GEMINI_MAX_RETRIES` — Retry count for transient `429`/`503` errors (default `2`)

See `frontend/.env.example`:

- `NEXT_PUBLIC_API_URL` — Backend base URL, defaults to `http://localhost:8000`

## Planned Next Phases

- **Phase 3**: Persistent ORM models and live room availability, pricing, booking, and guest request tools.
- **Phase 4**: Browser voice integration using Web Speech API and SpeechSynthesis API.
