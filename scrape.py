import datetime
import html
import os
import time
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from curl_cffi import requests

FEEDS = [
    {
        "name": "Simon Willison Weblog",
        "url": "https://" + "simonwillison.net/",
        "output": "simon-willison.xml",
        "container_selector": ".entry",
        "link_selector": "h2 a, h3 a",
        "summary_selector": "p",
        "full_text": True,
        "content_selector": ".entry-content, .entry, article, main",
        "max_items": 30,
    },
    {
        "name": "Hacker News Frontpage",
        "url": "https://" + "news." + "https://ycombinator.com",
        "output": "hacker-news.xml",
        "container_selector": ".athing",
        "link_selector": ".titleline a",
        "summary_selector": ".sitebit",
        "full_text": False,
        "max_items": 30,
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
                timeout=30,
            )
            resp.raise_for_status()
            return resp.text
        except Exception as e:
            last_err = e
    raise last_err


def load_existing_items(output_file):
    """Preserve previously scraped items so feeds keep history across runs."""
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
    """Strip scripts/styles/navs and convert relative images/links to absolute URLs."""
    for bad in soup_node.select("script, style, nav, footer, header, aside, form, .share, .related, .comments"):
        bad.decompose()
    for tag in soup_node.find_all(["a", "img"]):
        attr = "href" if tag.name == "a" else "src"
        if tag.get(attr):
            tag[attr] = urljoin(base_url, tag[attr])
    return str(soup_node)


def fetch_full_article(url, content_selector, extra_headers=None):
    try:
        time.sleep(0.8)  # Polite delay to avoid rate limits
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


def fetch_articles(feed):
    page_html = smart_get(feed["url"], feed.get("headers"))
    soup = BeautifulSoup(page_html, "html.parser")
    existing = load_existing_items(feed["output"])

    new_articles = []
    seen_links = set()

    for container in soup.select(feed["container_selector"]):
        link_tag = container.select_one(feed["link_selector"])
        if not link_tag:
            continue

        raw_url = link_tag.get("href", "").strip()
        url = urljoin(feed["url"], raw_url)
        title = link_tag.get_text(" ", strip=True)

        if not raw_url or not title or url in seen_links:
            continue
        seen_links.add(url)

        # Reuse cached full text if we already scraped this URL in an earlier run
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

    # Merge newly seen articles on top of older archived items
    for link, old_item in existing.items():
        if link not in seen_links:
            new_articles.append(old_item)

    return new_articles[: feed.get("max_items", 30)]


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
    tree.write(feed["output"], encoding="utf-8", xml_declaration=True)


if __name__ == "__main__":
    for feed in FEEDS:
        try:
            items = fetch_articles(feed)
            if items:
                build_rss(feed, items)
                print(f"[OK] Saved {len(items)} items to {feed['output']}")
            else:
                print(f"[WARN] No articles matched for {feed['name']}")
        except Exception as e:
            print(f"[ERROR] Failed {feed['name']}: {e}")
