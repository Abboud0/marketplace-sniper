# test_webhook.py
from dotenv import load_dotenv
load_dotenv()

import os, requests
url = os.getenv("DISCORD_WEBHOOK", "")
print("Using webhook:", "set" if url else "NOT SET")
if url:
    r = requests.post(url, json={"content":"Test ping from Marketplace Sniper"}, timeout=10)
    print("Status:", r.status_code, "Body:", r.text[:200])
