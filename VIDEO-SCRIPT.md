# Token Coroner: 3-minute demo video script (AI Agents track)

Target length 2:50. Screen recording of the web UI (`python -m coroner serve`) plus one terminal.
Narration in English (human voice or TTS; if TTS, say so in the YouTube description). Show "Data by CoinGecko" on screen.

| Time | Screen | Narration |
|---|---|---|
| 0:00-0:20 | Title card, then the page header | "Every day thousands of pump.fun tokens graduate to a real pool. A week later, about 92 of every 100 have stopped trading. Token Coroner is an AI agent that tells you which kind you are looking at, and shows its work." |
| 0:20-0:50 | Type into the ask box: *Is this new pump.fun graduate likely to survive the week?* Live log scrolls | "I ask in plain English. The agent plans: find the newest graduate on CoinGecko, pull market data, pools, candles and trades from CoinGecko's on-chain API, then read the mint account straight from Solana: mint and freeze authority, Token-2022 extensions, pool vault and developer balances." |
| 0:50-1:20 | Tool-call trace panel, then the facts table; click a citation chip | "Every tool call is in the trace. Every fact has exactly one source: CoinGecko endpoint or Solana RPC call, with the time. Click any citation and you land on the fact it rests on. If Claude writes the narrative, a citation to a fact that was never recorded gets the narrative rejected." |
| 1:20-1:50 | Base-rate chart and verdict card | "Then the part a chart can't give you: base rates. The agent finds the 400 most similar tokens among 5,417 graduations from October and November, and shows how many were still trading a week or more later, with a 95% interval, next to the 8% of all graduates." |
| 1:50-2:15 | Switch between recorded dossiers: the copycat AU79 ("Already dead"), the 6-minute rug (HNR, "High risk"), DEADFRESH | "Different tokens, different stories: a copycat that borrowed a famous ticker and collapsed, a token that lost 96% in its first minutes, a young token whose neighbours did better than average. Red flags are rules, not vibes: active authorities, risky Token-2022 extensions, thin liquidity, one wallet dominating trades, copycat tickers." |
| 2:15-2:35 | Terminal: `claude mcp add token-coroner -- python -m coroner mcp`, then `python -m coroner ask --replay cassettes/...` and `python -m unittest` | "Other agents can use the same tools over MCP. Every demo dossier replays byte for byte from recorded API responses, and the tests check that. No key needed: without an Anthropic key a deterministic planner runs; without a CoinGecko key it uses the free public API." |
| 2:35-2:50 | sha256 line; `python -m coroner receipt ... --dry-run`; closing card | "Each dossier has a hash you can anchor on Solana devnet as a memo receipt. Token Coroner: facts with sources, base rates with uncertainty, never financial advice. Data by CoinGecko." |

Recording notes
- Record the live question first (it takes 1-3 minutes on the free API: cut the wait, keep the log scrolling for 2-3 s).
- Keep the browser at 1280 px wide; zoom 110% for legibility.
- Closing card: repo URL, "AI Agents track · Long Tail: a CoinGecko API hackathon on Solana", "Data by CoinGecko".
