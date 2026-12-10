# Token Coroner

**An AI agent that autopsies Solana tokens.** Ask it about a mint, a ticker, or "the newest pump.fun graduate".
It plans its own tool calls across the **CoinGecko on-chain API**, **direct Solana RPC reads** and **survival base
rates from 5,417 past launchpad graduations**, then writes a dossier in which every line cites the API call it came
from: facts, red flags, a base-rate comparison with a 95% interval, and a plain-English verdict. Not financial advice.

**Live demo (recorded dossiers):** https://tekun.github.io/token-coroner/ *(after the repo is published)* ·
Track: **AI Agents** · Long Tail: a CoinGecko API hackathon on Solana · Data by [CoinGecko](https://www.coingecko.com/en/api)

![Dossier view](docs/img/dossier.png)

## Why

Most pump.fun graduates die within days. Of 5,417 Solana launchpad graduations from 16 Oct to 30 Nov 2026, only
**8.0%** still had $100+ of daily volume 7-52 days later, and **1.7%** held half their graduation price after a week.
A trader looking at a fresh graduate sees a chart and a Telegram link; the Coroner shows the base rate, the on-chain
facts and the specific red flags, each with its source, in about a minute.

## Six real dossiers (10 Dec 2026, in `docs/data/dossiers/`)

| Question | Token | Verdict | Why, in the agent's own cited facts |
|---|---|---|---|
| "Is this new pump.fun graduate likely to survive the week?" | NEURABOOK (2-minute-old pool) | Long odds | 6.6% of 395 similar graduates still traded 7+ days later (95% CI 4.5-9.5%); deep $72.6k pool; authorities revoked; low GT score |
| "Is J56Q…pump a rug? It graduated minutes ago." | HNR | High risk | price −96.8% from its high within minutes, $24 of pool liquidity, 9 other tokens share the ticker |
| "Is dtcM…pump likely to survive the week?" | AU79 (copycat) | Already dead | 16 other "AU79" tokens, the deepest with $32.2M of liquidity; this one −100% from its high, no trades for 3.6 h, last 300 trades 295 sells |
| "Is D8rY…pump likely to survive the week?" | DEADFRESH (8 h old) | Better than most graduates | 20.0% of 400 neighbours still traded a week later vs 8.0% overall; "Twitter" link is a single post |
| "Is 12hG…pump likely to survive the week?" | VCITY (65 h old) | Long odds | +1,365% since launch but 6.0% neighbour survival; 10 copycat tickers, one deeper |
| "Is Fartcoin still alive, or is it another pump.fun corpse?" | Fartcoin | Past the first week | resolved from the name; 783 days of trading, $3.6M pool, CoinGecko-listed |

Each one replays offline from `cassettes/` and the tests check that the replay matches the published dossier's sha256.

| HNR: rug within minutes | NEURABOOK: the newest graduate |
|---|---|
| ![HNR](docs/img/dossier-HNR.png) | ![NEURABOOK](docs/img/dossier-NEURABOOK.png) |

Screenshots are generated headlessly with `python scripts/screenshots.py` (Edge/Chrome `--headless`).

## What the agent does

```
question ──► planner (Claude tool use, or the offline planner) ──► tools ──► facts (one source each)
                                                                     │
                     red-flag rules + nearest-neighbour base rates ◄─┘
                                       │
                   dossier: verdict + interval, flags, cited narrative, trace, sha256 ──► (optional) devnet memo receipt
```

| Tool | Source | What it adds |
|---|---|---|
| `find_token`, `recent_graduates` | CoinGecko `/onchain/search/pools`, `/networks/solana/new_pools` | resolve tickers / pick the newest PumpSwap, Raydium or Meteora graduation |
| `token_market` | CoinGecko `/networks/solana/tokens/{mint}` | price, FDV, liquidity, 24h volume, CoinGecko coin listing |
| `ticker_clones` | CoinGecko `/onchain/search/pools` | copycat tokens trading under the same ticker, and whether this one is the deepest |
| `token_info` | CoinGecko `/tokens/{mint}/info` | holders and top-10 share, authorities, GT score, honeypot flag, developer holding, socials, graduation time |
| `token_pools` | CoinGecko `/tokens/{mint}/pools` | main pool, DEX, pool age, liquidity, 1h/24h buys and sells |
| `price_history` | CoinGecko `/pools/{pool}/ohlcv/{minute,hour}` | change since first candle, drawdown from the high, time since the last trade, first-hour outcome |
| `recent_trades` | CoinGecko `/pools/{pool}/trades` | buy/sell split, distinct wallets, share of volume from the single busiest wallet |
| `top_holders` | CoinGecko `/tokens/{mint}/top_holders` (paid plans) | holder addresses; on the free API the agent falls back to Solana RPC |
| `solana_mint_account` | Solana RPC `getAccountInfo` | mint/freeze authority straight from chain, supply, token program, risky Token-2022 extensions (permanent delegate, transfer hook, transfer fee, pausable, default-frozen) |
| `solana_largest_accounts` | Solana RPC `getTokenLargestAccounts`, `getTokenAccountBalance` | concentration outside the pool vault; on the public RPC: pool-vault and developer balances via their associated token accounts |
| `survival_base_rates` | `data/cohort.csv.gz` | nearest neighbours (holders, liquidity, top-10 share, launchpad, first-hour outcome) among 5,417 graduations, with Wilson 95% intervals |

### Guardrails that keep it honest

- **Facts, not prose, are the unit of truth.** Tools record facts (text, value, provider, endpoint, time). Flags and
  the verdict are computed from facts by rules, never by the LLM.
- **Citation check.** With Claude, the narrative must cite fact ids on every sentence; ids that were never recorded
  get the narrative rejected and sent back.
- **Required evidence.** If a planner skips market data, pools, the on-chain authority read or the base rates, the
  harness runs them before the dossier is built (marked `guardrail` in the trace).
- **Stale data is called out.** E.g. CoinGecko's holder snapshot can lag on minute-old tokens ("2 holders"); the agent
  records that and does not use it.
- **Reproducible.** Every API response a dossier used is saved to a cassette; `--replay` rebuilds the same dossier,
  byte for byte (same sha256), with no network. The tests do this for every demo dossier.

## Run it (judges: 2 minutes, no keys needed)

Python 3.10+; the core uses only the standard library.

```bash
git clone https://github.com/tekun/token-coroner && cd token-coroner
python -m unittest -v                                   # offline tests, incl. exact replay of every demo dossier
python -m coroner ask --replay cassettes/dtcMk1SsYLHQHBpNCDQMuiSottznPoS3R3ABGBrpump.json.gz  # recorded, no network
python -m coroner ask "Is this new pump.fun graduate likely to survive the week?"   # live, free public APIs
python -m coroner serve                                  # web UI with the live agent: http://127.0.0.1:8787
```

Optional extras: `pip install -r requirements.txt` (`anthropic` for the Claude planner, `solders` for the pool-vault
fallback and devnet receipts). Copy `.env.example` to `.env` to add keys:

| Variable | Effect |
|---|---|
| `COINGECKO_API_KEY`, `COINGECKO_API_PLAN` | faster dossiers on pro-api.coingecko.com (`pro`) or the Demo plan (`demo`); unlocks `top_holders`. Without a key the free public on-chain API is used (~30 calls/min, cached in `.cache/`). |
| `ANTHROPIC_API_KEY`, `CORONER_MODEL` | the Claude planner (default `claude-sonnet-5-5`, tool use, adaptive thinking). Without a key the deterministic offline planner runs. |
| `SOLANA_RPC_URL` | your own mainnet RPC (also enables `getTokenLargestAccounts`, which the public RPC throttles). |

### MCP server (for other agents)

```bash
claude mcp add token-coroner -- python -m coroner mcp
```

Exposes all evidence tools plus `autopsy` (the full dossier) over stdio JSON-RPC (MCP `2025-06-18`), so any MCP
client (Claude Code, Claude Desktop, other agent frameworks) can cite CoinGecko- and Solana-sourced facts.

### Devnet receipt (optional)

```bash
python -m coroner receipt docs/data/dossiers/<MINT>.json --dry-run   # builds + simulates the memo transaction
python -m coroner receipt docs/data/dossiers/<MINT>.json             # sends it once the devnet signer has test SOL
python -m coroner verify  docs/data/dossiers/<MINT>.json             # re-hashes the file and finds the memo on devnet
```

Writes `token-coroner:v1:<mint>:<sha256>` with the SPL Memo program on **devnet only** (the code checks the genesis
hash and refuses any other cluster). A throwaway signer is created in `.coroner/` (git-ignored); public devnet RPC
airdrops are closed, so fund it once with free test SOL at https://faucet.solana.com. A receipt proves the dossier
existed unchanged at that block time. It does not prove the dossier is right.

## How CoinGecko API is used

CoinGecko is the agent's primary evidence source: 9 of 12 tools call it, and every market fact in a dossier cites
a CoinGecko endpoint.

- **On-chain DEX API, network `solana`:** `/networks/solana/tokens/{mint}`, `/tokens/{mint}/info`,
  `/tokens/{mint}/pools`, `/tokens/{mint}/top_holders` (paid plans), `/pools/{pool}/ohlcv/{timeframe}`,
  `/pools/{pool}/trades`, `/networks/solana/new_pools`, `/search/pools`.
- **Base rates:** the cohort outcomes come from two CoinGecko `/networks/solana/tokens/multi` re-price snapshots
  (2 and 7 Dec 2026) and CoinGecko OHLCV (minute 90 to day 7), from our earlier Long Tail entries.
- **Rate limits:** sqlite cache with per-endpoint TTLs, per-host pacing and backoff on 429; one dossier at a time in
  the web UI. A typical dossier is ~10 CoinGecko calls.
- **Keys:** `COINGECKO_API_KEY` from the environment or `.env` only; it is sent as a header and never written to the
  cache, cassettes or logs (cache keys use canonical paths without hosts or keys).
- **Attribution:** "Data by CoinGecko" on every page, in every dossier and in MCP tool results.

## How Solana is used

- **Solana is the subject:** pump.fun → PumpSwap (and Raydium / Meteora) graduations on CoinGecko's `solana` network.
- **Direct on-chain reads (Solana RPC, mainnet):** `getAccountInfo` (jsonParsed) for mint and freeze authority,
  supply, SPL Token vs Token-2022 and its extensions; `getTokenLargestAccounts` + `getMultipleAccounts` for holder
  concentration; `getTokenAccountBalance` on associated-token-account PDAs for the pool vault and developer wallet.
  CoinGecko's authority fields are cross-checked against the chain, and the chain wins.
- **Optional devnet memo receipt** of each dossier hash (SPL Memo program), with a verifier. Devnet only.
- No wallets with funds, no mainnet transactions, no trading.

## What was built since 1 Dec 2026

Everything in this repository is new for this hackathon (first commit 10 Dec 2026): the agent and both planners,
all 12 tools, the Solana RPC layer, red-flag rules, verdict logic, citation checker, guardrails, cassette record /
replay, web UI, MCP server, devnet receipts, tests and the demo dossiers.

Reused as **input data** (prior work, CC BY 4.0) and clearly separate: the 5,417-token graduation dataset
(`memelaunch_v1`) and two CoinGecko re-price snapshots built for our earlier Long Tail entries
([LaunchLens](https://github.com/tekun/launchlens), Analytics track; [Graveyard](https://github.com/tekun/graveyard),
Trading track). `scripts/build_cohort.py` shows exactly how `data/cohort.csv.gz` was derived from them. Token Coroner
is a different product (an agent answering questions about one token, with tools, citations and MCP) for a different
track.

## Limits (read before trusting a verdict)

- Base rates come from Oct-Nov 2026 graduations, mostly pump.fun. Regimes change; intervals are shown for a reason.
- Matching uses features at graduation. For tokens older than a day, holders and liquidity have drifted, so the agent
  matches on fewer features and says so.
- "Still trading" means at least $100 of 24h volume in the 7 Dec snapshot; it is a low bar, not success.
- The public RPC throttles `getTokenLargestAccounts`; the fallback (pool vault + developer balances) sees less.
- CoinGecko data for minute-old tokens can lag (holder counts, liquidity). The agent flags what it can detect.
- The offline planner follows a fixed sequence; the Claude planner adapts its plan but cannot add facts the tools did
  not return.

## Project layout

```
coroner/agent.py       planners (Claude tool use + offline), guardrails, dossier assembly
coroner/tools.py       the 12 tools; each records facts with sources
coroner/coingecko.py   CoinGecko client (pro / demo / public)
coroner/solana.py      Solana RPC reads, Token-2022 extension checks, ATA balances
coroner/baserates.py   nearest-neighbour base rates + Wilson intervals
coroner/dossier.py     red-flag rules, verdict, citation check, sha256, Markdown
coroner/net.py         cache, pacing, cassettes (record / replay)
coroner/server.py      web UI + JSON API      coroner/mcp_server.py  MCP stdio server
coroner/receipt.py     devnet memo receipts   docs/                  static demo (GitHub Pages)
data/cohort.csv.gz     5,417 graduations with outcomes   cassettes/  recorded API responses per demo dossier
```

## License

Code: MIT. `data/cohort.csv.gz`: derived from the memelaunch dataset (CC BY 4.0) and CoinGecko API responses.
Market data by [CoinGecko](https://www.coingecko.com). Nothing here is financial advice.
