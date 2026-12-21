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

from config import URL_SUBSCRIPTION, URL_GMP, URL_IM_GMP, URL_IM_SUB, CACHE_JSON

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


def _tables(url, http_first=False):
    if http_first:
        try:
            ts = [_flatten(t) for t in pd.read_html(io.StringIO(_get(url, retries=2)))]
            if ts:
                return ts
        except Exception:  # noqa: BLE001
            pass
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


def _text(url, http_first=False):
    """Rendered page text (for card-style pages that have no <table>)."""
    if http_first:
        try:
            from bs4 import BeautifulSoup
            t = BeautifulSoup(_get(url, retries=2), "lxml").get_text("\n")
            if "QIB" in t and "MAINBOARD" in t:
                return t
        except Exception:  # noqa: BLE001
            pass
    if _browser_ok():
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            b = p.chromium.launch()
            pg = b.new_context(user_agent=HEADERS["User-Agent"], locale="en-IN").new_page()
            pg.goto(url, wait_until="domcontentloaded", timeout=60000)
            try:
                pg.wait_for_function("document.body.innerText.includes('QIB')", timeout=30000)
            except Exception:  # noqa: BLE001
                pass
            t = pg.inner_text("body")
            b.close()
            return t
    from bs4 import BeautifulSoup
    return BeautifulSoup(_get(url), "lxml").get_text("\n")


def fetch_im_gmp():
    """ipomarket.in GMP table(s): first table = mainboard (tbl 0), next = SME."""
    frames = [t for t in _tables(URL_IM_GMP, http_first=True)
              if all(k in " ".join(t.columns).lower() for k in ("company", "gmp", "status"))]
    if not frames:
        raise ValueError("no GMP table found")
    rows = []
    for k, t in enumerate(frames):
        c = dict(name=_col(t, "company"), band=_col(t, "price"), open=_col(t, "open"), close=_col(t, "close"),
                 gmp=_col(t, "gmp", avoid=("%",)), pct=_col(t, "%"), est=_col(t, "est"), status=_col(t, "status"), upd=_col(t, "updated"))
        for _, r in t.iterrows():
            if pd.isna(r[c["name"]]):
                continue
            band = nums(r[c["band"]]) if c["band"] else []
            rows.append({"name": clean_name(r[c["name"]]), "tbl": k,
                         "open": to_date(r[c["open"]]), "close": to_date(r[c["close"]]),
                         "price_low": min(band) if band else None, "price_high": max(band) if band else None,
                         "gmp": num(r[c["gmp"]]), "gmp_pct": num(r[c["pct"]]), "est_listing": num(r[c["est"]]),
                         "status_im": str(r[c["status"]]).strip().upper() if c["status"] else None,
                         "gmp_updated": (lambda u: None if u in ("", "—", "-", "nan") else u)(str(r[c["upd"]]).strip()) if c["upd"] else None})
    return pd.DataFrame(rows)


def fetch_im_sub():
    """ipomarket.in subscription cards -> QIB / NII (approx from sNII+bNII) / Retail / Total, lot."""
    text = _text(URL_IM_SUB, http_first=True)
    ms = list(re.finditer(r"(MAINBOARD|SME)\s*(.{2,70}?)\s*(OPEN|UPCOMING|CLOSED)\b", text, re.S))
    rows = []
    for i, m in enumerate(ms):
        if m.group(1) == "SME":
            continue
        chunk = text[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(text)]
        grab = lambda pat: (lambda x: float(x.group(1)) if x else None)(re.search(pat, chunk))  # noqa: E731
        b, sn = grab(r"bNII[^)]*\)\s*([\d.]+)x"), grab(r"sNII[^)]*\)\s*([\d.]+)x")
        nii = (sn + 2 * b) / 3 if b is not None and sn is not None else (b if b is not None else sn)
        rows.append({"name": clean_name(re.sub(r"\s+", " ", m.group(2))), "qib": grab(r"QIB\s*([\d.]+)x"),
                     "nii": nii, "retail": grab(r"Retail\s*([\d.]+)x"), "total_sub": grab(r"Total\s*([\d.]+)x"),
                     "lot": grab(r"Lot\s*(\d[\d,]*)")})
    if not rows:
        raise ValueError("no subscription cards found")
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
    if ok(c) and not ok(l):
        return "Closed – awaiting listing" if (today - c).days <= 7 else "Listed"
    return "Listed"


LAST_STATUS = []


def _avg(*v):
    v = [x for x in v if x is not None and not pd.isna(x)]
    return sum(v) / len(v) if v else None


