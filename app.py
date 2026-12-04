import html
import re
from concurrent.futures import ThreadPoolExecutor

import requests
from flask import Flask, request, jsonify

app = Flask(__name__)

HEADERS = {"User-Agent": "ReplayAI/1.0"}
TIMEOUT = 5

STOPWORDS = set(
    "a an the is are was were be been do does did of in on at to for from with "
    "about and or but who what whats when where which why how tell me you i my "
    "please can could would should it its this that these those there search "
    "look up find reddit wikipedia think thinks say says".split()
)
MUSIC_WORDS = {"song", "songs", "album", "albums", "artist", "singer", "rapper",
               "music", "lyrics", "sings", "sang"}
BOOK_WORDS = {"book", "books", "novel", "novels", "author", "wrote"}

SEARCH_PATTERN = re.compile(
    r"\b(who|what|whats|when|where|which|why|how|latest|news|today|current|"
    r"price|score|search|look up|best|vs|versus|explain|tell me about|reddit|"
    r"wikipedia|recommend|meaning)\b"
)
SMALL_TALK = re.compile(
    r"\b(how are you|how r u|what'?s up|who are you|what are you|your name|"
    r"who made you|what can you do)\b"
)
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


def item(source, domain, title, snippet, url):
    return {
        "source": source,
        "domain": domain,
        "title": str(title or source)[:150],
        "snippet": " ".join(str(snippet or "").split())[:300],
        "url": url or "",
    }


def keywords(message, drop=()):
    words = [w.strip(".'-") for w in re.findall(r"[a-z0-9][a-z0-9'+#.-]*", message.lower())]
    kept = [w for w in words if w and w not in STOPWORDS and w not in drop]
    return " ".join(kept[:8]) or message.strip(" ?!.")


def safe(fn, arg):
    try:
        return fn(arg) or []
    except Exception:
        return []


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
    )]


def search_wikipedia(query):
    r = requests.get(
        "https://en.wikipedia.org/w/api.php",
        params={
            "action": "query",
            "list": "search",
            "srsearch": query[:200],
            "format": "json",
            "srlimit": 2,
        },
        headers=HEADERS,
        timeout=TIMEOUT,
    )
    out = []
    for h in r.json().get("query", {}).get("search", []):
        title = h["title"]
        out.append(item(
            "Wikipedia", "wikipedia.org", title,
            html.unescape(re.sub(r"<[^>]+>", "", h.get("snippet", ""))),
            "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"),
        ))
    return out


def search_reddit(query):
    # Reddit closed its own free search, so this uses the PullPush archive.
    r = requests.get(
        "https://api.pullpush.io/reddit/search/submission/",
        params={"q": query, "size": 4, "sort": "desc", "sort_type": "score"},
        headers=HEADERS,
        timeout=6,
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


def find_info(message):
    lower = message.lower().strip()

    m = WEATHER_PATTERN.search(lower)
    if m:
        city = re.sub(r"\b(today|tomorrow|tonight|right now|now|this week)\b", "", m.group(1))
        found = safe(get_weather, city.strip(" ?.!"))
        if found:
            return found

    jobs = []
    m = DEFINE_PATTERN.search(lower)
    if m:
        jobs.append((search_dictionary, m.group(1) or m.group(2)))

    is_question = (
        len(lower.split()) >= 3
        and ("?" in lower or SEARCH_PATTERN.search(lower))
        and not SMALL_TALK.search(lower)
    )
    if is_question:
        kw = keywords(message)
        is_code = bool(CODE_PATTERN.search(lower))
        if is_code:
            jobs.append((search_stackoverflow, kw))
            jobs.append((search_github, kw))
        if MUSIC_PATTERN.search(lower):
            jobs.append((search_music, keywords(message, MUSIC_WORDS)))
        if BOOK_PATTERN.search(lower):
            jobs.append((search_books, keywords(message, BOOK_WORDS)))
        jobs.append((search_wikipedia, message.strip(" ?!.")))
        jobs.append((search_reddit, kw))
        jobs.append((search_ddg, kw))
        if is_code or NEWS_PATTERN.search(lower):
            jobs.append((search_hackernews, kw))

    if not jobs:
        return []

    # Search every platform at the same time so replies stay fast.
    with ThreadPoolExecutor(max_workers=len(jobs)) as pool:
        futures = [pool.submit(safe, fn, arg) for fn, arg in jobs]
        results = [r for f in futures for r in f.result()]
    return results[:12]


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
    <div class="msg bot">Hey! I'm Replay AI. Ask me anything or just chat.</div>
  </div>
  <form id="form">
    <input id="input" type="text" placeholder="Ask Replay AI..." autocomplete="off" required />
    <button id="send" type="submit">Send</button>
  </form>
  <script>
    const AI_URL = "https://text.pollinations.ai/openai";
    const SYSTEM_PROMPT =
      "You are Replay AI, a friendly, casual assistant. Chat naturally, like a " +
      "helpful friend. Keep answers short unless the user asks for detail. " +
      "Write in plain text without markdown symbols. " +
      "Sometimes you will be given search results from sites like Wikipedia and " +
      "Reddit. Use them only if they actually help answer the question, and " +
      "ignore them if they are unrelated. Do not list the sources or paste links " +
      "in your reply. If you don't know something, say so instead of guessing.";

    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const send = document.getElementById("send");
    const chat = document.getElementById("chat");
    const chatHistory = [];

    function sleep(ms) {
      return new Promise((resolve) => setTimeout(resolve, ms));
    }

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

    async function getSources(text) {
      try {
        const res = await fetch("/api/search", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text }),
        });
        const data = await res.json();
        return data.results || [];
      } catch (err) {
        return [];
      }
    }

    async function askAI(text, sources) {
      let system = SYSTEM_PROMPT;
      if (sources.length) {
        system += "\n\nSearch results:\n" +
          sources.map((s) => "- [" + s.source + "] " + s.title + ": " + s.snippet).join("\n");
      }
      const messages = [{ role: "system", content: system }]
        .concat(chatHistory.slice(-10))
        .concat([{ role: "user", content: text }]);

      for (let attempt = 0; attempt < 4; attempt++) {
        const res = await fetch(AI_URL, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ model: "openai", messages: messages }),
        });
        if (res.status === 429) {
          await sleep(5000);
          continue;
        }
        if (!res.ok) {
          throw new Error("AI error " + res.status);
        }
        const data = await res.json();
        const choice = data.choices && data.choices[0];
        const reply = choice && choice.message && choice.message.content;
        return (reply || "").trim() || "I didn't come up with an answer. Try asking again.";
      }
      return "The free AI is busy right now. Wait a few seconds and try again.";
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text || send.disabled) return;
      send.disabled = true;
      addMsg(text, "user");
      input.value = "";
      const bubble = addMsg("Thinking...", "bot");

      try {
        const sources = await getSources(text);
        const reply = await askAI(text, sources);
        bubble.textContent = reply;
        chatHistory.push({ role: "user", content: text });
        chatHistory.push({ role: "assistant", content: reply });
        addRings(bubble, sources);
      } catch (err) {
        bubble.textContent = "Couldn't reach the AI (" + err.message + "). Try again in a moment.";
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


@app.route("/api/search", methods=["POST"])
def search():
    data = request.get_json(silent=True) or {}
    message = (data.get("message") or "").strip()
    if not message:
        return jsonify({"results": []})
    return jsonify({"results": find_info(message)})


if __name__ == "__main__":
    app.run(debug=True)
