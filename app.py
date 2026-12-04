import ast
import html
import math
import operator
import random
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from flask import Flask, request, jsonify, render_template_string
import requests
from ddgs import DDGS

app = Flask(__name__)

HEADERS = {
    "User-Agent": "ReplayAI/2.1 (Replay Development; https://www.replaygg.xyz)"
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

US_STATES = {
    "al": "Alabama", "ak": "Alaska", "az": "Arizona", "ar": "Arkansas",
    "ca": "California", "co": "Colorado", "ct": "Connecticut", "de": "Delaware",
    "fl": "Florida", "ga": "Georgia", "hi": "Hawaii", "id": "Idaho",
    "il": "Illinois", "in": "Indiana", "ia": "Iowa", "ks": "Kansas",
    "ky": "Kentucky", "la": "Louisiana", "me": "Maine", "md": "Maryland",
    "ma": "Massachusetts", "mi": "Michigan", "mn": "Minnesota", "ms": "Mississippi",
    "mo": "Missouri", "mt": "Montana", "ne": "Nebraska", "nv": "Nevada",
    "nh": "New Hampshire", "nj": "New Jersey", "nm": "New Mexico", "ny": "New York",
    "nc": "North Carolina", "nd": "North Dakota", "oh": "Ohio", "ok": "Oklahoma",
    "or": "Oregon", "pa": "Pennsylvania", "ri": "Rhode Island", "sc": "South Carolina",
    "sd": "South Dakota", "tn": "Tennessee", "tx": "Texas", "ut": "Utah",
    "vt": "Vermont", "va": "Virginia", "wa": "Washington", "wv": "West Virginia",
    "wi": "Wisconsin", "wy": "Wyoming", "dc": "District of Columbia"
}

WMO_CODES = {
    0: "Clear sky", 1: "Mainly clear", 2: "Partly cloudy", 3: "Overcast",
    45: "Foggy", 48: "Depositing rime fog",
    51: "Light drizzle", 53: "Moderate drizzle", 55: "Dense drizzle",
    61: "Light rain", 63: "Moderate rain", 65: "Heavy rain",
    66: "Light freezing rain", 67: "Heavy freezing rain",
    71: "Light snow", 73: "Moderate snow", 75: "Heavy snow", 77: "Snow grains",
    80: "Light rain showers", 81: "Moderate rain showers", 82: "Heavy rain showers",
    85: "Light snow showers", 86: "Heavy snow showers",
    95: "Thunderstorm", 96: "Thunderstorm with hail", 99: "Severe thunderstorm with hail"
}

# --- 1. SAFE MATH & UNIT CONVERTER ---
SAFE_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Pow: operator.pow,
    ast.Mod: operator.mod,
    ast.USub: operator.neg,
}

def try_unit_conversion(text: str):
    low = text.lower().strip().rstrip("?")
    m = re.search(
        r"(-?\d+(?:\.\d+)?)\s*(f|fahrenheit|c|celsius|miles?|mi|km|kilometers?|lbs?|pounds?|kg|kilograms?|ft|feet|meters?|m|inches?|in|cm)\s+(?:to|in)\s+(f|fahrenheit|c|celsius|miles?|mi|km|kilometers?|lbs?|pounds?|kg|kilograms?|ft|feet|meters?|m|inches?|in|cm)\b",
        low,
    )
    if not m:
        return None
    val = float(m.group(1))
    u1, u2 = m.group(2), m.group(3)

    def norm(u):
        if u in ("f", "fahrenheit"): return "f"
        if u in ("c", "celsius"): return "c"
        if u in ("mile", "miles", "mi"): return "mi"
        if u in ("km", "kilometer", "kilometers"): return "km"
        if u in ("lb", "lbs", "pound", "pounds"): return "lb"
        if u in ("kg", "kilogram", "kilograms"): return "kg"
        if u in ("ft", "feet"): return "ft"
        if u in ("m", "meter", "meters"): return "m"
        if u in ("in", "inch", "inches"): return "in"
        if u in ("cm",): return "cm"
        return u

    a, b = norm(u1), norm(u2)
    pairs = {
        ("f", "c"): ((val - 32) * 5 / 9, "°C"),
        ("c", "f"): ((val * 9 / 5) + 32, "°F"),
        ("mi", "km"): (val * 1.60934, "km"),
        ("km", "mi"): (val / 1.60934, "miles"),
        ("lb", "kg"): (val * 0.453592, "kg"),
        ("kg", "lb"): (val / 0.453592, "lbs"),
        ("ft", "m"): (val * 0.3048, "meters"),
        ("m", "ft"): (val / 0.3048, "feet"),
        ("in", "cm"): (val * 2.54, "cm"),
        ("cm", "in"): (val / 2.54, "inches"),
    }
    if (a, b) in pairs:
        res, label = pairs[(a, b)]
        return f"{val:g} {u1} is {round(res, 2):g} {label}."
    return None

