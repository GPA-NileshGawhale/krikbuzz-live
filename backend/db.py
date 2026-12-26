import sqlite3
import json
import os
from datetime import datetime, timezone

DB_PATH = os.getenv("DB_PATH", "krikbuzz.db")

def get_conn():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    return conn

def init_db():
    conn = get_conn()
    cur = conn.cursor()
    cur.executescript("""
    CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        name TEXT NOT NULL,
        role TEXT NOT NULL DEFAULT 'fan',
        created_at TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS matches (
        id TEXT PRIMARY KEY,
        title TEXT NOT NULL,
        team_a TEXT NOT NULL,
        team_b TEXT NOT NULL,
        status TEXT NOT NULL DEFAULT 'live',
        current_innings INTEGER NOT NULL DEFAULT 1,
        current_over INTEGER NOT NULL DEFAULT 0,
        last_seq INTEGER NOT NULL DEFAULT 0
    );

    CREATE TABLE IF NOT EXISTS balls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_id TEXT NOT NULL,
        seq INTEGER NOT NULL,
        innings INTEGER NOT NULL,
        over_num INTEGER NOT NULL,
        ball_in_over INTEGER NOT NULL,
        runs INTEGER NOT NULL,
        is_wicket INTEGER NOT NULL DEFAULT 0,
        is_legal INTEGER NOT NULL DEFAULT 1,
        extra_type TEXT,
        batsman TEXT NOT NULL,
        bowler TEXT NOT NULL,
        commentary TEXT,
        created_at TEXT NOT NULL,
        UNIQUE(match_id, seq)
    );

    CREATE TABLE IF NOT EXISTS predictions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        innings INTEGER NOT NULL,
        over_num INTEGER NOT NULL,
        bucket TEXT NOT NULL,
        scored INTEGER NOT NULL DEFAULT 0,
        points INTEGER NOT NULL DEFAULT 0,
        created_at TEXT NOT NULL,
        UNIQUE(match_id, user_id, innings, over_num)
    );

    CREATE TABLE IF NOT EXISTS chat_messages (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        match_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        user_name TEXT NOT NULL,
        text TEXT NOT NULL,
        created_at TEXT NOT NULL
    );
    """)
    # Seed the required always-live demo match
    cur.execute("""
        INSERT OR IGNORE INTO matches (id, title, team_a, team_b, status, current_innings, current_over, last_seq)
        VALUES ('demo', 'IND vs AUS - Live T20', 'IND', 'AUS', 'live', 1, 0, 0)
    """)
    conn.commit()
    conn.close()

def compute_scoreboard(match_id: str):
    conn = get_conn()
    balls = conn.execute(
        "SELECT * FROM balls WHERE match_id = ? ORDER BY seq ASC", (match_id,)
    ).fetchall()
    conn.close()

    total_runs = 0
    wickets = 0
    legal_balls = 0
    batsman_runs = {}
    bowler_wickets = {}

    for b in balls:
        total_runs += b["runs"]
        if b["is_wicket"]:
            wickets += 1
            bowler_wickets[b["bowler"]] = bowler_wickets.get(b["bowler"], 0) + 1
        if b["is_legal"]:
            legal_balls += 1
        batsman_runs[b["batsman"]] = batsman_runs.get(b["batsman"], 0) + (b["runs"] if not b["extra_type"] else 0)

    overs_completed = legal_balls // 6
    balls_rem = legal_balls % 6
    overs_str = f"{overs_completed}.{balls_rem}"
    run_rate = round((total_runs / legal_balls) * 6, 2) if legal_balls > 0 else 0.0

    return {
        "matchId": match_id,
        "runs": total_runs,
        "wickets": wickets,
        "overs": overs_str,
        "legalBalls": legal_balls,
        "runRate": run_rate,
        "lastSeq": balls[-1]["seq"] if balls else 0,
        "batsmanRuns": batsman_runs,
        "bowlerWickets": bowler_wickets,
    }