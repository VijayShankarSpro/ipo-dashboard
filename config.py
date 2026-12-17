from pathlib import Path

BASE = Path(__file__).parent
DATA = BASE / "data"
DATA.mkdir(exist_ok=True)
DB_PATH = DATA / "ipo.db"
CACHE_JSON = DATA / "last_scrape.json"
OVERRIDES = BASE / "overrides.csv"

# Source pages. If a site changes its URL, edit it here.
URL_IPO_LIST = "https://www.chittorgarh.com/report/mainboard-ipo-list-in-india-bse-nse/83/"
URL_SUBSCRIPTION = "https://www.chittorgarh.com/report/ipo-subscription-status-live-bidding-data-bse-nse/21/"
URL_GMP = "https://www.investorgain.com/report/live-ipo-gmp/331/"

# Scoring weights (sum = 1.0)
WEIGHTS = {
    "gmp": 0.25,
    "subscription": 0.25,
    "fundamentals": 0.25,
    "market": 0.15,
    "valuation": 0.10,
}

# Verdict thresholds
APPLY_AT = 68
AVOID_BELOW = 48

# Sector -> Yahoo Finance index ticker
SECTOR_INDEX = {
    "it": "^CNXIT", "technology": "^CNXIT",
    "banking": "^NSEBANK", "financial services": "^CNXFIN", "nbfc": "^CNXFIN",
    "pharma": "^CNXPHARMA", "healthcare": "^CNXPHARMA",
    "auto": "^CNXAUTO", "fmcg": "^CNXFMCG", "consumer": "^CNXFMCG",
    "metals": "^CNXMETAL", "energy": "^CNXENERGY", "power": "^CNXENERGY",
    "realty": "^CNXREALTY", "infra": "^CNXINFRA", "capital goods": "^CNXINFRA",
}
