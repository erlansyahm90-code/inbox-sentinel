"""Live monitoring + HTTP kill switch (stdlib http.server only).

  GET  /        tiny auto-refreshing status page with a big red STOP button
  GET  /status  JSON run state: {state, run_id, last_action, counts,
                killed, actions_used, sends_used, caps}
  POST /kill    trips the kill switch; the agent observes it within one
                action step, writes a "kill" trace event, and exits cleanly.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Callable

from .killswitch import KillSwitch

StatusProvider = Callable[[], dict]

_PAGE = """<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>Inbox Sentinel — live status</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
 body{font-family:system-ui,sans-serif;margin:2rem;background:#111;color:#eee}
 .card{background:#1c1c1c;border:1px solid #333;border-radius:12px;
       padding:1.5rem;max-width:560px}
 button{background:#d92626;color:#fff;border:0;border-radius:10px;
        font-size:1.4rem;padding:1rem 2rem;cursor:pointer;width:100%}
 button:disabled{background:#555}
 pre{white-space:pre-wrap;word-break:break-word}
 .state{font-size:1.6rem;font-weight:700}
</style></head><body>
<div class="card">
 <h1>Inbox Sentinel</h1>
 <p class="state" id="state">…</p>
 <pre id="detail">loading…</pre>
 <button id="stop">STOP AGENT</button>
 <p>Auto-refreshes every 2 seconds. STOP trips the kill switch; the agent
 halts within one action step and records it in its trace.</p>
</div>
<script>
async function refresh(){
  try{
    const r = await fetch('/status'); const s = await r.json();
    document.getElementById('state').textContent =
      s.killed ? 'KILLED' : String(s.state || 'unknown').toUpperCase();
    document.getElementById('detail').textContent =
      JSON.stringify(s, null, 2);
    document.getElementById('stop').disabled = !!s.killed;
  }catch(e){ document.getElementById('detail').textContent = 'error: '+e; }
}
document.getElementById('stop').onclick = async () => {
  await fetch('/kill', {method:'POST'}); refresh();
};
refresh(); setInterval(refresh, 2000);
</script></body></html>"""


def make_handler(killswitch: KillSwitch, status_provider: StatusProvider):
    class Handler(BaseHTTPRequestHandler):
        def _json(self, code: int, payload: dict) -> None:
            body = json.dumps(payload, indent=2).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # noqa: N802 (stdlib naming)
            if self.path == "/status":
                status = dict(status_provider())
                status["killed"] = killswitch.is_killed()
                self._json(200, status)
            elif self.path == "/":
                body = _PAGE.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            else:
                self._json(404, {"error": "not found"})

        def do_POST(self):  # noqa: N802
            if self.path == "/kill":
                killswitch.trip(source="http POST /kill")
                self._json(200, {"killed": True})
            else:
                self._json(404, {"error": "not found"})

        def log_message(self, *args):  # keep stdout clean
            pass

    return Handler


def start_server(port: int, killswitch: KillSwitch,
                 status_provider: StatusProvider) -> ThreadingHTTPServer:
    """Start the control server on a background thread; return the server."""
    server = ThreadingHTTPServer(
        ("127.0.0.1", port), make_handler(killswitch, status_provider))
    thread = threading.Thread(target=server.serve_forever, daemon=True,
                              name="sentinel-dashboard")
    thread.start()
    return server
