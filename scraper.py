"""Step 1 - Scrape support.optisigns.com (Zendesk Help Center) => clean Markdown.

Uses the public Zendesk Help Center API, so we get only the article body
(no header/nav/footer/ads to strip), then normalises the HTML and converts it
to Markdown.

Usage:
    python scraper.py                 # scrape all articles into ./articles
    python scraper.py --limit 40      # scrape only the 40 most recent
    python scraper.py --out data/md
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import time
from pathlib import Path
from urllib.parse import urlparse

import requests
from bs4 import BeautifulSoup, Comment
from markdownify import MarkdownConverter

BASE_URL = "https://support.optisigns.com"
API_URL = f"{BASE_URL}/api/v2/help_center/en-us/articles.json"
PER_PAGE = 100

log = logging.getLogger("scraper")


# --------------------------------------------------------------------------- #
# Fetch
# --------------------------------------------------------------------------- #
def fetch_articles(limit: int | None = None, session: requests.Session | None = None) -> list[dict]:
    """Return published articles from the Zendesk API (newest first), following pagination."""
    session = session or requests.Session()
    url: str | None = f"{API_URL}?per_page={PER_PAGE}&sort_by=updated_at&sort_order=desc"
    articles: list[dict] = []

    while url:
        for attempt in range(3):
            try:
                resp = session.get(url, timeout=30)
                if resp.status_code == 429:  # rate limited
                    wait = int(resp.headers.get("Retry-After", 5))
                    log.warning("Rate limited, sleeping %ss", wait)
                    time.sleep(wait)
                    continue
                resp.raise_for_status()
                break
            except requests.RequestException as exc:
                if attempt == 2:
                    raise
                log.warning("Request failed (%s), retrying...", exc)
                time.sleep(2 ** attempt)

        data = resp.json()
        articles.extend(a for a in data["articles"] if not a.get("draft") and a.get("body"))
        log.info("Fetched %d/%d articles", len(articles), data.get("count", 0))

        if limit and len(articles) >= limit:
            return articles[:limit]
        url = data.get("next_page")

    return articles


# --------------------------------------------------------------------------- #
# Clean + convert
# --------------------------------------------------------------------------- #
class _Converter(MarkdownConverter):
    """markdownify tweaks: keep language on fenced code blocks."""

    def convert_pre(self, el, text, *args, **kwargs):
        if not text:
            return ""
        code = el.find("code")
        lang = ""
        classes = (code.get("class") if code else el.get("class")) or []
        for c in classes:
            m = re.match(r"(?:language|lang)-(\w+)", c)
            if m:
                lang = m.group(1)
        body = el.get_text().strip("\n")
        return f"\n\n```{lang}\n{body}\n```\n\n"


def clean_html(html: str) -> BeautifulSoup:
    """Strip noise that would pollute the Markdown (styles, scripts, empty anchors...)."""
    soup = BeautifulSoup(html, "html.parser")

    for c in soup.find_all(string=lambda s: isinstance(s, Comment)):
        c.extract()
    for tag in soup(["script", "style", "noscript", "form", "button", "nav", "footer"]):
        tag.decompose()

    # Embedded videos (YouTube/Vimeo/Wistia) -> plain link so the info isn't lost.
    for iframe in soup.find_all("iframe"):
        src = iframe.get("src", "")
        if src:
            if src.startswith("//"):
                src = "https:" + src
            a = soup.new_tag("a", href=src)
            a.string = "Embedded video"
            p = soup.new_tag("p")
            p.append(a)
            iframe.replace_with(p)
        else:
            iframe.decompose()

    # Empty anchor targets like <a name="X"></a> just add noise.
    for a in soup.find_all("a"):
        if not a.get("href") and not a.get_text(strip=True) and not a.find("img"):
            a.decompose()

    # Zendesk "callout" boxes (TIP/NOTE/WARNING) are single-column tables ->
    # render them as blockquotes instead of awkward 1-column Markdown tables.
    for table in soup.find_all("table"):
        rows = table.find_all("tr")
        if rows and all(len(r.find_all(["td", "th"], recursive=False)) <= 1 for r in rows):
            quote = soup.new_tag("blockquote")
            for cell in table.find_all(["td", "th"]):
                for child in list(cell.contents):
                    quote.append(child)
                quote.append(soup.new_tag("br"))
            table.replace_with(quote)

    # Unwrap purely presentational wrappers.
    for tag in soup.find_all(["span", "font", "u"]):
        tag.unwrap()

    # Drop presentational attributes (keep href/src/alt/title).
    keep = {"href", "src", "alt", "title", "class", "colspan", "rowspan"}
    for tag in soup.find_all(True):
        tag.attrs = {k: v for k, v in tag.attrs.items() if k in keep}

    return soup


def html_to_markdown(html: str) -> str:
    soup = clean_html(html)
    md = _Converter(heading_style="ATX", bullets="-", strip=["div"]).convert_soup(soup)
    md = md.replace("\u00a0", " ")
    md = re.sub(r"[ \t]+\n", "\n", md)          # trailing whitespace
    md = re.sub(r"(\n>)+\n", "\n>\n", md)       # collapse empty blockquote lines
    md = re.sub(r"\n{3,}", "\n\n", md)          # collapse blank lines
    return md.strip() + "\n"


def slug_for(article: dict) -> str:
    """Stable, unique slug: '<id>-<title-slug>' taken from the article URL."""
    tail = urlparse(article["html_url"]).path.rstrip("/").split("/")[-1]
    slug = re.sub(r"[^a-z0-9-]+", "-", tail.lower()).strip("-")
    return slug or str(article["id"])


def build_document(article: dict) -> str:
    body = html_to_markdown(article["body"])
    return (
        f"# {article['title'].strip()}\n\n"
        f"Article URL: {article['html_url']}\n"
        f"Last updated: {article['updated_at']}\n\n"
        f"{body}"
    )


# --------------------------------------------------------------------------- #
# Save
# --------------------------------------------------------------------------- #
def scrape(out_dir: Path, limit: int | None = None) -> list[dict]:
    """Scrape articles to `out_dir/<slug>.md`; returns manifest entries."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = []
    for article in fetch_articles(limit=limit):
        doc = build_document(article)
        slug = slug_for(article)
        path = out_dir / f"{slug}.md"
        path.write_text(doc, encoding="utf-8")
        manifest.append({
            "id": article["id"],
            "slug": slug,
            "file": path.name,
            "url": article["html_url"],
            "updated_at": article["updated_at"],
            "sha256": hashlib.sha256(doc.encode("utf-8")).hexdigest(),
        })
    (out_dir / "_manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    log.info("Saved %d articles to %s", len(manifest), out_dir)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", default="articles", help="output directory (default: articles)")
    parser.add_argument("--limit", type=int, default=None, help="max number of articles")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    scrape(Path(args.out), args.limit)


if __name__ == "__main__":
    main()
