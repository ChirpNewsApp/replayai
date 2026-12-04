import re
import requests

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
            params={"order": "desc", "sort": "relevance", "q": query, "site": "stackoverflow", "pagesize": 2},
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

    # 1. Weather check
    weather_match = re.search(r"weather\s+(?:in\s+)?([a-zA-Z\s]+)", lower)
    if weather_match:
        w = get_weather(weather_match.group(1).strip())
        if w:
            return [w]

    # 2. Dictionary check ("define X" or "meaning of X")
    def_match = re.search(r"(?:define|meaning of)\s+([a-zA-Z-]+)", lower)
    if def_match:
        d = search_dictionary(def_match.group(1).strip())
        if d:
            results.append(d)

    # 3. Coding check
    code_words = ["python", "javascript", "html", "css", "error", "bug", "code", "flask", "api", "git"]
    if any(word in lower for word in code_words):
        results.extend(search_stackoverflow(q))

    # 4. General knowledge (DuckDuckGo Instant + Wikipedia)
    ddg = search_ddg_instant(q)
    if ddg:
        results.append(ddg)
    results.extend(search_wikipedia(q))

    # 5. Tech / news fallback if nothing else hit
    if not results or "news" in lower:
        results.extend(search_hackernews(q))

    return results[:5]
