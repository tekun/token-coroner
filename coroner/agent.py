"""The Coroner agent: plan -> call tools -> dossier.

Two planners share the same tools and the same dossier builder:
  * claude   - Claude (Anthropic Messages API, tool use) decides which tools to call and writes a narrative
               in which every sentence cites recorded fact ids; citations are machine-checked.
  * offline  - a deterministic planner (no API key needed) that runs the standard autopsy sequence.
After either planner, a guardrail runs any required evidence tool the planner skipped, so a dossier never
goes out without on-chain authority checks and base rates.
"""
import json
import os
import re
import time

from . import dossier as D
from .tools import B58, Toolbox, pct, usd, utc

DEFAULT_MODEL = "claude-sonnet-5-5"
REQUIRED = ("token_market", "token_info", "token_pools", "solana_mint_account", "survival_base_rates")

SYSTEM = """You are Token Coroner, an analyst agent for Solana tokens, especially fresh launchpad graduates \
(pump.fun -> PumpSwap and similar). Given a question, plan and call tools to gather evidence, then call \
write_dossier exactly once.

Rules:
- Resolve the token first (find_token or recent_graduates) unless the user gave a mint address.
- Gather: token_market, ticker_clones (copycats), token_info, token_pools, then price_history and recent_trades on the main pool, \
solana_mint_account and solana_largest_accounts (pass the main pool), then survival_base_rates with the values \
you observed (holders, liquidity_usd, top10_pct = top10_wallets_share*100 from solana_largest_accounts, \
launchpad, and above_half_at_1h if known). For tokens older than a day, holders/liquidity have drifted since \
graduation: still call survival_base_rates but say the comparison is looser.
- Every tool result lists `facts` with ids like F7. In write_dossier, every sentence of the narrative must end \
with at least one citation like [F7]. Never state a number that is not in a cited fact.
- Be plain-spoken and calibrated: give the base rate with its interval, name the red flags, say what would \
change the picture. Never tell the user to buy or sell; this is not financial advice.
- Keep the narrative under 180 words."""

WRITE_DOSSIER = {
    "name": "write_dossier",
    "description": "Finish: submit the plain-English reading of the evidence. Every sentence must cite fact ids "
                   "like [F3].",
    "input_schema": {"type": "object", "properties": {
        "narrative": {"type": "string", "description": "<=180 words, every sentence cites [F#]"},
        "what_would_change_my_mind": {"type": "string", "description": "one sentence, cite [F#] if it uses a number"}},
        "required": ["narrative"], "additionalProperties": False},
}


def launchpad_guess(mint, dex):
    if mint and mint.endswith("pump"):
        return "pump.fun"
    if dex == "pumpswap":
        return "pump.fun"
    return None