def try_math(text: str):
    low = text.lower().strip().rstrip(" ?=")

    # Percentage: "20% of 150"
    pm = re.search(r"(\d+(?:\.\d+)?)\s*%\s*of\s*(\d+(?:\.\d+)?)", low)
    if pm:
        pct, total = float(pm.group(1)), float(pm.group(2))
        ans = round((pct / 100.0) * total, 6)
        ans = int(ans) if ans.is_integer() else ans
        return f"{pct:g}% of {total:g} is {ans}."

    # Square root: "square root of 144" or "sqrt 144"
    sm = re.search(r"(?:square root of|sqrt)\s*(\d+(?:\.\d+)?)", low)
    if sm:
        num = float(sm.group(1))
        ans = round(math.sqrt(num), 6)
        ans = int(ans) if ans.is_integer() else ans
        return f"The square root of {num:g} is {ans}."

    cleaned = re.sub(r"^(what is|whats|what's|calculate|solve|compute)\s+", "", low)
    cleaned = re.sub(r"\bplus\b", "+", cleaned)
    cleaned = re.sub(r"\bminus\b", "-", cleaned)
    cleaned = re.sub(r"\b(times|multiplied by)\b", "*", cleaned)
    cleaned = re.sub(r"\b(divided by|over)\b", "/", cleaned)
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
        if isinstance(result, float):
            result = int(result) if result.is_integer() else round(result, 6)
        return f"The answer is {result}."
    except Exception:
        return None

