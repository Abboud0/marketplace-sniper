# built-ins
import os, re
from datetime import datetime
from urllib.parse import urlparse
from dotenv import load_dotenv
load_dotenv()

# third party libs
import feedparser           # reads RSS feeds
import requests             # sends the webhook post to Discord

from apscheduler.schedulers.background import BackgroundScheduler # runs job on an interval
from jobs.craigslist_job import run_craigslist_job_for_search

from flask import Flask, render_template, request, redirect, url_for, flash
from models import SessionLocal, Search, Listing
from sqlalchemy import desc # helper for sorting by newer first

app = Flask(__name__)

app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev")

# Discord webhook URL ((optional)) to not skip alerts
DISCORD_WEBHOOK = os.getenv("DISCORD_WEBHOOK", "")

# === Small helper utilities ===
# Simple regex to find a $price in text (e.g., "$6,500")
PRICE_RE = re.compile(r"\$\s?([0-9][0-9,]*)")

def parse_price(text: str | None):
    """Try to extract a price string like '$6,500' from a title or summary."""
    if not text:
        return None
    m = PRICE_RE.search(text)
    return m.group(0) if m else None

def matches_filters(title: str, search: Search) -> bool:
    """
    Check if a listing title passes the user's filters:
    - If keywords are defined, at least one must be present.
    - If any block word is present, the listing is rejected.
    """
    
    t = (title or "").lower()
    kws = search.keyword_list()
    blocks = search.block_list()
    if kws and not any(k in t for k in kws):
        return False
    if any(b in t for b in blocks):
        return False
    return True

def send_discord(message: str):
    """
    Send a simple text alert to Discord using an incoming webhook.
    This is FREE to use. If DISCORD_WEBHOOK is blank, we just no-op.
    """
    
    if not DISCORD_WEBHOOK:
        # no webhook configured - skip
        return
    try:
        # Discord expects JSON with a 'content' field.
        requests.post(DISCORD_WEBHOOK, json={"content": message}, timeout=10)
    except Exception as e:
        # never crash the app on alert failure; just log to console
        print("[discord] error:", e)
        
# how often the background checker runs (in mins), can be overridden in .env
CHECK_INTERVAL_MIN = int(os.getenv("CHECK_INTERVAL_MIN", "5"))

@app.route("/")
def index():
    session = SessionLocal()
    try:
        search_count = session.query(Search).count()
        listing_count = session.query(Listing).count()
    finally:
        session.close()
    return render_template("index.html", search_count=search_count, listing_count=listing_count)

@app.post("/run/craigslist/<int:search_id>")
def run_craigslist(search_id):
    """
    Trigger the Craigslist job for a single saved search.
    - POST-only to avoid accidental runs by URL clicks.
    - Shows a flash message and returns to the Saved Searches page.
    """
    # quick existence check so we can give a nice message if missing
    db = SessionLocal()
    try:
        s = db.get(Search, search_id)
        if not s:
            flash(f"Search #{search_id} not found.", "warning")
            return redirect(url_for(searches_page))
    finally:
        db.close()
        
    try:
        # run the job, it reads s.rss_urls (normal CL search URLs)
        # scrapes HTML, de-dupes by link, and saves new listings.
        run_craigslist_job_for_search(search_id=search_id, max_items_per_url=30)
        flash(f"Craigslist run started for search #{search_id}. Check your Listings page.", "success")
    except Exception as e:
        # logged for debugging; user sees a friendly message
        app.logger.exception("Craigslist run failed")
        flash(f"Craigslist run failed: {e}", "danger")
        
    return redirect(url_for("searches_page"))

@app.route("/searches")
def searches_page():
    session = SessionLocal()
    try:
        searches = session.query(Search).all()
        return render_template("searches.html", searches=searches)
    finally:
        session.close()

def check_all_searches():
    """
    Background job:
    - For each enabled search, read each RSS URL
    - Store NEW matching listings
    - Send a Discord alert
    """
    session = SessionLocal()
    try:
        searches = session.query(Search).filter_by(enabled=True).all()

        for s in searches:
            # Each search can watch multiple RSS URLs (comma-separated)
            rss_list = [u.strip() for u in (s.rss_urls or "").split(",") if u.strip()]

            for url in rss_list:
                try:
                    print(f"[check] {s.name}: {url}")
                    feed = feedparser.parse(url)
                    host = urlparse(url).netloc  # e.g., 'jacksonville.craigslist.org'

                    for e in feed.entries:
                        link  = getattr(e, "link", "").strip()
                        title = getattr(e, "title", "").strip()
                        if not link or not title:
                            continue

                        # Skip if already stored
                        if session.query(Listing).filter_by(link=link).first():
                            continue

                        summary  = getattr(e, "summary", "")
                        price    = parse_price(title) or parse_price(summary)
                        location = getattr(e, "author", "") or getattr(e, "where", "")

                        # Apply this search's keyword/block filters
                        if not matches_filters(title, s):
                            continue

                        # Save to DB
                        item = Listing(
                            search_id=s.id,
                            source=host,
                            title=title,
                            link=link,
                            price=price,
                            location=location,
                            posted_at=datetime.utcnow(),
                            alerted=False,
                        )
                        session.add(item)
                        session.commit()

                        # Build & send alert
                        meta = []
                        if price:    meta.append(f"💵 {price}")
                        if location: meta.append(f"📍 {location}")
                        msg = f"**New listing:** {title}\n{link}\n🔎 {host}"
                        if meta:
                            msg += "\n" + " | ".join(meta)
                        send_discord(msg)

                        item.alerted = True
                        session.commit()

                except Exception as ex:
                    # Log but keep going
                    print("[job] error:", type(ex).__name__, ex)
    finally:
        session.close()


