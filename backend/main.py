import asyncio
import json
import os
import random
import time
from collections import defaultdict, deque
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional, Set

import jwt
from dotenv import load_dotenv
from fastapi import Depends, FastAPI, Header, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from passlib.context import CryptContext
from pydantic import BaseModel

from ai_service import ask_the_match, generate_ball_commentary, moderate_chat_message
from db import compute_scoreboard, get_conn, init_db

load_dotenv()

JWT_SECRET = os.getenv("JWT_SECRET", "dev-secret-change-in-prod")
JWT_ALGO = "HS256"
pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

BATSMEN = ["V. Kohli", "R. Sharma", "S. Gill", "S. Yadav", "H. Pandya", "R. Pant"]
BOWLERS = ["M. Starc", "P. Cummins", "J. Hazlewood", "A. Zampa", "G. Maxwell"]

# Active WebSocket connections per match_id
ws_clients: Dict[str, Set[WebSocket]] = defaultdict(set)
# Rate limiter: user_id -> deque of timestamps (5 msgs / 10 sec)
chat_rate: Dict[int, deque] = defaultdict(deque)

# ----------------- Auth Helpers -----------------
def create_token(user_id: int, email: str, name: str, role: str) -> str:
    payload = {
        "sub": str(user_id),
        "email": email,
        "name": name,
        "role": role,
        "exp": datetime.now(timezone.utc) + timedelta(days=7),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)

def get_current_user(authorization: Optional[str] = Header(default=None)):
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Missing or invalid Bearer token")
    token = authorization.split(" ", 1)[1].strip()
    try:
        payload = jwt.decode(token, JWT_SECRET, algorithms=[JWT_ALGO])
        return {
            "id": int(payload["sub"]),
            "email": payload["email"],
            "name": payload["name"],
            "role": payload["role"],
        }
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

def require_admin(user=Depends(get_current_user)):
    if user["role"] != "admin":
        raise HTTPException(status_code=403, detail="Admin role required")
    return user

# ----------------- WebSocket Broadcast -----------------
async def broadcast(match_id: str, message: dict):
    dead = []
    payload = json.dumps(message)
    for ws in list(ws_clients.get(match_id, set())):
        try:
            await ws.send_text(payload)
        except Exception:
            dead.append(ws)
    for ws in dead:
        ws_clients[match_id].discard(ws)

# ----------------- Ball Simulation & Scoring -----------------
def bucket_for_runs(over_runs: int) -> str:
    if over_runs <= 5:
        return "0-5"
    if over_runs <= 10:
        return "6-10"
    return "11+"

async def score_completed_over(match_id: str, innings: int, over_num: int):
    conn = get_conn()
    row = conn.execute(
        "SELECT COALESCE(SUM(runs), 0) as total FROM balls WHERE match_id=? AND innings=? AND over_num=?",
        (match_id, innings, over_num),
    ).fetchone()
    actual_bucket = bucket_for_runs(row["total"])
    preds = conn.execute(
        "SELECT * FROM predictions WHERE match_id=? AND innings=? AND over_num=? AND scored=0",
        (match_id, innings, over_num),
    ).fetchall()
    order = ["0-5", "6-10", "11+"]
    for p in preds:
        if p["bucket"] == actual_bucket:
            pts = 10
        elif abs(order.index(p["bucket"]) - order.index(actual_bucket)) == 1:
            pts = 3
        else:
            pts = 0
        conn.execute("UPDATE predictions SET scored=1, points=? WHERE id=?", (pts, p["id"]))
    conn.commit()
    conn.close()

async def attach_ai_commentary_async(match_id: str, seq: int, ball_data: dict):
    loop = asyncio.get_running_loop()
    commentary = await loop.run_in_executor(None, generate_ball_commentary, ball_data)
    conn = get_conn()
    conn.execute("UPDATE balls SET commentary=? WHERE match_id=? AND seq=?", (commentary, match_id, seq))
    conn.commit()
    conn.close()
    await broadcast(match_id, {"type": "commentary", "seq": seq, "commentary": commentary})

