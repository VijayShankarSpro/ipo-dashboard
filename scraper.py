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

from config import URL_IPO_LIST, URL_SUBSCRIPTION, URL_GMP, CACHE_JSON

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


def _tables(url):
    return [_flatten(t) for t in pd.read_html(io.StringIO(_get(url)))]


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


# ---------- sources ----------
def fetch_ipo_list():
    t = _pick(_tables(URL_IPO_LIST), ["open", "clos"])
    c_name = _col(t, "issuer", "company")
    c_open, c_close = _col(t, "open"), _col(t, "clos")
    c_list = _col(t, "listing date")
    c_price = _col(t, "issue price")
    c_size = _col(t, "amount", "size")
    rows = []
    for _, r in t.iterrows():
        if pd.isna(r[c_name]):
            continue
        p = nums(r[c_price]) if c_price else []
        rows.append({
            "name": clean_name(r[c_name]),
            "open": to_date(r[c_open]), "close": to_date(r[c_close]),
            "listing": to_date(r[c_list]) if c_list else None,
            "price_low": min(p) if p else None, "price_high": max(p) if p else None,
            "issue_size_cr": num(r[c_size]) if c_size else None,
        })
    return pd.DataFrame(rows)


def fetch_subscription():
    t = _pick(_tables(URL_SUBSCRIPTION), ["qib"])
    c_name = _col(t, "company", "issuer", "name")
    c_qib = _col(t, "qib")
    c_nii = _col(t, "nii", "hni", avoid=("snii", "bnii", "s-nii", "b-nii")) or _col(t, "nii", "hni")
    c_ret = _col(t, "retail")
    c_tot = _col(t, "total")
    rows = []
    for _, r in t.iterrows():
        if pd.isna(r[c_name]):
            continue
        rows.append({
            "name": clean_name(r[c_name]),
            "qib": num(r[c_qib]) if c_qib else None,
            "nii": num(r[c_nii]) if c_nii else None,
            "retail": num(r[c_ret]) if c_ret else None,
            "total_sub": num(r[c_tot]) if c_tot else None,
        })
    return pd.DataFrame(rows)


def fetch_gmp():
    t = _pick(_tables(URL_GMP), ["gmp"])
    c_name = _col(t, "ipo", "name", "company")
    c_price = _col(t, "price", avoid=("est",))
    c_gmp = _col(t, "gmp", avoid=("updated", "%"))
    c_est = _col(t, "est")
    c_lot = _col(t, "lot")
    c_size = _col(t, "size")
    c_open, c_close = _col(t, "open"), _col(t, "close")
    c_list = _col(t, "listing")
    rows = []
    for _, r in t.iterrows():
        if pd.isna(r[c_name]):
            continue
        price = num(r[c_price]) if c_price else None
        gmp = num(r[c_gmp]) if c_gmp else None
        est_txt = r[c_est] if c_est else None
        est = num(est_txt)
        pct = pct_in_parens(est_txt)
        if est is None and price is not None and gmp is not None:
            est = price + gmp
        if pct is None and price and gmp is not None:
            pct = gmp / price * 100
        rows.append({
            "name": clean_name(r[c_name]), "gmp_price": price, "gmp": gmp, "gmp_pct": pct,
            "est_listing": est, "lot": num(r[c_lot]) if c_lot else None,
            "gmp_size_cr": num(r[c_size]) if c_size else None,
            "open": to_date(r[c_open]) if c_open else None,
            "close": to_date(r[c_close]) if c_close else None,
            "listing": to_date(r[c_list]) if c_list else None,
        })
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
    if o is None and c is None:
        return "Unknown"
    if o and today < o:
        return "Upcoming"
    if c and today <= c:
        return "Open"
    if l and today < l:
        return "Closed – awaiting listing"
    if l and today == l:
        return "Listing today"
    return "Listed"


def scrape(include_listed_days=0):
    """Returns (DataFrame, warnings). Keeps current + upcoming IPOs by default."""
    today = dt.date.today()
    warnings = []
    lst = gmp = sub = None
    for label, fn in (("Chittorgarh IPO list", fetch_ipo_list),
                      ("InvestorGain GMP", fetch_gmp),
                      ("Chittorgarh subscription", fetch_subscription)):
        try:
            res = fn()
            if label.startswith("Chittorgarh IPO"):
                lst = res
            elif "GMP" in label:
                gmp = res
            else:
                sub = res
        except Exception as e:  # noqa: BLE001
            warnings.append(f"{label}: {str(e)[:160]}")

    base = lst.copy() if lst is not None and not lst.empty else pd.DataFrame(columns=["name"])
    if gmp is not None and not gmp.empty:
        have = {norm(n) for n in base["name"]}
        extra = gmp[[norm(n) not in have for n in gmp["name"]]]
        base = pd.concat([base, extra[["name", "open", "close", "listing"]]], ignore_index=True)

    if base.empty:
        return _from_cache(warnings)

    base["key"] = base["name"].map(norm)
    keys_g = [norm(n) for n in gmp["name"]] if gmp is not None else []
    keys_s = [norm(n) for n in sub["name"]] if sub is not None else []
    out = []
    for _, r in base.iterrows():
        d = r.to_dict()
        g = _lookup(gmp, r["key"], keys_g)
        s = _lookup(sub, r["key"], keys_s)
        if g is not None:
            for k in ("gmp", "gmp_pct", "est_listing", "lot"):
                d[k] = g[k]
            d["price_high"] = d.get("price_high") or g["gmp_price"]
            d["issue_size_cr"] = d.get("issue_size_cr") or g["gmp_size_cr"]
            for k in ("open", "close", "listing"):
                d[k] = d.get(k) if d.get(k) is not None and not pd.isna(d.get(k)) else g[k]
        if s is not None:
            for k in ("qib", "nii", "retail", "total_sub"):
                d[k] = s[k]
        d["issue_price"] = d.get("price_high")
        if d.get("est_listing") is None or pd.isna(d.get("est_listing")):
            if d.get("issue_price") and d.get("gmp") is not None and not pd.isna(d.get("gmp")):
                d["est_listing"] = d["issue_price"] + d["gmp"]
        d["status"] = status_of(d, today)
        out.append(d)
    df = pd.DataFrame(out)
    keep = df["status"].isin(["Upcoming", "Open", "Closed – awaiting listing", "Listing today", "Unknown"])
    if include_listed_days:
        recent = df["listing"].map(lambda x: x is not None and not pd.isna(x) and 0 <= (today - x).days <= include_listed_days)
        keep |= recent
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