# --- 2. CONVERSATIONAL & SIMPLE CHAT LAYER ---
def try_conversation(user_msg: str):
    low = re.sub(r"[^a-z0-9\s']", "", user_msg.lower()).strip()

    # Greetings
    if re.fullmatch(r"(hi|hey|hello|yo|sup|hiya|heyy+|helloo+|good morning|good afternoon|good evening|whats up|what's up|wsg)", low):
        return (
            "Hey! I'm Replay AI—built from scratch by Replay Development. "
            "Ask me about weather, math, unit conversions, facts, news, GitHub repos, Reddit, or ReplayGG!",
            ["Replay AI Brain"],
            [],
        )

    # Casual one-word reactions / banter
    if re.fullmatch(r"(bro|bruh|dude|man|dawg|fr|lol|lmao|lmfao|haha|ok|okay|k|bet|nice|cool|wow|wtf|wdym|huh|what|wait|test|testing)", low):
        replies = {
            "test": "Loud and clear! Replay AI is online and ready.",
            "testing": "Loud and clear! Replay AI is online and ready.",
            "huh": "Need me to explain something or look something up? Just ask!",
            "what": "Go ahead—ask me a question and I'll dig up the answer!",
            "bro": "My bad if I missed something! What do you want to know? (Try weather, math, facts, news, GitHub, or ReplayGG.)",
            "bruh": "Haha my bad—hit me with a real question and I got you!",
        }
        return (
            replies.get(low, "I'm here! Ask me a question—like weather in your city, math, facts, news, or anything about ReplayGG."),
            ["Replay AI Brain"],
            [],
        )

    # User roasting / frustrated with the bot
    if any(p in low for p in ["you are dumb", "youre dumb", "you're dumb", "so dumb", "very dumb", "stupid", "useless", "trash", "terrible", "suck", "broken", "idiotic", "bad ai"]):
        return (
            "Fair enough, I'm still learning! I'm a lightweight custom AI built from scratch—not a giant LLM—so I work best with direct questions like:\n"
            "• \"weather in Sherrills Ford NC\"\n"
            "• \"20% of 150\" or \"72 F to C\"\n"
            "• \"What is quantum computing?\"\n"
            "• \"github game engine\" or \"reddit best gaming mouse\"",
            ["Replay AI Brain"],
            [],
        )

    # How are you
    if any(p in low for p in ["how are you", "how r u", "hows it going", "how's it going", "you good"]):
        return ("Doing great and running fast! What can I look up for you today?", ["Replay AI Brain"], [])

    # ReplayGG knowledge
    if any(p in low for p in ["replaygg", "replay gg", "replayggxyz", "clipping software"]):
        return (
            "ReplayGG is free, lightweight game clipping software by Replay Development for Windows 10/11 and macOS 14+ (Apple silicon).\n"
            "• Instant Replay (F8): Quietly buffers your gameplay and saves clips in under a second using hardware encoding.\n"
            "• Unlimited Recording (F9): Streams full sessions straight to disk.\n"
            "• Up to 4K 60fps: 720p, 1080p, 1440p, or Native resolution, custom hotkeys, local MP4 clip library, and Discord Rich Presence.",
            ["ReplayGG Knowledge Base"],
            [{"name": "ReplayGG — Official Website", "url": "https://www.replaygg.xyz/"}],
        )

    # Identity & help
    if any(p in low for p in ["who are you", "what are you", "who made you", "what can you do", "help"]):
        return (
            "I'm Replay AI, built from scratch by Replay Development (the makers of ReplayGG). Here's what I'm good at:\n"
            "• Live weather (e.g. \"weather in Sherrills Ford NC\")\n"
            "• Math & conversions (e.g. \"15% of 240\", \"10 miles to km\")\n"
            "• Facts & definitions (Wikipedia & Wiktionary)\n"
            "• News, GitHub repos, Stack Overflow, Hacker News & Reddit",
            ["Replay AI Brain"],
            [{"name": "ReplayGG — replaygg.xyz", "url": "https://www.replaygg.xyz/"}],
        )

    # Fun simple commands
    if "flip a coin" in low or "coin flip" in low or "heads or tails" in low:
        return (f"I flipped a coin: **{random.choice(['Heads', 'Tails'])}**!", ["Replay AI Brain"], [])

    if "roll a dice" in low or "roll a die" in low or "roll dice" in low:
        return (f"You rolled a **{random.randint(1, 6)}**!", ["Replay AI Brain"], [])

    if "tell me a joke" in low or low == "joke":
        jokes = [
            "Why do programmers prefer dark mode? Because light attracts bugs.",
            "Why did the gamer bring a ladder to the match? To carry the team to the next level.",
            "A SQL query walks into a bar, walks up to two tables, and asks: 'Can I join you?'",
            "There are 10 types of people in the world: those who understand binary, and those who don't.",
        ]
        return (random.choice(jokes), ["Replay AI Brain"], [])

    if any(p in low for p in ["thank you", "thanks", "thx", "appreciate it"]):
        return ("You're welcome! Hit me up anytime.", ["Replay AI Brain"], [])

    if any(p in low for p in ["bye", "goodbye", "see ya", "cya", "gn", "goodnight"]):
        return ("See ya! Don't forget to hit F8 on your best plays.", ["Replay AI Brain"], [])

    if any(p in low for p in ["what time is it", "current time", "todays date", "today's date", "what is the date", "what day is it"]):
        now = datetime.now(timezone.utc).strftime("%A, %B %d, %Y at %H:%M UTC")
        return (f"The current UTC date and time is {now}.", ["Built-in Clock"], [])

    return None

# --- 3. QUERY UNDERSTANDING & RELEVANCE CHECK ---
def extract_keywords(text: str):
    words = re.findall(r"[a-zA-Z0-9']+", text.lower())
    return [w for w in words if w not in STOP_WORDS and len(w) > 1]

def extract_topic(text: str) -> str:
    q = text.strip().rstrip("?!.")
    patterns = [
        r"^(what is|what's|whats|what are|what was|what were|who is|who's|whos|who was|who are)\s+(a |an |the )?",
        r"^(tell me about|explain|describe|define|meaning of|what does)\s+(a |an |the )?",
        r"^(how does|how do|why is|why do|when did|where is)\s+(a |an |the )?",
        r"^(search|find|look up|check)\s+(on\s+)?(github|reddit|wikipedia|google|news|books)\s+(for|about)?\s*",
    ]
    for p in patterns:
        q = re.sub(p, "", q, flags=re.IGNORECASE).strip()
    q = re.sub(r"\s+(on github|on reddit|on wikipedia|news|mean)$", "", q, flags=re.IGNORECASE).strip()
    return q or text.strip()

def is_relevant(query: str, title: str, text: str) -> bool:
    q_kw = set(extract_keywords(query))
    if not q_kw:
        return False
    combined_kw = set(extract_keywords(title + " " + text[:300]))
    overlap = len(q_kw & combined_kw)
    if len(q_kw) == 1:
        return overlap >= 1
    return (overlap / len(q_kw)) >= 0.5

