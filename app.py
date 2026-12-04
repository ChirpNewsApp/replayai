import ast
import html
import operator
import random
import re
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)

# Change this to your real site link so Wikipedia knows who is asking.
SITE_URL = "https://replayai-nu.vercel.app"
HEADERS = {"User-Agent": f"ReplayAI/1.0 ({SITE_URL})"}
TIMEOUT = 5

NOT_FOUND = "I couldn't find anything on that. Try fewer words, like just the name of the thing."

STOPWORDS = set(
    "a an the is are was were be been do does did of in on at to for from with "
    "about and or but who what whats when where which why how tell me you i im my "
    "please can could would should it its this that these those there search "
    "look up find reddit wikipedia think thinks say says give show know some any "
    "so if has have had will we they he she his her their your am as by".split()
)
MUSIC_WORDS = {"song", "songs", "album", "albums", "artist", "singer", "rapper",
               "music", "lyrics", "sings", "sang"}
BOOK_WORDS = {"book", "books", "novel", "novels", "author", "wrote"}

CODE_PATTERN = re.compile(
    r"\b(python|javascript|java|html|css|flask|react|node|sql|git|github|api|"
    r"code|coding|error|bug|function|vercel)\b"
)
MUSIC_PATTERN = re.compile(r"\b(" + "|".join(MUSIC_WORDS) + r")\b")
BOOK_PATTERN = re.compile(r"\b(" + "|".join(BOOK_WORDS) + r")\b")
NEWS_PATTERN = re.compile(r"\b(news|latest|tech|startup|ai|programming)\b")
DEFINE_PATTERN = re.compile(
    r"(?:define|definition of|meaning of)\s+([a-z-]+)|what does\s+([a-z-]+)\s+mean"
)
WEATHER_PATTERN = re.compile(r"weather\s+(?:in|for|at)\s+([a-z .'-]+)")

JOKES = [
    "Why did the computer go to the doctor? It caught a virus.",
    "Why don't programmers like nature? Too many bugs.",
    "What do you call a fake noodle? An impasta.",
]

SMALL_TALK = [(re.compile(p), replies) for p, replies in [
    (r"\b(can|could|do|will) (you|u) (even )?(code|program|write code|make (me )?(a |an )?(website|game|app))",
     ["I can't write code myself. I'm a homemade brain, so I look things up instead of "
      "making things up. Ask me a coding question and I'll check Stack Overflow and GitHub."]),
    (r"^(yo|hi|hey|heya|hello|sup|hiya|howdy|wsg|wassup)( there| bro| man)?$",
     ["Hey! What do you want to look up?", "Yo! Ask me about anything.", "Hey! What's up?"]),
    (r"\b(how are you|how r u|hows it going|how you doing)\b",
     ["Doing good! What do you want to know?"]),
    (r"^(whats up|what is up|wyd)$",
     ["Not much, just waiting to look something up for you."]),
    (r"\b(who are you|what are you|your name|are you (an? )?(real )?(ai|robot|bot|human|chatgpt))\b",
     ["I'm Replay AI, a homemade brain. I don't use an AI company. I look things up on "
      "Wikipedia, Reddit and other sites and tell you what I find."]),
    (r"\bwho (made|created|built) (you|u)\b",
     ["My creator built me from scratch in Python."]),
    (r"^help$|\bwhat (can|do) you do\b",
     ["Ask me about a person, place or thing and I'll look it up. I can also do math, "
      "define words (define ...) and check the weather (weather in ...)."]),
    (r"\bjoke\b", JOKES),
    (r"^(thanks|thank you|thx|ty)\b", ["No problem!", "Anytime!"]),
    (r"^(bye|goodbye|cya|see ya|see you|gn|good night)\b", ["See you later!"]),
    (r"^(lol|lmao|haha|ok|okay|k|cool|nice|bet|fr)$",
     ["Got anything you want me to look up?"]),
]]

MATH_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
NOT_MATH = {"9/11", "24/7", "50/50"}

EXTRA_LINES = [
    ("Stack Overflow", "Top Stack Overflow question: {title}"),
    ("GitHub", "GitHub project: {title}. {snippet}"),
    ("Apple Music", "Song: {title}. {snippet}"),
    ("Open Library", "Book: {title}. {snippet}"),
    ("Reddit", "On Reddit: {title}"),
    ("Hacker News", "On Hacker News: {title}"),
]


def clip(text, limit):
    text = " ".join(str(text or "").split())
    if len(text) <= limit:
        return text
    cut = text[:limit]
    end = cut.rfind(". ")
    return cut[:end + 1] if end > limit // 2 else cut.rstrip() + "..."


def item(source, domain, title, snippet, url, limit=300):
    return {
        "source": source,
        "domain": domain,
        "title": str(title or source)[:150],
        "snippet": clip(snippet, limit),
        "url": url or "",
    }


