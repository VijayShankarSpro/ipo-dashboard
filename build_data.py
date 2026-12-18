"""Scrape, score and write docs/data.json for the static page.  Usage: python build_data.py [--demo]"""
import json, sys, datetime as dt
from pathlib import Path
import pandas as pd
import scoring, market as mk
from scraper import scrape, norm, status_of, LAST_STATUS
from demo import demo_data
from config import OVERRIDES

DOCS = Path(__file__).parent / "docs"
HIST = DOCS / "history.json"
OVR = ["sector", "rev_growth_pct", "pat_growth_pct", "roe_pct", "debt_equity", "pe", "peer_pe", "ofs_pct"]


def clean(v):
    if v is None or (isinstance(v, float) and v != v) or v is pd.NaT:
        return None
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v.item() if hasattr(v, "item") else v


def main(demo):
    warnings = []
    if demo:
        df = demo_data(); df["status"] = df.apply(lambda r: status_of(r.to_dict()), axis=1)
    else:
        df, warnings = scrape(include_listed_days=0)
    hist = json.loads(HIST.read_text()) if HIST.exists() and not demo else {}
    now = dt.datetime.utcnow()
    ovr = pd.read_csv(OVERRIDES) if OVERRIDES.exists() else pd.DataFrame()
    if not ovr.empty:
        ovr["key"] = ovr["name"].map(norm)
        df = df.merge(ovr[["key"] + OVR].drop_duplicates("key"), on="key", how="left", suffixes=("", "_o"))
        for c in OVR:
            if c + "_o" in df:
                df[c] = df[c + "_o"].combine_first(df[c]) if c in df else df[c + "_o"]
                df = df.drop(columns=c + "_o")
    for c in OVR:
        if c not in df.columns:
            df[c] = None
    mkt = mk.market_snapshot()
    rows = []
    for _, r in df.iterrows():
        row = {k: clean(v) for k, v in r.to_dict().items()}
        h = hist.setdefault(row["key"], [])
        if row.get("gmp_pct") is not None or row.get("total_sub") is not None:
            h.append([now.isoformat(timespec="minutes"), row.get("gmp_pct"), row.get("total_sub")])
        del h[:-80]
        pts = [p for p in h if p[1] is not None and p[0] >= (now - dt.timedelta(hours=48)).isoformat()]
        trend = pts[-1][1] - pts[0][1] if len(pts) > 1 else None
        ssc, sret = mk.sector_score(row.get("sector")) if row.get("sector") else (None, None)
        row["result"] = scoring.evaluate(row, mkt, ssc, sret, trend)
        row["history"] = h
        rows.append(row)
    if not demo:
        try:
            from ai import commentary
            for row in [x for x in rows if x["status"] != "Listed"][:12]:
                row["ai"] = commentary({k: v for k, v in row.items() if k not in ("result", "history")}, row["result"], mkt)
        except Exception as e:  # noqa: BLE001
            warnings.append(f"AI commentary skipped: {str(e)[:80]}")
        HIST.write_text(json.dumps(hist))
    rows.sort(key=lambda x: -x["result"]["total"])
    out = {"updated": now.isoformat(timespec="minutes") + "Z", "market": mkt, "warnings": warnings, "sources": [] if demo else list(LAST_STATUS), "ipos": rows, "demo": demo}
    (DOCS / "data.json").write_text(json.dumps(out, default=str))
    print(f"wrote {len(rows)} IPOs; warnings: {warnings}")


if __name__ == "__main__":
    main("--demo" in sys.argv)
