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
    "User-Agent": "ReplayAI/2.0 (Replay Development; https://www.replaygg.xyz)"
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
    """Official Open-Meteo Free Weather API."""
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
    """Official GitHub Public Search API."""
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
    """Checks Reddit public JSON; falls back to open web search for site:reddit.com if blocked."""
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
    """Google News public RSS feed."""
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

    # Built-in Replay AI & ReplayGG knowledge
    if re.fullmatch(r"(hi|hey|hello|yo|sup|whats up|what's up)[!.\s]*", low):
        return (
            "Hey! I'm Replay AI—built from scratch by Replay Development (the makers of ReplayGG). "
            "Ask me anything about games, tech, live weather, news, GitHub repos, Reddit discussions, math, or ReplayGG!",
            ["Replay AI Brain"],
            [],
        )

    if any(p in low for p in ["replaygg", "replay gg", "replaygg.xyz", "clipping software"]):
        return (
            "ReplayGG is free, lightweight game clipping software by Replay Development for Windows 10/11 and macOS 14+ (Apple silicon).\n"
            "• Instant Replay (F8): Quietly buffers the last moments of your game and saves clips in under a second with hardware encoding.\n"
            "• Unlimited Recording (F9): Streams full sessions straight to disk.\n"
            "• Up to 4K 60fps: Choose 720p, 1080p, 1440p, or Native resolution, with custom hotkeys, a local MP4 clip library, and Discord Rich Presence.",
            ["ReplayGG Knowledge Base"],
            [{"name": "ReplayGG — Official Website", "url": "https://www.replaygg.xyz/"}],
        )

    if any(p in low for p in ["who are you", "what are you", "how do you work", "who made you"]):
        return (
            "I'm Replay AI, a custom research AI built from scratch by Replay Development (the creators of ReplayGG). "
            "I route your questions across open, ToS-friendly sources—Wikipedia, Wiktionary, GitHub, Stack Overflow, "
            "Hacker News, Reddit, Google News, Google Books, Open-Meteo, arXiv, and the open web—and link every source I use.",
            ["Replay AI Brain"],
            [{"name": "ReplayGG — replaygg.xyz", "url": "https://www.replaygg.xyz/"}],
        )

    if any(p in low for p in ["thank you", "thanks", "thx"]):
        return ("You're welcome! Hit me up anytime you need an answer.", ["Replay AI Brain"], [])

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

    # --- GENERAL WATERFALL ---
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

