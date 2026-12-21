import datetime
import html
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
from bs4 import BeautifulSoup
from curl_cffi import requests

FEEDS = [
    {
        "name": "Bureau of Immigration Philippines - Press Releases",
        "url": "https://immigration.gov.ph",
        "output": "bi-press.xml",
        "container_selector": "article, .post, .type-post, .entry",
        "link_selector": "h2 a, h3 a, .entry-title a, a[rel='bookmark']",
        "summary_selector": ".entry-summary, .entry-content, p",
    },
    {
        "name": "Simon Willison Weblog (Test)",
        "url": "https://simonwillison.net",
        "output": "test-blog.xml",
        "container_selector": ".entry",
        "link_selector": "h2 a, h3 a",
        "summary_selector": "p",
    },
    {
        "name": "Hacker News Frontpage (Test)",
        "url": "https://ycombinator.com",
        "output": "test-hn.xml",
        "container_selector": "tr.athing",
        "link_selector": ".titleline > a",
        "summary_selector": ".sitebit",
    },

]

def fetch_articles(feed):
    response = requests.get(feed["url"], impersonate="chrome120", timeout=30)
    response.raise_for_status()

    soup = BeautifulSoup(response.text, "html.parser")
    articles = []
    seen_links = set()

    for container in soup.select(feed["container_selector"]):
        link_tag = container.select_one(feed["link_selector"])
        if not link_tag:
            continue

        raw_url = link_tag.get("href", "").strip()
        url = urljoin(feed["url"], raw_url)
        title = link_tag.get_text(strip=True)

        if not raw_url or not title or url in seen_links:
            continue
        seen_links.add(url)

        excerpt_tag = container.select_one(feed["summary_selector"])
        summary = excerpt_tag.get_text(" ", strip=True) if excerpt_tag else title

        time_tag = container.select_one("time[datetime]")
        pub_date = None
        if time_tag and time_tag.get("datetime"):
            try:
                dt = datetime.datetime.fromisoformat(time_tag["datetime"].replace("Z", "+00:00"))
                pub_date = dt.strftime("%a, %d %b %Y %H:%M:%S %z")
            except ValueError:
                pass

        articles.append({
            "title": title,
            "link": url,
            "description": summary,
            "pubDate": pub_date
        })

    return articles[:25]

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
        if item["pubDate"]:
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
