"""MCP server (stdio, JSON-RPC 2.0, no SDK dependency) exposing the Coroner's tools to other agents.

  claude mcp add token-coroner -- python -m coroner mcp

Tools: every evidence tool the Coroner agent uses (CoinGecko on-chain, Solana RPC, survival base rates) plus
`autopsy`, which runs the whole agent and returns the cited dossier.
"""
import json
import sys

from . import __version__

PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")

AUTOPSY = {
    "name": "autopsy",
    "description": "Run the full Token Coroner agent on a question or Solana mint and return a dossier: facts with "
                   "one source per line, red flags, survival base rates from 5,417 past graduations, verdict with "
                   "uncertainty, tool-call trace and sha256. Not financial advice.",
    "inputSchema": {"type": "object", "properties": {"question": {"type": "string"}}, "required": ["question"]},
}


def _err(log):
    return lambda line: print(line, file=sys.stderr, flush=True)


class Server:
    def __init__(self):
        from .__main__ import make_agent
        self.make_agent = make_agent
        self.agent, _ = make_agent(log=_err(None))

    def tools(self):
        out = [{"name": t["name"], "description": t["description"], "inputSchema": t["input_schema"]}
               for t in self.agent.tb.schemas()]
        return out + [AUTOPSY]

    def call(self, name, args):
        if name == "autopsy":
            from .__main__ import run_question
            from .dossier import to_markdown
            d = run_question(args.get("question", ""), planner="offline", log=_err(None))
            if "error" in d:
                return [{"type": "text", "text": d["error"]}], True
            slim = {k: d[k] for k in ("subject", "verdict", "flags", "facts", "trace", "sha256", "attribution",
                                      "disclaimer")}
            return [{"type": "text", "text": to_markdown(d)},
                    {"type": "text", "text": json.dumps(slim, default=str)}], False
        r = self.agent.tb.call(name, args or {})
        r = dict(r)
        r["facts"] = [f for f in self.agent.tb.facts if f["id"] in r.get("fact_ids", [])]
        r["attribution"] = "Data by CoinGecko (https://www.coingecko.com)"
        return [{"type": "text", "text": json.dumps(r, default=str)}], bool(r.get("error"))

    def handle(self, msg):
        mid, method, params = msg.get("id"), msg.get("method"), msg.get("params") or {}
        if mid is None:  # notification
            return None
        if method == "initialize":
            want = params.get("protocolVersion")
            res = {"protocolVersion": want if want in PROTOCOLS else PROTOCOLS[0],
                   "capabilities": {"tools": {"listChanged": False}},
                   "serverInfo": {"name": "token-coroner", "version": __version__},
                   "instructions": "Evidence tools for Solana tokens (CoinGecko on-chain API + Solana RPC + survival "
                                   "base rates). Cite the returned fact ids. Not financial advice."}
        elif method == "ping":
            res = {}
        elif method == "tools/list":
            res = {"tools": self.tools()}
        elif method == "tools/call":
            try:
                content, is_err = self.call(params.get("name"), params.get("arguments") or {})
                res = {"content": content, "isError": is_err}
            except Exception as e:
                res = {"content": [{"type": "text", "text": f"{type(e).__name__}: {e}"}], "isError": True}
        else:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": f"method not found: {method}"}}
        return {"jsonrpc": "2.0", "id": mid, "result": res}


def main(stdin=sys.stdin, stdout=sys.stdout):
    srv = Server()
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            out = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}
        else:
            out = srv.handle(msg)
        if out is not None:
            stdout.write(json.dumps(out, default=str) + "\n")
            stdout.flush()
    return 0
