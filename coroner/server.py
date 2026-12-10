"""Local web UI: serves docs/ (the same page as the static demo) plus a small JSON API.

  POST /api/ask {"question": "..."}  -> {"job": id}
  GET  /api/job/<id>                 -> {"status": "running"|"done"|"error", "log": [...], "dossier": {...}}
  GET  /api/health                   -> planner and API mode
"""
import json
import os
import threading
import uuid
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

from .__main__ import ROOT, run_question

DOCS = os.path.join(ROOT, "docs")
JOBS = {}
LOCK = threading.Lock()  # one dossier at a time: keeps us inside CoinGecko's rate limit


def _run(job_id, question):
    job = JOBS[job_id]
    try:
        with LOCK:
            d = run_question(question, log=lambda line: job["log"].append(line))
        job["dossier"] = d
        job["status"] = "error" if "error" in d else "done"
    except Exception as e:  # report, don't crash the server
        job["status"] = "error"
        job["log"].append(f"error: {type(e).__name__}: {e}")


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=DOCS, **kw)

    def log_message(self, fmt, *args):
        pass

    def _json(self, code, obj):
        body = json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/api/health":
            has_key = bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))
            return self._json(200, {"live": True, "planner": "claude" if has_key else "offline",
                                    "coingecko": "key" if os.environ.get("COINGECKO_API_KEY") else "public"})
        if self.path.startswith("/api/job/"):
            job = JOBS.get(self.path.rsplit("/", 1)[-1])
            return self._json(200 if job else 404, job or {"error": "no such job"})
        return super().do_GET()

    def do_POST(self):
        if self.path != "/api/ask":
            return self._json(404, {"error": "not found"})
        n = int(self.headers.get("Content-Length") or 0)
        try:
            q = (json.loads(self.rfile.read(n) or b"{}").get("question") or "").strip()[:500]
        except json.JSONDecodeError:
            q = ""
        if not q:
            return self._json(400, {"error": "question required"})
        jid = uuid.uuid4().hex[:12]
        JOBS[jid] = {"status": "running", "question": q, "log": [], "dossier": None}
        threading.Thread(target=_run, args=(jid, q), daemon=True).start()
        return self._json(202, {"job": jid})


def serve(port=8787):
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"Token Coroner UI: http://127.0.0.1:{port}  (Ctrl+C to stop)")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0