# --- 5. REPLAYGG-THEMED PUBLIC WEBSITE UI ---
HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Replay AI · by ReplayGG</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 36 36'%3E%3Crect width='36' height='36' rx='10' fill='%230d2618'/%3E%3Crect x='1' y='1' width='34' height='34' rx='9' fill='none' stroke='%2322c55e' stroke-opacity='0.45' stroke-width='1.5'/%3E%3Cpath d='M18 8.5a9.5 9.5 0 1 1-8.2 4.7' fill='none' stroke='%2322c55e' stroke-width='2.6' stroke-linecap='round'/%3E%3Cpath d='M7.5 9.5v4.8h4.8' fill='none' stroke='%2322c55e' stroke-width='2.6' stroke-linecap='round' stroke-linejoin='round'/%3E%3Cpolygon points='15.8,13.6 22.8,18 15.8,22.4' fill='%234ade80'/%3E%3C/svg%3E" />
  <style>
    :root {
      --bg: #09090b;
      --surface: #111114;
      --surface-2: #18181c;
      --border: #232329;
      --text: #f4f4f5;
      --muted: #9ca3af;
      --green: #22c55e;
      --green-bright: #4ade80;
      --green-dark: #16a34a;
      --green-soft: rgba(34, 197, 94, 0.12);
      --green-border: rgba(34, 197, 94, 0.28);
    }

    * {
      box-sizing: border-box;
      margin: 0;
      padding: 0;
      font-family: -apple-system, BlinkMacSystemFont, "Inter", "Segoe UI", Roboto, sans-serif;
    }

    body {
      background: radial-gradient(circle at 50% -15%, rgba(34, 197, 94, 0.13), transparent 48%), var(--bg);
      color: var(--text);
      display: flex;
      flex-direction: column;
      height: 100dvh;
    }

    /* Header */
    header {
      padding: 13px 20px;
      background: rgba(17, 17, 20, 0.85);
      backdrop-filter: blur(12px);
      border-bottom: 1px solid var(--border);
      display: flex;
      justify-content: space-between;
      align-items: center;
      gap: 12px;
    }

    .brand {
      display: flex;
      align-items: center;
      gap: 11px;
    }

    .logo-wrap {
      width: 34px;
      height: 34px;
      border-radius: 10px;
      background: linear-gradient(145deg, rgba(34, 197, 94, 0.22), rgba(22, 163, 74, 0.08));
      border: 1px solid var(--green-border);
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 0 18px rgba(34, 197, 94, 0.2);
      flex-shrink: 0;
    }

    .brand-text {
      display: flex;
      align-items: center;
      gap: 9px;
      flex-wrap: wrap;
    }

    .brand-text h1 {
      font-size: 16px;
      font-weight: 700;
      letter-spacing: -0.02em;
    }

    .brand-text h1 span {
      color: var(--green-bright);
    }

    .status-pill {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      font-size: 11px;
      font-weight: 600;
      letter-spacing: 0.04em;
      color: var(--green-bright);
      background: var(--green-soft);
      border: 1px solid var(--green-border);
      padding: 3px 9px;
      border-radius: 999px;
    }

    .status-dot {
      width: 6px;
      height: 6px;
      border-radius: 50%;
      background: var(--green);
      box-shadow: 0 0 8px var(--green);
      animation: pulse 2s infinite;
    }

    @keyframes pulse {
      0%, 100% { opacity: 1; }
      50% { opacity: 0.45; }
    }

    .header-actions {
      display: flex;
      align-items: center;
      gap: 8px;
    }

    .nav-btn {
      background: var(--surface-2);
      color: #d4d4d8;
      border: 1px solid var(--border);
      padding: 7px 12px;
      border-radius: 9px;
      cursor: pointer;
      font-size: 13px;
      font-weight: 500;
      text-decoration: none;
      transition: all 0.15s ease;
    }

    .nav-btn:hover {
      border-color: var(--green-border);
      color: #fff;
      background: #1f1f25;
    }

    .nav-btn.green-link {
      color: var(--green-bright);
      background: var(--green-soft);
      border-color: var(--green-border);
    }

    .nav-btn.green-link:hover {
      background: rgba(34, 197, 94, 0.22);
    }

    /* Chat Area */
    #chat {
      flex: 1;
      overflow-y: auto;
      padding: 24px 18px;
      display: flex;
      flex-direction: column;
      gap: 14px;
      max-width: 840px;
      width: 100%;
      margin: 0 auto;
    }

    .hero-card {
      background: linear-gradient(180deg, rgba(24, 24, 28, 0.9), rgba(17, 17, 20, 0.95));
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 22px;
      display: flex;
      flex-direction: column;
      gap: 12px;
    }

    .hero-top {
      display: flex;
      align-items: center;
      gap: 10px;
    }

    .hero-card h2 {
      font-size: 19px;
      font-weight: 700;
      letter-spacing: -0.02em;
    }

    .hero-card p {
      font-size: 14px;
      color: var(--muted);
      line-height: 1.55;
    }

    .suggestions {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
      margin-top: 4px;
    }

    .chip-btn {
      background: var(--bg);
      color: #d4d4d8;
      border: 1px solid var(--border);
      padding: 7px 12px;
      border-radius: 10px;
      font-size: 13px;
      cursor: pointer;
      transition: all 0.15s ease;
    }

    .chip-btn:hover {
      border-color: var(--green-border);
      color: var(--green-bright);
      background: var(--green-soft);
    }

    .msg {
      max-width: 85%;
      padding: 13px 16px;
      border-radius: 16px;
      line-height: 1.58;
      white-space: pre-wrap;
      word-wrap: break-word;
      font-size: 15px;
    }

    .user {
      align-self: flex-end;
      background: linear-gradient(135deg, var(--green), var(--green-dark));
      color: #03170a;
      font-weight: 500;
      border-bottom-right-radius: 4px;
      box-shadow: 0 4px 18px rgba(34, 197, 94, 0.18);
    }

    .ai {
      align-self: flex-start;
      background: var(--surface);
      border: 1px solid var(--border);
      border-bottom-left-radius: 4px;
    }

    .trace {
      font-size: 11px;
      color: var(--muted);
      margin-bottom: 7px;
      display: inline-block;
      background: var(--surface-2);
      border: 1px solid var(--border);
      padding: 2px 8px;
      border-radius: 6px;
    }

    .sources {
      margin-top: 10px;
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
    }

    .source-chip {
      font-size: 12px;
      color: var(--green-bright);
      background: var(--green-soft);
      border: 1px solid var(--green-border);
      padding: 4px 10px;
      border-radius: 999px;
      text-decoration: none;
      transition: all 0.15s ease;
    }

    .source-chip:hover {
      background: var(--green);
      color: #03170a;
      font-weight: 600;
    }

    .thinking {
      color: var(--green-bright);
      font-style: italic;
    }

    /* Input Bar */
    #input-area {
      padding: 14px 16px 16px;
      background: rgba(17, 17, 20, 0.92);
      border-top: 1px solid var(--border);
      display: flex;
      flex-direction: column;
      align-items: center;
      gap: 8px;
    }

    #form {
      display: flex;
      gap: 10px;
      max-width: 840px;
      width: 100%;
    }

    #input {
      flex: 1;
      padding: 13px 16px;
      border-radius: 12px;
      border: 1px solid var(--border);
      background: var(--bg);
      color: #fff;
      font-size: 15px;
      outline: none;
      transition: border-color 0.15s ease, box-shadow 0.15s ease;
    }

    #input:focus {
      border-color: var(--green);
      box-shadow: 0 0 0 3px rgba(34, 197, 94, 0.14);
    }

    #send {
      padding: 12px 22px;
      border-radius: 12px;
      border: none;
      background: linear-gradient(135deg, var(--green), var(--green-dark));
      color: #03170a;
      font-weight: 700;
      font-size: 14px;
      cursor: pointer;
      transition: transform 0.1s ease, filter 0.15s ease;
    }

    #send:hover {
      filter: brightness(1.08);
    }

    #send:active {
      transform: scale(0.98);
    }

    #send:disabled {
      opacity: 0.45;
      cursor: not-allowed;
    }

    .footer-note {
      font-size: 11px;
      color: #6b7280;
    }

    .footer-note a {
      color: var(--green-bright);
      text-decoration: none;
    }

    .footer-note a:hover {
      text-decoration: underline;
    }
  </style>
