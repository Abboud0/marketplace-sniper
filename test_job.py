"""
Run this to execute the job once without Flask's reloader.
"""
from dotenv import load_dotenv
load_dotenv()
from jobs.craigslist_job import run_craigslist_job_for_search

# Use a real Search.id that exists in your DB
run_craigslist_job_for_search(search_id=1, max_items_per_url=30)
