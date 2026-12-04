import ast
import html
import operator
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from flask import Flask, request, jsonify, render_template_string
import requests
from ddgs import DDGS

app = Flask(__name__)

# Polite, unique User-Agent required by Wikipedia, GitHub, and Reddit ToS
HEADERS = {
    "User-Agent": "ScratchBrainAI/2.0 (Educational Open-Source Bot; Vercel)"
}

STOP_WORDS = {
    "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
    "what", "who", "where", "when", "why", "how", "which", "whom",
    "do", "does", "did", "can", "could", "would", "should", "will",
    "tell", "me", "about", "explain", "define", "meaning", "of", "in",
    "on", "at", "to", "for", "with", "by", "from", "up", "into", "or",
    "and", "but", "if", "it", "its", "this", "that", "these", "those",
    "my", "your", "please", "give", "find", "search", "info", "information",
    "github", "reddit", "google", "news", "book", "books", "stackoverflow"
}

# --- 1. SAFE MATH SOLVER ---
SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
}

def try_math(text: str):
    cleaned = text.lower().strip()
    cleaned = re.sub(r"^(what is|calculate|solve|compute)\s+", "", cleaned)
    cleaned = cleaned.replace("x", "*").replace("^", "**").strip(" ?=")
    if not re.fullmatch(r"[\d\s\+\-\*\/\(\)\.\%]+", cleaned):
        return None
    if not any(op in cleaned for op in "+-*/%"):
        return None
    try:
        def _eval(node):
            if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
                return node.value
            if isinstance(node, ast.BinOp) and type(node.op) in SAFE_OPS:
                left, right = _eval(node.left), _eval(node.right)
                if isinstance(node.op, ast.Pow) and abs(right) > 100:
                    raise ValueError("Exponent too large")
                return SAFE_OPS[type(node.op)](left, right)
            if isinstance(node, ast.UnaryOp) and type(node.op) in SAFE_OPS:
                return SAFE_OPS[type(node.op)](_eval(node.operand))
            raise ValueError("Unsupported")

        result = _eval(ast.parse(cleaned, mode="eval").body)
        if isinstance(result, float) and result.is_integer():
            result = int(result)
        return f"The answer is {result}."
    except Exception:
        return None

# --- 2. QUERY UNDERSTANDING & SENTENCE RANKER ---
def extract_keywords(text: str):
    words = re.findall(r"[a-zA-Z0-9']+", text.lower())
    return [w for w in words if w not in STOP_WORDS and len(w) > 1]

def extract_topic(text: str) -> str:
    q = text.strip().rstrip("?!.")
    patterns = [
        r"^(what is|what are|what was|what were|who is|who was|who are)\s+(a |an |the )?",
        r"^(tell me about|explain|describe|define|meaning of|what does)\s+(a |an |the )?",
        r"^(how does|how do|why is|why do|when did|where is)\s+(a |an |the )?",
        r"^(search|find|look up|check)\s+(on\s+)?(github|reddit|wikipedia|google|news|books)\s+(for|about)?\s*",
    ]
    for p in patterns:
        q = re.sub(p, "", q, flags=re.IGNORECASE).strip()
    q = re.sub(r"\s+(on github|on reddit|on wikipedia|news|mean)$", "", q, flags=re.IGNORECASE).strip()
    return q or text.strip()

def synthesize_answer(question: str, raw_text: str, max_sentences: int = 3) -> str:
    raw_text = re.sub(r"\s+", " ", raw_text).strip()
    sentences = re.split(r"(?<=[.!?])\s+", raw_text)
    sentences = [s.strip() for s in sentences if 25 <= len(s.strip()) <= 450]
    if not sentences:
        return raw_text[:500]

    q_keywords = set(extract_keywords(question))
    scored = []
    for idx, sent in enumerate(sentences):
        s_words = set(extract_keywords(sent))
        overlap = len(q_keywords & s_words)
        pos_bonus = 1.5 if idx == 0 else (0.7 if idx == 1 else 0.0)
        scored.append(((overlap * 2.0) + pos_bonus, idx, sent))

    top = sorted(scored, key=lambda x: x[0], reverse=True)[:max_sentences]
    top_ordered = sorted(top, key=lambda x: x[1])
    return " ".join(s for _, _, s in top_ordered)

