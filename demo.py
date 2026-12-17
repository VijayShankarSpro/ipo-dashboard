"""Fictional demo data so the dashboard works offline (toggle 'Demo mode' in the sidebar)."""
import datetime as dt
import pandas as pd


def demo_data():
    t = dt.date.today()
    d = lambda n: t + dt.timedelta(days=n)
    rows = [
        # name, open, close, listing, price, lot, size, gmp, qib, nii, retail, total, sector, fundamentals...
        ("Demo Solar Energy Ltd", -3, -1, 3, 120, 120, 850, 42, 58.2, 71.0, 18.4, 44.0, "Energy", 38, 45, 22, 0.4, 24, 32, 30),
        ("Demo Pharma Labs Ltd", -1, 1, 5, 310, 48, 1400, 18, 6.1, 9.8, 4.2, 6.3, "Pharma", 14, 12, 16, 0.9, 38, 34, 65),
        ("Demo Fin Services Ltd", 1, 3, 8, 95, 150, 420, -2, None, None, None, None, "NBFC", 9, 4, 9, 3.2, 31, 22, 95),
        ("Demo Auto Components Ltd", 4, 6, 11, 540, 27, 2100, 65, None, None, None, None, "Auto", 27, 31, 19, 0.6, 26, 28, 20),
        ("Demo Retail Brands Ltd", -2, 0, 4, 205, 73, 960, 5, 2.4, 3.1, 1.8, 2.2, "FMCG", 11, 8, 14, 1.1, 55, 40, 50),
    ]
    out = []
    for r in rows:
        (name, o, c, l, price, lot, size, gmp, qib, nii, ret, tot, sector, rg, pg, roe, de, pe, ppe, ofs) = r
        out.append(dict(
            name=name, key=name.lower().replace(" ", ""), open=d(o), close=d(c), listing=d(l),
            price_low=price - 10, price_high=price, issue_price=price, lot=lot, issue_size_cr=size,
            gmp=gmp, gmp_pct=gmp / price * 100, est_listing=price + gmp,
            qib=qib, nii=nii, retail=ret, total_sub=tot, sector=sector, rev_growth_pct=rg, pat_growth_pct=pg,
            roe_pct=roe, debt_equity=de, pe=pe, peer_pe=ppe, ofs_pct=ofs,
        ))
    return pd.DataFrame(out)