def keywords(message, drop=()):
    words = [w.strip(".'-") for w in re.findall(r"[a-z0-9][a-z0-9'+#.-]*", message.lower())]
    kept = [w for w in words if w and w not in STOPWORDS and w not in drop]
    return " ".join(kept[:8]) or message.strip(" ?!.")


def relevant(query, result):
    # Keep a result only if it mentions at least half of the words we searched for.
    words = [w for w in query.lower().split() if len(w) > 2]
    if not words:
        return True
    text = (result["title"] + " " + result["snippet"]).lower()
    hits = sum(w in text for w in words)
    return hits >= (len(words) + 1) // 2


def safe(fn, arg):
    try:
        return fn(arg) or []
    except Exception:
        return []


def calc(node):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float):
        return node.value
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
        value = calc(node.operand)
        return -value if isinstance(node.op, ast.USub) else value
    if isinstance(node, ast.BinOp) and type(node.op) in MATH_OPS:
        left, right = calc(node.left), calc(node.right)
        if isinstance(node.op, ast.Pow) and (abs(left) > 1000 or abs(right) > 30):
            raise ValueError("too big")
        return MATH_OPS[type(node.op)](left, right)
    raise ValueError("not math")


def try_math(text):
    expr = re.sub(r"^(what is|whats|calculate|calc|solve|how much is)\s+", "", text)
    expr = expr.rstrip(" =").strip()
    expr = re.sub(r"(?<=[\d)])\s*[x×]\s*(?=[\d(])", "*", expr)
    expr = expr.replace("^", "**").replace("÷", "/")
    if (
        len(expr) > 80
        or expr in NOT_MATH
        or not re.fullmatch(r"[\d\s.+\-*/()%]+", expr)
        or not re.search(r"\d\s*[+\-*/%]", expr)
    ):
        return None
    try:
        value = calc(ast.parse(expr, mode="eval").body)
        if isinstance(value, complex):
            return None
        if isinstance(value, float):
            value = round(value, 6)
            if value.is_integer():
                value = int(value)
    except ZeroDivisionError:
        return "You can't divide by zero."
    except Exception:
        return None
    return f"{expr.replace('**', '^')} = {value}"


def get_weather(city):
    geo = requests.get(
        "https://geocoding-api.open-meteo.com/v1/search",
        params={"name": city, "count": 1},
        timeout=TIMEOUT,
    ).json()
    if not geo.get("results"):
        return []
    place = geo["results"][0]
    weather = requests.get(
        "https://api.open-meteo.com/v1/forecast",
        params={
            "latitude": place["latitude"],
            "longitude": place["longitude"],
            "current_weather": True,
            "temperature_unit": "fahrenheit",
        },
        timeout=TIMEOUT,
    ).json()
    cw = weather.get("current_weather", {})
    return [item(
        "Open-Meteo", "open-meteo.com",
        f"Weather in {place['name']}, {place.get('country', '')}",
        f"Temperature: {cw.get('temperature')}°F, wind: {cw.get('windspeed')} km/h",
        "https://open-meteo.com/",
    )]


def search_dictionary(word):
    r = requests.get(
        f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}", timeout=TIMEOUT
    )
    if not r.ok:
        return []
    data = r.json()[0]
    meaning = data["meanings"][0]
    return [item(
        "Dictionary", "dictionaryapi.dev",
        f"{data['word']} ({meaning['partOfSpeech']})",
        meaning["definitions"][0]["definition"],
        (data.get("sourceUrls") or [""])[0],
    )]


def search_wikipedia(query):
    r = requests.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query[:200],
            "gsrlimit": 2,
            "prop": "extracts",
            "exintro": 1,
            "explaintext": 1,
            "exsentences": 3,
            "exlimit": 2,
        },
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    pages = r.json().get("query", {}).get("pages", {}).values()
    out = []
    for p in sorted(pages, key=lambda p: p.get("index", 99)):
        extract = (p.get("extract") or "").strip()
        if not extract or "refer to" in extract or extract.endswith(":"):
            continue
        out.append(item(
            "Wikipedia", "wikipedia.org", p["title"], extract,
            "https://en.wikipedia.org/wiki/" + p["title"].replace(" ", "_"),
            limit=600,
        ))
    return out


def search_ddg(query):
    data = requests.get(
        "https://api.duckduckgo.com/",
        params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
        headers=HEADERS,
        timeout=TIMEOUT,
    ).json()
    if not data.get("AbstractText"):
        return []
    return [item(
        "DuckDuckGo", "duckduckgo.com",
        data.get("Heading", query), data["AbstractText"], data.get("AbstractURL", ""),
        limit=600,
    )]