async def simulate_one_ball(match_id: str = "demo"):
    conn = get_conn()
    match = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
    if not match:
        conn.close()
        return None

    last_seq = match["last_seq"]
    next_seq = last_seq + 1
    legal_count = conn.execute(
        "SELECT COUNT(*) as c FROM balls WHERE match_id=? AND is_legal=1", (match_id,)
    ).fetchone()["c"]

    # Loop forever after 20 overs (120 legal balls)
    if legal_count >= 120:
        conn.execute("DELETE FROM balls WHERE match_id=?", (match_id,))
        conn.execute("DELETE FROM predictions WHERE match_id=?", (match_id,))
        conn.execute("UPDATE matches SET last_seq=0, current_over=0 WHERE id=?", (match_id,))
        conn.commit()
        next_seq = 1
        legal_count = 0

    over_num = legal_count // 6
    ball_in_over = (legal_count % 6) + 1

    outcome = random.choices(
        ["0", "1", "2", "4", "6", "W", "WD"],
        weights=[25, 30, 12, 14, 8, 6, 5],
        k=1,
    )[0]

    is_wicket = 1 if outcome == "W" else 0
    is_legal = 0 if outcome == "WD" else 1
    extra_type = "wide" if outcome == "WD" else None
    runs = 1 if outcome == "WD" else (0 if outcome == "W" else int(outcome))
    batsman = BATSMEN[(legal_count // 12) % len(BATSMEN)]
    bowler = BOWLERS[over_num % len(BOWLERS)]
    now = datetime.now(timezone.utc).isoformat()

    conn.execute(
        """INSERT INTO balls (match_id, seq, innings, over_num, ball_in_over, runs, is_wicket, is_legal, extra_type, batsman, bowler, commentary, created_at)
           VALUES (?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (match_id, next_seq, over_num, ball_in_over, runs, is_wicket, is_legal, extra_type, batsman, bowler, "Generating commentary...", now),
    )
    conn.execute(
        "UPDATE matches SET last_seq=?, current_over=? WHERE id=?",
        (next_seq, over_num + (1 if is_legal and ball_in_over == 6 else 0), match_id),
    )
    conn.commit()
    conn.close()

    if is_legal and ball_in_over == 6:
        await score_completed_over(match_id, 1, over_num)

    scoreboard = compute_scoreboard(match_id)
    ball_msg = {
        "type": "ball",
        "seq": next_seq,
        "matchId": match_id,
        "innings": 1,
        "over": over_num,
        "ballInOver": ball_in_over,
        "runs": runs,
        "isWicket": bool(is_wicket),
        "isLegal": bool(is_legal),
        "extraType": extra_type,
        "batsman": batsman,
        "bowler": bowler,
        "commentary": None,
        "scoreboard": scoreboard,
        "timestamp": now,
    }
    # Broadcast immediately (never blocked by LLM)
    await broadcast(match_id, ball_msg)
    # Generate AI commentary in background
    asyncio.create_task(attach_ai_commentary_async(match_id, next_seq, ball_msg))
    return ball_msg

async def background_simulator():
    while True:
        await asyncio.sleep(3)
        try:
            await simulate_one_ball("demo")
        except Exception as e:
            print(f"Simulator error: {e}")

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # Seed admin user
    conn = get_conn()
    admin_email = os.getenv("ADMIN_EMAIL", "admin@krikbuzz.live")
    admin_pw = os.getenv("ADMIN_PASSWORD", "admin123")
    if not conn.execute("SELECT id FROM users WHERE email=?", (admin_email,)).fetchone():
        conn.execute(
            "INSERT INTO users (email, password_hash, name, role, created_at) VALUES (?, ?, ?, 'admin', ?)",
            (admin_email, pwd_context.hash(admin_pw), "Match Admin", datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
    conn.close()
    sim_task = asyncio.create_task(background_simulator())
    yield
    sim_task.cancel()

app = FastAPI(title="Krikbuzz Live API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# ----------------- Request Models -----------------
class SignupReq(BaseModel):
    email: str
    password: str
    name: str

class LoginReq(BaseModel):
    email: str
    password: str

class PredictionReq(BaseModel):
    innings: int = 1
    over: int
    bucket: str  # "0-5", "6-10", "11+"

class ChatReq(BaseModel):
    text: str

class AskReq(BaseModel):
    question: str

# ----------------- Required Contract Endpoints -----------------
@app.get("/api/health")
def health():
    return {"status": "ok"}

@app.post("/api/auth/signup")
def signup(req: SignupReq):
    conn = get_conn()
    if conn.execute("SELECT id FROM users WHERE email=?", (req.email,)).fetchone():
        conn.close()
        raise HTTPException(status_code=409, detail="Email already registered")
    now = datetime.now(timezone.utc).isoformat()
    pw_hash = pwd_context.hash(req.password)
    cur = conn.execute(
        "INSERT INTO users (email, password_hash, name, role, created_at) VALUES (?, ?, ?, 'fan', ?)",
        (req.email, pw_hash, req.name, now),
    )
    user_id = cur.lastrowid
    conn.commit()
    conn.close()
    token = create_token(user_id, req.email, req.name, "fan")
    return {"token": token, "user": {"id": user_id, "email": req.email, "name": req.name, "role": "fan"}}

@app.post("/api/auth/login")
def login(req: LoginReq):
    conn = get_conn()
    user = conn.execute("SELECT * FROM users WHERE email=?", (req.email,)).fetchone()
    conn.close()
    if not user or not pwd_context.verify(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    token = create_token(user["id"], user["email"], user["name"], user["role"])
    return {
        "token": token,
        "user": {"id": user["id"], "email": user["email"], "name": user["name"], "role": user["role"]},
    }

@app.get("/api/matches")
def list_matches():
    conn = get_conn()
    rows = conn.execute("SELECT * FROM matches").fetchall()
    conn.close()
    return {"matches": [dict(r) | {"scoreboard": compute_scoreboard(r["id"])} for r in rows]}

@app.get("/api/matches/{match_id}/balls")
def get_balls(match_id: str, since: int = Query(default=0, ge=0)):
    conn = get_conn()
    rows = conn.execute(
        "SELECT * FROM balls WHERE match_id=? AND seq>? ORDER BY seq ASC", (match_id, since)
    ).fetchall()
    conn.close()
    balls = [
        {
            "type": "ball",
            "seq": r["seq"],
            "matchId": r["match_id"],
            "innings": r["innings"],
            "over": r["over_num"],
            "ballInOver": r["ball_in_over"],
            "runs": r["runs"],
            "isWicket": bool(r["is_wicket"]),
            "isLegal": bool(r["is_legal"]),
            "extraType": r["extra_type"],
            "batsman": r["batsman"],
            "bowler": r["bowler"],
            "commentary": r["commentary"],
        }
        for r in rows
    ]
    return {"balls": balls}

@app.post("/api/matches/{match_id}/predictions")
def submit_prediction(match_id: str, req: PredictionReq, user=Depends(get_current_user)):
    if req.bucket not in ("0-5", "6-10", "11+"):
        raise HTTPException(status_code=400, detail="Invalid bucket. Use 0-5, 6-10, or 11+")
    conn = get_conn()
    match = conn.execute("SELECT * FROM matches WHERE id=?", (match_id,)).fetchone()
    if not match:
        conn.close()
        raise HTTPException(status_code=404, detail="Match not found")
    # Lock prediction once over has started
    if req.over < match["current_over"] or (
        conn.execute(
            "SELECT 1 FROM balls WHERE match_id=? AND innings=? AND over_num=? LIMIT 1",
            (match_id, req.innings, req.over),
        ).fetchone()
    ):
        conn.close()
        raise HTTPException(status_code=409, detail="Over already started; predictions locked")
    try:
        conn.execute(
            "INSERT INTO predictions (match_id, user_id, innings, over_num, bucket, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (match_id, user["id"], req.innings, req.over, req.bucket, datetime.now(timezone.utc).isoformat()),
        )
        conn.commit()
    except Exception:
        conn.close()
        raise HTTPException(status_code=409, detail="Already predicted for this over")
    conn.close()
    return {"status": "ok", "over": req.over, "bucket": req.bucket}

@app.get("/api/matches/{match_id}/leaderboard")
def leaderboard(match_id: str):
    conn = get_conn()
    rows = conn.execute(
        """SELECT u.id as userId, u.name, SUM(p.points) as points
           FROM users u
           INNER JOIN predictions p ON u.id = p.user_id AND p.match_id = ?
           WHERE u.role != 'admin'
           GROUP BY u.id
           HAVING SUM(p.points) > 0
           ORDER BY points DESC, u.id ASC
           LIMIT 20""",
        (match_id,),
    ).fetchall()
    conn.close()
    return {"leaderboard": [dict(r) for r in rows]}

@app.post("/api/matches/{match_id}/chat")
async def post_chat(match_id: str, req: ChatReq, user=Depends(get_current_user)):
    # Rate limit: 5 messages per 10 seconds per user
    now_ts = time.time()
    q = chat_rate[user["id"]]
    while q and now_ts - q[0] > 10:
        q.popleft()
    if len(q) >= 5:
        raise HTTPException(status_code=429, detail="Rate limit exceeded (max 5 messages per 10s)")
    if not moderate_chat_message(req.text):
        raise HTTPException(status_code=422, detail="Message blocked by AI moderation")
    q.append(now_ts)
    created_at = datetime.now(timezone.utc).isoformat()
    conn = get_conn()
    conn.execute(
        "INSERT INTO chat_messages (match_id, user_id, user_name, text, created_at) VALUES (?, ?, ?, ?, ?)",
        (match_id, user["id"], user["name"], req.text, created_at),
    )
    conn.commit()
    conn.close()
    msg = {"type": "chat", "matchId": match_id, "userName": user["name"], "text": req.text, "createdAt": created_at}
    await broadcast(match_id, msg)
    return msg

@app.post("/api/matches/{match_id}/ask")
def ask_match(match_id: str, req: AskReq):
    scoreboard = compute_scoreboard(match_id)
    conn = get_conn()
    recent = conn.execute(
        "SELECT * FROM balls WHERE match_id=? ORDER BY seq DESC LIMIT 6", (match_id,)
    ).fetchall()
    conn.close()
    answer = ask_the_match(req.question, scoreboard, [dict(r) for r in recent])
    return {"answer": answer}

@app.post("/api/matches/{match_id}/simulate")
async def trigger_simulate(match_id: str, admin=Depends(require_admin)):
    ball = await simulate_one_ball(match_id)
    if not ball:
        raise HTTPException(status_code=404, detail="Match not found")
    return ball

# ----------------- WebSocket Hub with Replay -----------------
@app.websocket("/ws")
async def websocket_endpoint(
    websocket: WebSocket,
    matchId: str = Query(default="demo"),
    since: int = Query(default=0),
):
    await websocket.accept()
    # 1. Replay missed balls in order before registering for live fan-out
    conn = get_conn()
    missed = conn.execute(
        "SELECT * FROM balls WHERE match_id=? AND seq>? ORDER BY seq ASC", (matchId, since)
    ).fetchall()
    conn.close()
    for r in missed:
        await websocket.send_text(
            json.dumps({
                "type": "ball",
                "seq": r["seq"],
                "matchId": r["match_id"],
                "innings": r["innings"],
                "over": r["over_num"],
                "ballInOver": r["ball_in_over"],
                "runs": r["runs"],
                "isWicket": bool(r["is_wicket"]),
                "isLegal": bool(r["is_legal"]),
                "extraType": r["extra_type"],
                "batsman": r["batsman"],
                "bowler": r["bowler"],
                "commentary": r["commentary"],
            })
        )
    # 2. Register for live broadcast
    ws_clients[matchId].add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        ws_clients[matchId].discard(websocket)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)