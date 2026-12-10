"""Token Coroner CLI.

  python -m coroner ask "is <MINT> likely to survive the week?"   live dossier (offline planner without a key)
  python -m coroner ask --replay cassettes/<MINT>.json.gz          re-run a recorded dossier with no network
  python -m coroner serve                                          web UI at http://127.0.0.1:8787
  python -m coroner mcp                                            MCP server on stdio (tools for other agents)
  python -m coroner demo <MINT> [<MINT> ...]                       build docs/data dossiers + cassettes
  python -m coroner receipt docs/data/dossiers/<MINT>.json         anchor the dossier hash on Solana devnet
  python -m coroner verify docs/data/dossiers/<MINT>.json          check a devnet receipt
"""
import argparse
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def load_dotenv(path=os.path.join(ROOT, ".env")):
    if not os.path.exists(path):
        return
    for line in open(path, encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if v and not os.environ.get(k):
            os.environ[k] = v


def make_agent(replay=None, planner="auto", log=print, verbose=False):
    from .agent import Agent
    from .baserates import Cohort
    from .coingecko import CoinGecko
    from .net import Fetcher
    from .solana import SolanaRPC
    from .tools import Toolbox

    # One "as of" time per dossier: ages are computed against the moment the question was asked,
    # so a replay from the cassette reproduces the dossier (and its sha256) exactly.
    start = time.time()
    clock = lambda: start  # noqa: E731
    rep = None
    if replay:
        rep = Fetcher.load_cassette(replay)
        frozen = rep.get("_meta", {}).get("clock")
        if frozen:
            clock = lambda: frozen  # noqa: E731
        planner = "offline"
    fetcher = Fetcher(cache_path=os.path.join(ROOT, ".cache", "http.db"), replay=rep, verbose=verbose)
    tb = Toolbox(CoinGecko(fetcher), SolanaRPC(fetcher), Cohort(), clock=clock)
    return Agent(tb, planner=planner, log=log), fetcher


def run_question(question, replay=None, planner="auto", log=print, record=None):
    agent, fetcher = make_agent(replay, planner, log)
    t = agent.tb.clock()
    d = agent.run(question)
    if record and "error" not in d:
        fetcher.recorded["_meta"] = {"clock": t, "question": question}
        fetcher.save_cassette(record)
    d.setdefault("api_mode", agent.tb.cg.mode)
    if replay and "error" not in d:
        d["replayed"] = True  # rebuilt offline from recorded API responses; tool timings are replay timings
    return d


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    load_dotenv()
    ap = argparse.ArgumentParser(prog="coroner", description="Token Coroner: an AI agent that autopsies Solana tokens")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("ask")
    a.add_argument("question", nargs="?")
    a.add_argument("--replay", help="cassette (.json.gz) to replay with no network")
    a.add_argument("--planner", choices=["auto", "claude", "offline"], default="auto")
    a.add_argument("--json", help="write dossier JSON here")
    a.add_argument("--md", help="write dossier Markdown here")
    a.add_argument("--record", help="save every API response used to this cassette")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=8787)
    sub.add_parser("mcp")
    dm = sub.add_parser("demo")
    dm.add_argument("mints", nargs="*")
    dm.add_argument("--from-cassettes", action="store_true", help="rebuild all demo dossiers offline")
    dm.add_argument("--question", default="Is {mint} likely to survive the week?")
    r = sub.add_parser("receipt")
    r.add_argument("dossier")
    r.add_argument("--dry-run", action="store_true", help="simulate only, never send")
    v = sub.add_parser("verify")
    v.add_argument("dossier")
    args = ap.parse_args(argv)

    if args.cmd == "ask":
        from .dossier import to_markdown
        q = args.question
        if args.replay and not q:
            from .net import Fetcher
            q = Fetcher.load_cassette(args.replay).get("_meta", {}).get("question")
        if not q:
            ap.error("give a question or --replay")
        print(f"Question: {q}")
        d = run_question(q, args.replay, args.planner, record=args.record)
        if "error" in d:
            print(d["error"])
            return 2
        print()
        print(to_markdown(d))
        if args.json:
            json.dump(d, open(args.json, "w", encoding="utf-8"), indent=1, default=str)
        if args.md:
            open(args.md, "w", encoding="utf-8").write(to_markdown(d))
        return 0
    if args.cmd == "serve":
        from .server import serve
        return serve(args.port)
    if args.cmd == "mcp":
        from .mcp_server import main as mcp_main
        return mcp_main()
    if args.cmd == "demo":
        from .demo import build, rebuild_from_cassettes
        if args.from_cassettes:
            return rebuild_from_cassettes()
        return build(args.mints, args.question)
    if args.cmd in ("receipt", "verify"):
        from . import receipt
        d = json.load(open(args.dossier, encoding="utf-8"))
        if args.cmd == "receipt":
            out = receipt.anchor(d, dry_run=args.dry_run)
            if not out.get("dry_run"):
                d["receipt"] = out
                json.dump(d, open(args.dossier, "w", encoding="utf-8"), indent=1, default=str)
            print(json.dumps(out, indent=1))
        else:
            print(json.dumps(receipt.verify(d), indent=1))
        return 0


if __name__ == "__main__":
    sys.exit(main())