def search_reddit(query):
    # Reddit closed its own free search, so this uses the PullPush archive.
    r = requests.get(
        "https://api.pullpush.io/reddit/search/submission/",
        params={"q": query, "size": 4, "sort": "desc", "sort_type": "score"},
        headers=HEADERS,
        timeout=4,
    )
    out = []
    for p in r.json().get("data", []):
        if p.get("over_18"):
            continue
        body = (p.get("selftext") or "").strip()
        if body in ("[removed]", "[deleted]"):
            body = ""
        out.append(item(
            "Reddit", "reddit.com", p.get("title", ""),
            f"r/{p.get('subreddit', '')} ({p.get('score', 0)} upvotes) {body}",
            "https://www.reddit.com" + p.get("permalink", ""),
        ))
    return out[:2]


def search_stackoverflow(query):
    r = requests.get(
        "https://api.stackexchange.com/2.3/search/advanced",
        params={
            "order": "desc",
            "sort": "relevance",
            "q": query,
            "site": "stackoverflow",
            "pagesize": 2,
        },
        timeout=TIMEOUT,
    )
    return [
        item(
            "Stack Overflow", "stackoverflow.com", html.unescape(q["title"]),
            f"Score: {q['score']}, answers: {q['answer_count']}", q["link"],
        )
        for q in r.json().get("items", [])
    ]


