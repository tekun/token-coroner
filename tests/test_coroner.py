"""Offline tests: no network, no API keys. Run: python -m unittest -v"""
import glob
import io
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from coroner import dossier as D  # noqa: E402
from coroner.baserates import Cohort, wilson  # noqa: E402


def fact(fid, key, value, text="x"):
    return {"id": fid, "key": key, "text": text, "value": value,
            "source": {"provider": "test", "endpoint": "test", "url": None, "fetched_at": "now"}}


class BaseRates(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = Cohort()

    def test_cohort_size(self):
        self.assertEqual(len(self.c.rows), 5417)

    def test_wilson(self):
        lo, hi = wilson(8, 100)
        self.assertLess(lo, 0.08)
        self.assertGreater(hi, 0.08)
        self.assertEqual(wilson(0, 0), (None, None))

    def test_match_and_outcomes(self):
        br = self.c.base_rates(holders=300, liquidity_usd=8000, top10_pct=24, launchpad="pump.fun")
        self.assertEqual(br["n_matched"], 400)
        st = br["matched"]["still_trading_7d_plus"]
        self.assertTrue(0 <= st["rate"] <= 1)
        self.assertLessEqual(st["ci95"][0], st["rate"])
        self.assertGreaterEqual(st["ci95"][1], st["rate"])
        # survivors are rare overall: guard against a broken join silently inflating the base rate
        self.assertLess(br["all_graduates"]["still_trading_7d_plus"]["rate"], 0.2)

    def test_conditioning_on_first_hour(self):
        up = self.c.base_rates(above_half_at_1h=True)["matched"]["still_trading_7d_plus"]["rate"]
        down = self.c.base_rates(above_half_at_1h=False)["matched"]["still_trading_7d_plus"]["rate"]
        self.assertGreater(up, down)


class Flags(unittest.TestCase):
    def test_active_authority_is_severe(self):
        facts = [fact("F1", "mint_authority", "SomeAuthority111"), fact("F2", "freeze_authority", None),
                 fact("F3", "base_still_trading", {"rate": 0.2, "ci95": [0.15, 0.25], "n": 400, "all_rate": 0.08})]
        flags = D.red_flags(facts)
        self.assertEqual(flags[0]["severity"], "severe")
        self.assertEqual(flags[0]["facts"], ["F1"])
        self.assertEqual(D.verdict(facts, flags)["label"], "High risk")

    def test_revoked_is_good_and_low_base_rate_fades(self):
        facts = [fact("F1", "mint_authority", None), fact("F2", "freeze_authority", None),
                 fact("F3", "pool_liquidity_usd", 20000.0),
                 fact("F4", "base_still_trading", {"rate": 0.03, "ci95": [0.02, 0.05], "n": 400, "all_rate": 0.08})]
        flags = D.red_flags(facts)
        self.assertTrue(any(f["severity"] == "good" for f in flags))
        self.assertFalse(any(f["severity"] == "severe" for f in flags))
        self.assertEqual(D.verdict(facts, flags)["label"], "Most likely fades")

    def test_token2022_extension(self):
        flags = D.red_flags([fact("F1", "ext_permanentDelegate", "permanentDelegate")])
        self.assertEqual(flags[0]["severity"], "severe")

    def test_copycat(self):
        flags = D.red_flags([fact("F1", "ticker_clones", {"others": 3, "is_most_liquid": False, "top_other": "abc"})])
        self.assertIn("Copycat", flags[0]["text"])


class Citations(unittest.TestCase):
    def test_check(self):
        facts = [fact("F1", "a", 1), fact("F2", "b", 2)]
        self.assertEqual(D.check_citations("Liquidity is thin [F1]. Holders few [F2].", facts), (True, []))
        self.assertEqual(D.check_citations("Made up [F9].", facts), (False, ["F9"]))
        self.assertFalse(D.check_citations("No citations at all.", facts)[0])


class Replay(unittest.TestCase):
    """Every recorded demo dossier must be reproduced exactly from its cassette with no network."""

    def test_demo_dossiers_replay(self):
        from coroner.__main__ import run_question
        from coroner.net import Fetcher
        cassettes = sorted(glob.glob(os.path.join(ROOT, "cassettes", "*.json.gz")))
        cassettes = [c for c in cassettes if not os.path.basename(c).startswith("_")]
        if not cassettes:
            self.skipTest("no cassettes recorded")
        for c in cassettes:
            mint = os.path.basename(c)[:-len(".json.gz")]
            with self.subTest(mint=mint):
                with open(os.path.join(ROOT, "docs", "data", "dossiers", mint + ".json"), encoding="utf-8") as fh:
                    want = json.load(fh)
                q = Fetcher.load_cassette(c)["_meta"]["question"]
                got = run_question(q, replay=c, log=lambda *_: None)
                self.assertEqual(got["verdict"], want["verdict"])
                self.assertEqual([f["text"] for f in got["facts"]], [f["text"] for f in want["facts"]])
                self.assertEqual(got["sha256"], want["sha256"])
                self.assertEqual(D.canonical_hash(want), want["sha256"])


class MCP(unittest.TestCase):
    def test_initialize_and_list(self):
        from coroner import mcp_server
        reqs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2025-06-18"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call",
                 "params": {"name": "survival_base_rates", "arguments": {"holders": 400, "launchpad": "pump.fun"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "nope"}]
        out = io.StringIO()
        mcp_server.main(io.StringIO("\n".join(json.dumps(r) for r in reqs) + "\n"), out)
        res = [json.loads(l) for l in out.getvalue().splitlines()]
        self.assertEqual(len(res), 4)  # the notification gets no reply
        self.assertEqual(res[0]["result"]["serverInfo"]["name"], "token-coroner")
        names = {t["name"] for t in res[1]["result"]["tools"]}
        self.assertTrue({"token_info", "solana_mint_account", "survival_base_rates", "autopsy"} <= names)
        body = json.loads(res[2]["result"]["content"][0]["text"])
        self.assertIn("matched", body)
        self.assertTrue(body["facts"])
        self.assertEqual(res[3]["error"]["code"], -32601)


class ClaudePlanner(unittest.TestCase):
    """The Claude planner loop against a fake client: tool calls are executed, and a narrative citing an
    unknown fact id is rejected until it cites real ones."""

    def test_loop_with_fake_client(self):
        import types
        from coroner.agent import Agent

        class Block(types.SimpleNamespace):
            pass

        class TB:
            def __init__(self):
                self.facts, self.trace, self.state = [], [], {}

            def schemas(self):
                return []

            def call(self, name, args):
                fid = f"F{len(self.facts) + 1}"
                self.facts.append(fact(fid, name, 1, f"{name} ok"))
                self.trace.append({"tool": name, "args": args})
                return {"summary": "ok", "fact_ids": [fid]}

        script = [
            [Block(type="tool_use", id="t1", name="token_info", input={"mint": "M"})],
            [Block(type="tool_use", id="t2", name="write_dossier", input={"narrative": "Invented [F7]."})],
            [Block(type="tool_use", id="t3", name="write_dossier", input={"narrative": "Checked [F1]."})],
        ]
        sent = []

        class Msgs:
            def create(self, **kw):
                sent.append(kw)
                return types.SimpleNamespace(stop_reason="tool_use", content=script[len(sent) - 1])

        fake = types.SimpleNamespace(beta=types.SimpleNamespace(messages=Msgs()))
        try:
            import anthropic
        except ImportError:
            self.skipTest("anthropic SDK not installed")
        orig = anthropic.Anthropic
        anthropic.Anthropic = lambda: fake
        try:
            ag = Agent(TB(), planner="claude", log=lambda *_: None)
            ag.run_claude("check M")
        finally:
            anthropic.Anthropic = orig
        self.assertEqual(len(sent), 3)
        self.assertEqual(ag.narrative, "Checked [F1].")
        self.assertEqual(sent[0]["model"], "claude-sonnet-5-5")
        results = [b for m in sent[-1]["messages"] if m["role"] == "user" and isinstance(m["content"], list)
                   for b in m["content"]]
        rejected = next(b for b in results if b["tool_use_id"] == "t2")
        self.assertTrue(rejected["is_error"])
        self.assertIn("F7", rejected["content"])


if __name__ == "__main__":
    unittest.main()
