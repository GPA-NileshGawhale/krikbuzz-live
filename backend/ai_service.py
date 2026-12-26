import os
import re
import time
from dotenv import load_dotenv
from google import genai

# Load backend/.env BEFORE reading GEMINI_API_KEY
load_dotenv()

GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
client = genai.Client(api_key=GEMINI_API_KEY) if GEMINI_API_KEY else None
MODEL_NAME = "gemini-3.5-flash-lite"

print(
    "Gemini client loaded:",
    bool(client),
    "| Key starts with:",
    GEMINI_API_KEY[:6] if GEMINI_API_KEY else "EMPTY",
)

BANNED_FALLBACK = {"idiot", "stupid", "abuse", "kill", "hate", "trash"}
_last_ai_commentary_ts = 0.0


def generate_ball_commentary(ball: dict) -> str:
    global _last_ai_commentary_ts
    is_wicket = ball.get("isWicket", ball.get("is_wicket", False))
    extra_type = ball.get("extraType", ball.get("extra_type"))
    runs = ball.get("runs", 0)

    fallback = (
        f"WICKET! {ball['bowler']} strikes and sends {ball['batsman']} back!"
        if is_wicket
        else f"FOUR! {ball['batsman']} cracks it to the boundary off {ball['bowler']}!"
        if runs == 4
        else f"SIX! {ball['batsman']} launches {ball['bowler']} over the ropes!"
        if runs == 6
        else f"{ball['batsman']} scores {runs} run(s) off {ball['bowler']}."
    )

    # Throttle AI commentary to stay within free-tier quota (15 RPM):
    # Only call Gemini on wickets/boundaries AND at least 10 seconds apart.
    now = time.time()
    is_big_moment = is_wicket or runs >= 4
    if not client or not is_big_moment or (now - _last_ai_commentary_ts < 10):
        return fallback

    _last_ai_commentary_ts = now
    try:
        prompt = (
            f"Write ONE short, exciting cricket commentary sentence (max 15 words) strictly from this ball data. "
            f"Do not invent extra stats or players.\n"
            f"Batsman: {ball['batsman']}, Bowler: {ball['bowler']}, Runs: {runs}, "
            f"Wicket: {is_wicket}, Extra: {extra_type or 'none'}."
        )
        resp = client.models.generate_content(model=MODEL_NAME, contents=prompt)
        return (resp.text or fallback).strip().replace("\n", " ")
    except Exception as e:
        print("GEMINI COMMENTARY ERROR:", repr(e))
        return fallback


def moderate_chat_message(text: str) -> bool:
    """Returns True if message is SAFE, False if ABUSIVE (blocks with HTTP 422)."""
    lowered = text.lower()
    if any(re.search(rf"\b{w}\b", lowered) for w in BANNED_FALLBACK):
        return False
    if not client:
        return True
    try:
        prompt = (
            "You are a chat moderator for a live cricket match. "
            "Reply ONLY with 'SAFE' or 'BLOCK'. Block hate speech, slurs, harassment, or abuse. "
            f"Message: {text}"
        )
        resp = client.models.generate_content(model=MODEL_NAME, contents=prompt)
        return "BLOCK" not in (resp.text or "SAFE").upper()
    except Exception as e:
        print("GEMINI MODERATION ERROR:", repr(e))
        return True


def ask_the_match(question: str, scoreboard: dict, recent_balls: list) -> str:
    if not client:
        top_bat = max(scoreboard["batsmanRuns"].items(), key=lambda x: x[1], default=("None", 0))
        return (
            f"Based on stored data: Score is {scoreboard['runs']}/{scoreboard['wickets']} "
            f"in {scoreboard['overs']} overs (RR {scoreboard['runRate']}). "
            f"Top scorer so far: {top_bat[0]} ({top_bat[1]} runs)."
        )
    context = (
        f"Scoreboard: {scoreboard['runs']}/{scoreboard['wickets']} in {scoreboard['overs']} overs, "
        f"Run Rate: {scoreboard['runRate']}.\n"
        f"Batsman Runs: {scoreboard['batsmanRuns']}\n"
        f"Bowler Wickets: {scoreboard['bowlerWickets']}\n"
        f"Last 6 Balls: {[{k: b[k] for k in ('seq', 'over_num', 'ball_in_over', 'batsman', 'bowler', 'runs', 'is_wicket')} for b in recent_balls]}"
    )
    prompt = (
        "You are a strict cricket stats assistant. Answer the user's question using ONLY the JSON data below. "
        "NEVER invent numbers, players, or facts. If the data cannot answer the question, explicitly refuse by saying "
        "'I don't have enough data from this match to answer that.'\n\n"
        f"Data:\n{context}\n\nQuestion: {question}"
    )
    try:
        resp = client.models.generate_content(model=MODEL_NAME, contents=prompt)
        return (resp.text or "I don't have enough data from this match to answer that.").strip()
    except Exception as e:
        print("GEMINI ASK ERROR:", repr(e))
        return "AI is briefly busy (rate limit). Please try again in a few seconds."