# --- 3. TOS-FRIENDLY SOURCE CONNECTORS ---
def search_weather(text: str):
    """Official Open-Meteo Free Weather API (no key needed)."""
    m = re.search(r"weather\s+(?:in|for|at)\s+([a-zA-Z\s,]+)", text, re.IGNORECASE)
    if not m:
        return None
    city = m.group(1).strip(" ?.!").split(",")[0].strip()
    if not city:
        return None
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        places = geo.get("results")
        if not places:
            return None
        p = places[0]
        w = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": p["latitude"],
                "longitude": p["longitude"],
                "current": "temperature_2m,wind_speed_10m",
                "temperature_unit": "fahrenheit",
            },
            headers=HEADERS,
            timeout=2.5,
        ).json()
        cur = w.get("current", {})
        temp_f = cur.get("temperature_2m")
        wind = cur.get("wind_speed_10m")
        if temp_f is not None:
            temp_c = round((temp_f - 32) * 5 / 9, 1)
            loc = f"{p['name']}, {p.get('country', '')}".strip(", ")
            return {
                "text": f"Current weather in {loc}: {temp_f}°F ({temp_c}°C), wind speed {wind} km/h.",
                "sources": [{"name": f"Open-Meteo — {loc}", "url": "https://open-meteo.com/"}],
            }
    except Exception:
        pass
    return None

def search_wikipedia(topic: str):
    """Official Wikipedia MediaWiki API (CC BY-SA)."""
    try:
        s_res = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={"action": "query", "list": "search", "srsearch": topic, "srlimit": 3, "format": "json"},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        for item in s_res.get("query", {}).get("search", []):
            title = item["title"]
            p_res = requests.get(
                "https://en.wikipedia.org/w/api.php",
                params={
                    "action": "query", "prop": "extracts|info", "exintro": True,
                    "explaintext": True, "inprop": "url", "titles": title, "format": "json",
                },
                headers=HEADERS,
                timeout=2.5,
            ).json()
            for page in p_res.get("query", {}).get("pages", {}).values():
                extract = (page.get("extract") or "").strip()
                url = page.get("fullurl") or f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}"
                if len(extract) > 80 and "may refer to:" not in extract.lower()[:120]:
                    return {
                        "text": extract,
                        "sources": [{"name": f"Wikipedia — {title}", "url": url}],
                    }
    except Exception:
        pass
    return None

