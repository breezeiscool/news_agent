"""Company discovery feeds are acquisition channels, not proof of full coverage."""
from pathlib import Path
from urllib.parse import urlencode

import yaml

ROOT = Path(__file__).resolve().parents[2]


def load_bp_config():
    path = ROOT / "config/finance_bp.yaml"
    config = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    registry_path = ROOT / config.get("company_registry", "config/company_watch.yaml")
    registry = yaml.safe_load(registry_path.read_text(encoding="utf-8")) if registry_path.exists() else {}
    return config or {}, registry or {}


def company_feeds(config, registry):
    feeds = [dict(feed) for feed in registry.get("feeds", [])]
    if not config.get("company_discovery", False):
        return feeds
    for index, company in enumerate(registry.get("companies", []), 1):
        english = company.get("language") == "en"
        params = {"q": f'({company["query"]}) when:1d',
                  "hl": "en-US" if english else "zh-CN",
                  "gl": "US" if english else "CN",
                  "ceid": "US:en" if english else "CN:zh-Hans"}
        feeds.append({"id": f"company-discovery-{index:02d}",
                      "name": f'{company["name"]} · 新闻检索',
                      "url": "https://news.google.com/rss/search?" + urlencode(params),
                      "company": company["name"], "tier": "T2", "discovery": True,
                      "max_items": config.get("company_feed_max_items", 40)})
    return feeds


def registry_for_groups(registry, groups):
    """Respect the active audience's keyword list, including OTT and industry-only editions."""
    known = {c["name"]: c for c in registry.get("companies", [])}
    companies = []
    for group in groups:
        if not any(x in (group.get("category") or "") for x in ("公司", "客户", "监控")):
            continue
        name = group.get("display_name") or group.get("group_key")
        aliases = [word if isinstance(word, str) else word.get("word", "")
                   for word in group.get("normal", [])]
        companies.append(known.get(name, {"name": name, "aliases": aliases}))
    return {**registry, "companies": companies}


def discovery_stats(raw_items, feeds, groups):
    active = {c["name"] for c in registry_for_groups({}, groups)["companies"]}
    mapping = {f["id"]: f["company"] for f in feeds if f.get("company") in active}
    by_company = {}
    industry_items = []
    industry_feeds = {f["id"] for f in feeds if f.get("tier") in ("T1", "T2") and not f.get("company")}
    for item in raw_items or []:
        name = mapping.get(item.get("feed_id"))
        if name:
            by_company.setdefault(name, []).append({**item, "source_id": item["feed_id"],
                "source_name": item.get("feed_name", "新闻检索"), "is_rss": True})
        elif item.get("feed_id") in industry_feeds:
            industry_items.append({**item, "source_id": item["feed_id"],
                                   "source_name": item.get("feed_name", "行业订阅"), "is_rss": True})
    stats = [{"word": name, "category": "公司监控", "titles": titles, "count": len(titles)}
             for name, titles in by_company.items()]
    if industry_items:
        stats.append({"word": "行业候选", "category": "行业动态", "titles": industry_items, "count": len(industry_items)})
    return stats

