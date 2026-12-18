"""Collects IPO data from Chittorgarh (list, subscription) and InvestorGain (GMP).

Column matching is fuzzy on purpose, so small layout changes on the sites don't break it.
Every source is wrapped in try/except: if one fails you still get the others plus a warning.
"""
import io
import json
import re
import time
import datetime as dt
from difflib import get_close_matches

import pandas as pd
import requests

import os
import subprocess
import sys

from config import URL_SUBSCRIPTION, URL_GMP, CACHE_JSON

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                  "(KHTML, like Gecko) Chrome/124.0 Safari/537.36",
    "Accept-Language": "en-IN,en;q=0.9",
}


# ---------- helpers ----------
def _get(url, retries=3):
    last = None
    for i in range(retries):
        try:
            r = requests.get(url, headers=HEADERS, timeout=25)
            r.raise_for_status()
            return r.text
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url} -> {last}")


def _flatten(df):
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = [" ".join(dict.fromkeys(str(p) for p in c if "Unnamed" not in str(p))) for c in df.columns]
    df.columns = [str(c).strip() for c in df.columns]
    return df


_BR = None


def _browser_ok():
    """Playwright renders the JS-loaded tables. In CI we install Chromium on first use."""
    global _BR
    if _BR is None:
        try:
            import playwright  # noqa: F401
            if os.getenv("CI"):
                subprocess.run([sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"], check=False)
            _BR = True
        except ImportError:
            _BR = False
    return _BR


def _html(url):
    if not _browser_ok():
        return _get(url)
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        b = p.chromium.launch()
        pg = b.new_context(user_agent=HEADERS["User-Agent"], locale="en-IN").new_page()
        pg.goto(url, wait_until="domcontentloaded", timeout=60000)
        try:
            pg.wait_for_function("document.querySelectorAll('table tbody tr td').length>20", timeout=45000)
        except Exception:  # noqa: BLE001
            pass
        pg.wait_for_timeout(1500)
        html = pg.content()
        b.close()
    return html


def _tables(url):
    html = _html(url)
    try:
        return [_flatten(t) for t in pd.read_html(io.StringIO(html))]
    except ValueError:
        m = re.search(r"<title>(.*?)</title>", html, re.S)
        raise RuntimeError(f"no tables in page ({len(html)} bytes, title: {(m.group(1).strip() if m else '?')[:60]})")


def _pick(tables, must_have):
    best = None
    for t in tables:
        cols = " ".join(t.columns).lower()
        if all(k in cols for k in must_have) and (best is None or len(t) > len(best)):
            best = t
    if best is None:
        raise ValueError(f"no table with columns containing {must_have}")
    return best


def _col(df, *any_of, avoid=()):
    for c in df.columns:
        lc = c.lower()
        if any(k in lc for k in any_of) and not any(a in lc for a in avoid):
            return c
    return None


def norm(name):
    s = str(name).lower()
    s = re.sub(r"\[?\bsme\b\]?", " ", s)
    s = re.sub(r"\s+(upcoming|open|closed|listed|new)\s*$", " ", s)
    s = re.sub(r"\b(ipo|limited|ltd|pvt|private)\b", " ", s)
    return re.sub(r"[^a-z0-9]", "", s)


def clean_name(name):
    s = re.sub(r"\s+(UPCOMING|OPEN|CLOSED|LISTED|NEW)\s*$", "", str(name).strip(), flags=re.I)
    return re.sub(r"\s+IPO\s*$", "", s, flags=re.I).strip()


def num(x):
    if x is None or (isinstance(x, float) and pd.isna(x)):
        return None
    m = re.search(r"-?\d[\d,]*\.?\d*", str(x).replace("−", "-"))
    return float(m.group().replace(",", "")) if m else None


def nums(x):
    return [float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*\.?\d*", str(x))]


def pct_in_parens(x):
    m = re.search(r"\(\s*(-?[\d.]+)\s*%", str(x).replace("−", "-"))
    return float(m.group(1)) if m else None


def to_date(x, today=None):
    today = today or dt.date.today()
    if x is None or (isinstance(x, float) and pd.isna(x)) or str(x).strip() in ("", "-", "--", "TBA"):
        return None
    s = str(x).strip()
    if not re.search(r"\d{4}", s):
        s = f"{s} {today.year}"
    d = pd.to_datetime(s, errors="coerce", dayfirst=False)
    if pd.isna(d):
        d = pd.to_datetime(s, errors="coerce", dayfirst=True)
    if pd.isna(d):
        return None
    d = d.date()
    if (today - d).days > 200:      # "10-Jan" scraped in December means next year
        d = d.replace(year=d.year + 1)
    return d


# ---------- sources (InvestorGain, an affiliate of Chittorgarh) ----------
_MARK = re.compile(r"\s*(BSE SME|NSE SME|SME|InvIT|IPO)\s*(CT|U|O|C|L)?\s*(Allotted)?\s*$")


def parse_name(cell):
    """'Atomberg Technologies IPO...GMP...(30.71%)' -> (clean name, is_sme, gmp_pct)."""
    s = re.sub(r"\s+", " ", str(cell)).strip()
    m = re.search(r"\(\s*(-?[\d.]+)\s*%\s*\)", s)
    pct = float(m.group(1)) if m else None
    cut = re.split(r"GMP|₹|\[email|@", s)[0].strip()
    sme = bool(re.search(r"\bSME(CT|U|O|C|L)?(?=Allotted|\b)", cut))
    prev = None
    while prev != cut:
        prev, cut = cut, _MARK.sub("", cut).strip()
    return cut, sme, pct


def fetch_live():
    """Live GMP page: names, dates, price, lot, size, total subscription and GMP %."""
    t = _pick(_tables(URL_GMP), ["close", "listing"])
    c = {k: _col(t, k) for k in ("name", "price", "size", "lot", "open", "close", "listing", "sub")}
    rows = []
    for _, r in t.iterrows():
        raw = r[c["name"]]
        if pd.isna(raw) or str(raw).strip().lower().startswith("name"):
            continue
        name, sme, pct = parse_name(raw)
        if not name or sme:
            continue
        price = num(r[c["price"]]) or None
        gmp = round(price * pct / 100, 2) if price and pct is not None else None
        rows.append({
            "name": name, "open": to_date(r[c["open"]]), "close": to_date(r[c["close"]]),
            "listing": to_date(r[c["listing"]]), "price_low": price, "price_high": price,
            "issue_size_cr": num(r[c["size"]]), "lot": num(r[c["lot"]]),
            "gmp": gmp, "gmp_pct": pct, "est_listing": price + gmp if gmp is not None else None,
            "total_sub": num(r[c["sub"]]),
        })
    return pd.DataFrame(rows)


def fetch_subscription():
    """Live subscription page: QIB / NII / Retail(RII) / Total and P/E."""
    t = _pick(_tables(URL_SUBSCRIPTION), ["qib", "total"])
    c_name = t.columns[0]
    c = {k: _col(t, *v) for k, v in dict(price=("price",), lot=("lot",), pe=("p/e",), qib=("qib",),
                                          nii=("nii",), retail=("rii", "retail"), total=("total",)).items()}
    rows = []
    for _, r in t.iterrows():
        raw = r[c_name]
        if pd.isna(raw):
            continue
        name, sme, _ = parse_name(raw)
        if not name or sme:
            continue
        g = lambda k: num(r[c[k]]) if c[k] else None  # noqa: E731
        rows.append({"name": name, "qib": g("qib"), "nii": g("nii"), "retail": g("retail"),
                     "total_sub": g("total"), "pe": g("pe"), "price": g("price"), "lot": g("lot")})
    return pd.DataFrame(rows)


# ---------- merge ----------
def _lookup(df, key, keys):
    if df is None or df.empty:
        return None
    if key in keys:
        return df.iloc[keys.index(key)]
    m = get_close_matches(key, keys, n=1, cutoff=0.88)
    return df.iloc[keys.index(m[0])] if m else None


def status_of(row, today=None):
    today = today or dt.date.today()
    o, c, l = row.get("open"), row.get("close"), row.get("listing")
    ok = lambda x: x is not None and not pd.isna(x)  # noqa: E731
    if not ok(o) and not ok(c):
        return "Unknown"
    if ok(o) and today < o:
        return "Upcoming"
    if ok(c) and today <= c:
        return "Open"
    if ok(l) and today < l:
        return "Closed – awaiting listing"
    if ok(l) and today == l:
        return "Listing today"
    return "Listed"


def scrape(include_listed_days=0):
    """Returns (DataFrame, warnings). Keeps current + upcoming mainboard IPOs by default."""
    today = dt.date.today()
    warnings, live, sub = [], None, None
    try:
        live = fetch_live()
    except Exception as e:  # noqa: BLE001
        warnings.append(f"InvestorGain live GMP page: {str(e)[:200]}")
    try:
        sub = fetch_subscription()
    except Exception as e:  # noqa: BLE001
        warnings.append(f"InvestorGain subscription page: {str(e)[:200]}")
    if live is None or live.empty:
        return _from_cache(warnings)

    live["key"] = live["name"].map(norm)
    keys_s = [norm(n) for n in sub["name"]] if sub is not None and not sub.empty else []
    out = []
    for _, r in live.iterrows():
        d = r.to_dict()
        s = _lookup(sub, r["key"], keys_s)
        if s is not None:
            for k in ("qib", "nii", "retail", "pe"):
                d[k] = s[k]
            if s["total_sub"] is not None and not pd.isna(s["total_sub"]):
                d["total_sub"] = s["total_sub"]
            if not d.get("lot") and s["lot"]:
                d["lot"] = s["lot"]
        d["issue_price"] = d.get("price_high")
        d["status"] = status_of(d, today)
        out.append(d)
    df = pd.DataFrame(out)
    keep = df["status"].isin(["Upcoming", "Open", "Closed – awaiting listing", "Listing today", "Unknown"])
    if include_listed_days:
        keep |= df["listing"].map(lambda x: x is not None and not pd.isna(x) and 0 <= (today - x).days <= include_listed_days)
    df = df[keep].sort_values(["open"], na_position="last").reset_index(drop=True)
    _save_cache(df, warnings)
    return df, warnings


def _save_cache(df, warnings):
    try:
        CACHE_JSON.write_text(json.dumps(
            {"saved": dt.datetime.now().isoformat(), "rows": json.loads(df.to_json(orient="records", date_format="iso"))},
            indent=1))
    except Exception:  # noqa: BLE001
        pass


def _from_cache(warnings):
    if CACHE_JSON.exists():
        j = json.loads(CACHE_JSON.read_text())
        df = pd.DataFrame(j["rows"])
        for k in ("open", "close", "listing"):
            df[k] = pd.to_datetime(df[k], errors="coerce").dt.date
        warnings.append(f"Live fetch failed; showing cached data from {j['saved'][:16]}.")
        return df, warnings
    warnings.append("No data available (live fetch failed and no cache exists).")
    return pd.DataFrame(), warnings
