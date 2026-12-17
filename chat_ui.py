"""Lightweight local web UI for testing OptiBot against Gemini File Search.

Uses only the Python standard library (http.server) + ask.py.
Usage:
    python chat_ui.py
Then open http://localhost:8000 in your browser.
"""
from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from google.genai import types

from ask import MODEL, SYSTEM_PROMPT
from uploader import get_client, get_or_create_store

PORT = int(os.getenv("PORT", "8000"))

_CLIENT = None
_STORE = None


def _init_store():
    global _CLIENT, _STORE
    if _CLIENT is None:
        _CLIENT = get_client()
        _STORE = get_or_create_store(_CLIENT)
    return _CLIENT, _STORE


def query_optibot(question: str) -> dict:
    client, store = _init_store()
    resp = client.models.generate_content(
        model=MODEL,
        contents=question,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            tools=[types.Tool(file_search=types.FileSearch(file_search_store_names=[store.name]))],
        ),
    )

    sources = []
    gm = resp.candidates[0].grounding_metadata if resp.candidates else None
    for gc in (gm.grounding_chunks or []) if gm else []:
        rc = gc.retrieved_context
        if not rc:
            continue
        url = next((m.string_value for m in (rc.custom_metadata or []) if m.key == "url"), None)
        if url and url not in sources:
            sources.append(url)

    return {
        "answer": resp.text or "",
        "sources": sources,
        "model": MODEL,
        "store_name": store.name,
        "store_display_name": store.display_name,
    }


HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width,initial-scale=1" />
  <title>OptiBot Playground (Gemini File Search)</title>
  <style>
    :root { --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f1f5f9; --accent:#10b981; --border:#334155; }
    * { box-sizing: border-box; }
    body { margin:0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background:var(--bg); color:var(--text); height:100vh; display:flex; flex-direction:column; }
    header { padding:14px 24px; background:var(--card); border-bottom:1px solid var(--border); display:flex; align-items:center; justify-content:space-between; gap:16px; flex-wrap:wrap; }
    .brand { display:flex; align-items:center; gap:10px; font-weight:700; font-size:18px; }
    .dot { width:10px; height:10px; border-radius:50%; background:var(--accent); box-shadow:0 0 8px var(--accent); }
    .meta { display:flex; gap:8px; flex-wrap:wrap; font-size:12px; color:var(--muted); }
    .pill { background:#0f172a; border:1px solid var(--border); padding:4px 10px; border-radius:999px; font-family:ui-monospace,Consolas,monospace; }
    main { flex:1; max-width:900px; width:100%; margin:0 auto; padding:20px; overflow-y:auto; display:flex; flex-direction:column; gap:16px; }
    .msg { padding:14px 18px; border-radius:12px; line-height:1.55; max-width:85%; }
    .user { align-self:flex-end; background:#0ea5e9; color:#fff; }
    .bot { align-self:flex-start; background:var(--card); border:1px solid var(--border); }
    .bot ul { margin:8px 0 8px 18px; padding:0; }
    .bot li { margin:4px 0; }
    .bot a { color:#38bdf8; }
    .citations { margin-top:12px; padding-top:10px; border-top:1px solid var(--border); font-size:12.5px; color:var(--muted); }
    .citations div { margin-top:4px; }
    .citations a { color:#34d399; word-break:break-all; }
    .samples { display:flex; gap:8px; flex-wrap:wrap; }
    .sample-btn { background:var(--card); color:var(--text); border:1px solid var(--border); border-radius:999px; padding:6px 12px; font-size:13px; cursor:pointer; }
    .sample-btn:hover { border-color:var(--accent); }
    form { max-width:900px; width:100%; margin:0 auto; padding:14px 20px 20px; display:flex; gap:10px; }
    input { flex:1; padding:12px 16px; border-radius:10px; border:1px solid var(--border); background:var(--card); color:var(--text); font-size:15px; outline:none; }
    input:focus { border-color:var(--accent); }
    button[type=submit] { padding:12px 20px; border-radius:10px; border:none; background:var(--accent); color:#052e16; font-weight:700; cursor:pointer; font-size:15px; }
    button[type=submit]:disabled { opacity:.5; cursor:not-allowed; }
    details.sys { max-width:900px; width:100%; margin:12px auto 0; padding:0 20px; font-size:12px; color:var(--muted); }
    details.sys pre { background:var(--card); border:1px solid var(--border); padding:10px 14px; border-radius:8px; white-space:pre-wrap; margin:6px 0 0; }
  </style>
</head>
<body>
  <header>
    <div class="brand"><span class="dot"></span> OptiBot Playground</div>
    <div class="meta">
      <span class="pill" id="model-pill">Model: __MODEL__</span>
      <span class="pill" id="store-pill">Store: __STORE__</span>
    </div>
  </header>

  <details class="sys">
    <summary>System Prompt (verbatim)</summary>
    <pre>__SYSTEM_PROMPT__</pre>
  </details>

  <main id="chat">
    <div class="msg bot">
      Hi! I'm <strong>OptiBot</strong>, grounded on the OptiSigns support knowledge base via Gemini File Search API.
      <div class="samples" style="margin-top:10px;">
        <button class="sample-btn" onclick="askSample(this.textContent)">How do I add a YouTube video?</button>
        <button class="sample-btn" onclick="askSample(this.textContent)">How do I restore deleted content from Trash?</button>
      </div>
    </div>
  </main>

  <form id="form">
    <input id="q" placeholder="Ask OptiBot a question..." autocomplete="off" required />
    <button id="send" type="submit">Send</button>
  </form>

  <script>
    const chat = document.getElementById('chat');
    const form = document.getElementById('form');
    const input = document.getElementById('q');
    const sendBtn = document.getElementById('send');

    function esc(s) {
      return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
    }

    function renderMd(md) {
      let html = esc(md)
        .replace(/\\[([^\\]]+)\\]\\((https?:\\/\\/[^)]+)\\)/g, '<a href="$2" target="_blank">$1</a>')
        .replace(/(^|[\\s(])(https?:\\/\\/[^\\s)<]+)/g, '$1<a href="$2" target="_blank">$2</a>')
        .replace(/\\*\\*([^*]+)\\*\\*/g, '<strong>$1</strong>')
        .replace(/`([^`]+)`/g, '<code>$1</code>');
      const lines = html.split('\\n');
      let out = [], inList = false;
      for (const line of lines) {
        const m = line.match(/^\\s*[-*]\\s+(.*)/);
        if (m) {
          if (!inList) { out.push('<ul>'); inList = true; }
          out.push('<li>' + m[1] + '</li>');
        } else {
          if (inList) { out.push('</ul>'); inList = false; }
          if (line.trim()) out.push('<p style="margin:6px 0">' + line + '</p>');
        }
      }
      if (inList) out.push('</ul>');
      return out.join('');
    }

    function addMsg(cls, html) {
      const div = document.createElement('div');
      div.className = 'msg ' + cls;
      div.innerHTML = html;
      chat.appendChild(div);
      chat.scrollTop = chat.scrollHeight;
      return div;
    }

    async function sendQuestion(q) {
      addMsg('user', esc(q));
      const pending = addMsg('bot', '<em>Searching OptiSigns knowledge base...</em>');
      sendBtn.disabled = true;
      try {
        const res = await fetch('/api/ask', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ question: q })
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Request failed');
        let body = renderMd(data.answer);
        if (data.sources && data.sources.length) {
          body += '<div class="citations"><strong>File Search Grounding Citations:</strong>' +
            data.sources.map(u => '<div>Article URL: <a href="' + esc(u) + '" target="_blank">' + esc(u) + '</a></div>').join('') +
            '</div>';
        }
        pending.innerHTML = body;
      } catch (err) {
        pending.innerHTML = '<span style="color:#f87171">Error: ' + esc(err.message) + '</span>';
      } finally {
        sendBtn.disabled = false;
        chat.scrollTop = chat.scrollHeight;
      }
    }

    function askSample(q) { input.value = ''; sendQuestion(q); }

    form.addEventListener('submit', e => {
      e.preventDefault();
      const q = input.value.trim();
      if (!q) return;
      input.value = '';
      sendQuestion(q);
    });
  </script>
</body>
</html>
"""


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        _, store = _init_store()
        page = (
            HTML.replace("__MODEL__", MODEL)
            .replace("__STORE__", f"{store.display_name} ({store.name})")
            .replace("__SYSTEM_PROMPT__", SYSTEM_PROMPT)
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        self.wfile.write(page)

    def do_POST(self):
        if self.path != "/api/ask":
            self.send_error(404)
            return
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length).decode("utf-8"))
        question = (payload.get("question") or "").strip()
        if not question:
            self._send_json(400, {"error": "question is required"})
            return
        try:
            self._send_json(200, query_optibot(question))
        except Exception as exc:
            self._send_json(500, {"error": str(exc)})

    def _send_json(self, code: int, obj: dict):
        data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        return  # keep console clean


def main():
    _, store = _init_store()
    print(f"OptiBot Playground ready on http://localhost:{PORT} (model={MODEL}, store={store.name})", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
