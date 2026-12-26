import { useEffect, useRef, useState } from "react";

const API_BASE = import.meta.env.VITE_API_BASE || "http://127.0.0.1:8000";
const WS_BASE = API_BASE.replace(/^http/, "ws");
const MATCH_ID = "demo";

export default function App() {
  const [token, setToken] = useState(localStorage.getItem("kb_token") || "");
  const [user, setUser] = useState(() => {
    try {
      return JSON.parse(localStorage.getItem("kb_user") || "null");
    } catch {
      return null;
    }
  });

  const [tab, setTab] = useState("feed"); // feed | predict | chat | ask
  const [wsStatus, setWsStatus] = useState("connecting");
  const [scoreboard, setScoreboard] = useState({
    runs: 0,
    wickets: 0,
    overs: "0.0",
    runRate: 0,
    lastSeq: 0,
  });
  const [balls, setBalls] = useState([]);
  const [chats, setChats] = useState([]);
  const [leaderboard, setLeaderboard] = useState([]);
  const [errorMsg, setErrorMsg] = useState("");
  const [infoMsg, setInfoMsg] = useState("");

  // Auth form
  const [showAuth, setShowAuth] = useState(false);
  const [authMode, setAuthMode] = useState("login");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");

  // Feature inputs
  const [predOver, setPredOver] = useState(1);
  const [predBucket, setPredBucket] = useState("6-10");
  const [chatText, setChatText] = useState("");
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [asking, setAsking] = useState(false);

  const lastSeqRef = useRef(0);
  const wsRef = useRef(null);
  const reconnectTimer = useRef(null);

  const flashError = (msg) => {
    setErrorMsg(msg);
    setInfoMsg("");
    setTimeout(() => setErrorMsg(""), 4000);
  };

  const flashInfo = (msg) => {
    setInfoMsg(msg);
    setErrorMsg("");
    setTimeout(() => setInfoMsg(""), 3500);
  };

  // Load initial match state and leaderboard
  const loadInitial = async () => {
    try {
      const mRes = await fetch(`${API_BASE}/api/matches`);
      const mData = await mRes.json();
      const demo = mData.matches?.find((m) => m.id === MATCH_ID);
      if (demo?.scoreboard) {
        setScoreboard(demo.scoreboard);
        const completedOvers = parseInt(demo.scoreboard.overs.split(".")[0], 10) || 0;
        setPredOver(completedOvers + 1);
      }
      const lbRes = await fetch(`${API_BASE}/api/matches/${MATCH_ID}/leaderboard`);
      const lbData = await lbRes.json();
      setLeaderboard(lbData.leaderboard || []);
    } catch {
      flashError("Could not reach backend API.");
    }
  };

  // WebSocket with auto-reconnect and seq replay
  useEffect(() => {
    loadInitial();
    let unmounted = false;

    const connect = () => {
      if (unmounted) return;
      setWsStatus("connecting");
      const url = `${WS_BASE}/ws?matchId=${MATCH_ID}&since=${lastSeqRef.current}`;
      const ws = new WebSocket(url);
      wsRef.current = ws;

      ws.onopen = () => setWsStatus("live");

      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === "ball") {
            if (data.seq > lastSeqRef.current) {
              lastSeqRef.current = data.seq;
            }
            if (data.scoreboard) {
              setScoreboard(data.scoreboard);
              const completed = parseInt(data.scoreboard.overs.split(".")[0], 10) || 0;
              setPredOver((prev) => (prev <= completed ? completed + 1 : prev));
            }
            setBalls((prev) => {
              if (prev.some((b) => b.seq === data.seq)) return prev;
              return [data, ...prev].slice(0, 40);
            });
          } else if (data.type === "commentary") {
            setBalls((prev) =>
              prev.map((b) => (b.seq === data.seq ? { ...b, commentary: data.commentary } : b))
            );
          } else if (data.type === "chat") {
            setChats((prev) => [...prev, data].slice(-50));
          }
        } catch {
          // ignore malformed message
        }
      };

      ws.onclose = () => {
        setWsStatus("reconnecting");
        if (!unmounted) {
          reconnectTimer.current = setTimeout(connect, 2000);
        }
      };

      ws.onerror = () => ws.close();
    };

    connect();
    const lbInterval = setInterval(loadInitial, 10000);

    return () => {
      unmounted = true;
      clearTimeout(reconnectTimer.current);
      clearInterval(lbInterval);
      wsRef.current?.close();
    };
  }, []);

  const handleAuth = async (e) => {
    e.preventDefault();
    const endpoint = authMode === "login" ? "/api/auth/login" : "/api/auth/signup";
    const body = authMode === "login" ? { email, password } : { email, password, name };
    try {
      const res = await fetch(`${API_BASE}${endpoint}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const data = await res.json();
      if (!res.ok) return flashError(data.detail || "Authentication failed");
      setToken(data.token);
      setUser(data.user);
      localStorage.setItem("kb_token", data.token);
      localStorage.setItem("kb_user", JSON.stringify(data.user));
      setShowAuth(false);
      flashInfo(`Welcome, ${data.user.name}!`);
    } catch {
      flashError("Network error during authentication.");
    }
  };

  const logout = () => {
    setToken("");
    setUser(null);
    localStorage.removeItem("kb_token");
    localStorage.removeItem("kb_user");
  };

  const submitPrediction = async () => {
    if (!token) {
      setShowAuth(true);
      return flashError("Please log in to submit a prediction.");
    }
    try {
      const res = await fetch(`${API_BASE}/api/matches/${MATCH_ID}/predictions`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ innings: 1, over: Number(predOver), bucket: predBucket }),
      });
      const data = await res.json();
      if (!res.ok) return flashError(data.detail || "Prediction rejected");
      flashInfo(`Locked in ${predBucket} runs for Over ${predOver}!`);
    } catch {
      flashError("Could not submit prediction.");
    }
  };

  const sendChat = async (e) => {
    e.preventDefault();
    if (!token) {
      setShowAuth(true);
      return flashError("Please log in to chat.");
    }
    if (!chatText.trim()) return;
    try {
      const res = await fetch(`${API_BASE}/api/matches/${MATCH_ID}/chat`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: `Bearer ${token}`,
        },
        body: JSON.stringify({ text: chatText.trim() }),
      });
      const data = await res.json();
      if (!res.ok) return flashError(data.detail || "Message blocked");
      setChatText("");
    } catch {
      flashError("Failed to send chat message.");
    }
  };

  const askMatch = async (e) => {
    e.preventDefault();
    if (!question.trim()) return;
    setAsking(true);
    setAnswer("");
    try {
      const res = await fetch(`${API_BASE}/api/matches/${MATCH_ID}/ask`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ question: question.trim() }),
      });
      const data = await res.json();
      setAnswer(data.answer || "No answer available.");
    } catch {
      flashError("Failed to ask AI assistant.");
    } finally {
      setAsking(false);
    }
  };

  return (
    <div className="min-h-screen max-w-md mx-auto bg-slate-950 text-slate-100 flex flex-col border-x border-slate-800">
      {/* Header */}
      <header className="px-4 py-3 bg-slate-900 border-b border-slate-800 flex items-center justify-between">
        <div>
          <h1 className="font-bold text-lg tracking-tight text-amber-400">Krikbuzz Live</h1>
          <p className="text-xs text-slate-400 flex items-center gap-1.5">
            <span
              className={`w-2 h-2 rounded-full ${
                wsStatus === "live" ? "bg-emerald-400 animate-pulse" : "bg-amber-400"
              }`}
            />
            {wsStatus === "live" ? "LIVE • IND vs AUS" : "Reconnecting..."}
          </p>
        </div>
        {user ? (
          <button
            onClick={logout}
            className="text-xs bg-slate-800 hover:bg-slate-700 px-3 py-1.5 rounded-full"
          >
            {user.name} (Logout)
          </button>
        ) : (
          <button
            onClick={() => setShowAuth(true)}
            className="text-xs bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold px-3 py-1.5 rounded-full"
          >
            Login / Signup
          </button>
        )}
      </header>

      {/* Live Scoreboard */}
      <section className="px-4 py-4 bg-gradient-to-br from-slate-900 to-slate-800 border-b border-slate-700">
        <div className="flex items-end justify-between">
          <div>
            <p className="text-xs uppercase tracking-wider text-slate-400">IND • 1st Innings</p>
            <p className="text-4xl font-extrabold mt-0.5">
              {scoreboard.runs}/{scoreboard.wickets}
            </p>
          </div>
          <div className="text-right">
            <p className="text-sm font-semibold text-amber-300">Overs {scoreboard.overs}</p>
            <p className="text-xs text-slate-300">CRR {scoreboard.runRate}</p>
          </div>
        </div>
      </section>

      {/* Alerts */}
      {errorMsg && (
        <div className="mx-3 mt-2 px-3 py-2 text-xs rounded bg-red-950 border border-red-700 text-red-200">
          {errorMsg}
        </div>
      )}
      {infoMsg && (
        <div className="mx-3 mt-2 px-3 py-2 text-xs rounded bg-emerald-950 border border-emerald-700 text-emerald-200">
          {infoMsg}
        </div>
      )}

      {/* Navigation Tabs */}
      <nav className="grid grid-cols-4 border-b border-slate-800 bg-slate-900 text-xs font-medium">
        {[
          ["feed", "Live Feed"],
          ["predict", "Predict"],
          ["chat", "Fan Chat"],
          ["ask", "Ask AI"],
        ].map(([id, label]) => (
          <button
            key={id}
            onClick={() => setTab(id)}
            className={`py-2.5 border-b-2 transition ${
              tab === id
                ? "border-amber-400 text-amber-300"
                : "border-transparent text-slate-400 hover:text-slate-200"
            }`}
          >
            {label}
          </button>
        ))}
      </nav>

      {/* Main Content */}
      <main className="flex-1 overflow-y-auto p-3 space-y-2.5">
        {tab === "feed" && (
          <>
            {balls.length === 0 ? (
              <p className="text-center text-sm text-slate-400 py-8">
                Waiting for next delivery...
              </p>
            ) : (
              balls.map((b) => (
                <article
                  key={b.seq}
                  className="p-3 rounded-lg bg-slate-900 border border-slate-800 flex gap-3"
                >
                  <div
                    className={`w-10 h-10 shrink-0 rounded-full flex items-center justify-center font-bold text-sm ${
                      b.isWicket
                        ? "bg-red-600 text-white"
                        : b.runs >= 4
                        ? "bg-emerald-500 text-slate-950"
                        : "bg-slate-800 text-slate-200"
                    }`}
                  >
                    {b.isWicket ? "W" : b.extraType === "wide" ? "WD" : b.runs}
                  </div>
                  <div className="min-w-0">
                    <p className="text-xs font-semibold text-amber-300">
                      Over {b.over}.{b.ballInOver} • {b.bowler} to {b.batsman}
                    </p>
                    <p className="text-sm text-slate-200 mt-0.5">
                      {b.commentary || "Generating commentary..."}
                    </p>
                  </div>
                </article>
              ))
            )}
          </>
        )}

        {tab === "predict" && (
          <div className="space-y-4">
            <div className="p-4 rounded-lg bg-slate-900 border border-slate-800 space-y-3">
              <h2 className="font-semibold text-sm text-amber-300">Predict Next Over Runs</h2>
              <div className="flex items-center gap-2 text-xs">
                <label className="text-slate-400">Over #</label>
                <input
                  type="number"
                  min={1}
                  max={20}
                  value={predOver}
                  onChange={(e) => setPredOver(e.target.value)}
                  className="w-20 px-2 py-1 rounded bg-slate-800 border border-slate-700"
                />
              </div>
              <div className="grid grid-cols-3 gap-2">
                {["0-5", "6-10", "11+"].map((bucket) => (
                  <button
                    key={bucket}
                    onClick={() => setPredBucket(bucket)}
                    className={`py-2 rounded text-xs font-semibold border ${
                      predBucket === bucket
                        ? "bg-amber-500 text-slate-950 border-amber-400"
                        : "bg-slate-800 text-slate-300 border-slate-700"
                    }`}
                  >
                    {bucket} runs
                  </button>
                ))}
              </div>
              <button
                onClick={submitPrediction}
                className="w-full py-2 rounded bg-emerald-500 hover:bg-emerald-400 text-slate-950 font-semibold text-sm"
              >
                Lock Prediction (+10 exact, +3 adjacent)
              </button>
            </div>

            <div className="p-4 rounded-lg bg-slate-900 border border-slate-800">
              <h2 className="font-semibold text-sm text-amber-300 mb-2">Live Leaderboard</h2>
              {leaderboard.length === 0 ? (
                <p className="text-xs text-slate-400">No scores yet.</p>
              ) : (
                <ul className="divide-y divide-slate-800 text-sm">
                  {leaderboard.map((row, idx) => (
                    <li key={row.userId} className="py-2 flex justify-between">
                      <span>
                        <span className="text-slate-500 mr-2">#{idx + 1}</span>
                        {row.name}
                      </span>
                      <span className="font-bold text-amber-400">{row.points} pts</span>
                    </li>
                  ))}
                </ul>
              )}
            </div>
          </div>
        )}

        {tab === "chat" && (
          <div className="flex flex-col h-full space-y-3">
            <div className="space-y-2 flex-1">
              {chats.length === 0 ? (
                <p className="text-center text-xs text-slate-400 py-6">
                  Say hi! Messages are AI-moderated (max 5 per 10s).
                </p>
              ) : (
                chats.map((c, i) => (
                  <div key={i} className="p-2.5 rounded bg-slate-900 border border-slate-800">
                    <p className="text-xs font-semibold text-amber-300">{c.userName}</p>
                    <p className="text-sm text-slate-200">{c.text}</p>
                  </div>
                ))
              )}
            </div>
            <form onSubmit={sendChat} className="flex gap-2">
              <input
                value={chatText}
                onChange={(e) => setChatText(e.target.value)}
                placeholder="Type a message..."
                className="flex-1 px-3 py-2 text-sm rounded bg-slate-800 border border-slate-700"
              />
              <button className="px-4 py-2 rounded bg-amber-500 text-slate-950 font-semibold text-sm">
                Send
              </button>
            </form>
          </div>
        )}

        {tab === "ask" && (
          <div className="space-y-3">
            <form onSubmit={askMatch} className="space-y-2">
              <label className="block text-xs text-slate-400">
                Ask anything about the live match (grounded strictly in stored data):
              </label>
              <input
                value={question}
                onChange={(e) => setQuestion(e.target.value)}
                placeholder="e.g. Who is the top scorer?"
                className="w-full px-3 py-2 text-sm rounded bg-slate-800 border border-slate-700"
              />
              <button
                disabled={asking}
                className="w-full py-2 rounded bg-amber-500 hover:bg-amber-400 text-slate-950 font-semibold text-sm disabled:opacity-50"
              >
                {asking ? "Thinking..." : "Ask the Match"}
              </button>
            </form>
            {answer && (
              <div className="p-3 rounded-lg bg-slate-900 border border-slate-700 text-sm text-slate-100">
                {answer}
              </div>
            )}
          </div>
        )}
      </main>

      {/* Auth Modal */}
      {showAuth && (
        <div className="fixed inset-0 bg-black/70 flex items-center justify-center p-4 z-50">
          <form
            onSubmit={handleAuth}
            className="w-full max-w-xs p-5 rounded-xl bg-slate-900 border border-slate-700 space-y-3"
          >
            <h2 className="font-bold text-base">
              {authMode === "login" ? "Login to Krikbuzz Live" : "Create Fan Account"}
            </h2>
            {authMode === "signup" && (
              <input
                required
                placeholder="Name"
                value={name}
                onChange={(e) => setName(e.target.value)}
                className="w-full px-3 py-2 text-sm rounded bg-slate-800 border border-slate-700"
              />
            )}
            <input
              required
              type="email"
              placeholder="Email"
              value={email}
              onChange={(e) => setEmail(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded bg-slate-800 border border-slate-700"
            />
            <input
              required
              type="password"
              placeholder="Password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              className="w-full px-3 py-2 text-sm rounded bg-slate-800 border border-slate-700"
            />
            <button className="w-full py-2 rounded bg-amber-500 text-slate-950 font-semibold text-sm">
              {authMode === "login" ? "Login" : "Sign Up"}
            </button>
            <div className="flex justify-between text-xs text-slate-400 pt-1">
              <button
                type="button"
                onClick={() => setAuthMode(authMode === "login" ? "signup" : "login")}
                className="underline"
              >
                {authMode === "login" ? "Need an account?" : "Already have an account?"}
              </button>
              <button type="button" onClick={() => setShowAuth(false)}>
                Cancel
              </button>
            </div>
          </form>
        </div>
      )}
    </div>
  );
}