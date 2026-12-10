# Superteam Earn submission draft: Token Coroner (track: AI Agents)

Deadline: 15 Dec 2026 23:59 UTC. Fill [brackets] after the repo is public and the video is uploaded.
Listing: Long Tail: AI Agents with CoinGecko Data (Superteam Earn).

**Link to Your Submission**
https://tekun.github.io/token-coroner/  [after GitHub Pages is enabled; otherwise the repo URL]

**Tweet Link** (optional)
[thread link, tag @coingecko_api @superteam, or leave empty]

**Public GitHub repository**
https://github.com/tekun/token-coroner  [after push]

**Demo video (≤3 min)**
[YouTube unlisted link, recorded from VIDEO-SCRIPT.md]

**Project name and one-line pitch**
Token Coroner: an AI agent that autopsies any Solana token in about a minute: it plans its own calls to CoinGecko's on-chain API and Solana RPC, compares the token with 5,417 past launchpad graduations (only 8.0% still trade a week later), and returns a dossier where every line cites its source.

**What role does CoinGecko API play in your project?**
CoinGecko is the agent's main evidence source: 9 of its 12 tools call CoinGecko's on-chain API on the `solana` network: /tokens/{mint} (price, FDV, liquidity, volume, coin listing), /tokens/{mint}/info (holders, top-10 share, authorities, GT score, honeypot flag, developer holding, graduation time), /tokens/{mint}/pools (main pool, age, buys/sells), /pools/{pool}/ohlcv (drawdown, first-hour outcome, last trade), /pools/{pool}/trades (wallet concentration, wash/sniper share), /new_pools (newest graduates), /search/pools (ticker resolution and copycat detection), and /tokens/{mint}/top_holders on paid plans. Every market fact in a dossier names the CoinGecko endpoint and fetch time, and the survival base rates were built from CoinGecko /tokens/multi re-price snapshots and OHLCV. Responses are cached and paced for rate limits; "Data by CoinGecko" appears on every view and in MCP tool results.

**How does your project use Solana?**
The agent reads Solana directly: getAccountInfo (jsonParsed) for mint and freeze authority, supply and Token-2022 extensions (permanent delegate, transfer hook, transfer fee, pausable), getTokenLargestAccounts/getMultipleAccounts for holder concentration, and getTokenAccountBalance on associated-token-account PDAs for the pool vault and developer wallet. On-chain authority data is cross-checked against CoinGecko's. The subject is Solana launchpad graduations (pump.fun → PumpSwap, Raydium, Meteora). Each dossier's sha256 can be anchored as an SPL Memo transaction on devnet (devnet only) and verified later.

**Team members' X handles**
[@HoneyloftStudio or the user's handle]

**Any feedback on building with CoinGecko API?**
The on-chain endpoints cover almost everything an agent needs for a token autopsy in very few calls, and /tokens/{mint}/info's launchpad_details (graduation time, migrated pool) is great for launchpad analysis. Pain points: the free tier returns frequent 429s (caching and pacing were essential), top_holders is paid-only, and for minute-old tokens the holder snapshot can lag badly (we saw "2 holders, top 10 = 105%" while 100+ wallets were trading), so a `last_updated`-based freshness flag per field would help agents decide what to trust. A sort=pool_created_at option on /dexes/{dex}/pools would make "newest graduates" easier.

**Anything Else?**
Built from 1 Dec 2026 (first commit 10 Dec). Reused only as input data: the 5,417-graduation dataset and CoinGecko snapshots from our earlier Long Tail entries (LaunchLens, Analytics; Graveyard, Trading); the README separates them, and this is a different product for a different track. Runs without any key (offline planner + free public APIs); with ANTHROPIC_API_KEY, Claude plans the tool calls and writes a narrative whose citations are machine-checked. MCP server mode exposes the tools to other agents. Demo dossiers replay offline byte-for-byte from recorded API responses. Not financial advice.

Checkboxes: scope confirmation + Terms of Use (user).
