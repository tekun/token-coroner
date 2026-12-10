"""Regenerate README screenshots headlessly: serves docs/ on a local port and captures it with a Chromium-based
browser in headless mode (Edge or Chrome; set BROWSER to its path if it is not found).

  python scripts/screenshots.py
"""
import functools
import http.server
import os
import shutil
import subprocess
import tempfile
import threading

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(ROOT, "docs")
CANDIDATES = [os.environ.get("BROWSER", ""),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              shutil.which("chromium") or "", shutil.which("google-chrome") or "", shutil.which("microsoft-edge") or ""]


def main():
    exe = next((c for c in CANDIDATES if c and os.path.exists(c)), None)
    if not exe:
        raise SystemExit("no Chromium-based browser found; set BROWSER")
    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    handler = functools.partial(Quiet, directory=DOCS)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port = srv.server_address[1]
    os.makedirs(os.path.join(DOCS, "img"), exist_ok=True)
    import json
    idx = json.load(open(os.path.join(DOCS, "data", "index.json"), encoding="utf-8"))
    shots = [("dossier.png", idx[0]["mint"], 2400)] + [(f"dossier-{e['symbol'] or i}.png".replace("/", ""), e["mint"], 1500)
                                                         for i, e in enumerate(idx[1:3], 1)]
    with tempfile.TemporaryDirectory() as prof:
        for name, mint, h in shots:
            out = os.path.join(DOCS, "img", name)
            subprocess.run([exe, "--headless=new", "--disable-gpu", "--hide-scrollbars", f"--user-data-dir={prof}",
                            f"--window-size=1280,{h}", "--virtual-time-budget=8000", f"--screenshot={out}",
                            f"http://127.0.0.1:{port}/index.html#{mint}"], check=False, timeout=120,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            print(name, os.path.getsize(out) if os.path.exists(out) else "FAILED")
    srv.shutdown()


if __name__ == "__main__":
    main()