def search_github(query):
    r = requests.get(
        "https://api.github.com/search/repositories",
        params={"q": query, "per_page": 2},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    return [
        item(
            "GitHub", "github.com", repo["full_name"],
            f"{repo.get('description') or 'No description'} ({repo.get('stargazers_count', 0)} stars)",
            repo["html_url"],
        )
        for repo in r.json().get("items", [])
    ]


def search_hackernews(query):
    r = requests.get(
        "https://hn.algolia.com/api/v1/search",
        params={"query": query, "tags": "story", "hitsPerPage": 2},
        timeout=TIMEOUT,
    )
    return [
        item(
            "Hacker News", "news.ycombinator.com", h["title"],
            f"Points: {h.get('points', 0)}, comments: {h.get('num_comments', 0)}",
            h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
        )
        for h in r.json().get("hits", [])
        if h.get("title")
    ]


def search_music(query):
    r = requests.get(
        "https://itunes.apple.com/search",
        params={"term": query, "media": "music", "entity": "song", "limit": 2},
        timeout=TIMEOUT,
    )
    return [
        item(
            "Apple Music", "music.apple.com",
            f"{s.get('trackName')} by {s.get('artistName')}",
            f"Album: {s.get('collectionName')}, released {str(s.get('releaseDate', ''))[:4]}",
            s.get("trackViewUrl", ""),
        )
        for s in r.json().get("results", [])
    ]


def search_books(query):
    r = requests.get(
        "https://openlibrary.org/search.json",
        params={"q": query, "limit": 2, "fields": "title,author_name,first_publish_year,key"},
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    return [
        item(
            "Open Library", "openlibrary.org", b.get("title", ""),
            f"By {', '.join(b.get('author_name', [])[:2]) or 'unknown'}, "
            f"first published {b.get('first_publish_year', 'unknown')}",
            "https://openlibrary.org" + b.get("key", ""),
        )
        for b in r.json().get("docs", [])
    ]


def find_info(text):
    m = WEATHER_PATTERN.search(text)
    if m:
        city = re.sub(r"\b(today|tomorrow|tonight|right now|now|this week)\b", "", m.group(1))
        found = safe(get_weather, city.strip(" ?.!"))
        if found:
            return found

    m = DEFINE_PATTERN.search(text)
    if m:
        found = safe(search_dictionary, m.group(1) or m.group(2))
        if found:
            return found

    kw = keywords(text)
    jobs = [(search_wikipedia, kw), (search_ddg, kw)]
    is_code = bool(CODE_PATTERN.search(text))
    if is_code:
        jobs.append((search_stackoverflow, kw))
        jobs.append((search_github, kw))
    if MUSIC_PATTERN.search(text):
        jobs.append((search_music, keywords(text, MUSIC_WORDS)))
    if BOOK_PATTERN.search(text):
        jobs.append((search_books, keywords(text, BOOK_WORDS)))
    jobs.append((search_reddit, kw))
    if is_code or NEWS_PATTERN.search(text):
        jobs.append((search_hackernews, kw))

    # Search every platform at the same time so replies stay fast.
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [(pool.submit(safe, fn, arg), arg) for fn, arg in jobs]
        return [r for f, arg in futures for r in f.result() if relevant(arg, r)]


def build_reply(results):
    first = {}
    for r in results:
        first.setdefault(r["source"], r)

    for name in ("Open-Meteo", "Dictionary"):
        if name in first:
            return f"{first[name]['title']}: {first[name]['snippet']}"

    parts = []
    main = first.get("Wikipedia") or first.get("DuckDuckGo")
    if main:
        parts.append(main["snippet"])
    for name, line in EXTRA_LINES:
        if name in first:
            parts.append(line.format(**first[name]))
    return "\n\n".join(parts)


def think(message):
    text = re.sub(r"[’']", "", message.lower()).strip(" ?!.")
    if not text:
        return "Type something and I'll look it up.", []

    answer = try_math(text)
    if answer:
        return answer, []

    if len(text.split()) <= 8:
        for pattern, replies in SMALL_TALK:
            if pattern.search(text):
                return random.choice(replies), []

    results = find_info(text)
    reply = build_reply(results)
    if not reply:
        return NOT_FOUND, []
    return reply, results


HTML = r"""
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Replay AI</title>
  <style>
    * { box-sizing: border-box; font-family: system-ui, -apple-system, sans-serif; }
    body { margin: 0; background: #0f1117; color: #f3f4f6; display: flex; flex-direction: column; height: 100vh; }
    header { padding: 16px 20px; background: #161a23; border-bottom: 1px solid #262c3a; font-weight: 700; font-size: 18px; }
    #chat { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; max-width: 800px; width: 100%; margin: 0 auto; }
    .msg { padding: 12px 16px; border-radius: 12px; max-width: 85%; line-height: 1.5; white-space: pre-wrap; }
    .user { background: #2563eb; align-self: flex-end; }
    .bot { background: #1c2230; border: 1px solid #2a3245; align-self: flex-start; }
    .rings { display: flex; margin-top: 12px; }
    .ring { width: 36px; height: 36px; border-radius: 50%; border: 3px solid #c9ccd3; background: transparent; display: flex; align-items: center; justify-content: center; margin-left: -10px; text-decoration: none; color: #c9ccd3; font-size: 13px; font-weight: 700; }
    .ring:first-child { margin-left: 0; }
    .ring:hover { border-color: #ffffff; }
    .ring img { width: 16px; height: 16px; border-radius: 3px; }
    form { display: flex; gap: 10px; padding: 14px 20px; background: #161a23; border-top: 1px solid #262c3a; }
    input { flex: 1; padding: 12px 14px; border-radius: 10px; border: 1px solid #2d3548; background: #0f1117; color: #fff; font-size: 15px; }
    button { padding: 12px 20px; border-radius: 10px; border: none; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    button:disabled { opacity: 0.5; cursor: default; }
  </style>
</head>
<body>
  <header>Replay AI</header>
  <div id="chat">
    <div class="msg bot">Hey! I'm Replay AI. Ask me about anything and I'll look it up. Tap the rings under an answer to read more.</div>
  </div>
  <form id="form">
    <input id="input" type="text" placeholder="Ask Replay AI..." autocomplete="off" required />
    <button id="send" type="submit">Send</button>
  </form>
  <script>
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const send = document.getElementById("send");
    const chat = document.getElementById("chat");

    function addMsg(text, cls) {
      const div = document.createElement("div");
      div.className = "msg " + cls;
      div.textContent = text;
      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return div;
    }

    function addRings(bubble, sources) {
      const seen = new Set();
      const row = document.createElement("div");
      row.className = "rings";
      sources.forEach((s) => {
        if (seen.has(s.source)) return;
        seen.add(s.source);
        const isLink = s.url && s.url.startsWith("http");
        const ring = document.createElement(isLink ? "a" : "span");
        ring.className = "ring";
        ring.title = s.source;
        if (isLink) {
          ring.href = s.url;
          ring.target = "_blank";
          ring.rel = "noopener";
        }
        const img = document.createElement("img");
        img.src = "https://www.google.com/s2/favicons?sz=64&domain=" + s.domain;
        img.alt = s.source;
        img.onerror = () => {
          img.remove();
          ring.textContent = s.source[0];
        };
        ring.appendChild(img);
        row.appendChild(ring);
      });
      if (seen.size) bubble.appendChild(row);
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text || send.disabled) return;
      send.disabled = true;
      addMsg(text, "user");
      input.value = "";
      const bubble = addMsg("Looking it up...", "bot");

      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text }),
        });
        if (!res.ok) throw new Error("error " + res.status);
        const data = await res.json();
        bubble.textContent = data.reply;
        addRings(bubble, data.sources || []);
      } catch (err) {
        bubble.textContent = "Something went wrong (" + err.message + "). Try again in a moment.";
      }
      send.disabled = false;
      chat.scrollTop = chat.scrollHeight;
      input.focus();
    });
  </script>
</body>
</html>
"""


@app.route("/")
def home():
    return HTML


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    message = str(data.get("message") or "").strip()[:500]
    reply, sources = think(message)
    return jsonify({"reply": reply, "sources": sources})


if __name__ == "__main__":
    app.run(debug=True)
