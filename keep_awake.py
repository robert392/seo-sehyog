"""Open the Streamlit app like a visitor; if it is asleep, press the wake-up button and wait until it loads."""
import os
import sys
import time

from playwright.sync_api import sync_playwright

url = os.environ.get("APP_URL", "").strip()
if not url.startswith("http"):
    sys.exit("Set the APP_URL secret in GitHub (Settings → Secrets and variables → Actions) to your app's address.")

with sync_playwright() as p:
    browser = p.chromium.launch()
    page = browser.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=90_000)
    time.sleep(8)
    wake = page.get_by_role("button", name="Yes, get this app back up!")
    if wake.count():
        print("App was asleep: pressing the wake-up button")
        wake.first.click()
        time.sleep(90)                      # give the app time to start
    else:
        print("App is awake")
    # stay a little so the visit counts as activity
    time.sleep(20)
    print("Title:", page.title())
    browser.close()
