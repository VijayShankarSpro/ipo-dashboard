"""Market and sector context from Yahoo Finance (Nifty, India VIX, sector indices)."""
import yfinance as yf
from config import SECTOR_INDEX


def _series(ticker, period="1y"):
    try:
        h = yf.Ticker(ticker).history(period=period)["Close"].dropna()
        return h if len(h) > 60 else None
    except Exception:
        return None


def _trend_score(s):
    """0-100 from 1-month return and position vs 50/200-day averages."""
    score = 50
    r1m = (s.iloc[-1] / s.iloc[-22] - 1) * 100
    if r1m > 3:
        score += 15
    elif r1m > 0.5:
        score += 8
    elif r1m < -5:
        score -= 18
    elif r1m < -2:
        score -= 8
    ma50 = s.tail(50).mean()
    score += 10 if s.iloc[-1] > ma50 else -10
    if len(s) >= 200:
        score += 8 if s.iloc[-1] > s.tail(200).mean() else -8
    return max(0, min(100, score)), float(r1m), bool(s.iloc[-1] > ma50)


def market_snapshot():
    out = {"ok": False, "score": 50, "label": "Unavailable (neutral assumed)", "nifty": None,
           "ret_1m": None, "above_50dma": None, "vix": None}
    nifty = _series("^NSEI")
    if nifty is None:
        return out
    score, r1m, above = _trend_score(nifty)
    vix = _series("^INDIAVIX", "3mo")
    v = float(vix.iloc[-1]) if vix is not None else None
    if v is not None:
        score += 6 if v < 14 else -10 if v > 20 else 0
    score = max(0, min(100, score))
    out.update(ok=True, score=score, nifty=float(nifty.iloc[-1]), ret_1m=r1m, above_50dma=above, vix=v,
               label="Bullish" if score >= 65 else "Cautious" if score < 45 else "Neutral")
    return out


def sector_score(sector):
    if not sector:
        return None, None
    t = SECTOR_INDEX.get(str(sector).strip().lower())
    if not t:
        return None, None
    s = _series(t)
    if s is None:
        return None, None
    sc, r1m, _ = _trend_score(s)
    return sc, r1m