def synthesize_answer(question: str, raw_text: str, max_sentences: int = 3) -> str:
    raw_text = re.sub(r"\s+", " ", raw_text).strip()
    sentences = re.split(r"(?<=[.!?])\s+", raw_text)
    sentences = [s.strip() for s in sentences if 20 <= len(s.strip()) <= 450]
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

# --- 4. SMART WEATHER (HANDLES "sherrills ford nc", "austin, tx", ETC.) ---
def search_weather(text: str):
    m = re.search(
        r"(?:weather|temperature|temp|forecast)\s+(?:in|for|at|of)\s+([a-zA-Z0-9\s,.-]+)",
        text,
        re.IGNORECASE,
    )
    if not m:
        m = re.search(r"([a-zA-Z\s,.-]+?)\s+(?:weather|temperature|forecast)\b", text, re.IGNORECASE)
    if not m:
        return None

    raw_loc = m.group(1).strip(" ?.!,").strip()
    raw_loc = re.sub(r"\b(right now|today|currently|please)\b", "", raw_loc, flags=re.IGNORECASE).strip(" ,")
    if not raw_loc:
        return None

    # Split out state abbreviation or full state name if present (e.g., "sherrills ford nc")
    target_state = None
    city_query = raw_loc

    parts = [p.strip() for p in raw_loc.split(",") if p.strip()]
    if len(parts) >= 2:
        city_query = parts[0]
        st = parts[1].lower()
        target_state = US_STATES.get(st, parts[1])
    else:
        tokens = raw_loc.split()
        if len(tokens) >= 2 and tokens[-1].lower() in US_STATES:
            target_state = US_STATES[tokens[-1].lower()]
            city_query = " ".join(tokens[:-1])
        else:
            for full_st in US_STATES.values():
                if raw_loc.lower().endswith(" " + full_st.lower()):
                    target_state = full_st
                    city_query = raw_loc[: -(len(full_st) + 1)].strip()
                    break

    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city_query, "count": 8, "language": "en", "format": "json"},
            headers=HEADERS,
            timeout=3.0,
        ).json()
        places = geo.get("results") or []

        # Pick the best matching city (prefer matching state if given)
        chosen = None
        if places:
            if target_state:
                for p in places:
                    admin1 = (p.get("admin1") or "").lower()
                    if target_state.lower() in admin1 or admin1 in target_state.lower():
                        chosen = p
                        break
            if not chosen:
                chosen = places[0]

        if not chosen:
            return None

        w = requests.get(
            "https://api.open-meteo.com/v1/forecast",
            params={
                "latitude": chosen["latitude"],
                "longitude": chosen["longitude"],
                "current": "temperature_2m,apparent_temperature,relative_humidity_2m,weather_code,wind_speed_10m",
                "temperature_unit": "fahrenheit",
                "wind_speed_unit": "mph",
            },
            headers=HEADERS,
            timeout=3.0,
        ).json()
        cur = w.get("current", {})
        temp_f = cur.get("temperature_2m")
        if temp_f is None:
            return None

        feels_f = cur.get("apparent_temperature")
        humidity = cur.get("relative_humidity_2m")
        wind_mph = cur.get("wind_speed_10m")
        cond = WMO_CODES.get(cur.get("weather_code"), "Current conditions")
        temp_c = round((temp_f - 32) * 5 / 9, 1)

        loc_parts = [chosen.get("name"), chosen.get("admin1"), chosen.get("country")]
        loc_str = ", ".join(p for p in loc_parts if p)

        details = [f"{cond} in {loc_str}: {temp_f}°F ({temp_c}°C)"]
        if feels_f is not None:
            details.append(f"feels like {feels_f}°F")
        if humidity is not None:
            details.append(f"humidity {humidity}%")
        if wind_mph is not None:
            details.append(f"wind {wind_mph} mph")

        return {
            "text": " · ".join(details) + ".",
            "sources": [{"name": f"Open-Meteo — {loc_str}", "url": "https://open-meteo.com/"}],
        }
    except Exception:
        return None

# --- 5. OTHER SOURCE CONNECTORS ---
def search_wikipedia(topic: str, original_q: str):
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
                    if is_relevant(topic, title, extract):
                        return {
                            "text": extract,
                            "sources": [{"name": f"Wikipedia — {title}", "url": url}],
                        }
    except Exception:
        pass
    return None

