import datetime
import json
import os
import re
from urllib.parse import quote, urljoin, urlparse
from bs4 import BeautifulSoup
from curl_cffi import requests

BUILTIN_CANDIDATES = [
    {
        "container_selector": "article",
        "link_selector": "h2 a, h3 a, h1 a, .entry-title a, a",
        "summary_selector": ".entry-summary, .excerpt, .summary, p",
    },
    {
        "container_selector": ".post, .type-post, .blog-post",
        "link_selector": "h2 a, h3 a, .entry-title a, a",
        "summary_selector": ".entry-summary, .excerpt, .summary, p",
    },
    {
        "container_selector": ".item, .card, .news-item, .post-item, .article-item",
        "link_selector": "h2 a, h3 a, h4 a, a",
        "summary_selector": "p, .summary, .excerpt, .desc",
    },
    {
        "container_selector": "main li, .content li",
        "link_selector": "a",
        "summary_selector": "p, span",
    },
]

IMPERSONATE_PROFILES = ["chrome124", "chrome120", "safari17_0"]

def smart_get(url, extra_headers=None):
    last_err = None
    for profile in IMPERSONATE_PROFILES:
        try:
            resp = requests.get(
                url,
                impersonate=profile,
                headers=extra_headers or {},
                timeout=12,
            )
            resp.raise_for_status()
            return resp.text
        except Exception as e:
            last_err = e

    relay_url = os.environ.get("CF_RELAY_URL", "").strip().rstrip("/")
    relay_key = os.environ.get("CF_RELAY_KEY", "").strip()
    if relay_url and relay_key:
        proxied = f"{relay_url}/?key={quote(relay_key, safe='')}&url={quote(url, safe='')}"
        resp = requests.get(proxied, timeout=30)
        resp.raise_for_status()
        return resp.text

    raise last_err

def load_saved_selectors():
    if not os.path.exists("selectors.json"):
        return []
    try:
        with open("selectors.json", "r", encoding="utf-8") as f:
            rules = json.load(f)
        return sorted(rules, key=lambda r: r.get("hits", 1), reverse=True)
    except Exception:
        return []

def detect_site_name(soup, fallback_url):
    meta = soup.select_one('meta[property="og:site_name"]')
    raw = (meta.get("content") or "").strip() if meta else ""
    if not raw and soup.title and soup.title.string:
        raw = soup.title.string.strip()
    if raw:
        for sep in [" | ", " — ", " – ", " - "]:
            if sep in raw:
                parts = [p.strip() for p in raw.split(sep) if p.strip()]
                raw = parts[-1] if len(parts) > 1 else parts[0]
                break
        if raw:
            return raw[:60]
    return urlparse(fallback_url).netloc.replace("www.", "")

def slugify(text):
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]
    return (slug or "custom-feed") + ".xml"

def evaluate_rule(soup, base_url, rule):
    matches = []
    seen = set()
    for box in soup.select(rule["container_selector"]):
        link_tag = box if box.name == "a" else box.select_one(rule["link_selector"])
        if not link_tag:
            continue
        href = (link_tag.get("href") or "").strip()
        title = link_tag.get_text(" ", strip=True)
        if not href or href.startswith("#") or len(title) < 8:
            continue
        full_url = urljoin(base_url, href)
        if full_url in seen:
            continue
        seen.add(full_url)
        matches.append({"title": title, "link": full_url})
    return matches

def main():
    target_url = os.environ.get("TARGET_URL", "").strip()
    request_id = os.environ.get("REQUEST_ID", "").strip()

    result = {
        "request_id": request_id,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "ok": False,
        "url": target_url,
    }

    try:
        page_html = smart_get(target_url)
        soup = BeautifulSoup(page_html, "html.parser")
        site_name = detect_site_name(soup, target_url)

        best_rule = None
        best_matches = []
        best_source = "built-in"

        for source_label, pool in [("saved", load_saved_selectors()), ("built-in", BUILTIN_CANDIDATES)]:
            for rule in pool:
                found = evaluate_rule(soup, target_url, rule)
                if len(found) >= 2 and len(found) > len(best_matches):
                    best_matches = found
                    best_rule = rule
                    best_source = source_label
            if source_label == "saved" and len(best_matches) >= 3:
                break

        result["name"] = site_name
        result["output"] = slugify(site_name)

        if best_rule:
            result["ok"] = True
            result["source"] = best_source
            result["count"] = len(best_matches)
            result["container_selector"] = best_rule["container_selector"]
            result["link_selector"] = best_rule["link_selector"]
            result["summary_selector"] = best_rule["summary_selector"]
            result["samples"] = best_matches[:3]
        else:
            result["error"] = "No repeating post pattern matched (page may require JavaScript)."
    except Exception as e:
        result["error"] = str(e).splitlines()[0][:140]

    with open("preview.json", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=2)
        f.write("\n")

if __name__ == "__main__":
    main()