class Agent:
    def __init__(self, toolbox: Toolbox, planner="auto", model=None, log=print):
        self.tb = toolbox
        self.log = log
        self.model = model or os.environ.get("CORONER_MODEL", DEFAULT_MODEL)
        if planner == "auto":
            planner = "claude" if (os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")) \
                else "offline"
        self.planner = planner
        self.narrative = None
        self.narrative_check = None

    def _call(self, name, args):
        self.log(f"  -> {name}({json.dumps(args)})")
        r = self.tb.call(name, args)
        self.log(f"     {r.get('summary') or r.get('error') or ''}")
        return r

    def _called(self, name):
        return any(t["tool"] == name and not t.get("error") for t in self.tb.trace)

    # -- offline planner ----------------------------------------------------------
    def resolve(self, question):
        m = B58.search(question)
        if m:
            return m.group(0)
        q = question.lower()
        if any(w in q for w in ("new", "latest", "fresh", "graduate", "just launched", "newest")):
            r = self._call("recent_graduates", {"limit": 10})
            gs = [g for g in r.get("graduates", []) if (g.get("liquidity_usd") or 0) > 0]
            return gs[0]["mint"] if gs else None
        words = [w for w in re.findall(r"\$?[A-Za-z][A-Za-z0-9]{1,15}", question)
                 if w.lower().strip("$") not in STOP]
        if not words:
            return None
        r = self._call("find_token", {"query": words[0].strip("$")})
        c = r.get("candidates") or []
        return c[0]["mint"] if c else None

    def gather(self, mint):
        mk = self._call("token_market", {"mint": mint})
        if mk.get("symbol"):
            self._call("ticker_clones", {"symbol": mk["symbol"], "mint": mint})
        self._call("token_info", {"mint": mint})
        pools = self._call("token_pools", {"mint": mint})
        pool = pools.get("pool")
        if pool:
            self._call("price_history", {"pool": pool})
            self._call("recent_trades", {"pool": pool})
        self._call("solana_mint_account", {"mint": mint})
        self._call("solana_largest_accounts", {"mint": mint, **({"pool": pool} if pool else {})})
        self._call("survival_base_rates", self.base_rate_args(mint))

    def base_rate_args(self, mint):
        s = self.tb.state
        args = {}
        young = (s.get("pool_age_h") or 0) < 24
        if young and s.get("holders") is not None and s.get("holders_reliable"):
            args["holders"] = s["holders"]
        if young and s.get("pool_liquidity_usd") is not None:
            args["liquidity_usd"] = round(s["pool_liquidity_usd"], 2)
        if s.get("top10_wallets_share") is not None:
            args["top10_pct"] = round(s["top10_wallets_share"] * 100, 2)
        lp = launchpad_guess(mint, s.get("dex"))
        if lp:
            args["launchpad"] = lp
        if s.get("ret_1h") is not None:
            args["above_half_at_1h"] = s["ret_1h"] > -0.5
        return args

    # -- Claude planner -------------------------------------------------------------
    def run_claude(self, question, max_turns=16):
        import anthropic  # optional dependency, only needed with an API key

        client = anthropic.Anthropic()
        tools = self.tb.schemas() + [WRITE_DOSSIER]
        messages = [{"role": "user", "content": question}]
        for _ in range(max_turns):
            resp = client.beta.messages.create(
                model=self.model, max_tokens=16000, system=SYSTEM, tools=tools, messages=messages,
                thinking={"type": "adaptive"}, output_config={"effort": "medium"},
                betas=["server-side-fallback-2026-07-01"], fallbacks="default")
            if resp.stop_reason == "refusal":
                self.log("  model declined; falling back to the offline planner")
                return None
            messages.append({"role": "assistant", "content": resp.content})
            uses = [b for b in resp.content if b.type == "tool_use"]
            if resp.stop_reason == "pause_turn":
                continue
            if not uses:
                break
            results, done = [], False
            for u in uses:
                if u.name == "write_dossier":
                    text = (u.input or {}).get("narrative", "")
                    extra = (u.input or {}).get("what_would_change_my_mind")
                    if extra:
                        text += "\n\nWhat would change the picture: " + extra
                    ok, unknown = D.check_citations(text, self.tb.facts)
                    self.narrative_check = {"ok": ok, "unknown_ids": unknown}
                    if ok:
                        self.narrative = text
                        results.append({"type": "tool_result", "tool_use_id": u.id, "content": "dossier accepted"})
                        done = True
                    else:
                        results.append({"type": "tool_result", "tool_use_id": u.id, "is_error": True,
                                        "content": f"rejected: cite recorded fact ids on every sentence; unknown ids "
                                                   f"{unknown}" if unknown else "rejected: no [F#] citations"})
                    continue
                r = self._call(u.name, u.input or {})
                r = dict(r)
                r["facts"] = [{"id": f["id"], "text": f["text"]} for f in self.tb.facts if f["id"] in r.get("fact_ids", [])]
                results.append({"type": "tool_result", "tool_use_id": u.id,
                                "content": json.dumps(r, default=str)[:6000], "is_error": bool(r.get("error"))})
            messages.append({"role": "user", "content": results})
            if done:
                break
        m = B58.search(question)
        mint = m.group(0) if m else self.tb.state.get("_mint")
        return mint

    # -- main -----------------------------------------------------------------------
    def run(self, question):
        t0 = time.time()
        planner = self.planner
        mint = None
        if planner == "claude":
            try:
                mint = self.run_claude(question)
            except Exception as e:  # missing SDK, auth or network: never leave the user without a dossier
                self.log(f"  Claude planner unavailable ({type(e).__name__}: {str(e)[:120]}); using offline planner")
                planner = "offline"
            if mint is None:
                mint = self._mint_from_trace()
        if planner == "offline" or mint is None:
            if mint is None:
                mint = self.resolve(question)
            if mint is None:
                return {"error": "Could not identify a token. Give a Solana mint address or a ticker."}
            if planner == "offline":
                self.gather(mint)
        # guardrail: required evidence
        for name in REQUIRED:
            if not self._called(name):
                self.log(f"  guardrail: {name} was not called; running it")
                args = {"mint": mint} if name != "survival_base_rates" else self.base_rate_args(mint)
                self._call(name, args)
                self.tb.trace[-1]["guardrail"] = True
        return self.build(question, mint, planner, time.time() - t0)

    def _mint_from_trace(self):
        for t in self.tb.trace:
            if t["args"].get("mint"):
                return t["args"]["mint"]
        return None

    def build(self, question, mint, planner, secs):
        facts = self.tb.facts
        flags = D.red_flags(facts)
        verdict = D.verdict(facts, flags)
        s = self.tb.state
        d = {
            "schema": "token-coroner/dossier@1",
            "question": question,
            "subject": {"mint": mint, "symbol": s.get("symbol"), "name": s.get("name"), "pool": s.get("pool"),
                        "dex": s.get("dex")},
            "generated_at": utc(self.tb.clock()),
            "planner": planner if planner == "offline" else f"claude:{self.model}",
            "verdict": verdict,
            "flags": flags,
            "facts": facts,
            "narrative": self.narrative,
            "narrative_check": self.narrative_check,
            "trace": self.tb.trace,
            "candles": s.get("candles"),
            "base_rates": s.get("base_rates"),
            "seconds": round(secs, 1),
            "attribution": "Data by CoinGecko (https://www.coingecko.com). On-chain reads: Solana RPC.",
            "disclaimer": D.DISCLAIMER,
        }
        if not d["narrative"]:
            d["narrative"] = offline_narrative(facts, flags, verdict)
            d["narrative_check"] = {"ok": D.check_citations(d["narrative"], facts)[0], "template": True}
        d["sha256"] = D.canonical_hash(d)
        return d


STOP = {"is", "this", "the", "a", "an", "will", "it", "token", "coin", "should", "i", "buy", "sell", "survive",
        "week", "likely", "to", "of", "on", "solana", "what", "about", "how", "safe", "rug", "check", "can", "you",
        "me", "tell", "does", "do", "be", "dead", "alive", "and", "or", "for", "in", "my", "pump", "fun"}


def offline_narrative(facts, flags, verdict):
    """Template reading used without an LLM: still one citation per sentence."""
    f = {x["key"]: x for x in facts}
    out = []

    def say(text, *keys):
        ids = [f[k]["id"] for k in keys if k in f]
        if ids:
            out.append(text + " " + "".join(f"[{i}]" for i in ids))

    if "pool_age_h" in f and "pool_liquidity_usd" in f:
        say(f"The main pool is {f['pool_age_h']['value']:.1f} hours old with "
            f"{usd(f['pool_liquidity_usd']['value'])} of liquidity.", "pool_age_h", "pool_liquidity_usd")
    if "change_since_first_candle" in f:
        say(f"Since its first candle the price moved {pct(f['change_since_first_candle']['value'])}, and it "
            f"sits {pct(-(f.get('drawdown_from_high', {}).get('value') or 0), False)} below its high.", "change_since_first_candle",
            "drawdown_from_high")
    if "mint_authority" in f:
        ok = f["mint_authority"]["value"] is None and f.get("freeze_authority", {}).get("value") is None
        say("On-chain, mint and freeze authority are revoked." if ok else
            "On-chain, an authority that can change supply or freeze holders is still active.",
            "mint_authority", "freeze_authority")
    if "largest_wallet_share" in f:
        say(f"Outside the pool, the largest wallet holds {pct(f['largest_wallet_share']['value'], False)} "
            f"of supply.", "largest_wallet_share")
    if verdict.get("facts"):
        first = verdict["text"].split(". ")[0].rstrip(".") + "."
        out.append(first + " " + "".join(f"[{i}]" for i in verdict["facts"]))
    if "base_day7" in f:
        say("In a random sample of earlier graduates, the typical token lost about half its minute-90 price by "
            "day 7.", "base_day7")
    n_sev = sum(1 for x in flags if x["severity"] == "severe")
    n_cau = sum(1 for x in flags if x["severity"] == "caution")
    ids = sorted({i for x in flags if x["severity"] != "good" for i in x["facts"]}, key=lambda s: int(s[1:]))
    if ids:
        out.append(f"The agent raised {n_sev} severe and {n_cau} caution flag(s). " + "".join(f"[{i}]" for i in ids[:6]))
    return " ".join(out)