</head>
<body>
  <header>
    <div class="brand">
      <div class="logo-wrap" aria-hidden="true">
        <svg width="22" height="22" viewBox="0 0 24 24" fill="none">
          <path d="M12 4a8 8 0 1 1-6.9 3.95" stroke="#22c55e" stroke-width="2.3" stroke-linecap="round"/>
          <path d="M3.6 4.6v4.1h4.1" stroke="#22c55e" stroke-width="2.3" stroke-linecap="round" stroke-linejoin="round"/>
          <polygon points="10.2,8.4 16.3,12 10.2,15.6" fill="#4ade80"/>
        </svg>
      </div>
      <div class="brand-text">
        <h1>Replay <span>AI</span></h1>
        <span class="status-pill"><span class="status-dot"></span>READY</span>
      </div>
    </div>

    <div class="header-actions">
      <a class="nav-btn green-link" href="https://www.replaygg.xyz/" target="_blank" rel="noopener noreferrer">ReplayGG ↗</a>
      <button class="nav-btn" onclick="clearChat()">New Chat</button>
    </div>
  </header>

  <div id="chat">
    <div class="hero-card" id="welcome-card">
      <div class="hero-top">
        <h2>Never miss the answer.</h2>
      </div>
      <p>
        I'm <strong>Replay AI</strong>—a fast, from-scratch research brain by <strong>Replay Development</strong>.
        Ask me about facts, live weather, news, GitHub repos, Reddit discussions, coding help, math, or <strong>ReplayGG</strong>.
      </p>
      <div class="suggestions">
        <button class="chip-btn" onclick="quickAsk('What is ReplayGG?')">What is ReplayGG?</button>
        <button class="chip-btn" onclick="quickAsk('github game engine')">GitHub game engines</button>
        <button class="chip-btn" onclick="quickAsk('reddit best gaming mouse')">Reddit best gaming mouse</button>
        <button class="chip-btn" onclick="quickAsk('weather in Tokyo')">Weather in Tokyo</button>
      </div>
    </div>
  </div>

  <div id="input-area">
    <form id="form">
      <input id="input" type="text" placeholder="Ask Replay AI anything (facts, github, reddit, weather, news)..." autocomplete="off" required />
      <button id="send" type="submit">Send</button>
    </form>
    <div class="footer-note">
      Replay AI · Made by Replay Development · Clip your best plays at <a href="https://www.replaygg.xyz/" target="_blank" rel="noopener noreferrer">replaygg.xyz</a>
    </div>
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
            a.textContent = "↗ " + (s.name || "Source");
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
      chat.innerHTML = "";
      addMessage("Chat cleared. Ready for your next question!", "ai");
    }

    function quickAsk(question) {
      input.value = question;
      form.requestSubmit();
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      const welcome = document.getElementById("welcome-card");
      if (welcome) welcome.remove();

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
