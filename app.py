import re
import requests
from flask import Flask, request, jsonify, render_template_string

app = Flask(__name__)

HEADERS = {"User-Agent": "ReplayAI/1.0 (https://github.com/replay-ai)"}
TIMEOUT = 5


def get_weather(city):
    try:
        geo = requests.get(
            "https://geocoding-api.open-meteo.com/v1/search",
            params={"name": city, "count": 1},
            timeout=TIMEOUT,
        ).json()
        if not geo.get("results"):
            return None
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
        return {
            "source": "Open-Meteo",
            "title": f"Weather in {place['name']}, {place.get('country', '')}",
            "snippet": f"Temperature: {cw.get('temperature')}°F | Wind: {cw.get('windspeed')} km/h",
            "url": "https://open-meteo.com/",
        }
    except Exception:
        return None


def search_dictionary(word):
    try:
        r = requests.get(
            f"https://api.dictionaryapi.dev/api/v2/entries/en/{word}",
            timeout=TIMEOUT,
        )
        if not r.ok:
            return None
        data = r.json()[0]
        meaning = data["meanings"][0]
        definition = meaning["definitions"][0]["definition"]
        return {
            "source": "Dictionary",
            "title": f"{data['word']} ({meaning['partOfSpeech']})",
            "snippet": definition,
            "url": data.get("sourceUrls", [""])[0],
        }
    except Exception:
        return None


def search_ddg_instant(query):
    try:
        r = requests.get(
            "https://api.duckduckgo.com/",
            params={"q": query, "format": "json", "no_html": 1, "skip_disambig": 1},
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        if not r.ok:
            return None
        data = r.json()
        if data.get("AbstractText"):
            return {
                "source": "DuckDuckGo",
                "title": data.get("Heading", query),
                "snippet": data["AbstractText"],
                "url": data.get("AbstractURL", ""),
            }
    except Exception:
        pass
    return None


def search_wikipedia(query):
    try:
        r = requests.get(
            "https://en.wikipedia.org/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query,
                "format": "json",
                "utf8": 1,
                "srlimit": 2,
            },
            headers=HEADERS,
            timeout=TIMEOUT,
        )
        if not r.ok:
            return []
        hits = r.json().get("query", {}).get("search", [])
        results = []
        for h in hits:
            clean_snippet = re.sub(r"<[^>]+>", "", h.get("snippet", ""))
            title = h["title"]
            results.append({
                "source": "Wikipedia",
                "title": title,
                "snippet": clean_snippet + "...",
                "url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
            })
        return results
    except Exception:
        return []


def search_stackoverflow(query):
    try:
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
        if not r.ok:
            return []
        return [
            {
                "source": "Stack Overflow",
                "title": item["title"],
                "snippet": f"Score: {item['score']} | Answers: {item['answer_count']}",
                "url": item["link"],
            }
            for item in r.json().get("items", [])
        ]
    except Exception:
        return []


def search_hackernews(query):
    try:
        r = requests.get(
            "https://hn.algolia.com/api/v1/search",
            params={"query": query, "hitsPerPage": 2},
            timeout=TIMEOUT,
        )
        if not r.ok:
            return []
        return [
            {
                "source": "Hacker News",
                "title": h.get("title") or "HN Post",
                "snippet": f"Points: {h.get('points', 0)} | Comments: {h.get('num_comments', 0)}",
                "url": h.get("url") or f"https://news.ycombinator.com/item?id={h.get('objectID')}",
            }
            for h in r.json().get("hits", [])
            if h.get("title")
        ]
    except Exception:
        return []


def smart_search(query):
    q = query.strip()
    lower = q.lower()
    results = []

    weather_match = re.search(r"weather\s+(?:in\s+)?([a-zA-Z\s]+)", lower)
    if weather_match:
        w = get_weather(weather_match.group(1).strip())
        if w:
            return [w]

    def_match = re.search(r"(?:define|meaning of)\s+([a-zA-Z-]+)", lower)
    if def_match:
        d = search_dictionary(def_match.group(1).strip())
        if d:
            results.append(d)

    code_words = ["python", "javascript", "html", "css", "error", "bug", "code", "flask", "api", "git"]
    if any(word in lower for word in code_words):
        results.extend(search_stackoverflow(q))

    ddg = search_ddg_instant(q)
    if ddg:
        results.append(ddg)
    results.extend(search_wikipedia(q))

    if not results or "news" in lower:
        results.extend(search_hackernews(q))

    return results[:5]


HTML = """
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
    .msg { padding: 12px 16px; border-radius: 12px; max-width: 85%; line-height: 1.5; }
    .user { background: #2563eb; align-self: flex-end; }
    .bot { background: #1c2230; border: 1px solid #2a3245; align-self: flex-start; }
    .card { margin-top: 8px; padding: 10px; background: #131722; border-radius: 8px; border: 1px solid #262c3a; }
    .card a { color: #60a5fa; text-decoration: none; font-weight: 600; }
    .badge { font-size: 11px; color: #9ca3af; text-transform: uppercase; margin-bottom: 4px; }
    form { display: flex; gap: 10px; padding: 14px 20px; background: #161a23; border-top: 1px solid #262c3a; }
    input { flex: 1; padding: 12px 14px; border-radius: 10px; border: 1px solid #2d3548; background: #0f1117; color: #fff; font-size: 15px; }
    button { padding: 12px 20px; border-radius: 10px; border: none; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
  </style>
</head>
<body>
  <header>Replay AI</header>
  <div id="chat">
    <div class="msg bot">Hey! Ask me anything — weather, definitions, coding questions, or facts.</div>
  </div>
  <form id="form">
    <input id="input" type="text" placeholder="Ask Replay AI..." autocomplete="off" required />
    <button type="submit">Send</button>
  </form>
  <script>
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const chat = document.getElementById("chat");

    function addMsg(html, cls) {
      const div = document.createElement("div");
      div.className = "msg " + cls;
      div.innerHTML = html;
      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return div;
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;
      addMsg(text.replace(/</g, "&lt;"), "user");
      input.value = "";
      const loading = addMsg("Searching...", "bot");

      try {
        const res = await fetch("/api/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ message: text }),
        });
        const data = await res.json();
        if (!data.results || data.results.length === 0) {
          loading.textContent = "I couldn't find anything for that. Try rephrasing!";
          return;
        }
        loading.innerHTML = data.results.map(r => `
          <div class="card">
            <div class="badge">${r.source}</div>
            <a href="${r.url}" target="_blank" rel="noopener">${r.title}</a>
            <div>${r.snippet}</div>
          </div>
        `).join("");
      } catch (err) {
        loading.textContent = "Something went wrong. Please try again.";
      }
    });
  </script>
</body>
</html>
"""


@app.route("/")
def home():
    return render_template_string(HTML)


@app.route("/api/chat", methods=["POST"])
def chat():
    data = request.get_json(silent=True) or {}
    query = (data.get("message") or "").strip()
    if not query:
        return jsonify({"results": []})
    return jsonify({"results": smart_search(query)})


if __name__ == "__main__":
    app.run(debug=True)
