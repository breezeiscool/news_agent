"""Bounded first-party article reads; extract article text without a paid proxy."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
from urllib.parse import urlsplit

import requests


class ArticleText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = self.skipped = 0
        self.parts = []
        self.description = ""

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "nav", "footer", "header"):
            self.skipped += 1
        if tag in ("article", "main"):
            self.depth += 1
        values = dict(attrs)
        if tag == "meta" and values.get("property", values.get("name", "")) in ("og:description", "description"):
            self.description = values.get("content", "")

    def handle_endtag(self, tag):
        if tag in ("script", "style", "nav", "footer", "header"):
            self.skipped = max(0, self.skipped - 1)
        if tag in ("article", "main"):
            self.depth = max(0, self.depth - 1)

    def handle_data(self, data):
        if self.depth and not self.skipped and data.strip():
            self.parts.append(data.strip())


def enrich_articles(items, budget=12, timeout=8, cache_dir="output/bp_cache/articles"):
    # Avoid spending the whole reading budget on the first company in the list.
    selected, companies = [], set()
    for item in sorted(items, key=lambda i: (not i["company_watch"], -(i.get("priority") or 0))):
        if not item.get("url") or not item.get("time_verified"):
            continue
        if urlsplit(item["url"]).hostname == "news.google.com":
            continue  # An aggregator listing is not the publisher's article body.
        name = next(iter(item["companies"]), "")
        if name and name in companies:
            continue
        selected.append(item)
        companies.add(name)
        if len(selected) >= budget:
            break
    if budget <= 0:
        return

    def read(item):
        url = item["url"]
        path = Path(cache_dir) / (sha256(url.encode()).hexdigest() + ".json")
        try:
            if path.exists():
                value = json.loads(path.read_text(encoding="utf-8"))
            else:
                with requests.get(url, headers={"User-Agent": "Mozilla/5.0 NewsBriefing/1.0"}, timeout=timeout, stream=True) as response:
                    response.raise_for_status()
                    if "html" not in response.headers.get("Content-Type", ""):
                        return
                    body = bytearray()
                    for chunk in response.iter_content(16384):
                        body.extend(chunk)
                        if len(body) >= 1_000_000:
                            break
                    parser = ArticleText()
                    parser.feed(body.decode(response.encoding or "utf-8", errors="replace"))
                    text = "\n".join(parser.parts)
                    # A successful HTTP request alone does not mean article content was obtained.
                    if len(text) < 200 or any(x in text.casefold() for x in ("enable javascript", "access denied", "verify you are human")):
                        return
                    value = {"text": text[:6500], "url": response.url}
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(value, ensure_ascii=False), encoding="utf-8")
            item["article_text"] = value["text"]
            item["article_url"] = value["url"]
        except (requests.RequestException, OSError, ValueError):
            return

    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(read, selected))
