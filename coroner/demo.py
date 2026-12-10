"""Build the static demo: run the agent live, save each dossier to docs/data/dossiers/ and every API response
it used to cassettes/ (so `python -m coroner ask --replay ...` and the tests reproduce it with no network)."""
import json
import os

from .__main__ import ROOT, run_question

OUT = os.path.join(ROOT, "docs", "data")


def rebuild_from_cassettes():
    """Re-derive every demo dossier from its recorded API responses (no network). Use after changing rules."""
    import glob
    items = sorted(glob.glob(os.path.join(ROOT, "cassettes", "*.json.gz")))
    return build([c for c in items if not os.path.basename(c).startswith("_")], replay=True)


def build(items, question_tpl="Is {mint} likely to survive the week?", replay=False):
    os.makedirs(os.path.join(OUT, "dossiers"), exist_ok=True)
    os.makedirs(os.path.join(ROOT, "cassettes"), exist_ok=True)
    idx_path = os.path.join(OUT, "index.json")
    index = json.load(open(idx_path)) if os.path.exists(idx_path) else []
    for item in items:
        if replay:
            from .net import Fetcher
            q = Fetcher.load_cassette(item)["_meta"]["question"]
            print(f"\n=== (replay) {q}")
            d = run_question(q, replay=item, log=lambda *_: None)
            mint = d["subject"]["mint"]
        else:
            q = item if " " in item else question_tpl.format(mint=item)
            print(f"\n=== {q}")
            tmp = os.path.join(ROOT, "cassettes", "_pending.json.gz")
            d = run_question(q, record=tmp)
            if "error" in d:
                print("  skipped:", d["error"])
                continue
            mint = d["subject"]["mint"]
            os.replace(tmp, os.path.join(ROOT, "cassettes", f"{mint}.json.gz"))
        d["cassette"] = f"cassettes/{mint}.json.gz"
        json.dump(d, open(os.path.join(OUT, "dossiers", f"{mint}.json"), "w", encoding="utf-8"), indent=1, default=str)
        pos = next((i for i, e in enumerate(index) if e["mint"] == mint), len(index))
        index = [e for e in index if e["mint"] != mint]
        index.insert(pos, {"mint": mint, "symbol": d["subject"]["symbol"], "question": q, "verdict": d["verdict"]["label"],
                      "tone": d["verdict"]["tone"], "generated_at": d["generated_at"], "sha256": d["sha256"]})
        json.dump(index, open(idx_path, "w", encoding="utf-8"), indent=1)
        print(f"  -> {d['verdict']['label']} ({len(d['facts'])} facts, {len(d['trace'])} tool calls)")
    return 0
