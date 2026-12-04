from flask import Flask, request, jsonify, render_template_string
from ddgs import DDGS

app = Flask(__name__)

HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>My Ollama AI</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: #0f0f10; color: #ececec; display: flex; flex-direction: column; height: 100dvh; }
    header { padding: 14px 20px; background: #18181b; border-bottom: 1px solid #27272a; display: flex; justify-content: space-between; align-items: center; gap: 10px; }
    header h1 { font-size: 17px; font-weight: 600; }
    .header-btns { display: flex; gap: 8px; }
    header button { background: #27272a; color: #d4d4d8; border: none; padding: 7px 13px; border-radius: 8px; cursor: pointer; font-size: 13px; }
    header button:hover { background: #3f3f46; color: #fff; }
    #url-bar { display: none; padding: 10px 20px; background: #1f1f23; border-bottom: 1px solid #27272a; gap: 8px; justify-content: center; }
    #url-bar.open { display: flex; }
    #ollama-url { flex: 1; max-width: 520px; padding: 8px 12px; border-radius: 8px; border: 1px solid #3f3f46; background: #0f0f10; color: #fff; font-size: 13px; }
    #save-url { padding: 8px 14px; border-radius: 8px; border: none; background: #2563eb; color: #fff; font-size: 13px; cursor: pointer; }
    #chat { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; max-width: 800px; width: 100%; margin: 0 auto; }
    .msg { max-width: 82%; padding: 12px 16px; border-radius: 16px; line-height: 1.55; white-space: pre-wrap; word-wrap: break-word; font-size: 15px; }
    .user { align-self: flex-end; background: #2563eb; color: #fff; border-bottom-right-radius: 4px; }
    .ai { align-self: flex-start; background: #18181b; border: 1px solid #27272a; border-bottom-left-radius: 4px; }
    .search-tag { font-size: 12px; color: #93c5fd; margin-bottom: 6px; display: block; }
    .thinking { color: #a1a1aa; font-style: italic; }
    #input-area { padding: 14px 16px; background: #18181b; border-top: 1px solid #27272a; display: flex; justify-content: center; }
    #form { display: flex; gap: 10px; max-width: 800px; width: 100%; }
    #input { flex: 1; padding: 12px 16px; border-radius: 12px; border: 1px solid #3f3f46; background: #0f0f10; color: #fff; font-size: 15px; outline: none; }
    #input:focus { border-color: #2563eb; }
    #send { padding: 12px 20px; border-radius: 12px; border: none; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    #send:hover { background: #1d4ed8; }
    #send:disabled { opacity: 0.5; cursor: not-allowed; }
  </style>
</head>
<body>
  <header>
    <h1>My Ollama AI (qwen3:8b)</h1>
    <div class="header-btns">
      <button onclick="toggleUrlBar()">⚙️ Ollama URL</button>
      <button onclick="clearChat()">New Chat</button>
    </div>
  </header>

  <div id="url-bar">
    <input id="ollama-url" type="text" placeholder="http://localhost:11434" />
    <button id="save-url" onclick="saveUrl()">Save</button>
  </div>

  <div id="chat">
    <div class="msg ai">Hey! I'm hosted on Vercel and connected directly to your Mac's Ollama (infinite usage + free web search). Ask me anything!</div>
  </div>

  <div id="input-area">
    <form id="form">
      <input id="input" type="text" placeholder="Message your AI..." autocomplete="off" required />
      <button id="send" type="submit">Send</button>
    </form>
  </div>

  <script>
    const MODEL = "qwen3:8b";
    const SYSTEM_PROMPT = {
      role: "system",
      content: "You are a helpful, concise AI assistant. Use search_web whenever you need live, recent, or factual info you aren't sure about."
    };
    const TOOLS = [
      {
        type: "function",
        function: {
          name: "search_web",
          description: "Search the internet for current events, live info, or facts.",
          parameters: {
            type: "object",
            properties: {
              query: { type: "string", description: "The search query" }
            },
            required: ["query"]
          }
        }
      }
    ];

    const chat = document.getElementById("chat");
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const sendBtn = document.getElementById("send");
    const urlBar = document.getElementById("url-bar");
    const urlInput = document.getElementById("ollama-url");

    let messages = [SYSTEM_PROMPT];
    urlInput.value = localStorage.getItem("ollama_url") || "http://localhost:11434";

    function getOllamaUrl() {
      return (localStorage.getItem("ollama_url") || "http://localhost:11434").replace(/\/$/, "");
    }

    function toggleUrlBar() {
      urlBar.classList.toggle("open");
    }

    function saveUrl() {
      const val = (urlInput.value.trim() || "http://localhost:11434").replace(/\/$/, "");
      localStorage.setItem("ollama_url", val);
      urlBar.classList.remove("open");
      addMessage("Saved Ollama URL: " + val, "ai");
    }

    function addMessage(text, role, searches = []) {
      const div = document.createElement("div");
      div.className = "msg " + role;
      if (searches.length > 0) {
        const tag = document.createElement("span");
        tag.className = "search-tag";
        tag.textContent = "🔍 Searched: " + searches.join(", ");
        div.appendChild(tag);
      }
      div.appendChild(document.createTextNode(text));
      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return div;
    }

    function clearChat() {
      messages = [SYSTEM_PROMPT];
      chat.innerHTML = '<div class="msg ai">Chat cleared! Ask me anything.</div>';
    }

    async function askOllama(useTools = true) {
      const body = {
        model: MODEL,
        messages: messages,
        stream: false,
        think: false
      };
      if (useTools) body.tools = TOOLS;

      const res = await fetch(getOllamaUrl() + "/api/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body)
      });
      if (!res.ok) throw new Error("Ollama returned status " + res.status);
      return await res.json();
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      addMessage(text, "user");
      messages.push({ role: "user", content: text });
      input.value = "";
      sendBtn.disabled = true;

      const loading = addMessage("Thinking...", "ai");
      loading.classList.add("thinking");
      const searched = [];

      try {
        let data = await askOllama(true);
        let msg = data.message;
        messages.push(msg);

        if (msg.tool_calls && msg.tool_calls.length > 0) {
          for (const tc of msg.tool_calls) {
            if (tc.function && tc.function.name === "search_web") {
              const args = typeof tc.function.arguments === "string"
                ? JSON.parse(tc.function.arguments)
                : tc.function.arguments;
              const q = args.query || "";
              searched.push(q);
              loading.textContent = "Searching the web for: " + q + "...";

              const searchRes = await fetch("/search", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ query: q })
              });
              const searchData = await searchRes.json();
              messages.push({ role: "tool", content: searchData.result });
            }
          }

          loading.textContent = "Reading search results...";
          data = await askOllama(false);
          msg = data.message;
          messages.push(msg);
        }

        loading.remove();
        addMessage(msg.content || "No response.", "ai", searched);
      } catch (err) {
        loading.remove();
        addMessage(
          "Could not reach Ollama at " + getOllamaUrl() +
          ". Make sure Ollama is open, you ran `launchctl setenv OLLAMA_ORIGINS \"*\"` + restarted Ollama, and you're using Chrome/Brave/Firefox.",
          "ai"
        );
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

@app.route("/search", methods=["POST"])
def search():
    query = (request.json or {}).get("query", "")
    try:
        results = DDGS().text(query, max_results=3)
        return jsonify({"result": str(results)[:2500]})
    except Exception as e:
        return jsonify({"result": f"Search unavailable: {e}"})
