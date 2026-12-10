"""Turn recorded facts into a dossier: red flags (rules), a verdict with uncertainty, a content hash."""
import hashlib
import json
import re

from .tools import pct, usd

DISCLAIMER = ("Not financial advice. Base rates describe what happened to similar past tokens; they are not a "
              "prediction for this one. Data by CoinGecko; on-chain reads from Solana RPC.")


def _get(facts, key):
    for f in facts:
        if f["key"] == key:
            return f
    return None


def red_flags(facts):
    """Each flag: severity (severe|caution|good), text, fact ids it rests on."""
    out = []

    def add(sev, text, *keys):
        ids = [f["id"] for k in keys for f in facts if f["key"] == k]
        out.append({"severity": sev, "text": text, "facts": ids})

    v = {f["key"]: f["value"] for f in facts}
    if v.get("mint_authority"):
        add("severe", "Mint authority is still active: new supply can be minted at any time", "mint_authority")
    elif v.get("cg_mint_authority") == "yes" and "mint_authority" not in v:
        add("severe", "CoinGecko reports an active mint authority", "cg_mint_authority")
    if v.get("freeze_authority"):
        add("severe", "Freeze authority is still active: holder accounts can be frozen", "freeze_authority")
    elif v.get("cg_freeze_authority") == "yes" and "freeze_authority" not in v:
        add("severe", "CoinGecko reports an active freeze authority", "cg_freeze_authority")
    for k in v:
        if k.startswith("ext_"):
            add("severe", f"Risky Token-2022 extension: {v[k]}", k)
    if v.get("is_honeypot") == "yes":
        add("severe", "Flagged as a honeypot", "is_honeypot")
    if v.get("not_a_mint"):
        add("severe", "Address is not a token mint", "not_a_mint")
    lc = v.get("last_candle_age_h")
    young = (v.get("pool_age_h") or 1e9) < 48
    if lc is not None and (lc > 6 or (young and lc > 2)):
        add("severe", f"No trades for {lc:.1f} h{' on a pool under two days old' if young and lc <= 6 else ''}: "
            f"the market looks abandoned", "last_candle_age_h")
    dd0 = v.get("drawdown_from_high")
    if dd0 is not None and dd0 <= -0.95:
        add("severe", f"Price has collapsed {pct(-dd0, False)} from its high", "drawdown_from_high")
    liq = v.get("pool_liquidity_usd")
    if liq is not None and liq < 1000:
        add("severe", f"Main pool liquidity only {usd(liq)}", "pool_liquidity_usd")
    elif liq is not None and liq < 10000:
        add("caution", f"Thin liquidity ({usd(liq)}): small sells move the price a lot", "pool_liquidity_usd")
    lw = v.get("largest_wallet_share")
    if lw is not None and lw > 0.10:
        add("caution", f"One wallet holds {pct(lw, False)} of supply", "largest_wallet_share")
    t10 = v.get("top10_wallets_share")
    if t10 is not None and t10 > 0.30:
        add("caution", f"Top 10 wallets (excluding the pool) hold {pct(t10, False)}", "top10_wallets_share")
    dev_on = v.get("dev_wallet_share_onchain")
    dev = v.get("dev_holding_pct")
    if dev_on is not None:
        if dev_on > 0.05:
            add("caution", f"Developer wallet still holds {pct(dev_on, False)} on-chain", "dev_wallet_share_onchain")
    elif dev is not None and dev > 5:
        add("caution", f"Developer still holds {dev:.1f}% (CoinGecko)", "dev_holding_pct")
    ts = v.get("trades_sample")
    if ts and ts["buy_usd"] and ts["sell_usd"] > 1.5 * ts["buy_usd"]:
        add("caution", f"Recent selling outweighs buying ({usd(ts['sell_usd'])} vs {usd(ts['buy_usd'])})", "trades_sample")
    tt = v.get("top_trader_share")
    if tt is not None and tt > 0.30:
        add("caution", f"A single wallet made {pct(tt, False)} of recent volume (bot, sniper or wash trading)",
            "top_trader_share")
    dd = v.get("drawdown_from_high")
    if dd is not None and -0.95 < dd < -0.70:
        add("caution", f"Price is {pct(-dd, False)} below its high", "drawdown_from_high")
    if v.get("twitter_is_post"):
        add("caution", "The 'Twitter' link is a single post, not a project account (common in copy-paste launches)",
            "twitter_is_post")
    if v.get("socials") == 0:
        add("caution", "No website or social links", "socials")
    tc = v.get("ticker_clones")
    if tc and tc["others"] and not tc["is_most_liquid"]:
        add("caution", f"Copycat risk: {tc['others']} other token(s) use this ticker and one has deeper liquidity "
            f"- check you have the right mint", "ticker_clones")
    g = v.get("gt_score")
    if g is not None and g < 30:
        add("caution", f"Low GeckoTerminal trust score ({g:.0f}/100)", "gt_score")
    age = v.get("pool_age_h")
    if age is not None and age < 1:
        add("caution", f"Pool is only {age * 60:.0f} minutes old: very little evidence yet", "pool_age_h")
    if v.get("coingecko_coin_id"):
        add("good", f"Listed as a CoinGecko coin ({v['coingecko_coin_id']})", "coingecko_coin_id")
    if liq is not None and liq >= 50000:
        add("good", f"Deep liquidity ({usd(liq)})", "pool_liquidity_usd")
    if age is not None and age > 24 * 7 and lc is not None and lc < 6:
        add("good", f"Still trading {age / 24:.0f} days after its pool opened", "pool_age_h", "last_candle_age_h")
    if v.get("mint_authority") is None and "mint_authority" in v and v.get("freeze_authority") is None \
            and "freeze_authority" in v and not any(k.startswith("ext_") for k in v):
        add("good", "Mint and freeze authority revoked, no risky Token-2022 extensions", "mint_authority",
            "freeze_authority")
    return out


