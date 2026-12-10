"""CoinGecko API client (on-chain DEX endpoints for the `solana` network + core /simple/price).

Key handling (never hard-code or commit a key):
  COINGECKO_API_KEY   optional. Without it the free public on-chain API is used (slower, ~30 calls/min).
  COINGECKO_API_PLAN  "pro" (Analyst/Lite/Pro keys, pro-api.coingecko.com; default) or "demo".

Data provided by CoinGecko (https://www.coingecko.com).
"""
import os
import urllib.parse

PUBLIC_ONCHAIN = "https://api.geckoterminal.com/api/v2"
PRO_ROOT = "https://pro-api.coingecko.com/api/v3"
DEMO_ROOT = "https://api.coingecko.com/api/v3"
WEB_POOL = "https://www.coingecko.com/en/solana/pool/{}"  # human-readable page cited in dossiers


def fnum(x):
    if x is None or x == "":
        return None
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


class CoinGecko:
    def __init__(self, fetcher):
        self.f = fetcher
        key = os.environ.get("COINGECKO_API_KEY", "").strip()
        plan = os.environ.get("COINGECKO_API_PLAN", "pro").strip().lower()
        if key:
            root = DEMO_ROOT if plan == "demo" else PRO_ROOT
            self.onchain_root, self.core_root = root + "/onchain", root
            self.headers = {("x-cg-demo-api-key" if plan == "demo" else "x-cg-pro-api-key"): key}
            self.mode = "coingecko-" + ("demo" if plan == "demo" else "pro")
            gap = 2.1 if plan == "demo" else 0.3
        else:
            self.onchain_root, self.core_root = PUBLIC_ONCHAIN, DEMO_ROOT
            self.headers = {}
            self.mode = "public"
            gap = 2.6
        host = urllib.parse.urlparse(self.onchain_root).netloc
        fetcher.gaps[host] = gap
        fetcher.gaps.setdefault(urllib.parse.urlparse(self.core_root).netloc, gap)

    def get(self, path, params=None, ttl=600, core=False):
        """Returns (status, body, source_label). source_label is the canonical endpoint we cite."""
        qs = ("?" + urllib.parse.urlencode(params)) if params else ""
        root = self.core_root if core else self.onchain_root
        canonical = ("coingecko:" if core else "coingecko:onchain") + path + qs
        status, body, _ = self.f.fetch(root + path + qs, headers=self.headers, ttl=ttl, cache_url=canonical)
        label = ("/" if core else "/onchain") + path.split("?")[0]
        return status, body, label

    # -- endpoints (all on CoinGecko's `solana` network) --------------------
    def token(self, mint, ttl=300):
        return self.get(f"/networks/solana/tokens/{mint}", ttl=ttl)

    def token_info(self, mint, ttl=1800):
        return self.get(f"/networks/solana/tokens/{mint}/info", ttl=ttl)

    def token_pools(self, mint, ttl=300):
        return self.get(f"/networks/solana/tokens/{mint}/pools", ttl=ttl)

    def top_holders(self, mint, ttl=1800):
        # Paid-plan endpoint: returns 401 on the public API; the agent then falls back to Solana RPC.
        return self.get(f"/networks/solana/tokens/{mint}/top_holders", ttl=ttl)

    def pool(self, pool, ttl=300):
        return self.get(f"/networks/solana/pools/{pool}", ttl=ttl)

    def ohlcv(self, pool, timeframe="minute", aggregate=5, limit=300, ttl=300):
        return self.get(f"/networks/solana/pools/{pool}/ohlcv/{timeframe}",
                        {"aggregate": aggregate, "limit": limit, "currency": "usd", "token": "base"}, ttl=ttl)

    def trades(self, pool, ttl=180):
        return self.get(f"/networks/solana/pools/{pool}/trades", ttl=ttl)

    def new_pools(self, page=1, ttl=120):
        return self.get("/networks/solana/new_pools", {"page": page}, ttl=ttl)

    def search_pools(self, query, ttl=600):
        return self.get("/search/pools", {"query": query, "network": "solana"}, ttl=ttl)

    def sol_price(self, ttl=600):
        status, body, label = self.get("/simple/price", {"ids": "solana", "vs_currencies": "usd"}, ttl=ttl, core=True)
        try:
            return float(body["solana"]["usd"]), label
        except (TypeError, KeyError, ValueError):
            return None, label