@app.route("/searches/new", methods=["GET", "POST"])
def new_search():
    if request.method == "POST":
        name = request.form["name"]
        rss_urls = request.form["rss_urls"]
        keywords = request.form.get("keywords", "")
        block_words = request.form.get("block_words", "")

        session = SessionLocal()
        try:
            rss_urls = _rss_autofix_all(request.form["rss_urls"]) # ensure format=rss + strip hashes
            s = Search(
                name=name,
                rss_urls=rss_urls,
                keywords=keywords,
                block_words=block_words,
                enabled=True
            )
            session.add(s)
            session.commit()
        finally:
            session.close()

        return redirect(url_for("searches_page"))

    return render_template("search_form.html")

# Run the background job every CHECK_INTERVAL_MIN minutes
scheduler = BackgroundScheduler()
scheduler.add_job(func=check_all_searches, trigger="interval", minutes=CHECK_INTERVAL_MIN)
scheduler.start()

@app.route("/listings")
def listings_page():
    """
    show the most recent 100 lisitngs stored in the database.
    showing everything we caught, not only the discord pings
    """
    session = SessionLocal()
    try:
        # query listings, order newest first (by 'seen_at' timestamp),
        # only take the latest 100 to avoid large tables
        items = (
            session.query(Listing)
            .order_by(desc(Listing.posted_at))  # sort newest first
            .limit(100)
            .all()
        )
        return render_template("listings.html", items=items)
    finally:
        session.close() # close the DB session
        
        
def _rss_autofix_all(raw:str) -> str:
    """
    given a comma separated list of URLs, trim and ensure each one ends with 'format=rss'.
    keeps existing query params intact. if URL already has 'format=rss', leave it as-is
    """
    
    fixed = []
    for part in (raw or "").split(","):
        url = part.strip()
        if not url:
            continue
        low = url.lower()
        if "format=rss" not in low:
            # if URL has query params, append with &; else use ?
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}format=rss"
        # remove any hash fragments like #search=...
        url = url.split("#", 1)[0]
        fixed.append(url)
    return ", ".join(fixed)

@app.route("/searches/<int:search_id>/edit", methods=["GET", "POST"])
def edit_search(search_id: int):
    """
    edit an exisitng search, reuses 'search_form.html' with a 'search' object
    auto-fixes RSS URLs to include format=rss and stripes hash fragments
    """
    session = SessionLocal()
    try:
        s = session.query(Search).get(search_id)
        if not s:
            flash("Search not found.", "danger")
            return redirect(url_for("searches_page"))
        
        if request.method == "POST":
            s.name = request.form["name"].strip()
            # auto fix RSS inputs
            s.rss_urls = _rss_autofix_all(request.form["rss_urls"])
            s.keywords = request.form.get("keywords", "").strip()
            s.block_words = request.form.get("block_words", "").strip()
            session.commit()
            flash("Search updated.", "success")
            return redirect(url_for("searches_page"))
        
        # GET -> render form with existing values
        return render_template("search_form.html", search=s)
    finally:
        session.close()

@app.route("/searches/<int:search_id>/toggle", methods=["POST"])
def toggle_search(search_id: int):
    """
    Flip the 'enabled' flag for a search (Enable/Disable).
    """
    session = SessionLocal()
    try:
        s = session.query(Search).get(search_id)
        if not s:
            flash("Search not found.", "danger")
            return redirect(url_for("searches_page"))
        s.enabled = not s.enabled
        session.commit()
        flash(f"{'Enabled' if s.enabled else 'Disabled'} '{s.name}'.", "info")
        return redirect(url_for("searches_page"))
    finally:
        session.close()


@app.route("/searches/<int:search_id>/delete", methods=["POST"])
def delete_search(search_id: int):
    """
    Delete a search. (Does not delete existing listings; those stay in history.)
    """
    session = SessionLocal()
    try:
        s = session.query(Search).get(search_id)
        if not s:
            flash("Search not found.", "danger")
            return redirect(url_for("searches_page"))
        session.delete(s)
        session.commit()
        flash("Search deleted.", "warning")
        return redirect(url_for("searches_page"))
    finally:
        session.close()


if __name__ == "__main__":
    app.run(debug=True, use_reloader=False)