def verdict(facts, flags):
    v = {f["key"]: f["value"] for f in facts}
    st = v.get("base_still_trading") or {}
    p, ci, n = st.get("rate"), st.get("ci95") or [None, None], st.get("n")
    severe = [f for f in flags if f["severity"] == "severe"]
    caution = [f for f in flags if f["severity"] == "caution"]
    age = v.get("pool_age_h")
    lc = v.get("last_candle_age_h")
    cite = [f["id"] for f in facts if f["key"] in ("base_still_trading",)]
    dead = (lc is not None and lc > 2 and ((v.get("drawdown_from_high") or 0) <= -0.95
                                           or (v.get("pool_liquidity_usd") or 1e9) < 1000))
    if dead:
        label, tone = "Already dead", "bad"
        text = (f"No trades for {lc:.1f} h and the price or liquidity has collapsed: this token has, in effect, "
                f"already stopped trading. For reference, only {pct(p, False)} of similar graduates were still "
                f"trading 7+ days later (n={n}).")
        cite = cite + [f["id"] for f in facts if f["key"] in ("last_candle_age_h", "drawdown_from_high",
                                                               "pool_liquidity_usd")]
    elif age is not None and age > 24 * 7 and lc is not None and lc < 6 and not severe:
        label, tone = "Past the first week", "neutral"
        cite = [f["id"] for f in facts if f["key"] in ("pool_age_h", "last_candle_age_h")]
        text = (f"This token has already traded for {age / 24:.0f} days, which only a small minority of graduates "
                f"manage. Base rates for fresh graduates matter less here; judge it on liquidity and holders.")
    elif severe:
        label, tone = "High risk", "bad"
        text = (f"{len(severe)} structural red flag(s) found. Even before them, only {pct(p, False)} of similar "
                f"graduates were still trading a week or more later (n={n}).")
    elif p is None:
        label, tone = "Not enough data", "neutral"
        text = "The agent could not compare this token with past graduates."
    elif p < 0.05:
        label, tone = "Most likely fades", "bad"
        text = (f"About {pct(p, False)} of similar graduates were still trading 7+ days later "
                f"(95% CI {pct(ci[0], False)}-{pct(ci[1], False)}, n={n}). Most tokens like this stop trading.")
    elif p < 1.25 * (st.get("all_rate") or 0) or p < 0.10:
        label, tone = "Long odds", "warn"
        text = (f"{pct(p, False)} of similar graduates were still trading 7+ days later "
                f"(95% CI {pct(ci[0], False)}-{pct(ci[1], False)}, n={n}), close to the "
                f"{pct(st.get('all_rate'), False)} of all graduates: most tokens like this stop trading.")
    elif p < 0.15:
        label, tone = "Long odds, better than average", "warn"
        text = (f"{pct(p, False)} of similar graduates were still trading 7+ days later "
                f"(95% CI {pct(ci[0], False)}-{pct(ci[1], False)}, n={n}), above the "
                f"{pct(st.get('all_rate'), False)} of all graduates, but still unlikely.")
    else:
        label, tone = "Better than most graduates", "warn"
        text = (f"{pct(p, False)} of similar graduates were still trading 7+ days later "
                f"(95% CI {pct(ci[0], False)}-{pct(ci[1], False)}, n={n}), well above the "
                f"{pct(st.get('all_rate'), False)} of all graduates. Survival is still the exception, not the rule.")
    if caution:
        text += f" {len(caution)} caution flag(s) below."
    return {"label": label, "tone": tone, "text": text, "facts": cite,
            "uncertainty": "Base rates come from Oct-Nov 2026 graduations and nearest-neighbour matching on three "
                           "features; market regimes change. Wide intervals mean little evidence."}


