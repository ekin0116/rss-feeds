import datetime
import html
import json
import os
import time
from urllib.parse import quote, urljoin
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from curl_cffi import requests

with open("feeds.json", "r", encoding="utf-8") as f:
    FEEDS = json.load(f)

IMPERSONATE_PROFILES = ["chrome124", "chrome120", "safari17_0"]

FEEDS_DIR = "feeds"

AUTO_CANDIDATES = [
    {
        "container_selector": ".entry",
        "link_selector": "h2 a, h3 a, a",
        "summary_selector": "p",
    },
    {
        "container_selector": ".athing",
        "link_selector": ".titleline a",
        "summary_selector": ".sitebit",
    },
    {
        "container_selector": ".story",
        "link_selector": ".u-url",
        "summary_selector": ".domain",
    },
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

def needs_auto(value):
    return not value or str(value).strip().lower() == "auto"

def load_saved_selectors():
    if not os.path.exists("selectors.json"):
        return []
    try:
        with open("selectors.json", "r", encoding="utf-8") as f:
            rules = json.load(f)
        return sorted(rules, key=lambda r: r.get("hits", 1), reverse=True)
    except Exception:
        return []

NATIVE_FEEDS_FILE = "native_feeds.json"

FEED_LINK_TYPES = (
    "application/rss+xml",
    "application/atom+xml",
    "application/feed+json",
    "application/json",
)

COMMON_FEED_PATHS = (
    "/feed/",
    "/feed",
    "/rss.xml",
    "/rss",
    "/atom.xml",
    "/index.xml",
    "/feed.xml",
    "/?feed=rss2",
)


def load_native_feeds():
    if not os.path.exists(NATIVE_FEEDS_FILE):
        return {}
    try:
        with open(NATIVE_FEEDS_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_native_feeds(registry):
    with open(NATIVE_FEEDS_FILE, "w", encoding="utf-8") as f:
        json.dump(registry, f, indent=2, ensure_ascii=False, sort_keys=True)
        f.write("\n")


def looks_like_feed_body(body):
    head = (body or "").lstrip()[:400].lower()
    return (
        head.startswith("<?xml")
        or "<rss" in head
        or "<feed" in head
        or "jsonfeed.org" in head
    )


def find_native_feed(soup, base_url, extra_headers=None):
    candidates = []
    for tag in soup.select('link[rel~="alternate"][href]'):
        link_type = (tag.get("type") or "").lower()
        if any(ft in link_type for ft in FEED_LINK_TYPES):
            candidates.append(urljoin(base_url, tag["href"].strip()))

    for path in COMMON_FEED_PATHS:
        candidates.append(urljoin(base_url, path))

    seen = set()
    for candidate in candidates:
        if candidate in seen:
            continue
        seen.add(candidate)
        try:
            body = smart_get(candidate, extra_headers)
            if looks_like_feed_body(body):
                return candidate
        except Exception:
            continue
    return None


def load_previous_status():
    if not os.path.exists("status.json"):
        return {}
    try:
        with open("status.json", "r", encoding="utf-8") as f:
            return json.load(f).get("feeds", {})
    except Exception:
        return {}

def record_native_feed(feed, soup, registry, prev_status=None):
    key = feed["output"]
    existing = registry.get(key)
    if existing and existing.get("site_url") == feed["url"]:
        return existing.get("feed_url")

    prev_entry = (prev_status or {}).get(key, {})
    if prev_entry.get("native_checked") and prev_entry.get("site_url") == feed["url"]:
        return None

    native_url = find_native_feed(soup, feed["url"], feed.get("headers"))
    if native_url:
        registry[key] = {
            "name": feed.get("name") or key,
            "site_url": feed["url"],
            "feed_url": native_url,
            "checked_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        }
        print(f"[NATIVE] Found {key} -> {native_url}")
    return native_url

def detect_site_name(soup, fallback_url):
    meta = soup.select_one('meta[property="og:site_name"], meta[property="og:title"]')
    raw = (meta.get("content") or "").strip() if meta else ""
    if not raw and soup.title and soup.title.string:
        raw = soup.title.string.strip()
    if raw:
        for sep in [" | ", " — ", " – ", " - "]:
            if sep in raw:
                raw = raw.split(sep)[0].strip()
                break
        if raw:
            return raw[:60]
    return fallback_url

def detect_selectors(soup, base_url):
    best_rule = None
    best_score = 0

    for rule in load_saved_selectors() + AUTO_CANDIDATES:
        containers = soup.select(rule["container_selector"])
        seen = set()
        for box in containers:
            link_tag = box if box.name == "a" else box.select_one(rule["link_selector"])
            if not link_tag:
                continue
            href = (link_tag.get("href") or "").strip()
            title = link_tag.get_text(" ", strip=True)
            if not href or href.startswith("#") or len(title) < 8:
                continue
            full_url = urljoin(base_url, href)
            if full_url not in seen:
                seen.add(full_url)

        if len(seen) >= 2 and len(seen) > best_score:
            best_score = len(seen)
            best_rule = rule

    return best_rule

def load_existing_items(output_file):
    existing = {}
    if not os.path.exists(output_file):
        return existing
    try:
        tree = ET.parse(output_file)
        for item in tree.findall("./channel/item"):
            link = (item.findtext("link") or "").strip()
            if not link:
                continue
            existing[link] = {
                "title": item.findtext("title") or link,
                "link": link,
                "description": item.findtext("description") or "",
                "pubDate": item.findtext("pubDate"),
            }
    except Exception:
        pass
    return existing


def clean_article_html(soup_node, base_url):
    for bad in soup_node.select("script, style, nav, footer, header, aside, form, .share, .related, .comments"):
        bad.decompose()
    for tag in soup_node.find_all(["a", "img"]):
        attr = "href" if tag.name == "a" else "src"
        if tag.get(attr):
            tag[attr] = urljoin(base_url, tag[attr])
    return str(soup_node)


def fetch_full_article(url, content_selector, extra_headers=None):
    try:
        time.sleep(0.8)
        page_html = smart_get(url, extra_headers)
        soup = BeautifulSoup(page_html, "html.parser")
        body = soup.select_one(content_selector) or soup.find("article") or soup.find("main")
        if body:
            return clean_article_html(body, url)
    except Exception:
        pass
    return None


def extract_pub_date(container):
    time_tag = container.select_one("time[datetime]")
    if time_tag and time_tag.get("datetime"):
        raw = time_tag["datetime"].strip().replace("Z", "+00:00")
        try:
            dt = datetime.datetime.fromisoformat(raw)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=datetime.timezone.utc)
            return dt.strftime("%a, %d %b %Y %H:%M:%S %z")
        except ValueError:
            pass
    return None


def fetch_articles(feed, native_registry=None, prev_status=None):
    page_html = smart_get(feed["url"], feed.get("headers"))
    soup = BeautifulSoup(page_html, "html.parser")
    xml_path = os.path.join(FEEDS_DIR, feed["output"])
    existing = load_existing_items(xml_path)
    detected_now = False

    if needs_auto(feed.get("name")):
        feed["name"] = detect_site_name(soup, feed["url"])
        detected_now = True

    if native_registry is not None:
        native_url = record_native_feed(feed, soup, native_registry, prev_status)
        if native_url:
            return [], detected_now, native_url

    if feed.get("single_page_mode"):
        body = soup.select_one(feed.get("content_selector", "main, body"))
        if not body:
            return [], False, None
        text = body.get_text("\n", strip=True)
        issued_line = next((line for line in text.splitlines() if "Issued at:" in line), "")
        title = f"{feed['name']} ({issued_line})" if issued_line else f"{feed['name']} ({datetime.date.today()})"
        unique_link = f"{feed['url']}#{issued_line.replace(' ', '_') or datetime.date.today()}"

        if unique_link in existing:
            return list(existing.values())[: feed.get("max_items", 14)], False, None

        cleaned_html = clean_article_html(body, feed["url"])
        new_entry = [{
            "title": title,
            "link": unique_link,
            "description": cleaned_html,
            "pubDate": datetime.datetime.now(datetime.timezone.utc).strftime("%a, %d %b %Y %H:%M:%S +0000"),
        }]
        return (new_entry + list(existing.values()))[: feed.get("max_items", 14)], False, None

    if (
        needs_auto(feed.get("container_selector"))
        or needs_auto(feed.get("link_selector"))
        or needs_auto(feed.get("summary_selector"))
    ):
        found = detect_selectors(soup, feed["url"])
        if found:
            feed["container_selector"] = found["container_selector"]
            feed["link_selector"] = found["link_selector"]
            feed["summary_selector"] = found["summary_selector"]
            detected_now = True
        else:
            return [], False, None

    new_articles = []
    seen_links = set()

    for container in soup.select(feed["container_selector"]):
        link_tag = container if container.name == "a" else container.select_one(feed["link_selector"])
        if not link_tag:
            continue

        raw_url = link_tag.get("href", "").strip()
        url = urljoin(feed["url"], raw_url)
        title = link_tag.get_text(" ", strip=True)

        if not raw_url or not title or url in seen_links:
            continue
        seen_links.add(url)

        if url in existing and existing[url].get("description"):
            new_articles.append(existing[url])
            continue

        excerpt_tag = container.select_one(feed.get("summary_selector", "p"))
        summary = excerpt_tag.get_text(" ", strip=True) if excerpt_tag else title

        full_html = None
        if feed.get("full_text"):
            full_html = fetch_full_article(
                url,
                feed.get("content_selector", "article, .entry-content, .post-content, main"),
                feed.get("headers"),
            )

        pub_date = extract_pub_date(container) or datetime.datetime.now(datetime.timezone.utc).strftime(
            "%a, %d %b %Y %H:%M:%S +0000"
        )

        new_articles.append({
            "title": title,
            "link": url,
            "description": full_html if full_html else summary,
            "pubDate": pub_date,
        })

    for link, old_item in existing.items():
        if link not in seen_links:
            new_articles.append(old_item)

    return new_articles[: feed.get("max_items", 30)], detected_now, None

def build_rss(feed, articles):
    rss = ET.Element("rss", version="2.0")
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = feed["name"]
    ET.SubElement(channel, "link").text = feed["url"]
    ET.SubElement(channel, "description").text = f"Automated RSS feed for {feed['name']}"
    ET.SubElement(channel, "lastBuildDate").text = datetime.datetime.now(datetime.timezone.utc).strftime(
        "%a, %d %b %Y %H:%M:%S +0000"
    )

    for item in articles:
        entry = ET.SubElement(channel, "item")
        ET.SubElement(entry, "title").text = html.unescape(item["title"])
        ET.SubElement(entry, "link").text = item["link"]
        ET.SubElement(entry, "guid").text = item["link"]
        ET.SubElement(entry, "description").text = html.unescape(item["description"])
        if item.get("pubDate"):
            ET.SubElement(entry, "pubDate").text = item["pubDate"]

    tree = ET.ElementTree(rss)
    ET.indent(tree, space="  ")
    os.makedirs(FEEDS_DIR, exist_ok=True)
    tree.write(os.path.join(FEEDS_DIR, feed["output"]), encoding="utf-8", xml_declaration=True)

if __name__ == "__main__":
    prev_status = load_previous_status()
    status_report = {
        "last_run": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "feeds": {},
    }
    feeds_changed = False
    native_registry = load_native_feeds()
    native_before = json.dumps(native_registry, sort_keys=True)

    for feed in FEEDS:
        out = feed["output"]
        try:
            items, detected_now, native_url = fetch_articles(feed, native_registry, prev_status)
            if detected_now:
                feeds_changed = True
            if native_url:
                print(f"[SKIP] Native RSS available for {feed['name']}: {native_url}")
                status_report["feeds"][out] = {
                    "ok": True,
                    "site_url": feed["url"],
                    "native_checked": True,
                    "native_rss": native_url,
                    "message": f"NATIVE RSS (skipped XML): {native_url}",
                }
            elif items:
                build_rss(feed, items)
                print(f"[OK] Saved {len(items)} items to {out}")
                note = f"OK ({len(items)} items)"
                if detected_now:
                    note += f" - auto-saved selector: {feed['container_selector']}"
                status_report["feeds"][out] = {
                    "ok": True,
                    "site_url": feed["url"],
                    "native_checked": True,
                    "message": note,
                }
            else:
                print(f"[WARN] No articles matched for {feed['name']}")
                status_report["feeds"][out] = {
                    "ok": False,
                    "site_url": feed["url"],
                    "native_checked": True,
                    "message": "WARN: 0 articles matched (auto-detect failed; set selectors manually)",
                }
        except Exception as e:
            err_msg = str(e).splitlines()[0][:120]
            print(f"[ERROR] Failed {feed['name']}: {err_msg}")
            status_report["feeds"][out] = {
                "ok": False,
                "site_url": feed["url"],
                "message": f"ERROR: {err_msg}",
            }

    if feeds_changed:
        with open("feeds.json", "w", encoding="utf-8") as f:
            json.dump(FEEDS, f, indent=2)
            f.write("\n")

    if json.dumps(native_registry, sort_keys=True) != native_before:
        save_native_feeds(native_registry)

    with open("status.json", "w", encoding="utf-8") as sf:
        json.dump(status_report, sf, indent=2)