def scrape(include_listed_days=0):
    """Returns (DataFrame, warnings). Merges InvestorGain and ipomarket.in; mainboard only."""
    today = dt.date.today()
    warnings, got = [], {}
    LAST_STATUS.clear()
    for k, label, fn in (("live", "InvestorGain live GMP page", fetch_live),
                         ("sub", "InvestorGain subscription page", fetch_subscription),
                         ("im", "ipomarket.in GMP page", fetch_im_gmp),
                         ("ims", "ipomarket.in subscription page", fetch_im_sub)):
        try:
            got[k] = fn()
            LAST_STATUS.append({"key": k, "label": label, "ok": True, "rows": int(len(got[k])), "error": ""})
        except Exception as e:  # noqa: BLE001
            got[k] = None
            warnings.append(f"{label}: {str(e)[:200]}")
            LAST_STATUS.append({"key": k, "label": label, "ok": False, "rows": 0, "error": str(e)[:200]})
    live, sub, im, ims = got["live"], got["sub"], got["im"], got["ims"]
    from_live = live is not None and not live.empty
    if from_live:
        base = live.copy()
    elif im is not None and not im.empty:
        base = im[im["tbl"] == 0].drop(columns=["tbl"]).copy()
        base["listing"] = None
        warnings.append("Using ipomarket.in as the base list because InvestorGain was unavailable.")
    else:
        return _from_cache(warnings)

    base["key"] = base["name"].map(norm)
    pools = {k: ([norm(n) for n in v["name"]] if v is not None and not v.empty else []) for k, v in
             (("sub", sub), ("im", im), ("ims", ims))}
    ok = lambda x: x is not None and not pd.isna(x)  # noqa: E731
    out = []
    for _, r in base.iterrows():
        d = r.to_dict()
        s_, m_, ms_ = (_lookup(sub, r["key"], pools["sub"]), _lookup(im, r["key"], pools["im"]),
                       _lookup(ims, r["key"], pools["ims"]))
        ig_gmp, ig_pct = (d.get("gmp"), d.get("gmp_pct")) if from_live else (None, None)
        im_gmp, im_pct = (m_["gmp"], m_["gmp_pct"]) if m_ is not None else (None, None)
        d.update(gmp_ig=ig_gmp, gmp_ig_pct=ig_pct, gmp_im=im_gmp, gmp_im_pct=im_pct,
                 gmp=im_gmp if ok(im_gmp) else ig_gmp, gmp_pct=im_pct if ok(im_pct) else ig_pct,
                 gmp_updated=m_["gmp_updated"] if m_ is not None else None,
                 gmp_gap=abs(ig_pct - im_pct) if ok(ig_pct) and ok(im_pct) else None)
        if m_ is not None:
            for k in ("price_low", "price_high"):
                if not ok(d.get(k)):
                    d[k] = m_[k]
            for k in ("open", "close"):
                if not ok(d.get(k)):
                    d[k] = m_[k]
        if s_ is not None:
            for k in ("qib", "nii", "retail", "pe"):
                d[k] = s_[k]
            if ok(s_["total_sub"]):
                d["total_sub"] = s_["total_sub"]
            if not ok(d.get("lot")) and ok(s_["lot"]):
                d["lot"] = s_["lot"]
        if ms_ is not None:                       # fill gaps from ipomarket.in subscription cards
            for k in ("qib", "nii", "retail", "total_sub", "lot"):
                if not ok(d.get(k)) and ok(ms_[k]):
                    d[k] = ms_[k]
        d["issue_price"] = d.get("price_high")
        if ok(d.get("issue_price")) and ok(d.get("gmp")):
            d["est_listing"] = d["issue_price"] + d["gmp"]
        else:
            d["est_listing"] = None
        d["status"] = status_of(d, today)
        if m_ is not None:
            d["status"] = {"OPEN": "Open", "UPCOMING": "Upcoming", "CLOSED": "Closed – awaiting listing"}.get(
                str(m_["status_im"]).upper(), d["status"])
        out.append(d)
    df = pd.DataFrame(out)
    for col in ("qib", "nii", "retail", "total_sub", "lot", "pe", "listing", "gmp", "gmp_pct"):
        if col not in df:
            df[col] = None
    keep = df["status"].isin(["Upcoming", "Open", "Closed – awaiting listing", "Listing today", "Unknown"])
    if include_listed_days:
        keep |= df["listing"].map(lambda x: ok(x) and 0 <= (today - x).days <= include_listed_days)
    df = df[keep].sort_values(["open"], na_position="last").reset_index(drop=True)
    for st in LAST_STATUS:
        col = {"live": "gmp_ig_pct", "im": "gmp_im_pct"}.get(st["key"])
        if col and st["ok"] and col in df:
            st["matched"] = int(df[col].notna().sum())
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
