# Marketplace Sniper

A Flask web app that scrapes Craigslist search pages (HTML now that RSS is gone), saves results to SQLite, and optionally alerts via Discord.

## Features
- HTML scraping for Craigslist search pages (no RSS required).
- Saved Searches UI (name, keywords, block words, and **search URLs**).
- De-duplication at DB level (`Listing.link` unique).
- Optional Discord webhook alerts for new listings.

## Tech Stack
- Python, Flask
- SQLAlchemy + SQLite
- Requests + BeautifulSoup4
- APScheduler (optional)

## Setup (Windows / PowerShell)
```powershell
# 1) create & activate a virtual env
python -m venv .venv
. .venv\Scripts\Activate.ps1

# 2) install deps
pip install -r requirements.txt

# 3) copy env file
copy .env.example .env
# then edit .env and fill in your webhook etc.

# 4) run the app
python app.py
