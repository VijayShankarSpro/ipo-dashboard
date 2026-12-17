# India IPO Dashboard (webpage)

`docs/index.html` is a static page that reads `docs/data.json`. A GitHub Action refreshes that file
four times a day (Mon-Sat, 9:00 / 12:00 / 15:00 / 18:00 IST) by scraping Chittorgarh and InvestorGain,
scoring each IPO, and committing the result. The page then shows the latest data to anyone who opens it.

## Deploy (free, ~5 minutes)
1. Create a GitHub repo and push this folder to it.
2. Settings > Pages > Deploy from branch > `main` / `/docs`. Your page: `https://<you>.github.io/<repo>/`
3. Actions tab > "Update IPO data" > Run workflow (first run fills data.json).
4. Optional: Settings > Secrets > add `ANTHROPIC_API_KEY` for AI commentary on each IPO.

## Fundamentals and sector
Edit `overrides.csv` on GitHub (name, sector, rev_growth_pct, pat_growth_pct, roe_pct, debt_equity, pe,
peer_pe, ofs_pct). Without them, the company/sector/valuation parts of the verdict stay neutral.

## Local test
    pip install -r requirements.txt
    python build_data.py --demo     # fictional data
    python build_data.py            # live
    python -m http.server -d docs   # open http://localhost:8000

Edit the schedule in `.github/workflows/update.yml`. Source URLs are in `config.py`.
GMP is unofficial; this is decision support, not investment advice.
