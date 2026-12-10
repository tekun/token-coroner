"""Optional: anchor a dossier's sha256 on Solana DEVNET with an SPL Memo transaction, and verify it later.

Devnet only, by design: the code checks the cluster's genesis hash and refuses anything else.
A throwaway keypair is created in .coroner/devnet-keypair.json (git-ignored). Fund it once with free devnet
test SOL (no value) at https://faucet.solana.com; until then the command only simulates the transaction. Requires `pip install solders`.

What a receipt proves: that this exact dossier (facts, flags, verdict, time) existed at the block time of the
memo transaction. It does not prove the dossier is right.
"""
import base64
import json
import os
import time
import urllib.request

DEVNET = "https://api.devnet.solana.com"
DEVNET_GENESIS = "EtWTRABZaYq6iMfeYKouRu166VU2xqa1wcaWoxPkrZBG"
MEMO_PROGRAM = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEYFILE = os.path.join(ROOT, ".coroner", "devnet-keypair.json")


def rpc(method, params, url=None):
    url = url or os.environ.get("DEVNET_RPC_URL", "").strip() or DEVNET
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, data=body, headers={"Content-Type": "application/json",
                                                          "User-Agent": "token-coroner/0.1"})
    with urllib.request.urlopen(req, timeout=30) as r:
        out = json.load(r)
    if "error" in out:
        raise RuntimeError(f"{method}: {out['error']}")
    return out["result"]


def memo_text(d):
    return f"token-coroner:v1:{d['subject']['mint']}:{d['sha256']}"


def _keypair():
    from solders.keypair import Keypair
    if os.path.exists(KEYFILE):
        return Keypair.from_bytes(bytes(json.load(open(KEYFILE))))
    os.makedirs(os.path.dirname(KEYFILE), exist_ok=True)
    kp = Keypair()
    json.dump(list(bytes(kp)), open(KEYFILE, "w"))
    return kp


def anchor(d, dry_run=False):
    try:
        from solders.hash import Hash
        from solders.instruction import AccountMeta, Instruction
        from solders.message import Message
        from solders.pubkey import Pubkey
        from solders.transaction import Transaction
    except ImportError:
        raise SystemExit("receipt needs `pip install solders`")
    if rpc("getGenesisHash", []) != DEVNET_GENESIS:
        raise SystemExit("refusing: RPC is not Solana devnet")
    kp = _keypair()
    me = str(kp.pubkey())
    bal = rpc("getBalance", [me])["value"]
    memo = memo_text(d).encode()
    ix = Instruction(Pubkey.from_string(MEMO_PROGRAM), memo, [AccountMeta(kp.pubkey(), True, False)])
    bh = rpc("getLatestBlockhash", [{"commitment": "finalized"}])["value"]["blockhash"]
    tx = Transaction([kp], Message([ix], kp.pubkey()), Hash.from_string(bh))
    if dry_run or bal < 10_000:
        # simulate: proves the transaction is well-formed without spending anything
        sim = rpc("simulateTransaction", [base64.b64encode(bytes(tx)).decode(),
                                          {"encoding": "base64", "sigVerify": True}])["value"]
        out = {"cluster": "devnet", "dry_run": True, "memo": memo.decode(), "signer": me,
               "balance_lamports": bal, "simulation_err": sim.get("err"), "logs": sim.get("logs")}
        if not dry_run:
            try:  # the RPC faucet is closed on most public devnet endpoints; try once anyway
                rpc("requestAirdrop", [me, 100_000_000])
                out["note"] = "airdrop requested; run the command again in a minute"
            except Exception as e:  # noqa: BLE001
                out["note"] = (f"devnet signer {me} has no test SOL ({str(e)[:80]}). Get free devnet SOL at "
                               f"https://faucet.solana.com for this address, then run the command again.")
        return out
    sig = rpc("sendTransaction", [base64.b64encode(bytes(tx)).decode(), {"encoding": "base64"}])
    for _ in range(30):
        st = rpc("getSignatureStatuses", [[sig]])["value"][0]
        if st and st.get("confirmationStatus") in ("confirmed", "finalized"):
            break
        time.sleep(2)
    return {"cluster": "devnet", "signature": sig, "memo": memo.decode(), "signer": me,
            "explorer": f"https://explorer.solana.com/tx/{sig}?cluster=devnet"}


def verify(d):
    from .dossier import canonical_hash
    rec = d.get("receipt")
    h = canonical_hash(d)
    out = {"dossier_hash_matches_file": h == d.get("sha256"), "sha256": h}
    if not rec:
        out["receipt"] = "none"
        return out
    tx = rpc("getTransaction", [rec["signature"], {"encoding": "json", "commitment": "confirmed",
                                                    "maxSupportedTransactionVersion": 0}])
    logs = (tx or {}).get("meta", {}).get("logMessages", []) if tx else []
    want = memo_text({"subject": d["subject"], "sha256": h})
    out.update({"onchain_memo_found": any(want in l for l in logs), "block_time": (tx or {}).get("blockTime"),
                "explorer": rec.get("explorer")})
    return out