CITE = re.compile(r"\[(F\d+)\]")


def check_citations(text, facts):
    """Returns (ok, unknown_ids). Used to reject LLM narratives that cite facts that were never recorded."""
    known = {f["id"] for f in facts}
    cited = CITE.findall(text or "")
    unknown = sorted(set(c for c in cited if c not in known))
    return (len(unknown) == 0 and len(cited) > 0), unknown


def canonical_hash(dossier):
    core = {k: dossier[k] for k in ("subject", "facts", "flags", "verdict", "generated_at")}
    blob = json.dumps(core, sort_keys=True, separators=(",", ":"), default=str).encode()
    return hashlib.sha256(blob).hexdigest()


def to_markdown(d):
    s = d["subject"]
    lines = [f"# Token Coroner dossier: {s.get('symbol') or '?'} ({s.get('mint')})", "",
             f"Question: {d['question']}", f"Generated {d['generated_at']} by planner `{d['planner']}`", "",
             f"## Verdict: {d['verdict']['label']}", d["verdict"]["text"], "", f"_{d['verdict']['uncertainty']}_", ""]
    if d.get("narrative"):
        lines += ["## Agent's reading", d["narrative"], ""]
    lines += ["## Red flags and signals"]
    for f in d["flags"] or [{"severity": "-", "text": "none found", "facts": []}]:
        lines.append(f"- **{f['severity']}** {f['text']} " + " ".join(f"[{i}]" for i in f["facts"]))
    lines += ["", "## Facts (one source per line)"]
    for f in d["facts"]:
        src = f["source"]
        lines.append(f"- [{f['id']}] {f['text']} — {src['provider']} `{src['endpoint']}` {src['fetched_at']}")
    lines += ["", "## Tool-call trace"]
    for t in d["trace"]:
        lines.append(f"{t['step']}. `{t['tool']}({json.dumps(t['args'])})` {t['ms']} ms — "
                     f"{t.get('summary') or t.get('error') or ''}")
    lines += ["", f"sha256: `{d['sha256']}`", "", DISCLAIMER]
    return "\n".join(lines)
