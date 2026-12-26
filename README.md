# Krikbuzz Live — Real-Time AI Cricket Match Centre

A mobile-first, real-time cricket match centre built for the **India AI Open (Round 2: Full Stack Developer - Build)**. Features an always-live ball simulator (`demo`), WebSocket fan-out with sequence-based reconnect replay, next-over predictions with a live leaderboard, rate-limited and AI-moderated fan chat, and grounded AI commentary/Q&A.

## Live Deployment
- **Frontend (Vercel):** [https://krikbuzz-live-phi-one.vercel.app/](https://krikbuzz-live-phi-one.vercel.app/)
- **Backend API & WebSocket (Render):** [https://krikbuzz-live-wnlt.onrender.com](https://krikbuzz-live-wnlt.onrender.com)

> *Note: Render's free tier spins down after inactivity, so the first request may take ~50 seconds to wake up.*

## Features Implemented
- **M1 Auth & Roles:** JWT-based signup/login with server-side `fan` and `admin` role enforcement.
- **M2 Live Feed & Scorecard:** SQLite-persisted ball deliveries with monotonic `seq`, legal-ball overs tracking, wickets, and current run rate (CRR).
- **M3 Realtime WebSocket Hub:** `/ws?matchId=demo&since=<seq>` replays missed balls in order before registering clients for live broadcast.
- **M4 Predictions & Leaderboard:** Next-over run buckets (`0-5`, `6-10`, `11+`), locked once the over starts, one prediction per fan per over, scored `+10` (exact) / `+3` (adjacent) / `0`. Cumulative fan points persist across looping demo matches.
- **M5 Fan Chat:** Realtime chat per match, 5 messages / 10 seconds rate limit (`HTTP 429`), and AI moderation (`HTTP 422`).
- **M6 AI Features:** Non-blocking async commentary on key moments (wickets/boundaries, throttled to stay within free-tier quota) and grounded "Ask the match" Q&A using stored match data only.
- **M7 Product Quality:** Responsive mobile-first UI built with React, Vite, and Tailwind CSS.

## Local Setup

### Backend (FastAPI)
```bash
cd backend
python -m venv venv
# Windows: .\venv\Scripts\Activate.ps1 | Mac/Linux: source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env  # Add your GEMINI_API_KEY and JWT_SECRET
python main.py
```

### Frontend (React + Vite)
```bash
cd frontend
npm install
npm run dev
```

## Environment Variables (`backend/.env.example`)
- `JWT_SECRET` — secret key for signing JWT tokens
- `GEMINI_API_KEY` — Google Gemini API key
- `ADMIN_EMAIL` / `ADMIN_PASSWORD` — seeded admin account credentials
- `CORS_ORIGINS` — allowed origins (`*` for demo)

## Test Credentials
- **Admin Login:** `admin@krikbuzz.live` / `admin123` (required for `POST /api/matches/:id/simulate`)
- **Fan Login:** Register any account via `/api/auth/signup` or the UI.

## AI Usage Log
- Used AI coding assistance to scaffold the FastAPI WebSocket hub, SQLite schema, and React Tailwind UI.
- Used `gemini-3.5-flash-lite` at runtime for async commentary (throttled for wickets/boundaries), chat moderation, and grounded match Q&A, with deterministic fallbacks if the API is unreachable or rate-limited.