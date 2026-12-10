"""The agent's tools. Every tool call returns a compact JSON result for the planner (LLM or offline) and
records *facts*: one sentence, one value, one source (provider + endpoint + time). The dossier is built
only from recorded facts, so every line in it can be traced to a real API response."""
import re
import time
from datetime import datetime, timezone

from .coingecko import WEB_POOL, fnum
from .solana import SolanaRPC

B58 = re.compile(r"\b[1-9A-HJ-NP-Za-km-z]{32,44}\b")
QUOTES = {"So11111111111111111111111111111111111111112", "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
          "Es9vMFrzaCERmJfrF4H2FYD4KCoNkY11McCe8BenwNYB"}
GRAD_DEXES = {"pumpswap", "raydium", "raydium-cpmm", "raydium-launchlab", "meteora-damm-v2", "meteora"}


def iso_ts(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def utc(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def usd(x):
    if x is None:
        return "n/a"
    if abs(x) >= 1e6:
        return f"${x/1e6:,.2f}M"
    if abs(x) >= 1e3:
        return f"${x/1e3:,.1f}k"
    if abs(x) >= 1:
        return f"${x:,.2f}"
    return f"${x:.3g}"


def pct(x, signed=True):
    if x is None:
        return "n/a"
    return f"{x*100:+.1f}%" if signed else f"{x*100:.1f}%"


def _rel(d, *path):
    for p in path:
        d = (d or {}).get(p)
    return d


def _addr(idv):
    return idv.split("_", 1)[1] if idv and "_" in idv else idv


class Toolbox:
    def __init__(self, cg, rpc: SolanaRPC, cohort, clock=time.time):
        self.cg, self.rpc, self.cohort, self.clock = cg, rpc, cohort, clock
        self.facts = []          # list of fact dicts
        self.state = {}          # structured values for the red-flag rules and the verdict
        self.trace = []          # one entry per tool call

    # -- facts ---------------------------------------------------------------
    def fact(self, key, text, value, provider, endpoint, url=None):
        fid = f"F{len(self.facts) + 1}"
        self.facts.append({"id": fid, "key": key, "text": text, "value": value,
                           "source": {"provider": provider, "endpoint": endpoint, "url": url,
                                      "fetched_at": utc(self.clock())}})
        self.state[key] = value
        return fid

    # -- registry --------------------------------------------------------------
    SPECS = [
        ("find_token", "Resolve a token from a Solana mint address, a ticker or a name. Returns candidate mints "
         "with their main pool. Use first when the user did not give a mint address.",
         {"query": {"type": "string", "description": "mint address, ticker or name"}}, ["query"]),
        ("recent_graduates", "List the newest pools on Solana DEXes where launchpad tokens graduate "
         "(PumpSwap, Raydium, Meteora), newest first. Use when asked about 'a new graduate' without a mint.",
         {"limit": {"type": "integer", "description": "max tokens to return (1-20)"}}, []),
        ("token_market", "CoinGecko on-chain token snapshot: price, FDV, market cap, liquidity, 24h volume, "
         "CoinGecko coin listing.", {"mint": {"type": "string"}}, ["mint"]),
        ("ticker_clones", "Search CoinGecko for other Solana tokens trading under the same ticker (copycat launches). "
         "Pass the token's symbol and mint.", {"symbol": {"type": "string"}, "mint": {"type": "string"}},
         ["symbol", "mint"]),
        ("token_info", "CoinGecko on-chain token info: holder count and top-10 share, mint/freeze authority, "
         "GT score, honeypot flag, developer holding, socials, launchpad graduation time.",
         {"mint": {"type": "string"}}, ["mint"]),
        ("token_pools", "CoinGecko pools for the token: picks the main pool (deepest liquidity) and reports DEX, "
         "pool age, liquidity, 1h/24h buys and sells, price change.", {"mint": {"type": "string"}}, ["mint"]),
        ("price_history", "CoinGecko OHLCV for a pool (5-minute candles for young pools, hourly otherwise): "
         "change since first candle, drawdown from the high, time since the last trade candle.",
         {"pool": {"type": "string"}}, ["pool"]),
        ("recent_trades", "CoinGecko last trades of a pool (up to 300, last 24h): buy/sell split, distinct "
         "wallets, share of volume from the single busiest wallet, time since last trade.",
         {"pool": {"type": "string"}}, ["pool"]),
        ("top_holders", "CoinGecko top holders of the token (paid API plans only; on the free API use "
         "solana_largest_accounts instead).", {"mint": {"type": "string"}}, ["mint"]),
        ("solana_mint_account", "Read the mint account directly from Solana RPC: mint authority, freeze "
         "authority, supply, token program and risky Token-2022 extensions (permanent delegate, transfer hook, "
         "transfer fee, ...).", {"mint": {"type": "string"}}, ["mint"]),
        ("solana_largest_accounts", "Solana RPC getTokenLargestAccounts + owners: share of supply held by the "
         "largest non-pool wallets.", {"mint": {"type": "string"},
                                       "pool": {"type": "string", "description": "main pool address, to exclude its vault"}},
         ["mint"]),
        ("survival_base_rates", "Compare with 5,417 Solana launchpad graduations (Oct-Nov 2026): nearest "
         "neighbours on holders, liquidity and top-10 share; returns how many were still trading 7-52 days "
         "later, with n and 95% intervals. Pass the values you observed.",
         {"holders": {"type": "number"}, "liquidity_usd": {"type": "number"}, "top10_pct": {"type": "number"},
          "launchpad": {"type": "string", "description": "e.g. pump.fun"},
          "above_half_at_1h": {"type": "boolean", "description": "only if the token is older than 1h: was its "
                               "price 1h after graduation above 50% of the graduation price?"}}, []),
    ]

    def schemas(self):
        out = []
        for name, desc, props, req in self.SPECS:
            out.append({"name": name, "description": desc,
                        "input_schema": {"type": "object", "properties": props, "required": req,
                                         "additionalProperties": False}})
        return out

    def call(self, name, args):
        t0 = time.time()
        n_before = len(self.facts)
        fn = getattr(self, "t_" + name, None)
        if fn is None:
            result = {"error": f"unknown tool {name}"}
        else:
            try:
                result = fn(**(args or {}))
            except TypeError as e:
                result = {"error": f"bad arguments: {e}"}
        new = [f["id"] for f in self.facts[n_before:]]
        if isinstance(result, dict):
            result.setdefault("fact_ids", new)
        self.trace.append({"step": len(self.trace) + 1, "tool": name, "args": args or {},
                           "ms": int((time.time() - t0) * 1000), "facts": new,
                           "summary": result.get("summary") if isinstance(result, dict) else None,
                           "error": result.get("error") if isinstance(result, dict) else None})
        return result

    # -- tools -----------------------------------------------------------------
    def t_find_token(self, query):
        q = query.strip()
        m = B58.search(q)
        if m:
            mint = m.group(0)
            st, body, ep = self.cg.token(mint)
            if st == 200 and body:
                a = body["data"]["attributes"]
                return {"candidates": [{"mint": mint, "symbol": a.get("symbol"), "name": a.get("name")}],
                        "summary": f"{a.get('symbol')} ({a.get('name')}) found on CoinGecko"}
            return {"candidates": [], "error": f"CoinGecko has no Solana token {mint} (HTTP {st})"}
        st, body, ep = self.cg.search_pools(q)
        cands, seen = [], set()
        for d in (body or {}).get("data", [])[:20]:
            base = _addr(_rel(d, "relationships", "base_token", "data", "id"))
            if not base or base in seen or base in QUOTES:
                continue
            seen.add(base)
            a = d["attributes"]
            cands.append({"mint": base, "pool": a.get("address"), "pool_name": a.get("name"),
                          "liquidity_usd": fnum(a.get("reserve_in_usd")),
                          "dex": _rel(d, "relationships", "dex", "data", "id")})
        cands.sort(key=lambda c: -(c["liquidity_usd"] or 0))
        return {"candidates": cands[:5], "summary": f"{len(cands)} Solana tokens match '{q}'"}

    def t_recent_graduates(self, limit=10):
        limit = max(1, min(int(limit or 10), 20))
        out = []
        for page in (1, 2):
            st, body, ep = self.cg.new_pools(page)
            for d in (body or {}).get("data", []):
                dex = _rel(d, "relationships", "dex", "data", "id")
                if dex not in GRAD_DEXES:
                    continue
                a = d["attributes"]
                base = _addr(_rel(d, "relationships", "base_token", "data", "id"))
                if base in QUOTES:
                    continue
                created = iso_ts(a.get("pool_created_at"))
                out.append({"mint": base, "pool": a.get("address"), "name": a.get("name"), "dex": dex,
                            "age_min": round((self.clock() - created) / 60, 1) if created else None,
                            "liquidity_usd": fnum(a.get("reserve_in_usd"))})
            if len(out) >= limit:
                break
        return {"graduates": out[:limit], "summary": f"{len(out[:limit])} new graduation pools (PumpSwap/Raydium/Meteora)"}

    def t_token_market(self, mint):
        st, body, ep = self.cg.token(mint)
        if st != 200 or not body:
            return {"error": f"token not found on CoinGecko (HTTP {st})"}
        a = body["data"]["attributes"]
        price, fdv = fnum(a.get("price_usd")), fnum(a.get("fdv_usd"))
        liq, vol = fnum(a.get("total_reserve_in_usd")), fnum(_rel(a, "volume_usd", "h24"))
        cid = a.get("coingecko_coin_id")
        self.state["symbol"], self.state["name"] = a.get("symbol"), a.get("name")
        self.fact("price_usd", f"Price {usd(price)} per token", price, "CoinGecko", ep)
        self.fact("fdv_usd", f"Fully diluted value {usd(fdv)}", fdv, "CoinGecko", ep)
        self.fact("liquidity_total_usd", f"Liquidity across all pools {usd(liq)}", liq, "CoinGecko", ep)
        self.fact("volume_24h_usd", f"24h trading volume {usd(vol)}", vol, "CoinGecko", ep)
        self.fact("coingecko_coin_id", "Listed as a CoinGecko coin: " + (cid if cid else "no (DEX-only token)"),
                  cid, "CoinGecko", ep)
        return {"symbol": a.get("symbol"), "name": a.get("name"), "price_usd": price, "fdv_usd": fdv,
                "liquidity_usd": liq, "volume_24h_usd": vol, "coingecko_coin_id": cid,
                "summary": f"{a.get('symbol')}: price {usd(price)}, FDV {usd(fdv)}, liquidity {usd(liq)}, 24h vol {usd(vol)}"}

    def t_ticker_clones(self, symbol, mint):
        st, body, ep = self.cg.search_pools(symbol)
        if st != 200 or body is None:
            return {"error": f"search failed (HTTP {st})"}
        liq_by_mint = {}
        for d in body.get("data", []):
            base = _addr(_rel(d, "relationships", "base_token", "data", "id"))
            name = (d["attributes"].get("name") or "").split(" / ")[0].strip()
            if not base or base in QUOTES or name.lower() != symbol.lower():
                continue
            liq = fnum(d["attributes"].get("reserve_in_usd")) or 0
            liq_by_mint[base] = max(liq_by_mint.get(base, 0), liq)
        others = {m: l for m, l in liq_by_mint.items() if m != mint}
        mine = liq_by_mint.get(mint)
        top_other = max(others.items(), key=lambda kv: kv[1]) if others else None
        is_top = top_other is None or (mine or 0) >= top_other[1]
        text = (f"{len(others)} other Solana token(s) in CoinGecko search results also trade as '{symbol}'"
                + ("" if not others else ("; this one has the deepest pool" if is_top else
                                          f"; the most liquid is {top_other[0][:6]}.. ({usd(top_other[1])}), not this one")))
        self.fact("ticker_clones", text, {"others": len(others), "is_most_liquid": is_top,
                                          "top_other": top_other[0] if top_other else None}, "CoinGecko", ep)
        return {"same_ticker_tokens": len(others), "this_is_most_liquid": is_top,
                "most_liquid_other": top_other[0] if top_other else None, "summary": text}

    def t_token_info(self, mint):
        st, body, ep = self.cg.token_info(mint)
        if st != 200 or not body:
            return {"error": f"token info unavailable (HTTP {st})"}
        a = body["data"]["attributes"]
        h = a.get("holders") or {}
        dist = h.get("distribution_percentage") or {}
        n_h = h.get("count")
        top10 = fnum(dist.get("top_10"))
        out = {}
        # CoinGecko's holder snapshot can lag on brand-new tokens (e.g. "2 holders, top 10 = 105%").
        reliable = n_h is not None and n_h >= 10 and (top10 is None or top10 <= 100)
        self.state["holders_reliable"] = reliable
        if n_h is not None and not reliable:
            self.fact("holders_stale", f"CoinGecko holder snapshot looks stale ({n_h} holders, top 10 = "
                      f"{top10 if top10 is not None else 'n/a'}%); the agent does not use it", True, "CoinGecko", ep)
            n_h, top10 = None, None
        if n_h is not None:
            self.fact("holders", f"{n_h:,} holders (CoinGecko, updated {h.get('last_updated', '?')[:16]})", n_h, "CoinGecko", ep)
        if top10 is not None:
            self.fact("top10_pct", f"Top 10 holders own {top10:.1f}% of supply (CoinGecko, may include pool vaults)",
                      top10, "CoinGecko", ep)
        for k, label in (("mint_authority", "Mint authority"), ("freeze_authority", "Freeze authority")):
            v = a.get(k)
            if v is not None:
                self.fact("cg_" + k, f"{label} (CoinGecko view): {v}", v, "CoinGecko", ep)
        if a.get("gt_score") is not None:
            self.fact("gt_score", f"GeckoTerminal trust score {a['gt_score']:.0f}/100", a["gt_score"], "CoinGecko", ep)
        if a.get("is_honeypot") not in (None, "unknown"):
            self.fact("is_honeypot", f"Honeypot check: {a['is_honeypot']}", a["is_honeypot"], "CoinGecko", ep)
        self.state["developer_address"] = a.get("developer_address")
        dev = fnum(a.get("developer_holding_percentage"))
        if dev is not None:
            self.fact("dev_holding_pct", f"Developer wallet holds {dev:.1f}% of supply", dev, "CoinGecko", ep)
        socials = [x for x in (a.get("websites") or [])] + ([a["twitter_handle"]] if a.get("twitter_handle") else []) \
            + ([a["telegram_handle"]] if a.get("telegram_handle") else [])
        self.fact("socials", f"Social links listed: {len(socials)}", len(socials), "CoinGecko", ep)
        if a.get("twitter_handle") and "/status/" in a["twitter_handle"]:
            self.fact("twitter_is_post", "The 'Twitter' link points to a single post, not a project account",
                      True, "CoinGecko", ep)
        lp = a.get("launchpad_details") or {}
        if lp.get("completed_at"):
            ts = iso_ts(lp["completed_at"])
            self.fact("graduated_at", f"Graduated from its launchpad at {utc(ts)} "
                      f"({(self.clock() - ts) / 3600:.1f} h ago)", ts, "CoinGecko", ep)
            out["graduated_at"] = utc(ts)
        elif lp:
            gp = fnum(lp.get("graduation_percentage"))
            self.fact("graduated_at", f"Still on its launchpad bonding curve ({gp or 0:.0f}% to graduation)", None,
                      "CoinGecko", ep)
        if lp.get("migrated_destination_pool_address"):
            self.state["migrated_pool"] = lp["migrated_destination_pool_address"]
        out.update({"holders": n_h, "top10_pct": top10, "mint_authority": a.get("mint_authority"),
                    "freeze_authority": a.get("freeze_authority"), "gt_score": a.get("gt_score"),
                    "dev_holding_pct": dev, "is_honeypot": a.get("is_honeypot"),
                    "summary": f"{n_h} holders, top10 {top10}%, mint auth {a.get('mint_authority')}, "
                               f"freeze auth {a.get('freeze_authority')}"})
        return out

    def t_token_pools(self, mint):
        st, body, ep = self.cg.token_pools(mint)
        pools = (body or {}).get("data", [])
        if not pools:
            return {"error": f"no pools found (HTTP {st})"}
        best = max(pools, key=lambda d: fnum(d["attributes"].get("reserve_in_usd")) or 0)
        a = best["attributes"]
        dex = _rel(best, "relationships", "dex", "data", "id")
        created = iso_ts(a.get("pool_created_at"))
        age_h = (self.clock() - created) / 3600 if created else None
        tx = a.get("transactions") or {}
        h1, h24 = tx.get("h1") or {}, tx.get("h24") or {}
        chg = a.get("price_change_percentage") or {}
        liq = fnum(a.get("reserve_in_usd"))
        addr = a["address"]
        url = WEB_POOL.format(addr)
        self.state["pool"], self.state["dex"], self.state["n_pools"] = addr, dex, len(pools)
        self.state["pool_addresses"] = [p["attributes"]["address"] for p in pools]
        self.fact("main_pool", f"Main pool {a.get('name')} on {dex} ({len(pools)} pool(s) in total)", addr,
                  "CoinGecko", ep, url)
        if age_h is not None:
            self.fact("pool_age_h", f"Main pool created {utc(created)} ({age_h:.1f} h ago)", age_h, "CoinGecko", ep, url)
        self.fact("pool_liquidity_usd", f"Main pool liquidity {usd(liq)}", liq, "CoinGecko", ep, url)
        b24, s24 = h24.get("buys"), h24.get("sells")
        if b24 is not None:
            self.fact("txns_24h", f"24h: {b24:,} buys / {s24:,} sells from {h24.get('buyers', 0):,} buyers and "
                      f"{h24.get('sellers', 0):,} sellers", {"buys": b24, "sells": s24,
                                                              "buyers": h24.get("buyers"), "sellers": h24.get("sellers")},
                      "CoinGecko", ep, url)
        if h1.get("buys") is not None:
            self.fact("txns_1h", f"Last hour: {h1['buys']:,} buys / {h1['sells']:,} sells",
                      {"buys": h1["buys"], "sells": h1["sells"]}, "CoinGecko", ep, url)
        c24 = fnum(chg.get("h24"))
        if c24 is not None:
            self.fact("change_24h", f"Price change 24h {c24:+.1f}%", c24, "CoinGecko", ep, url)
        return {"pool": addr, "dex": dex, "pool_age_h": round(age_h, 2) if age_h else None, "liquidity_usd": liq,
                "pools": len(pools), "txns_h1": h1, "txns_h24": h24, "price_change_pct": chg,
                "summary": f"main pool {addr[:6]}.. on {dex}, age {age_h:.1f} h, liquidity {usd(liq)}"
                if age_h is not None else f"main pool {addr[:6]}.. on {dex}"}

    def t_price_history(self, pool):
        age_h = self.state.get("pool_age_h")
        tf, agg, label = ("minute", 5, "5-minute") if (age_h is None or age_h <= 48) else ("hour", 1, "hourly")
        st, body, ep = self.cg.ohlcv(pool, tf, agg, 300 if tf == "minute" else 500)
        ohl = _rel(body, "data", "attributes", "ohlcv_list") or []
        if not ohl:
            return {"error": f"no candles (HTTP {st})"}
        ohl = sorted(ohl, key=lambda c: c[0])
        first_open, last_close = ohl[0][1], ohl[-1][4]
        hi = max(c[2] for c in ohl)
        url = WEB_POOL.format(pool)
        change = last_close / first_open - 1 if first_open else None
        dd = last_close / hi - 1 if hi else None
        bucket = 300 if tf == "minute" else 3600  # candle timestamps mark the start of the bucket
        last_age_h = max(0.0, (self.clock() - ohl[-1][0] - bucket) / 3600)
        self.state["candles"] = [[c[0], c[4]] for c in ohl][-300:]
        span_h = (ohl[-1][0] - ohl[0][0]) / 3600
        self.fact("change_since_first_candle", f"Price {pct(change)} since the first {label} candle "
                  f"{utc(ohl[0][0])} ({len(ohl)} candles over {span_h:.1f} h)", change, "CoinGecko", ep, url)
        self.fact("drawdown_from_high", f"Last close is {pct(dd)} from the highest {label} high", dd, "CoinGecko", ep, url)
        self.fact("last_candle_age_h", f"Last traded {label} candle ended {last_age_h:.1f} h ago", last_age_h, "CoinGecko", ep, url)
        # first-hour outcome, comparable with the cohort's survived_1h
        grad = self.state.get("graduated_at") or (ohl[0][0])
        if self.clock() - grad >= 3600 and tf == "minute":
            ref = next((c for c in ohl if c[0] >= grad - 300), ohl[0])[1]
            at1h = [c for c in ohl if c[0] <= grad + 3600]
            if at1h and ref:
                r1 = at1h[-1][4] / ref - 1
                self.fact("ret_1h", f"Price one hour after graduation was {pct(r1)} vs the graduation price", r1,
                          "CoinGecko", ep, url)
        return {"timeframe": label, "candles": len(ohl), "change": change, "drawdown_from_high": dd,
                "last_candle_age_h": round(last_age_h, 2), "summary": f"{label}: {pct(change)} since first candle, "
                f"{pct(dd)} from high, last trade candle {last_age_h:.1f} h ago"}

    def t_recent_trades(self, pool):
        st, body, ep = self.cg.trades(pool)
        trades = (body or {}).get("data", [])
        if not trades:
            return {"error": f"no trades in the last 24h (HTTP {st})"}
        url = WEB_POOL.format(pool)
        buys = sells = 0
        bv = sv = 0.0
        wallets = {}
        last = 0
        for t in trades:
            a = t["attributes"]
            v = fnum(a.get("volume_in_usd")) or 0
            w = a.get("tx_from_address")
            wallets[w] = wallets.get(w, 0) + v
            ts = iso_ts(a.get("block_timestamp")) or 0
            last = max(last, ts)
            if a.get("kind") == "buy":
                buys += 1
                bv += v
            else:
                sells += 1
                sv += v
        tot = bv + sv
        top_w, top_v = max(wallets.items(), key=lambda kv: kv[1])
        top_share = top_v / tot if tot else None
        self.fact("trades_sample", f"Last {len(trades)} trades: {buys} buys ({usd(bv)}) / {sells} sells ({usd(sv)}) "
                  f"from {len(wallets)} wallets", {"n": len(trades), "buys": buys, "sells": sells, "buy_usd": bv,
                                                   "sell_usd": sv, "wallets": len(wallets)}, "CoinGecko", ep, url)
        self.fact("top_trader_share", f"Busiest wallet accounts for {pct(top_share, False)} of that volume",
                  top_share, "CoinGecko", ep, url)
        self.fact("last_trade_age_min", f"Last trade {(self.clock() - last) / 60:.0f} min ago", (self.clock() - last) / 60,
                  "CoinGecko", ep, url)
        return {"n": len(trades), "buys": buys, "sells": sells, "buy_usd": round(bv, 2), "sell_usd": round(sv, 2),
                "wallets": len(wallets), "top_wallet_share": top_share,
                "summary": f"{len(trades)} trades, {buys}/{sells} buys/sells, {len(wallets)} wallets, "
                           f"top wallet {pct(top_share, False)} of volume"}

    def t_top_holders(self, mint):
        st, body, ep = self.cg.top_holders(mint)
        if st != 200 or not body:
            return {"error": f"CoinGecko top_holders needs a paid API plan (HTTP {st}); "
                             "use solana_largest_accounts for on-chain holder concentration"}
        hs = _rel(body, "data", "attributes", "holders") or []
        top = [{"address": h.get("address"), "pct": fnum(h.get("percentage"))} for h in hs[:10]]
        s = sum(h["pct"] or 0 for h in top)
        self.fact("cg_top10_holders", f"Top 10 holder addresses own {s:.1f}% (CoinGecko top_holders)", s, "CoinGecko", ep)
        return {"top": top, "summary": f"top 10 holders {s:.1f}%"}

    def t_solana_mint_account(self, mint):
        r = self.rpc.mint_account(mint)
        if r is None:
            return {"error": "mint account not readable from Solana RPC"}
        ep = f"getAccountInfo (slot {r['slot']:,})"
        if not r["is_mint"]:
            self.fact("not_a_mint", "Address is not a token mint on Solana", True, "Solana RPC", ep)
            return {"error": "not a mint", "owner": r["owner"]}
        dec = r["decimals"] or 0
        supply = r["supply_raw"] / (10 ** dec)
        self.state["supply"] = supply
        self.state["token_program"] = r["program"]
        self.fact("token_program", f"Token program: {r['program']}" +
                  (f" with extensions {', '.join(r['extensions'])}" if r["extensions"] else ""), r["program"],
                  "Solana RPC", ep)
        self.fact("mint_authority", "Mint authority: " + ("revoked (no new tokens can be minted)"
                                                          if not r["mint_authority"] else
                                                          f"ACTIVE ({r['mint_authority']}) - supply can be inflated"),
                  r["mint_authority"], "Solana RPC", ep)
        self.fact("freeze_authority", "Freeze authority: " + ("revoked" if not r["freeze_authority"] else
                                                              f"ACTIVE ({r['freeze_authority']}) - holders can be frozen"),
                  r["freeze_authority"], "Solana RPC", ep)
        self.fact("supply", f"On-chain supply {supply:,.0f} tokens ({dec} decimals)", supply, "Solana RPC", ep)
        if r["risky_extensions"]:
            for e, why in r["risky_extensions"].items():
                self.fact("ext_" + e, f"Token-2022 extension {e}: {why}", e, "Solana RPC", ep)
        self.state["risky_extensions"] = list(r["risky_extensions"])
        return {"program": r["program"], "mint_authority": r["mint_authority"], "freeze_authority": r["freeze_authority"],
                "supply": supply, "extensions": r["extensions"], "risky_extensions": r["risky_extensions"],
                "summary": f"{r['program']}, mint auth {'revoked' if not r['mint_authority'] else 'ACTIVE'}, "
                           f"freeze auth {'revoked' if not r['freeze_authority'] else 'ACTIVE'}"}

    def t_solana_largest_accounts(self, mint, pool=None):
        pools = set(self.state.get("pool_addresses") or [])
        if pool:
            pools.add(pool)
        supply = self.state.get("supply")
        program = self.state.get("token_program")
        if not supply or not program:
            info = self.rpc.mint_account(mint)
            if info and info.get("is_mint"):
                supply = info["supply_raw"] / (10 ** (info["decimals"] or 0))
                program = info["program"]
        r = self.rpc.largest_accounts(mint, pools)
        if r is None:
            return self._holders_fallback(mint, pool or self.state.get("pool"), supply, program)
        ep = f"getTokenLargestAccounts (slot {r['slot']:,})"
        accts = r["accounts"]
        pool_amt = sum(a["ui_amount"] for a in accts if a["is_pool"])
        wallets = [a for a in accts if not a["is_pool"]]
        # merge token accounts by owner
        by_owner = {}
        for a in wallets:
            by_owner[a["owner"] or a["token_account"]] = by_owner.get(a["owner"] or a["token_account"], 0) + a["ui_amount"]
        top = sorted(by_owner.items(), key=lambda kv: -kv[1])
        if not supply:
            return {"error": "supply unknown"}
        top1 = top[0][1] / supply if top else 0
        top10 = sum(v for _, v in top[:10]) / supply
        self.fact("pool_vault_share", f"AMM pool vault(s) hold {pct(pool_amt / supply, False)} of supply", pool_amt / supply,
                  "Solana RPC", ep)
        self.fact("largest_wallet_share", f"Largest non-pool wallet holds {pct(top1, False)} of supply"
                  + (f" ({top[0][0]})" if top else ""), top1, "Solana RPC", ep)
        self.fact("top10_wallets_share", f"10 largest non-pool wallets hold {pct(top10, False)} of supply", top10,
                  "Solana RPC", ep)
        return {"pool_vault_share": pool_amt / supply, "largest_wallet_share": top1, "top10_wallets_share": top10,
                "summary": f"pool vault {pct(pool_amt / supply, False)}, top wallet {pct(top1, False)}, "
                           f"top10 wallets {pct(top10, False)}"}

    def _holders_fallback(self, mint, pool, supply, program):
        """Public RPC refuses getTokenLargestAccounts: read the pool vault and developer balances directly
        (associated token accounts) and combine with CoinGecko's top-10 share."""
        if not (pool and supply and program):
            return {"error": "getTokenLargestAccounts throttled and pool/supply unknown; set SOLANA_RPC_URL"}
        out = {"method": "fallback: pool vault + developer ATA balances"}
        v = self.rpc.ata_balance(pool, mint, program)
        if v is None:
            return {"error": "getTokenLargestAccounts throttled; install `solders` for the vault fallback"}
        ep = f"getTokenAccountBalance (slot {v['slot']:,})" if v.get("slot") else "getTokenAccountBalance"
        share = v["ui_amount"] / supply
        if share > 0:
            self.fact("pool_vault_share", f"Main pool vault holds {pct(share, False)} of supply ({v['ata']})", share,
                      "Solana RPC", ep)
            out["pool_vault_share"] = share
        else:  # e.g. Raydium AMM v4 vaults are not associated token accounts of the pool address
            self.fact("pool_vault_unknown", "Pool vault is not the pool's associated token account (non-PumpSwap "
                      "layout); concentration outside the pool not measured", True, "Solana RPC", ep)
        dev = self.state.get("developer_address")
        if dev:
            d = self.rpc.ata_balance(dev, mint, program)
            if d is not None:
                ds = d["ui_amount"] / supply
                self.fact("dev_wallet_share_onchain", f"Developer wallet {dev[:6]}.. holds {pct(ds, False)} of supply "
                          f"on-chain right now", ds, "Solana RPC", ep)
                out["dev_wallet_share"] = ds
        t10 = self.state.get("top10_pct") if self.state.get("holders_reliable") and share > 0 else None
        if t10 is not None:
            ex = max(0.0, t10 / 100 - share)
            self.fact("top10_wallets_share", f"Top 10 holders excluding the pool vault: about {pct(ex, False)} "
                      f"(CoinGecko top-10 share minus on-chain vault balance)", ex, "CoinGecko + Solana RPC", ep)
            out["top10_wallets_share_approx"] = ex
        out["summary"] = ", ".join(f"{k} {pct(v_, False)}" for k, v_ in out.items() if isinstance(v_, float))
        return out

    def t_survival_base_rates(self, holders=None, liquidity_usd=None, top10_pct=None, launchpad=None,
                              above_half_at_1h=None):
        br = self.cohort.base_rates(holders=holders, liquidity_usd=liquidity_usd, top10_pct=top10_pct,
                                    launchpad=launchpad, above_half_at_1h=above_half_at_1h)
        m, a = br["matched"], br["all_graduates"]
        ep = "data/cohort.csv.gz (5,417 graduations; CoinGecko snapshots 2 & 7 Dec 2026)"
        st, al = m["still_trading_7d_plus"], a["still_trading_7d_plus"]
        ci = st["ci95"]
        self.state["base_rates"] = br
        self.fact("base_still_trading", f"Of {st['n']} similar past graduates, {pct(st['rate'], False)} were still "
                  f"trading 7-52 days later (95% CI {pct(ci[0], False)}-{pct(ci[1], False)}); all graduates: "
                  f"{pct(al['rate'], False)}", {**st, "all_rate": al["rate"]}, "Coroner cohort", ep)
        ah = m["above_half_7d_plus"]
        self.fact("base_above_half", f"{pct(ah['rate'], False)} of them held more than half their graduation price "
                  f"after 7+ days (n={ah['n']})", ah, "Coroner cohort", ep)
        h1 = m["above_half_1h"]
        self.fact("base_above_half_1h", f"{pct(h1['rate'], False)} were above half their graduation price one hour in "
                  f"(n={h1['n']})", h1, "Coroner cohort", ep)
        d7 = br["day7_after_min90_random_sample"]
        self.fact("base_day7", f"Random sample, minute 90 -> day 7: median {pct(d7['median_return'])}, "
                  f"{pct(d7['share_above_minus50'], False)} above -50% (n={d7['n']})", d7, "Coroner cohort",
                  "Graveyard after90 sample (CoinGecko OHLCV)")
        return {"n_matched": br["n_matched"], "matched": m, "all_graduates": a, "day7_random_sample": d7,
                "notes": br["notes"], "summary": f"{st['n']} similar graduates: {pct(st['rate'], False)} still trading "
                f"7d+ (all: {pct(al['rate'], False)})"}
