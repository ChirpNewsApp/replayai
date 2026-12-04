from flask import Flask, request, jsonify, render_template_string
from ddgs import DDGS

app = Flask(__name__)

HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Public AI</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; }
    body { background: #0f0f10; color: #ececec; display: flex; flex-direction: column; height: 100dvh; }
    header { padding: 12px 20px; background: #18181b; border-bottom: 1px solid #27272a; display: flex; justify-content: space-between; align-items: center; gap: 10px; flex-wrap: wrap; }
    header h1 { font-size: 17px; font-weight: 600; }
    .controls { display: flex; gap: 8px; align-items: center; }
    select, header button { background: #27272a; color: #ececec; border: 1px solid #3f3f46; padding: 7px 12px; border-radius: 8px; cursor: pointer; font-size: 13px; }
    header button:hover { background: #3f3f46; }
    #status-bar { padding: 10px 20px; background: #1e1b4b; border-bottom: 1px solid #312e81; font-size: 13px; color: #c7d2fe; display: flex; flex-direction: column; gap: 6px; }
    #status-bar.hidden { display: none; }
    #progress-track { width: 100%; height: 6px; background: #312e81; border-radius: 99px; overflow: hidden; }
    #progress-fill { height: 100%; width: 0%; background: #60a5fa; transition: width 0.2s; }
    #chat { flex: 1; overflow-y: auto; padding: 20px; display: flex; flex-direction: column; gap: 14px; max-width: 820px; width: 100%; margin: 0 auto; }
    .msg { max-width: 82%; padding: 12px 16px; border-radius: 16px; line-height: 1.55; white-space: pre-wrap; word-wrap: break-word; font-size: 15px; }
    .user { align-self: flex-end; background: #2563eb; color: #fff; border-bottom-right-radius: 4px; }
    .ai { align-self: flex-start; background: #18181b; border: 1px solid #27272a; border-bottom-left-radius: 4px; }
    .search-tag { font-size: 12px; color: #93c5fd; margin-bottom: 6px; display: block; }
    #input-area { padding: 14px 16px; background: #18181b; border-top: 1px solid #27272a; display: flex; justify-content: center; }
    #form { display: flex; gap: 8px; max-width: 820px; width: 100%; align-items: center; }
    #search-toggle { padding: 11px 13px; border-radius: 12px; border: 1px solid #3f3f46; background: #27272a; color: #a1a1aa; cursor: pointer; font-size: 13px; white-space: nowrap; }
    #search-toggle.active { background: #1d4ed8; border-color: #3b82f6; color: #fff; }
    #input { flex: 1; padding: 12px 16px; border-radius: 12px; border: 1px solid #3f3f46; background: #0f0f10; color: #fff; font-size: 15px; outline: none; }
    #input:focus { border-color: #2563eb; }
    #send { padding: 12px 20px; border-radius: 12px; border: none; background: #2563eb; color: #fff; font-weight: 600; cursor: pointer; }
    #send:hover { background: #1d4ed8; }
    #send:disabled, #input:disabled { opacity: 0.5; cursor: not-allowed; }
  </style>
</head>
<body>
  <header>
    <h1>Public AI</h1>
    <div class="controls">
      <select id="model-select" title="Choose AI Model">
        <option value="Llama-3.2-1B-Instruct-q4f16_1-MLC">Llama 3.2 1B (Fastest)</option>
        <option value="Qwen2.5-1.5B-Instruct-q4f16_1-MLC">Qwen 2.5 1.5B (Balanced)</option>
        <option value="Llama-3.2-3B-Instruct-q4f16_1-MLC">Llama 3.2 3B (Smarter)</option>
      </select>
      <button id="clear-btn">New Chat</button>
    </div>
  </header>

  <div id="status-bar">
    <div id="status-text">Initializing AI in your browser...</div>
    <div id="progress-track"><div id="progress-fill"></div></div>
  </div>

  <div id="chat">
    <div class="msg ai">Hey! I run 100% free right in your browser (infinite usage). Give me a moment to load the AI model, then ask me anything! Turn on "🔍 Web" if you want live internet search.</div>
  </div>

  <div id="input-area">
    <form id="form">
      <button type="button" id="search-toggle" title="Toggle live web search">🔍 Web: OFF</button>
      <input id="input" type="text" placeholder="Loading AI model..." autocomplete="off" disabled required />
      <button id="send" type="submit" disabled>Send</button>
    </form>
  </div>

  <script type="module">
    import * as webllm from "https://esm.run/@mlc-ai/web-llm";

    const SYSTEM_PROMPT = {
      role: "system",
      content: "You are a helpful, friendly, and concise AI assistant."
    };

    const chat = document.getElementById("chat");
    const form = document.getElementById("form");
    const input = document.getElementById("input");
    const sendBtn = document.getElementById("send");
    const clearBtn = document.getElementById("clear-btn");
    const modelSelect = document.getElementById("model-select");
    const searchToggle = document.getElementById("search-toggle");
    const statusBar = document.getElementById("status-bar");
    const statusText = document.getElementById("status-text");
    const progressFill = document.getElementById("progress-fill");

    let engine = null;
    let webSearchEnabled = false;
    let history = [SYSTEM_PROMPT];

    searchToggle.addEventListener("click", () => {
      webSearchEnabled = !webSearchEnabled;
      searchToggle.classList.toggle("active", webSearchEnabled);
      searchToggle.textContent = webSearchEnabled ? "🔍 Web: ON" : "🔍 Web: OFF";
    });

    clearBtn.addEventListener("click", () => {
      history = [SYSTEM_PROMPT];
      chat.innerHTML = '<div class="msg ai">Chat cleared! Ask me anything.</div>';
    });

    function addMessage(text, role, searchLabel = "") {
      const div = document.createElement("div");
      div.className = "msg " + role;
      if (searchLabel) {
        const tag = document.createElement("span");
        tag.className = "search-tag";
        tag.textContent = "🔍 Searched: " + searchLabel;
        div.appendChild(tag);
      }
      const span = document.createElement("span");
      span.textContent = text;
      div.appendChild(span);
      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return span;
    }

    async function loadModel(modelId) {
      input.disabled = true;
      sendBtn.disabled = true;
      modelSelect.disabled = true;
      statusBar.classList.remove("hidden");
      progressFill.style.width = "0%";
      statusText.textContent = "Loading " + modelId + " (cached in browser after first load)...";

      if (!navigator.gpu) {
        statusText.textContent = "Your browser doesn't support WebGPU. Please open this site in Chrome, Edge, or a recent Safari/Firefox.";
        return;
      }

      try {
        engine = await webllm.CreateMLCEngine(modelId, {
          initProgressCallback: (report) => {
            statusText.textContent = report.text;
            if (typeof report.progress === "number") {
              progressFill.style.width = Math.round(report.progress * 100) + "%";
            }
          }
        });
        statusBar.classList.add("hidden");
        input.disabled = false;
        sendBtn.disabled = false;
        input.placeholder = "Message Public AI...";
        input.focus();
      } catch (err) {
        statusText.textContent = "Failed to load model: " + err.message;
      } finally {
        modelSelect.disabled = false;
      }
    }

    modelSelect.addEventListener("change", () => loadModel(modelSelect.value));

    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      if (!engine) return;

      const text = input.value.trim();
      if (!text) return;

      addMessage(text, "user");
      input.value = "";
      input.disabled = true;
      sendBtn.disabled = true;

      let promptForModel = text;
      let searchLabel = "";

      if (webSearchEnabled) {
        searchLabel = text;
        try {
          const sRes = await fetch("/search", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ query: text })
          });
          const sData = await sRes.json();
          promptForModel =
            "Use these live web search results to answer the user accurately:\\n\\n" +
            sData.result +
            "\\n\\nUser question: " + text;
        } catch (err) {
          // Continue without search if it fails
        }
      }

      const requestMessages = [...history.slice(-8), { role: "user", content: promptForModel }];
      const replySpan = addMessage("...", "ai", searchLabel);

      try {
        const chunks = await engine.chat.completions.create({
          messages: requestMessages,
          stream: true,
          temperature: 0.7
        });

        let fullReply = "";
        for await (const chunk of chunks) {
          const delta = chunk.choices[0]?.delta?.content || "";
          fullReply += delta;
          replySpan.textContent = fullReply;
          chat.scrollTop = chat.scrollHeight;
        }

        history.push({ role: "user", content: text });
        history.push({ role: "assistant", content: fullReply });
      } catch (err) {
        replySpan.textContent = "Error generating response: " + err.message;
      } finally {
        input.disabled = false;
        sendBtn.disabled = false;
        input.focus();
      }
    });

    // Load default model on page open
    loadModel(modelSelect.value);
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
        formatted = "\\n".join(
            f"- {r.get('title', '')}: {r.get('body', '')}" for r in results
        )
        return jsonify({"result": formatted[:2500] or "No results found."})
    except Exception as e:
        return jsonify({"result": f"Search unavailable: {e}"})
