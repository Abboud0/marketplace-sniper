"""
Craigslist Scraper Module
-------------------------
This file provides functions to:
1. Build a Craigslist search URL based on region, category, and filters.
2. Scrape results from Craigslist search pages (HTML parsing).
3. Return structured Python dicts for each listing.

Example usage:
    from scrapers.craigslist import build_search_url, scrape_craigslist_search

    url = build_search_url(region="jacksonville", category="sss", query="xbox")
    for item in scrape_craigslist_search(url, max_pages=2):
        print(item)
"""

import os
import re
import time
import random
from datetime import datetime, timezone
from urllib.parse import urlencode, urljoin, urlparse, parse_qs

import requests
from bs4 import BeautifulSoup

# ---------- Settings ----------
# These are global settings used by the scraper.

HEADERS = {
    # user agent: tells craigslist on what browser are the user is using.
    # if that is not included, craigslist might block your browser.
    "User-Agent": os.getenv(
        "SCRAPER_UA"
        "Mozilla/5.0 (Windows NT 10.0; Win 64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    )
}

PAGE_SIZE = 120 # craigslist shows 120 results
REQUEST_DELAY = (1.0, 2.5) # random wait delay (in secs)

# ---------- Helper Functions ----------
def _normalize_price(text: str | None) -> int | None:
    """
    Convert a price listing string like "$1,200" into an integer like "1200".
    Return none is no price is found (free)
    """
    if not text:
        return None
    
    m = re.search(r"\$?\s*([0-9][0-9,]*)", text) # regex to find numbers
    return int(m.group(1).replace(",", "")) if m else None

def _extract_pid(tag, href: str | None = None) -> str | None:
    # 1) try attributes
    for attr in ("data-id", "data-pid"):
        if tag.has_attr(attr):
            return str(tag[attr])

    # 2) try pid query param in link
    a = tag.select_one("a")
    link = href or (a["href"] if (a and a.has_attr("href")) else None)
    if link:
        # /.../7876780400.html  ->  7876780400
        m = re.search(r"/(\d{6,})\.html", link)
        if m:
            return m.group(1)

        # ?pid=1234567890 fallback
        q = parse_qs(urlparse(link).query)
        if "pid" in q and q["pid"]:
            return q["pid"][0]

    return None

def _parse_result_li(li, base_url: str):
    # ----- anchor / title / url -----
    a = (
        li.select_one("a.titlestring")
        or li.select_one("a.cl-app-anchor")
        or li.select_one("a.result-title")
        or li.select_one("a")
    )
    raw_title = (a.get_text(strip=True) if a else "").strip()
    href = a["href"] if (a and a.has_attr("href")) else None
    url = urljoin(base_url, href) if href else None

    # ----- "official" price selector first -----
    price_el = li.select_one("span.price") or li.select_one("span.result-price")
    price = _normalize_price(price_el.get_text(strip=True) if price_el else None)

    # ----- "official" location selector first -----
    hood_el = (
        li.select_one("span.neighborhood")
        or li.select_one(".result-hood")
        or li.select_one("span.l2 small")
        or li.select_one("span.result-meta > span.location")
    )
    location = hood_el.get_text(strip=True).strip("()") if hood_el else None

    # ----- fallbacks when CL inlines everything into the title -----
    # Many categories now render like: "Title$123Someplace"
    full_text = " ".join(li.stripped_strings)

    # Fallback price from title/full_text
    if price is None:
        # look for first $123, $1,234 etc.
        m_price = re.search(r"\$\s*([0-9][0-9,]*)", raw_title) or re.search(r"\$\s*([0-9][0-9,]*)", full_text)
        if m_price:
            try:
                price = int(m_price.group(1).replace(",", ""))
            except Exception:
                price = None

    # Fallback location if it’s glued after price in the title (e.g., "...$200Jacksonville")
    if location is None and raw_title:
        # split on the *last* price occurrence so we capture any trailing neighborhood
        m_tail = re.search(r"(.*?)(\$\s*[0-9][0-9,]*)([A-Za-z].*)$", raw_title)
        if m_tail:
            # title (clean) is group(1). strip whitespace and dangling hyphens.
            title_clean = m_tail.group(1).strip(" -•|")
            tail_text = m_tail.group(3).strip()
            # keep short, human-looking locations (avoid swallowing more title)
            if 2 <= len(tail_text) <= 40 and re.search(r"[A-Za-z]", tail_text):
                location = tail_text
            if title_clean:
                raw_title = title_clean

    # If the "official" title node was empty but we have text, use a safer cleaned title
    title = raw_title

    # ----- post date -----
    time_el = li.select_one("time") or li.select_one("time.result-date")
    if time_el and time_el.has_attr("datetime"):
        try:
            post_date = datetime.fromisoformat(time_el["datetime"].replace("Z", "+00:00"))
        except Exception:
            post_date = None
    else:
        post_date = None

    # ----- pid with URL fallback -----
    pid = _extract_pid(li, href)

    return {
        "pid": pid,
        "title": title,
        "url": url,
        "price": price,
        "location": location,
        "post_date": post_date or datetime.now(timezone.utc),
    }

    
# ---------- Public API (the functions you’ll use) ----------
def build_search_url(
    region: str,
    category: str,
    query: str = "",
    min_price: int | None = None,
    max_price: int | None = None,
    has_image: bool = True,
    posted_today: bool = False,
    scheme: str = "https",
) -> str:
    """
    Build a Craigslist search URL.
    - region: Craigslist subdomain (e.g., "jacksonville")
    - category: section (e.g., "sss" = for-sale, "cta" = cars+trucks)
    - query: keyword search (e.g., "ps5")
    - min_price / max_price: price filters
    - has_image: only show listings with images
    - posted_today: only show today's posts

    Returns a ready-to-use URL.
    Example:
        https://jacksonville.craigslist.org/search/sss?query=ps5&min_price=100
    """
    base = f"{scheme}://{region}.craigslist.org/search/{category}"
    params = {}
    if query:
        params["query"] = query
    if min_price is not None:
        params["min_price"] = str(min_price)
    if max_price is not None:
        params["max_price"] = str(max_price)
    if has_image:
        params["hasPic"] = "1"
    if posted_today:
        params["postedToday"] = "1"
        
    return f"{base}?{urlencode(params)}" if params else base

def scrape_craigslist_search(search_url: str, max_pages: int = 3):
    """
    Scrape search results from Craigslist.
    - search_url: URL built by build_search_url()
    - max_pages: how many pages of results to scrape (each page = 120 listings)

    Yields one dictionary per listing.
    """
    # extract base (like https://jacksonville.craigslist.org)
    parsed = urlparse(search_url)
    base_url = f"{parsed.scheme}://{parsed.netloc}"
    
    for page_idx in range(max_pages):
        # Craigslist uses the 's=' parameter for pagination (offset)
        offset = page_idx * PAGE_SIZE
        page_url = f"{search_url}&s={offset}" if "?" in search_url else f"{search_url}?s={offset}"
        
        # send the HTTP request
        resp = requests.get(page_url, headers=HEADERS, timeout=15)
        resp.raise_for_status() # raise error if request failed
        
        # parse the HTML
        soup = BeautifulSoup(resp.text, "lxml")
        
        # results are inside <li> elements (different classes depending CL version)
        lis = soup.select("li.result-row") or soup.select("li.cl-static-search-result")
        
        # stop if no results are found
        if not lis:
            break
        
        # yield each parsed listing
        for li in lis:
            yield _parse_result_li(li, base_url)
            
        # wait a random delay before next page (avoid getting blocked)
        time.sleep(random.uniform(*REQUEST_DELAY))