def search_wiktionary(topic: str):
    """Official Wiktionary API (CC BY-SA)."""
    try:
        word = topic.split()[0].lower()
        res = requests.get(
            "https://en.wiktionary.org/w/api.php",
            params={"action": "query", "prop": "extracts", "explaintext": True, "exchars": 700, "titles": word, "format": "json"},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        for page_id, page in res.get("query", {}).get("pages", {}).items():
            if page_id == "-1":
                continue
            extract = (page.get("extract") or "").strip()
            if len(extract) > 40:
                return {
                    "text": extract,
                    "sources": [{"name": f"Wiktionary — {word}", "url": f"https://en.wiktionary.org/wiki/{word}"}],
                }
    except Exception:
        pass
    return None

def search_github(topic: str):
    """Official GitHub Public Search API (no key needed for basic search)."""
    try:
        res = requests.get(
            "https://api.github.com/search/repositories",
            params={"q": topic, "sort": "stars", "order": "desc", "per_page": 3},
            headers={**HEADERS, "Accept": "application/vnd.github+json"},
            timeout=2.5,
        ).json()
        items = res.get("items", [])
        if not items:
            return None
        lines = []
        sources = []
        for repo in items:
            name = repo.get("full_name", "Unknown")
            desc = (repo.get("description") or "No description provided.").strip()
            stars = repo.get("stargazers_count", 0)
            lang = repo.get("language") or "Code"
            url = repo.get("html_url", "")
            lines.append(f"• {name} ({lang}, ⭐ {stars:,}): {desc}")
            if url:
                sources.append({"name": f"GitHub — {name}", "url": url})
        return {"text": "Top GitHub repositories I found:\n" + "\n".join(lines), "sources": sources}
    except Exception:
        pass
    return None

def search_stackoverflow(topic: str):
    """Official Stack Exchange / Stack Overflow Public API."""
    try:
        res = requests.get(
            "https://api.stackexchange.com/2.3/search/advanced",
            params={"order": "desc", "sort": "relevance", "q": topic, "site": "stackoverflow", "pagesize": 3},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        items = res.get("items", [])
        if not items:
            return None
        lines = []
        sources = []
        for q in items:
            title = html.unescape(q.get("title", ""))
            score = q.get("score", 0)
            answered = "✅ Answered" if q.get("is_answered") else "Open"
            link = q.get("link", "")
            lines.append(f"• {title} ({answered}, score {score})")
            if link:
                sources.append({"name": f"Stack Overflow — {title[:45]}", "url": link})
        return {"text": "Relevant Stack Overflow threads:\n" + "\n".join(lines), "sources": sources}
    except Exception:
        pass
    return None

def search_hackernews(topic: str):
    """Official Hacker News Algolia Public API."""
    try:
        res = requests.get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": topic, "tags": "story", "hitsPerPage": 3},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        hits = res.get("hits", [])
        if not hits:
            return None
        lines = []
        sources = []
        for h in hits:
            title = h.get("title", "")
            pts = h.get("points") or 0
            hn_url = f"https://news.ycombinator.com/item?id={h.get('objectID')}"
            if title:
                lines.append(f"• {title} ({pts} points)")
                sources.append({"name": f"HN — {title[:45]}", "url": hn_url})
        if lines:
            return {"text": "Top Hacker News discussions:\n" + "\n".join(lines), "sources": sources}
    except Exception:
        pass
    return None

def search_reddit(topic: str):
    """Checks Reddit public JSON; falls back to web search for site:reddit.com if blocked."""
    try:
        res = requests.get(
            "https://www.reddit.com/search.json",
            params={"q": topic, "sort": "relevance", "limit": 3},
            headers=HEADERS,
            timeout=2.5,
        )
        if res.status_code == 200:
            posts = res.json().get("data", {}).get("children", [])
            lines = []
            sources = []
            for p in posts:
                d = p.get("data", {})
                title = d.get("title", "")
                sub = d.get("subreddit_name_prefixed", "r/reddit")
                snippet = (d.get("selftext") or "").replace("\n", " ").strip()[:160]
                link = "https://www.reddit.com" + d.get("permalink", "")
                if title:
                    extra = f" — {snippet}..." if snippet else ""
                    lines.append(f"• [{sub}] {title}{extra}")
                    sources.append({"name": f"{sub} — {title[:40]}", "url": link})
            if lines:
                return {"text": "What people are saying on Reddit:\n" + "\n".join(lines), "sources": sources}
    except Exception:
        pass

    # Graceful fallback if Reddit blocks cloud server IPs
    try:
        results = DDGS().text(f"site:reddit.com {topic}", max_results=3)
        if results:
            lines = [f"• {r.get('title', '')}: {r.get('body', '')[:160]}" for r in results]
            sources = [{"name": f"Reddit — {r.get('title', '')[:45]}", "url": r.get("href", "")} for r in results if r.get("href")]
            return {"text": "Reddit discussions I found:\n" + "\n".join(lines), "sources": sources}
    except Exception:
        pass
    return None

def search_google_news(topic: str):
    """Google News public RSS feed (non-commercial use)."""
    try:
        res = requests.get(
            "https://news.google.com/rss/search",
            params={"q": topic, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            headers=HEADERS,
            timeout=2.5,
        )
        root = ET.fromstring(res.text)
        items = root.findall(".//item")[:3]
        headlines = []
        sources = []
        for item in items:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_date = (item.findtext("pubDate") or "").strip()[:16]
            if title:
                headlines.append(f"• {title} ({pub_date})")
                if link:
                    sources.append({"name": title[:50], "url": link})
        if headlines:
            return {"text": "Latest headlines from Google News:\n" + "\n".join(headlines), "sources": sources}
    except Exception:
        pass
    return None

def search_google_books(topic: str):
    """Official Google Books Public API."""
    try:
        res = requests.get(
            "https://www.googleapis.com/books/v1/volumes",
            params={"q": topic, "maxResults": 1},
            headers=HEADERS,
            timeout=2.5,
        ).json()
        items = res.get("items", [])
        if not items:
            return None
        info = items[0].get("volumeInfo", {})
        title = info.get("title", "Unknown Book")
        authors = ", ".join(info.get("authors", ["Unknown Author"]))
        desc = info.get("description", "")
        link = info.get("infoLink", "")
        if desc:
            return {
                "text": desc,
                "sources": [{"name": f"Google Books — {title} by {authors}", "url": link}],
            }
    except Exception:
        pass
    return None

def search_arxiv(topic: str):
    """Official arXiv Open Research API."""
    try:
        res = requests.get(
            "https://export.arxiv.org/api/query",
            params={"search_query": f"all:{topic}", "start": 0, "max_results": 2},
            headers=HEADERS,
            timeout=2.5,
        )
        root = ET.fromstring(res.text)
        ns = {"atom": "http://www.w3.org/2005/Atom"}
        entry = root.find("atom:entry", ns)
        if entry is not None:
            title = (entry.findtext("atom:title", "", ns) or "").strip()
            summary = (entry.findtext("atom:summary", "", ns) or "").strip()
            link = (entry.findtext("atom:id", "", ns) or "").strip()
            if summary:
                return {
                    "text": summary,
                    "sources": [{"name": f"arXiv — {title[:50]}", "url": link}],
                }
    except Exception:
        pass
    return None

def search_open_web(question: str):
    """Final fallback: open web search snippets."""
    try:
        results = DDGS().text(question, max_results=3)
        if not results:
            return None
        combined = " ".join(r.get("body", "") for r in results if r.get("body"))
        sources = [
            {"name": r.get("title", "Web Result")[:55], "url": r.get("href", "")}
            for r in results if r.get("href")
        ]
        if combined:
            return {"text": combined, "sources": sources}
    except Exception:
        pass
    return None

# --- 4. MAIN BRAIN CONTROLLER ---
def run_brain(user_msg: str):
    start_time = time.time()
    low = user_msg.lower().strip()
    checked = []

    def time_left():
        return (time.time() - start_time) < 7.0

    # Built-in conversational & utility brain
    if re.fullmatch(r"(hi|hey|hello|yo|sup|whats up|what's up)[!.\s]*", low):
        return (
            "Hey! I'm Scratch AI—a custom brain built from scratch. Ask me about facts, live weather, "
            "news, books, GitHub repos, Reddit discussions, coding help, or math!",
            ["Built-in Brain"],
            [],
        )

    if any(p in low for p in ["who are you", "what are you", "how do you work"]):
        return (
            "I'm a from-scratch research AI hosted on Vercel! I route your question through open, "
            "ToS-friendly sources (Wikipedia, Wiktionary, GitHub, Stack Overflow, Hacker News, Reddit, "
            "Google News, Google Books, Open-Meteo, arXiv, and the open web) and cite every answer.",
            ["Built-in Brain"],
            [],
        )

    if any(p in low for p in ["thank you", "thanks", "thx"]):
        return ("You're welcome! Ask me anything else anytime.", ["Built-in Brain"], [])

    if any(p in low for p in ["what time is it", "current time", "today's date", "what is the date"]):
        now = datetime.now(timezone.utc).strftime("%A, %B %d, %Y at %H:%M UTC")
        return (f"The current UTC date and time is {now}.", ["Built-in Clock"], [])

    math_ans = try_math(user_msg)
    if math_ans:
        return (math_ans, ["Built-in Math Engine"], [])

    topic = extract_topic(user_msg)

    # --- SMART INTENT SHORTCUTS ---
    if "weather" in low:
        checked.append("Open-Meteo")
        w = search_weather(user_msg)
        if w:
            return (w["text"], checked, w["sources"])

    if any(w in low for w in ["github", "repo", "repository", "open source"]):
        checked.append("GitHub")
        gh = search_github(topic)
        if gh:
            return (gh["text"], checked, gh["sources"])

    if any(w in low for w in ["reddit", "opinions on", "people say about", "worth buying"]):
        checked.append("Reddit")
        rd = search_reddit(topic)
        if rd:
            return (rd["text"], checked, rd["sources"])

    if any(w in low for w in ["news", "latest", "today", "recent", "headlines", "happened"]):
        checked.append("Google News")
        gn = search_google_news(topic)
        if gn:
            return (gn["text"], checked, gn["sources"])

    if any(w in low for w in ["book", "novel", "author", "wrote"]):
        checked.append("Google Books")
        gb = search_google_books(topic)
        if gb:
            return (synthesize_answer(user_msg, gb["text"]), checked, gb["sources"])

    if any(w in low for w in ["python", "javascript", "error", "bug", "html", "css", "sql", "code", "stackoverflow"]):
        checked.append("Stack Overflow")
        so = search_stackoverflow(topic)
        if so:
            return (so["text"], checked, so["sources"])

    if any(w in low for w in ["define ", "meaning of", "what does "]):
        checked.append("Wiktionary")
        wk = search_wiktionary(topic)
        if wk:
            return (synthesize_answer(user_msg, wk["text"]), checked, wk["sources"])

    # --- GENERAL WATERFALL (DIGS DEEPER IF NOT FOUND) ---
    waterfall = [
        ("Wikipedia", lambda: search_wikipedia(topic), True),
        ("Wiktionary", lambda: search_wiktionary(topic) if len(topic.split()) <= 2 else None, True),
        ("GitHub", lambda: search_github(topic), False),
        ("Stack Overflow", lambda: search_stackoverflow(topic), False),
        ("Hacker News", lambda: search_hackernews(topic), False),
        ("Reddit", lambda: search_reddit(topic), False),
        ("arXiv", lambda: search_arxiv(topic), True),
        ("Google News", lambda: search_google_news(topic), False),
        ("Open Web", lambda: search_open_web(user_msg), True),
    ]

    for name, fn, should_synthesize in waterfall:
        if name in checked or not time_left():
            continue
        checked.append(name)
        res = fn()
        if res:
            reply = synthesize_answer(user_msg, res["text"]) if should_synthesize else res["text"]
            return (reply, checked, res["sources"])

    return (
        f"I searched across {', '.join(checked)} for '{topic}', but couldn't find a strong match. "
        "Try asking with simpler keywords!",
        checked,
        [],
    )

# --- 5. PUBLIC WEBSITE UI ---
HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Scratch AI</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: #0f0f10; color: #ececec; display: flex; flex-direction: column; height: 100dvh; }
    header { padding: 14px 20px; background: #18181b; border-bottom: 1px solid #27272a; display: flex; justify-content: space-between; align-items: center; }
    header h1 { font-size: 17px; font-weight: 600; }
    header span { font-size: 12px; color: #a1a1aa; margin-left: 8px; font-weight: 400; }
    header button { background: #27272a; color: #d4d4d8; border: none; padding: 7px 13px; border-radius: 8px; cursor: pointer; font-size: 13px; }
    header button:hover { background: #3f3f46; color: #fff; }
    #chat { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; max-width: 820px; width: 100%; margin: 0 auto; }
    .msg { max-width: 85%; padding: 13px 16px; border-radius: 16px; line-height: 1.55; white-space: pre-wrap; word-wrap: break-word; font-size: 15px; }
    .user { align-self: flex-end; background: #2563eb; color: #fff; border-bottom-right-radius: 4px; }
    .ai { align-self: flex-start; background: #18181b; border: 1px solid #27272a; border-bottom-left-radius: 4px; }
    .trace { font-size: 11px; color: #a1a1aa; margin-bottom: 6px; display: block; }
    .sources { margin-top: 10px; display: flex; flex-wrap: wrap; gap: 6px; }
    .source-chip { font-size: 12px; color: #93c5fd; background: #1e293b; border: 1px solid #334155; padding: 4px 10px; border-radius: 99px; text-decoration: none; }
    .source-chip:hover { background: #2563eb; color: #fff; border-color: #2563eb; }
    .thinking { color: #a1a1aa; font-style: italic; }
    #input-area { padding: 14px 16px; background: #18181b; border-top: 1px solid #27272a; display: flex; justify-content: center; }
    #form { display: flex; gap: 10px; max-width: 820px; width: 100%; }
    #input { flex: 1; padding: 12px 16px; border-radius: 12px; border: 1px solid #3f3f46; background: #0f0f10; color: #fff; font-size: 15px; outline: none; }
    #input:focus { border-color: #2563eb; }
    #send { padding: 12px 20px; border-radius: 12px; border: none; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    #send:hover { background: #1d4ed8; }
    #send:disabled { opacity: 0.5; cursor: not-allowed; }
  </style>
</head>
<body>
  <header>
    <h1>Scratch AI <span>Multi-Source Brain</span></h1>
    <button onclick="clearChat()">New Chat</button>
  </header>

  <div id="chat">
    <div class="msg ai">Hey! I'm a custom AI built from scratch. Ask me about facts, weather, news, books, GitHub repos, Reddit discussions, coding help, or math—I'll dig through open sources and link where I found it!</div>
  </div>

  <div id="input-area">
    <form id="form">
      <input id="input" type="text" placeholder="Ask anything (e.g. weather in Tokyo, github flask, reddit best laptop)..." autocomplete="off" required />
      <button id="send" type="submit">Send</button>
    </form>
  </div>

  <script>
    const chat = document.getElementById("chat");
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const sendBtn = document.getElementById("send");

    function addMessage(text, role, checked = [], sources = []) {
      const div = document.createElement("div");
      div.className = "msg " + role;

      if (checked.length > 0) {
        const trace = document.createElement("span");
        trace.className = "trace";
        trace.textContent = "Sources checked: " + checked.join(" → ");
        div.appendChild(trace);
      }

      const body = document.createElement("div");
      body.textContent = text;
      div.appendChild(body);

      if (sources.length > 0) {
        const wrap = document.createElement("div");
        wrap.className = "sources";
        for (const s of sources) {
          if (s.url && (s.url.startsWith("https://") || s.url.startsWith("http://"))) {
            const a = document.createElement("a");
            a.className = "source-chip";
            a.href = s.url;
            a.target = "_blank";
            a.rel = "noopener noreferrer";
            a.textContent = "🔗 " + (s.name || "Source");
            wrap.appendChild(a);
          }
        }
        div.appendChild(wrap);
      }

      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return div;
    }

    function clearChat() {
      chat.innerHTML = '<div class="msg ai">Chat cleared! Ask me anything.</div>';
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      addMessage(text, "user");
      input.value = "";
      sendBtn.disabled = true;

      const loading = addMessage("Searching open sources...", "ai");
      loading.classList.add("thinking");

      try {
        const res = await fetch("/ask", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text })
        });
        const data = await res.json();
        loading.remove();
        addMessage(data.reply, "ai", data.checked || [], data.sources || []);
      } catch (err) {
        loading.remove();
        addMessage("Error: Could not reach the server.", "ai");
      } finally {
        sendBtn.disabled = false;
        input.focus();
      }
    });
  </script>
</body>
</html>
"""

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/ask", methods=["POST"])
def ask():
    msg = ((request.json or {}).get("message") or "").strip()
    if not msg:
        return jsonify({"reply": "Type a question to get started!", "checked": [], "sources": []})
    reply, checked, sources = run_brain(msg)
    return jsonify({"reply": reply, "checked": checked, "sources": sources})
