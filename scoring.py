"""Rule-based IPO scoring. The score is deterministic; the AI layer (ai.py) only explains it."""
import math
import pandas as pd
from config import WEIGHTS, APPLY_AT, AVOID_BELOW

INF = math.inf


def _ok(x):
    return x is not None and not (isinstance(x, float) and math.isnan(x)) and not pd.isna(x)


def _band(x, bands):
    for ub, sc in bands:
        if x < ub:
            return sc
    return bands[-1][1]


def _clamp(x):
    return max(0, min(100, x))


def score_gmp(row, trend):
    pct = row.get("gmp_pct")
    if not _ok(pct):
        return None, "GMP not available yet."
    s = _band(pct, [(0, 5), (5, 30), (10, 50), (20, 68), (35, 85), (INF, 95)])
    note = f"GMP ₹{row.get('gmp'):.0f} ({pct:+.1f}%)."
    if _ok(row.get("gmp_ig_pct")) and _ok(row.get("gmp_im_pct")):
        note += f" Average of 2 sources (InvestorGain {row['gmp_ig_pct']:+.1f}%, IPO Market {row['gmp_im_pct']:+.1f}%)."
    if trend is not None:
        if trend > 2:
            s += 8; note += f" Rising ({trend:+.1f} pts in 48h)."
        elif trend < -2:
            s -= 10; note += f" Falling ({trend:+.1f} pts in 48h), a caution sign."
    return _clamp(s), note


def score_subscription(row):
    tot, qib = row.get("total_sub"), row.get("qib")
    if row.get("status") == "Upcoming" or not _ok(tot):
        return None, "Subscription not started."
    s = _band(tot, [(1, 10), (3, 30), (10, 50), (30, 70), (100, 85), (INF, 95)])
    note = f"Total {tot:.1f}x"
    if _ok(qib):
        note += f", QIB {qib:.1f}x"
        if qib >= 20:
            s += 5
        elif qib < 1 and row.get("status") != "Open":
            s -= 10; note += " (weak institutional demand)"
    if row.get("status") == "Open":
        note += ". Issue still open: final-day numbers matter most."
    return _clamp(s), note + ("" if note.endswith(".") else ".")


def score_fundamentals(row):
    parts, notes = [], []

    def add(key, bands, label, fmt="{:.1f}%"):
        v = row.get(key)
        if _ok(v):
            parts.append(_band(v, bands)); notes.append(f"{label} " + fmt.format(v))

    add("rev_growth_pct", [(0, 10), (10, 35), (20, 55), (35, 75), (INF, 90)], "Revenue growth")
    add("pat_growth_pct", [(0, 10), (10, 35), (25, 55), (50, 75), (INF, 90)], "PAT growth")
    add("roe_pct", [(8, 20), (15, 45), (25, 70), (INF, 90)], "ROE")
    add("debt_equity", [(0.5, 85), (1, 60), (2, 40), (INF, 20)], "D/E", "{:.2f}")
    add("ofs_pct", [(20, 85), (50, 65), (80, 45), (INF, 25)], "Offer-for-sale share")
    if not parts:
        return None, "No fundamentals entered (add them in overrides)."
    return sum(parts) / len(parts), "; ".join(notes) + "."


def score_valuation(row):
    pe, peer = row.get("pe"), row.get("peer_pe")
    if not (_ok(pe) and _ok(peer) and peer > 0):
        return None, "P/E vs peers not entered."
    r = pe / peer
    s = _band(r, [(0.8, 90), (1.0, 75), (1.2, 55), (1.5, 35), (INF, 15)])
    return s, f"P/E {pe:.1f} vs peer {peer:.1f} ({r:.2f}x)."


def score_market(market, sector_sc, sector_ret):
    m = market.get("score", 50)
    note = f"Market {market.get('label', 'n/a')}"
    if market.get("ret_1m") is not None:
        note += f" (Nifty 1M {market['ret_1m']:+.1f}%"
        note += f", VIX {market['vix']:.1f})" if market.get("vix") else ")"
    if sector_sc is None:
        return (m if market.get("ok") else None), note + "."
    return 0.6 * m + 0.4 * sector_sc, note + f"; sector 1M {sector_ret:+.1f}%."


def evaluate(row, market, sector_sc, sector_ret, trend):
    factors = {
        "gmp": score_gmp(row, trend),
        "subscription": score_subscription(row),
        "fundamentals": score_fundamentals(row),
        "market": score_market(market, sector_sc, sector_ret),
        "valuation": score_valuation(row),
    }
    total, conf, details = 0.0, 0.0, {}
    for k, (sc, note) in factors.items():
        w = WEIGHTS[k]
        total += w * (sc if sc is not None else 50)
        conf += w if sc is not None else 0
        details[k] = {"score": None if sc is None else round(sc), "note": note}
    total = round(total)

    verdict = "Apply" if total >= APPLY_AT else "Avoid" if total < AVOID_BELOW else "Neutral"
    flags = []
    gp, ts = row.get("gmp_pct"), row.get("total_sub")
    if _ok(gp) and gp < 0:
        flags.append("Negative GMP: market expects a listing below issue price.")
        if verdict == "Apply":
            verdict = "Neutral"
    if _ok(ts) and ts < 1 and row.get("status") in ("Closed – awaiting listing", "Listing today"):
        flags.append("Issue closed undersubscribed.")
        verdict = "Avoid"
    if _ok(row.get("gmp_gap")) and row["gmp_gap"] >= 10:
        flags.append(f"GMP sources disagree by {row['gmp_gap']:.0f} points; treat the GMP-based numbers with extra caution.")
    if _ok(row.get("ofs_pct")) and row["ofs_pct"] > 90:
        flags.append("Almost entirely offer-for-sale: promoters/investors are exiting, no growth capital.")
    if conf < 0.5:
        flags.append("Low data coverage: verdict is tentative. Fill in fundamentals or wait for GMP/subscription.")
    if verdict == "Apply" and row.get("status") == "Open" and not _ok(ts):
        flags.append("Re-check after final-day subscription data.")
    return {"total": total, "verdict": verdict, "confidence": round(conf * 100),
            "factors": details, "flags": flags}
