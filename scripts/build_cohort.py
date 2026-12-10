"""One-off: build data/cohort.csv.gz (base-rate table) from our two earlier Long Tail entries.

Inputs (prior work, CC BY 4.0, not shipped in this repo):
  ../launchlens/data/memelaunch_v1.csv.gz      5,417 graduations, features at detection + first-hour path
  ../launchlens/data/cohort_snapshot.csv.gz    CoinGecko /tokens/multi re-price, 2 Dec 2026
  ../graveyard/data/today_snapshot.csv.gz      CoinGecko /tokens/multi re-price, 7 Dec 2026
  ../graveyard/data/after90.csv.gz             minute-90 -> day-7 prices (CoinGecko OHLCV), random sample

Output (shipped, ~250 KB): data/cohort.csv.gz + data/cohort_meta.json
Run: python scripts/build_cohort.py   (needs pandas; the app itself only needs the stdlib)
"""
import json
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
LT = os.path.dirname(ROOT)

m = pd.read_csv(f"{LT}/launchlens/data/memelaunch_v1.csv.gz")
c2 = pd.read_csv(f"{LT}/launchlens/data/cohort_snapshot.csv.gz")
c7 = pd.read_csv(f"{LT}/graveyard/data/today_snapshot.csv.gz")
a90 = pd.read_csv(f"{LT}/graveyard/data/after90.csv.gz")

snap2 = pd.Timestamp("2026-12-02T00:00:00Z").timestamp()
snap7 = pd.Timestamp("2026-12-07T14:00:00Z").timestamp()

d = m[["mint", "launchpad", "grad_ts", "holders", "liq", "top_holders", "dev_pct", "mint_off", "freeze_off",
       "time_to_grad_s", "has_twitter", "has_website", "usd_price_at_seen", "ret_1h", "survived_1h",
       "survived_24h", "buys5m", "sells5m"]].copy()
d = d.merge(c2[["mint", "price_usd", "vol24h_usd"]].rename(columns={"price_usd": "p_dec2", "vol24h_usd": "v_dec2"}),
            on="mint", how="left")
d = d.merge(c7[["mint", "vol24h_usd", "reserve_usd"]].rename(columns={"vol24h_usd": "v_dec7", "reserve_usd": "liq_dec7"}),
            on="mint", how="left")

out = pd.DataFrame({
    "mint": d.mint,
    "launchpad": d.launchpad.fillna("unknown"),
    "grad_day": pd.to_datetime(d.grad_ts, unit="s").dt.strftime("%Y-%m-%d"),
    "holders": d.holders,
    "liq": d.liq.round(0),
    "top10_pct": d.top_holders.round(2),
    "mint_off": d.mint_off,
    "freeze_off": d.freeze_off,
    "mins_to_grad": (d.time_to_grad_s / 60).round(1),
    "social": ((d.has_twitter.fillna(0) + d.has_website.fillna(0)) > 0).astype(int),
    "sell_share5m": (d.sells5m / (d.buys5m + d.sells5m)).round(3),
    "ret_1h": d.ret_1h.round(4),
    "survived_1h": d.survived_1h,
    "survived_24h": d.survived_24h,
    # price at the 2 Dec snapshot relative to the price at graduation (only if >=7 days old by then)
    "ratio_dec2": np.where((snap2 - d.grad_ts) >= 7 * 86400, d.p_dec2 / d.usd_price_at_seen, np.nan).round(5),
    "age_dec7_d": ((snap7 - d.grad_ts) / 86400).round(1),
    # "still trading": at least $100 of volume in the 24 h before the 7 Dec CoinGecko snapshot
    "alive_dec7": np.where(d.v_dec7.isna(), np.nan, (d.v_dec7.fillna(0) >= 100).astype(float)),
    "liq_dec7": d.liq_dec7.round(0),
})
# ratio_dec2 NaN for tokens without a CoinGecko price (no recent trades): treat as dead (< 0.5) only when
# the token was found but unpriced; we keep NaN and let the app count "no price" explicitly.
out["no_price_dec2"] = np.where((snap2 - d.grad_ts) >= 7 * 86400, d.p_dec2.isna().astype(float), np.nan)
out.to_csv(f"{ROOT}/data/cohort.csv.gz", index=False, compression="gzip")

# day-7 after minute 90, random (non-listed) sample only: the listed group is survivor-biased by construction
s = a90[a90.group == "sample"].dropna(subset=["px90", "px_d7"])
r7 = (s.px_d7 / s.px90 - 1)
meta = {
    "built_from": ["memelaunch_v1 (LaunchLens, CC BY 4.0)", "CoinGecko /tokens/multi snapshots 2 Dec and 7 Dec 2026",
                   "Graveyard after90 sample (CoinGecko OHLCV)"],
    "n": int(len(out)),
    "grad_range": [out.grad_day.min(), out.grad_day.max()],
    "snapshot_dec7_utc": "2026-12-07T14:00Z",
    "day7_from_min90_random_sample": {
        "n": int(len(r7)), "median_return": round(float(r7.median()), 4),
        "share_above_minus50": round(float((r7 > -0.5).mean()), 4),
        "share_below_minus90": round(float((r7 <= -0.9).mean()), 4),
    },
    "overall": {
        "alive_dec7": round(float(out.alive_dec7.mean()), 4),
        "survived_1h": round(float(out.survived_1h.mean()), 4),
        "survived_24h": round(float(out.survived_24h.mean()), 4),
        "survived_24h_n": int(out.survived_24h.notna().sum()),
        "above_half_dec2": round(float((out.ratio_dec2 > 0.5).sum() / out.ratio_dec2.notna().add(out.no_price_dec2.fillna(0) > 0).sum()), 4),
    },
}
json.dump(meta, open(f"{ROOT}/data/cohort_meta.json", "w"), indent=1)
print(json.dumps(meta, indent=1))
print(os.path.getsize(f"{ROOT}/data/cohort.csv.gz"), "bytes", file=sys.stderr)
