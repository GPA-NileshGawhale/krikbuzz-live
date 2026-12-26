# Architecture — Krikbuzz Live

## Overview
[React Mobile-First Client (Vite + Tailwind)]
│  HTTP REST (Auth, Matches, Predictions, Chat, Ask)
│  WebSocket (/ws?matchId=demo&since=)
▼
[FastAPI Server + Async Ball Simulator (3s loop)]
├── SQLite (WAL mode): users, matches, balls, predictions, chat_messages
├── In-Memory WS Hub: match_id -> Set[WebSocket]
└── Background Executor: Google Gemini API (gemini-3.5-flash-lite)


## Key Design Decisions & Trade-offs

### 1. Reconnect Replay (`seq` Ordering)
Every delivery is persisted with a strictly increasing `seq` integer inside `balls`. When a client reconnects via `/ws?matchId=<id>&since=<seq>`, the server first queries `WHERE seq > since ORDER BY seq ASC`, streams all missed balls in order, and only then adds the socket to the live broadcast set.

### 2. Non-Blocking, Throttled AI Commentary
The ball simulator broadcasts each ball immediately over WebSockets so the feed stays low-latency. Commentary generation runs asynchronously via `asyncio.create_task` + `run_in_executor` and pushes a follow-up patch message. To stay within Gemini's free-tier rate limit (15 RPM), live AI calls are throttled to wickets/boundaries spaced at least 10 seconds apart, while regular balls use instant deterministic templates.

### 3. Grounding AI Against Hallucinations
`POST /api/matches/:id/ask` builds a compact JSON snapshot of the live scoreboard, batsman runs, bowler wickets, and the last 6 balls directly from SQLite and instructs the LLM to answer strictly from that data or explicitly refuse.

### 4. Looping Demo & Cumulative Leaderboard
When the simulated match reaches 120 legal balls (20 overs), ball history resets so the demo stays continuously live, while fan prediction points are preserved so the leaderboard remains active for reviewers and evaluators.

### 5. What Breaks First at 100,000 Fans?
- **Single-process in-memory WebSocket hub:** A single FastAPI worker cannot hold 100k concurrent sockets. Fix: horizontally scale stateless API/WS pods behind a load balancer using **Redis Pub/Sub** to fan out balls across instances.
- **SQLite write locks:** Under heavy concurrent predictions and chat writes, SQLite becomes a bottleneck. Fix: migrate to **PostgreSQL** with connection pooling (PgBouncer).
- **LLM rate limits & latency:** Running moderation/Q&A synchronously against an external API will throttle. Fix: add a fast local regex/classifier pre-filter, cache identical Q&A queries in Redis, and queue commentary via a worker pool.