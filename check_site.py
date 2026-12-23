import datetime
import json
import sys
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from scrape import (
    detect_selectors,
    detect_site_name,
    find_native_feed,
    load_native_feeds,
    save_native_feeds,
    smart_get,
)


def normalize_url(raw_url: str) -> str:
    url = raw_url.strip()
    if not url.startswith(("http://", "https://")):
        url = f"https://{url}"
    return url


def make_site_key(url: str) -> str:
    parsed = urlparse(url)
    host = parsed.netloc.lower().removeprefix("www.")
    path = parsed.path.rstrip("/")
    return f"{host}{path}" if path else host


def check_site(raw_url: str, extra_headers=None) -> dict:
    site_url = normalize_url(raw_url)
    page_html = smart_get(site_url, extra_headers)
    soup = BeautifulSoup(page_html, "html.parser")
    site_name = detect_site_name(soup, site_url)

    native_url = find_native_feed(soup, site_url, extra_headers)
    if native_url:
        registry = load_native_feeds()
        key = make_site_key(site_url)
        registry[key] = {
            "name": site_name,
            "site_url": site_url,
            "feed_url": native_url,
            "checked_at": datetime.datetime.now(datetime.timezone.utc).strftime(
                "%Y-%m-%d %H:%M UTC"
            ),
        }
        save_native_feeds(registry)
        print(f"[NATIVE] {site_name} -> {native_url}")
        return {
            "mode": "native",
            "key": key,
            "name": site_name,
            "site_url": site_url,
            "feed_url": native_url,
        }

    print(f"[NO NATIVE] Continuing site check for {site_url}")
    rule = detect_selectors(soup, site_url)
    return {
        "mode": "scrape",
        "name": site_name,
        "site_url": site_url,
        "selectors": rule,
    }


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python check_site.py <site_url>")
        sys.exit(1)

    result = check_site(sys.argv[1])
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["mode"] == "scrape":
        sys.exit(2)