def search_wiktionary(topic: str):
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
        lines, sources = [], []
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
        lines, sources = [], []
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
        lines, sources = [], []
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
    try:
        res = requests.get(
            "https://www.reddit.com/search.json",
            params={"q": topic, "sort": "relevance", "limit": 3},
            headers=HEADERS,
            timeout=2.5,
        )
        if res.status_code == 200:
            posts = res.json().get("data", {}).get("children", [])
            lines, sources = [], []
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
    try:
        res = requests.get(
            "https://news.google.com/rss/search",
            params={"q": topic, "hl": "en-US", "gl": "US", "ceid": "US:en"},
            headers=HEADERS,
            timeout=2.5,
        )
        root = ET.fromstring(res.text)
        items = root.findall(".//item")[:3]
        headlines, sources = [], []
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

def search_open_web(question: str):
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

# --- 6. MAIN BRAIN CONTROLLER ---
def run_brain(user_msg: str):
    start_time = time.time()
    low = user_msg.lower().strip()
    checked = []

    def time_left():
        return (time.time() - start_time) < 7.0

    # 1. Conversational / simple social replies first
    convo = try_conversation(user_msg)
    if convo:
        return convo

    # 2. Unit conversions & Math
    conv = try_unit_conversion(user_msg)
    if conv:
        return (conv, ["Built-in Converter"], [])

    math_ans = try_math(user_msg)
    if math_ans:
        return (math_ans, ["Built-in Math Engine"], [])

    # 3. Weather (never fall back to random Wikipedia articles!)
    if any(w in low for w in ["weather", "temperature", "forecast", "how hot", "how cold"]):
        checked.append("Open-Meteo")
        w = search_weather(user_msg)
        if w:
            return (w["text"], checked, w["sources"])
        return (
            "I couldn't find that location for weather. Try typing a city name like \"weather in Sherrills Ford NC\" or \"weather in Charlotte\".",
            checked,
            [],
        )

    topic = extract_topic(user_msg)

    # 4. Smart intent shortcuts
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

    # 5. General Waterfall (with relevance guard so it doesn't return junk)
    waterfall = [
        ("Open Web", lambda: search_open_web(user_msg) if len(user_msg.split()) >= 4 else None, True),
        ("Wikipedia", lambda: search_wikipedia(topic, user_msg), True),
        ("Wiktionary", lambda: search_wiktionary(topic) if len(topic.split()) <= 2 else None, True),
        ("GitHub", lambda: search_github(topic), False),
        ("Stack Overflow", lambda: search_stackoverflow(topic), False),
        ("Hacker News", lambda: search_hackernews(topic), False),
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
        f"I couldn't find a clear answer for \"{user_msg}\". Try asking a bit more directly (like \"What is ...\", \"weather in ...\", or a math problem)!",
        checked,
        [],
    )

# --- 7. REPLAYGG-THEMED PUBLIC WEBSITE UI ---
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
      background: radial-gradient(circle at 50% -15%, rgba(34, 197, 94, 0.14), transparent 48%), var(--bg);
      color: var(--text);
      display: flex;
      flex-direction: column;
      height: 100dvh;
    }

    header {
      padding: 13px 20px;
      background: rgba(17, 17, 20, 0.88);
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
      background: linear-gradient(145deg, rgba(34, 197, 94, 0.24), rgba(22, 163, 74, 0.08));
      border: 1px solid var(--green-border);
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 0 18px rgba(34, 197, 94, 0.22);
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
    }

    #send:hover {
      filter: brightness(1.08);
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
      <h2>Never miss the answer.</h2>
      <p>
        I'm <strong>Replay AI</strong>—a fast, from-scratch research brain by <strong>Replay Development</strong>.
        Ask me about live weather, math, unit conversions, facts, news, GitHub repos, Reddit discussions, or <strong>ReplayGG</strong>.
      </p>
      <div class="suggestions">
        <button class="chip-btn" onclick="quickAsk('weather in Sherrills Ford NC')">Weather in Sherrills Ford NC</button>
        <button class="chip-btn" onclick="quickAsk('What is ReplayGG?')">What is ReplayGG?</button>
        <button class="chip-btn" onclick="quickAsk('20% of 150')">20% of 150</button>
        <button class="chip-btn" onclick="quickAsk('github game engine')">GitHub game engines</button>
      </div>
    </div>
  </div>

  <div id="input-area">
    <form id="form">
      <input id="input" type="text" placeholder="Ask Replay AI anything (weather, math, facts, github, reddit, news)..." autocomplete="off" required />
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

      const loading = addMessage("Thinking...", "ai");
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
