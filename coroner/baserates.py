"""Survival base rates from 5,417 Solana launchpad graduations (16 Oct - 30 Nov 2026).

The table (data/cohort.csv.gz) was built by scripts/build_cohort.py from our earlier datasets plus two
CoinGecko re-price snapshots. The agent asks: "of the graduated tokens that looked like this one at
graduation, how many were still trading a week or more later?" and gets an answer with n and a 95% interval.
"""
import bisect
import csv
import gzip
import json
import math
import os

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _f(x):
    try:
        return float(x) if x not in ("", None) else None
    except ValueError:
        return None


def wilson(k, n, z=1.96):
    if n == 0:
        return (None, None)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


class Cohort:
    FEATURES = ("holders", "liq", "top10_pct")

    def __init__(self, path=None):
        path = path or os.path.join(DATA, "cohort.csv.gz")
        with gzip.open(path, "rt", encoding="utf-8") as f:
            self.rows = [{k: (v if k in ("mint", "launchpad", "grad_day") else _f(v)) for k, v in r.items()}
                         for r in csv.DictReader(f)]
        with open(os.path.join(DATA, "cohort_meta.json"), encoding="utf-8") as fh:
            self.meta = json.load(fh)
        self.sorted = {k: sorted(r[k] for r in self.rows if r[k] is not None) for k in self.FEATURES}
        self.by_mint = {r["mint"]: r for r in self.rows}

    def pct_rank(self, feat, v):
        s = self.sorted[feat]
        return bisect.bisect_left(s, v) / max(1, len(s) - 1)

    def match(self, holders=None, liquidity_usd=None, top10_pct=None, launchpad=None,
              above_half_at_1h=None, k=400):
        """Nearest neighbours on percentile ranks of the features that are known."""
        want = {"holders": holders, "liq": liquidity_usd, "top10_pct": top10_pct}
        want = {f: self.pct_rank(f, v) for f, v in want.items() if v is not None}
        pool = self.rows
        notes = []
        if launchpad:
            lp = [r for r in pool if r["launchpad"] == launchpad]
            if len(lp) >= 100:
                pool = lp
            else:
                notes.append(f"launchpad '{launchpad}' has only {len(lp)} cohort tokens; matched across all launchpads")
        if above_half_at_1h is not None:
            pool = [r for r in pool if r["survived_1h"] == (1.0 if above_half_at_1h else 0.0)]
            notes.append("conditioned on the first-hour outcome (above/below -50% one hour after graduation)")
        if want:
            def dist(r):
                d = 0.0
                for f, t in want.items():
                    v = r[f]
                    d += 1.0 if v is None else (self.pct_rank(f, v) - t) ** 2
                return d
            pool = sorted(pool, key=dist)[:k]
        return pool, notes

    def outcomes(self, rows):
        def rate(key, ok=lambda v: v == 1.0):
            vals = [r[key] for r in rows if r[key] is not None]
            k = sum(1 for v in vals if ok(v))
            lo, hi = wilson(k, len(vals))
            return {"rate": (k / len(vals)) if vals else None, "k": k, "n": len(vals), "ci95": [lo, hi]}
        # above half of graduation price at the 2 Dec snapshot; unpriced tokens count as not above
        priced = [r for r in rows if r["ratio_dec2"] is not None or r["no_price_dec2"] == 1.0]
        k = sum(1 for r in priced if (r["ratio_dec2"] or 0) > 0.5)
        lo, hi = wilson(k, len(priced))
        ages = sorted(r["age_dec7_d"] for r in rows if r["age_dec7_d"] is not None)
        return {
            "still_trading_7d_plus": rate("alive_dec7"),
            "above_half_7d_plus": {"rate": k / len(priced) if priced else None, "k": k, "n": len(priced), "ci95": [lo, hi]},
            "above_half_1h": rate("survived_1h"),
            "above_half_24h": rate("survived_24h"),
            "median_age_days": ages[len(ages) // 2] if ages else None,
        }

    def base_rates(self, **feat):
        rows, notes = self.match(**feat)
        return {
            "matched_on": {k: v for k, v in feat.items() if v is not None and k != "k"},
            "n_matched": len(rows),
            "matched": self.outcomes(rows),
            "all_graduates": self.outcomes(self.rows),
            "day7_after_min90_random_sample": self.meta["day7_from_min90_random_sample"],
            "notes": notes + [
                "cohort: %d Solana launchpad graduations %s..%s" % (self.meta["n"], *self.meta["grad_range"]),
                "'still trading' = at least $100 of 24h volume in the CoinGecko snapshot of 7 Dec 2026 "
                "(token ages 7-52 days)",
                "'above half' = price at the 2 Dec 2026 CoinGecko snapshot above 50% of the graduation price "
                "(tokens at least 7 days old; tokens with no price count as not above)",
            ],
        }
