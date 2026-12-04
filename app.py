import os
import json
from flask import Flask, request, jsonify, render_template_string
from openai import OpenAI
from ddgs import DDGS

app = Flask(__name__)

# Uses Vercel AI Gateway (change to any Free Tier model from vercel.com/ai-gateway/models)
MODEL = "openai/gpt-4o-mini"

SYSTEM_PROMPT = {
    "role": "system",
    "content": "You are a helpful, concise AI assistant. Use search_web whenever you need live, recent, or factual info you aren't sure about."
}

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "search_web",
            "description": "Search the internet for current events, live info, or facts.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "The search query"}
                },
                "required": ["query"],
            },
        },
    }
]

def search_web(query: str) -> str:
    try:
        results = DDGS().text(query, max_results=3)
        return str(results)[:2500]
    except Exception as e:
        return f"Search unavailable: {e}"

HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>My AI</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: #0f0f10; color: #ececec; display: flex; flex-direction: column; height: 100dvh; }
    header { padding: 14px 20px; background: #18181b; border-bottom: 1px solid #27272a; display: flex; justify-content: space-between; align-items: center; }
    header h1 { font-size: 17px; font-weight: 600; }
    header button { background: #27272a; color: #d4d4d8; border: none; padding: 7px 13px; border-radius: 8px; cursor: pointer; font-size: 13px; }
    header button:hover { background: #3f3f46; color: #fff; }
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
    <h1>My AI</h1>
    <button onclick="clearChat()">New Chat</button>
  </header>

  <div id="chat">
    <div class="msg ai">Hey! I'm powered by Vercel AI Gateway with live web search. Ask me anything!</div>
  </div>

  <div id="input-area">
    <form id="form">
      <input id="input" type="text" placeholder="Message your AI..." autocomplete="off" required />
      <button id="send" type="submit">Send</button>
    </form>
  </div>

  <script>
    const chat = document.getElementById("chat");
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const sendBtn = document.getElementById("send");
    let history = [];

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
      history = [];
      chat.innerHTML = '<div class="msg ai">Chat cleared! Ask me anything.</div>';
    }

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const text = input.value.trim();
      if (!text) return;

      addMessage(text, "user");
      history.push({ role: "user", content: text });
      input.value = "";
      sendBtn.disabled = true;

      const loading = addMessage("Thinking...", "ai");
      loading.classList.add("thinking");

      try {
        const res = await fetch("/chat", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ history: history.slice(-10) })
        });
        const data = await res.json();
        loading.remove();
        addMessage(data.reply, "ai", data.searched || []);
        history.push({ role: "assistant", content: data.reply });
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

@app.route("/chat", methods=["POST"])
def chat():
    # Automatically uses Vercel's built-in OIDC token when deployed on Vercel
    token = (
        request.headers.get("x-vercel-oidc-token")
        or os.environ.get("AI_GATEWAY_API_KEY")
        or os.environ.get("VERCEL_OIDC_TOKEN")
    )
    if not token:
        return jsonify({
            "reply": "Error: No Vercel token found. Make sure this is deployed on Vercel (or add AI_GATEWAY_API_KEY in Vercel Settings).",
            "searched": []
        })

    client = OpenAI(
        api_key=token,
        base_url="https://ai-gateway.vercel.sh/v1",
    )

    history = (request.json or {}).get("history", [])
    messages = [SYSTEM_PROMPT] + history
    searched = []

    try:
        response = client.chat.completions.create(
            model=MODEL,
            messages=messages,
            tools=TOOLS,
            tool_choice="auto",
        )
        msg = response.choices[0].message

        if msg.tool_calls:
            messages.append({
                "role": "assistant",
                "content": msg.content or "",
                "tool_calls": [
                    {
                        "id": tc.id,
                        "type": "function",
                        "function": {
                            "name": tc.function.name,
                            "arguments": tc.function.arguments,
                        },
                    }
                    for tc in msg.tool_calls
                ],
            })

            for tc in msg.tool_calls:
                if tc.function.name == "search_web":
                    args = json.loads(tc.function.arguments)
                    q = args.get("query", "")
                    searched.append(q)
                    result = search_web(q)
                    messages.append({
                        "role": "tool",
                        "tool_call_id": tc.id,
                        "content": result,
                    })

            response = client.chat.completions.create(
                model=MODEL,
                messages=messages,
            )
            msg = response.choices[0].message

        return jsonify({"reply": msg.content or "No response.", "searched": searched})
    except Exception as e:
        return jsonify({"reply": f"Error: {e}", "searched": searched})
