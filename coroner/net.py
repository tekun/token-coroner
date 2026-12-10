"""HTTP layer shared by the CoinGecko and Solana RPC clients.

* sqlite response cache (respects each caller's TTL; keeps CoinGecko rate limits happy)
* per-host pacing + backoff on 429/5xx
* cassettes: every response a dossier used can be recorded to a gzipped JSON file and
  replayed later with no network at all (that is how the demo dossiers and tests run offline)

Only the Python standard library is used.
"""
import gzip
import hashlib
import json
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "token-coroner/0.1 (+https://github.com/tekun/token-coroner)"


def request_key(method, url, body=None):
    """Stable cache key. Secrets never enter keys: they travel only in headers."""
    k = method + " " + url
    if body is not None:
        k += " " + hashlib.sha1(json.dumps(body, sort_keys=True).encode()).hexdigest()
    return k


class Fetcher:
    def __init__(self, cache_path=".cache/http.db", replay=None, verbose=False):
        self.verbose = verbose
        self.replay = replay          # dict key -> body, when running offline
        self.recorded = {}            # key -> body for every successful call this session
        self._last = {}               # host -> last request time
        self.gaps = {}                # host -> min seconds between calls
        self.calls = 0
        self.lock = threading.Lock()
        self.db = None
        if cache_path and replay is None:
            os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
            self.db = sqlite3.connect(cache_path, check_same_thread=False)
            self.db.execute("create table if not exists http_cache(k text primary key, ts real, body text)")

    # -- cassettes ---------------------------------------------------------
    @staticmethod
    def load_cassette(path):
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)

    def save_cassette(self, path, keys=None):
        data = {k: v for k, v in self.recorded.items() if keys is None or k in keys}
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with gzip.open(path, "wt", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"), sort_keys=True)
        return len(data)

    # -- core --------------------------------------------------------------
    def _pace(self, host):
        gap = self.gaps.get(host, 0.0)
        wait = gap - (time.time() - self._last.get(host, 0.0))
        if wait > 0:
            time.sleep(wait)
        self._last[host] = time.time()

    def fetch(self, url, headers=None, body=None, ttl=600, tries=5, cache_url=None):
        """GET (body None) or POST JSON. Returns (status, parsed_json_or_None, cached_bool).
        `cache_url` lets callers key the cache on a URL without secrets/host differences."""
        method = "POST" if body is not None else "GET"
        key = request_key(method, cache_url or url, body)
        if self.replay is not None:
            if key in self.replay:
                self.recorded[key] = self.replay[key]
                return 200, self.replay[key], True
            # not recorded: it failed (or was never made) during the live run, so fail the same way now
            return -2, None, True
        with self.lock:
            if self.db is not None and ttl:
                row = self.db.execute("select ts, body from http_cache where k=?", (key,)).fetchone()
                if row and (ttl is None or time.time() - row[0] < ttl):
                    val = json.loads(row[1])
                    self.recorded[key] = val
                    return 200, val, True
            host = urllib.parse.urlparse(url).netloc
            delay = 4.0
            status = -1
            for _ in range(tries):
                self._pace(host)
                self.calls += 1
                data = json.dumps(body).encode() if body is not None else None
                h = {"Accept": "application/json", "User-Agent": USER_AGENT}
                if body is not None:
                    h["Content-Type"] = "application/json"
                h.update(headers or {})
                req = urllib.request.Request(url, data=data, headers=h, method=method)
                try:
                    with urllib.request.urlopen(req, timeout=30) as r:
                        val = json.load(r)
                    # Solana RPC returns HTTP 200 with a JSON-RPC error for throttling sometimes
                    if isinstance(val, dict) and isinstance(val.get("error"), dict) and val["error"].get("code") == 429:
                        raise urllib.error.HTTPError(url, 429, "rpc 429", None, None)
                    if self.db is not None:
                        self.db.execute("insert or replace into http_cache values (?,?,?)",
                                        (key, time.time(), json.dumps(val, separators=(",", ":"))))
                        self.db.commit()
                    self.recorded[key] = val
                    return 200, val, False
                except urllib.error.HTTPError as e:
                    status = e.code
                    if e.code == 429 or e.code >= 500:
                        if self.verbose:
                            print(f"    HTTP {e.code} from {host}, backing off {delay:.0f}s")
                        time.sleep(delay)
                        delay = min(delay * 2, 60)
                        continue
                    return e.code, None, False
                except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                    status = -1
                    if self.verbose:
                        print(f"    network error {e!r}, retry in {delay:.0f}s")
                    time.sleep(delay)
                    delay = min(delay * 2, 60)
            # stale cache beats nothing
            if self.db is not None:
                row = self.db.execute("select ts, body from http_cache where k=?", (key,)).fetchone()
                if row:
                    val = json.loads(row[1])
                    self.recorded[key] = val
                    return 200, val, True
            return status, None, False
