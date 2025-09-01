# jobs/craigslist_job.py
"""
Craigslist Job (compatible with your models.py)
- Reads Search.rss_urls (comma-separated search URLs).
- Normalizes/cleans the URLs (removes format=rss if present).
- Scrapes HTML results and saves them into Listing.
- De-dupes by Listing.link (your model already has unique=True).
"""

import os
from datetime import datetime, timezone
from urllib.parse import urlparse, parse_qs, urlencode, urlunparse

import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from models import SessionLocal, Search, Listing
from scrapers.craigslist import scrape_craigslist_search

DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK", "")


# jobs/craigslist_job.py
import os, requests
from datetime import datetime, timezone

DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK", "")

def _fmt_price(p):
    # your DB stores price as string; try to format nicely
    if not p: return "N/A"
    try:
        n = int(str(p).replace(",", "").strip("$ "))
        return f"${n:,}"
    except Exception:
        return str(p)

def _notify_discord(listing):
    if not DISCORD_WEBHOOK:
        print("[Discord] Skipped: webhook not set"); return

    url  = listing.link
    name = (listing.title or "(no title)").strip()
    price = _fmt_price(listing.price)
    loc = listing.location or "—"
    posted = (listing.posted_at or datetime.now(timezone.utc)).isoformat()

    # Content text still useful for mobile notifications
    content = f"**{name}**\n{price} • {loc}\n{url}"

    # Optional embed (nicer formatting in channel)
    embed = {
        "title": name,
        "url": url,
        "color": 0x2E7D32,  # green-ish (optional)
        "fields": [
            {"name": "Price", "value": price, "inline": True},
            {"name": "Location", "value": loc, "inline": True},
        ],
        "timestamp": posted,  # shows small timestamp on the right
        "footer": {"text": "Marketplace Sniper • craigslist"},
    }

    try:
        r = requests.post(
            DISCORD_WEBHOOK,
            json={"content": content, "embeds": [embed]},
            timeout=10
        )
        if r.status_code not in (200, 204):
            print(f"[Discord] Failed: {r.status_code} {r.text[:200]}")
        else:
            print("[Discord] Sent")
    except Exception as e:
        print(f"[Discord] Exception: {e}")



def _is_craigslist_search_url(url: str) -> bool:
    """Return True if this looks like a Craigslist *search* URL (not an item page)."""
    try:
        p = urlparse(url)
        return ("craigslist.org" in p.netloc.lower()) and ("/search/" in p.path.lower())
    except Exception:
        return False


def _normalize_cl_search_url(url: str) -> str:
    """
    Clean up a Craigslist search URL:
    - remove format=rss if present,
    - keep other filters intact (query, price, zip, radius, etc).
    """
    try:
        p = urlparse(url)
        q = parse_qs(p.query)

        # drop format=rss keys (case-insensitive)
        if "format" in q and any(v.lower() == "rss" for v in q["format"]):
            q.pop("format", None)

        flat = {k: (v[0] if len(v) == 1 else v) for k, v in q.items()}
        new_query = urlencode(flat, doseq=True)
        return urlunparse((p.scheme, p.netloc, p.path, "", new_query, ""))
    except Exception:
        return url


def run_craigslist_job_for_search(search_id: int, max_items_per_url: int = 50) -> None:
    """
    Main entry:
    - Load Search by ID.
    - For each Craigslist search URL in rss_urls:
        * normalize,
        * scrape,
        * save new rows into Listing (de-dupe by link).
    """
    db = SessionLocal()
    try:
        search = db.get(Search, search_id)
        if not search:
            print(f"[CL] Search {search_id} not found")
            return

        # Parse comma-separated URLs
        raw_urls = [u.strip() for u in (search.rss_urls or "").split(",") if u.strip()]
        if not raw_urls:
            print(f"[CL] Search {search_id} has no URLs in rss_urls")
            return

        total_added = 0

        for raw_url in raw_urls:
            # Only process Craigslist *search* URLs
            if not _is_craigslist_search_url(raw_url):
                continue

            search_url = _normalize_cl_search_url(raw_url)

            added_this_url = 0
            count = 0
            for item in scrape_craigslist_search(search_url, max_pages=2):
                count += 1
                if count > max_items_per_url:
                    break

                url = item.get("url")
                title = (item.get("title") or "").strip()
                if not url or not title:
                    continue

                # De-dupe by unique link (Listing.link is unique=True)
                exists = db.execute(select(Listing).where(Listing.link == url)).scalar_one_or_none()
                if exists:
                    continue

                listing = Listing(
                    search_id=search.id,
                    source="craigslist",
                    title=title,
                    link=url,  # unique
                    price=(str(item.get("price")) if item.get("price") is not None else None),
                    location=item.get("location"),
                    posted_at=item.get("post_date") or datetime.now(timezone.utc),
                    seen_at=datetime.utcnow(),
                    alerted=False,
                )
                db.add(listing)
                try:
                    db.commit()
                    added_this_url += 1
                    total_added += 1
                    _notify_discord(listing)  # optional
                except IntegrityError:
                    db.rollback()

            print(f"[CL] URL done: added {added_this_url} new listings\n    {search_url}")

        print(f"[CL] Search {search_id}: total added {total_added}")

    finally:
        db.close()
