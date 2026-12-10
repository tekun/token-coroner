"""Minimal Solana JSON-RPC reads (mainnet by default; override with SOLANA_RPC_URL).

Reads used by the agent:
  getAccountInfo (jsonParsed)  mint & freeze authority, supply, decimals, token program, Token-2022 extensions
  getTokenLargestAccounts      the 20 largest token accounts
  getMultipleAccounts          owners of those accounts (to tell AMM pool vaults from wallets)
  getTokenAccountBalance       pool vault / developer balances via their associated token accounts
"""
import os
import urllib.parse

MAINNET = "https://api.mainnet-beta.solana.com"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"

# Token-2022 extensions that let someone other than the holder move, freeze, tax or block transfers.
RISKY_EXTENSIONS = {
    "permanentDelegate": "a permanent delegate can move or burn tokens from any holder",
    "transferHook": "every transfer runs an external program that can block or alter it",
    "transferFeeConfig": "a fee is taken on every transfer",
    "defaultAccountState": "new token accounts may start frozen",
    "pausableConfig": "transfers can be paused",
    "nonTransferable": "the token cannot be transferred",
}


class SolanaRPC:
    def __init__(self, fetcher, url=None):
        self.f = fetcher
        self.url = url or os.environ.get("SOLANA_RPC_URL", "").strip() or MAINNET
        # cite/cache under a neutral label so private RPC URLs (which may embed keys) never leak
        self.label = "solana-mainnet" if self.url == MAINNET or "mainnet" in self.url else "solana-rpc"
        fetcher.gaps.setdefault(urllib.parse.urlparse(self.url).netloc, 1.2)

    def call(self, method, params, ttl=120, tries=5):
        body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        status, val, _ = self.f.fetch(self.url, body=body, ttl=ttl, cache_url="rpc:" + self.label, tries=tries)
        if status != 200 or not isinstance(val, dict) or "result" not in val:
            return None
        return val["result"]

    def mint_account(self, mint):
        r = self.call("getAccountInfo", [mint, {"encoding": "jsonParsed", "commitment": "confirmed"}])
        if not r or not r.get("value"):
            return None
        v = r["value"]
        data = v.get("data") or {}
        parsed = data.get("parsed") if isinstance(data, dict) else None
        if not parsed or parsed.get("type") != "mint":
            return {"slot": r["context"]["slot"], "owner": v.get("owner"), "is_mint": False}
        info = parsed["info"]
        exts = [e.get("extension") for e in info.get("extensions", []) if isinstance(e, dict)]
        return {
            "slot": r["context"]["slot"],
            "owner": v.get("owner"),
            "program": "token-2022" if v.get("owner") == TOKEN_2022 else "spl-token",
            "is_mint": True,
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "supply_raw": int(info.get("supply", "0")),
            "decimals": info.get("decimals"),
            "extensions": exts,
            "risky_extensions": {e: RISKY_EXTENSIONS[e] for e in exts if e in RISKY_EXTENSIONS},
        }

    def largest_accounts(self, mint, pool_addresses=()):
        # the public mainnet endpoint throttles this indexed call hard: one try, then the caller falls back
        r = self.call("getTokenLargestAccounts", [mint, {"commitment": "confirmed"}],
                      tries=5 if self.url != MAINNET else 1)
        if not r or r.get("value") is None:
            return None
        accts = r["value"]
        owners = {}
        if accts:
            m = self.call("getMultipleAccounts", [[a["address"] for a in accts],
                                                  {"encoding": "jsonParsed", "commitment": "confirmed"}])
            for a, acc in zip(accts, (m or {}).get("value") or [None] * len(accts)):
                try:
                    owners[a["address"]] = acc["data"]["parsed"]["info"]["owner"]
                except (TypeError, KeyError):
                    owners[a["address"]] = None
        pools = set(pool_addresses)
        out = []
        for a in accts:
            owner = owners.get(a["address"])
            out.append({"token_account": a["address"], "owner": owner,
                        "ui_amount": float(a.get("uiAmountString") or a.get("uiAmount") or 0),
                        "is_pool": owner in pools if owner else False})
        return {"slot": r["context"]["slot"], "accounts": out}

    def ata_balance(self, owner, mint, program):
        """Token balance of `owner`'s associated token account for `mint` (needs `solders` for the PDA)."""
        try:
            from solders.pubkey import Pubkey
        except ImportError:
            return None
        prog = TOKEN_2022 if program == "token-2022" else TOKEN_PROGRAM
        ata, _ = Pubkey.find_program_address(
            [bytes(Pubkey.from_string(owner)), bytes(Pubkey.from_string(prog)), bytes(Pubkey.from_string(mint))],
            Pubkey.from_string(ATA_PROGRAM))
        r = self.call("getTokenAccountBalance", [str(ata), {"commitment": "confirmed"}])
        if not r or not r.get("value"):
            return {"ata": str(ata), "ui_amount": 0.0, "slot": (r or {}).get("context", {}).get("slot")}
        return {"ata": str(ata), "ui_amount": float(r["value"].get("uiAmountString") or 0), "slot": r["context"]["slot"]}
