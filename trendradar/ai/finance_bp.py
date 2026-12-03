"""One evidence-backed event ledger for the web report and the short email.

Company recall and reading priority are deliberately independent. A failed AI
batch leaves a visible pending record; it never means that a company has no news.
"""
from datetime import datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from trendradar.ai.client import AIClient
from trendradar.ai.curation import _canonical_url, _norm_title, _score_once, _cluster_with_ai, _SCORE_PROMPT
from trendradar.ai.prompt_loader import load_prompt_template

LEVELS = ("AI 芯片及硬件", "云基础设施", "大模型厂商", "AI 应用")
FACT_CATEGORIES = ("需求与预算", "订单与合作", "产能与交付", "价格与成本", "财报与回款", "人事与监管", "产品与技术", "市场交易")
EDITORIAL_POLICY = "facts-only-v1"


def _validate_fact_items(raw, members):
    """Require a verbatim evidence span from the cited article, not just an AI citation.

    This is a provenance check, not a claim that a publisher or a translation is
    independently verified. Fields without literal support are left blank.
    """
    articles = {m["id"]: m for m in members}
    result = []
    for item in raw if isinstance(raw, list) else []:
        if not isinstance(item, dict) or type(item.get("article_id")) is not int:
            continue
        article = articles.get(item["article_id"])
        quote, statement = item.get("quote"), item.get("statement")
        if (not article or item.get("category") not in FACT_CATEGORIES or
                not isinstance(quote, str) or not quote.strip() or
                not isinstance(statement, str) or not statement.strip()):
            continue
        # Compare each evidence field separately: no synthetic cross-field quotes.
        compact = lambda s: re.sub(r"\s+", "", s)
        field = next((k for k in ("article_text", "summary", "title")
                      if compact(quote) in compact(str(article.get(k) or ""))), None)
        if not field:
            continue
        def supported(value):
            if not isinstance(value, str) or not value.strip():
                return ""
            value = value.strip()
            needle = compact(value)
            # Do not accept 1 as evidence for 10, or USD as evidence for USDT.
            left = r"(?<![\d.,])" if needle[0].isdigit() else r"(?<![a-zA-Z])" if needle[0].isascii() and needle[0].isalpha() else ""
            right = r"(?![\d.,])" if needle[-1].isdigit() else r"(?![a-zA-Z])" if needle[-1].isascii() and needle[-1].isalpha() else ""
            # Preserve whitespace for word boundaries in phrases such as Q4
            # and 'plans'; the quote itself has already passed span validation.
            haystack = " ".join(quote.split())
            pattern = re.escape(" ".join(value.split()))
            return value if re.search(left + pattern + right, haystack) else ""
        details = {k: supported(item.get(k)) for k in ("period", "stage", "amount", "unit", "measurement")}
        result.append({"category": item["category"], "statement": statement.strip(),
                       "quote": quote.strip(), "article_id": item["article_id"], **details,
                       "reported_at": article.get("time", ""),
                       "time_basis": (article.get("sources") or [{}])[0].get("time_basis", "记录时间"),
                       "evidence_field": field,
                       "sources": (article.get("summary_sources", article.get("sources", [])) if field == "summary"
                                   else article.get("sources", [])[:1] if field == "article_text"
                                   else article.get("sources", []))})
    return result[:4]


def _company(category):
    return any(word in (category or "") for word in ("公司", "客户", "监控"))


def _matches(text, alias):
    if re.fullmatch(r"[a-zA-Z0-9 .&'-]+", alias):
        return bool(re.search(r"(?<![a-z0-9])" + re.escape(alias.casefold()) + r"(?![a-z0-9])", text.casefold()))
    return alias.casefold() in text.casefold()


def _stamp(value, now, date=""):
    if not value:
        return None
    text = str(value).strip()
    try:
        if re.fullmatch(r"\d{2}[:-]\d{2}", text):
            text = f'{date or now.date().isoformat()}T{text.replace("-", ":")}:00'
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
        return parsed.astimezone(now.tzinfo)
    except (TypeError, ValueError):
        return None


def report_window(now, evening=False):
    if now.tzinfo is None:
        now = now.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
    start = now.replace(hour=8, minute=0, second=0, microsecond=0) if evening else now - timedelta(hours=24)
    return {"start": start.isoformat(), "end": now.isoformat(), "edition": "evening" if evening else "morning",
            "label": "当日 08:00 至今 · 行业晚报" if evening else "过去 24 小时 · 晨报",
            "time_note": "RSS 按发布时间；热榜按首次观察时间，不能据此认定新闻发生时间。时间不明的材料另列待核。"}


def collect_articles(stats, rss_stats, registry, window, industry_limit=120):
    """Keep all company candidates. Deduplicate exact titles/URLs, never fuzzy facts."""
    now = datetime.fromisoformat(window["end"])
    start = datetime.fromisoformat(window["start"])
    by_url, by_title, records = {}, {}, []
    excluded_time = 0
    names = {entry["name"]: entry.get("aliases", []) for entry in registry.get("companies", [])}
    bare_names = {_norm_title(alias) for name, aliases in names.items() for alias in [name] + aliases}
    for kind, groups in (("hot", stats or []), ("rss", rss_stats or [])):
        for group in groups:
            is_company = _company(group.get("category"))
            for article in group.get("titles", []):
                title = str(article.get("title") or "").strip()
                if not title:
                    continue
                stamp = _stamp(article.get("published_at"), now) if kind == "rss" else _stamp(
                    article.get("first_time"), now, article.get("observed_date", ""))
                if stamp and not start <= stamp <= now:
                    excluded_time += 1
                    continue
                text = title + " " + str(article.get("summary") or "")
                companies = [name for name, aliases in names.items() if any(_matches(text, a) for a in [name] + aliases)]
                if is_company and group.get("word") and group["word"] not in companies:
                    companies.append(group["word"])
                if window["edition"] == "evening":
                    companies = []
                evidence = article.get("evidence") or [{"title": title,
                    "url": article.get("url") or article.get("mobile_url") or article.get("mobileUrl") or "",
                    "source_name": article.get("source_name") or article.get("source") or "未知来源"}]
                sources = []
                for source in evidence:
                    url = str(source.get("url") or "")
                    try:
                        valid_url = urlsplit(url).scheme in ("http", "https")
                    except ValueError:
                        valid_url = False
                    if not valid_url:
                        continue
                    sources.append({"title": source.get("title") or title, "url": url,
                                    "name": (article.get("author") if str(article.get("source_id", "")).startswith("company-discovery-") else "")
                                        or source.get("source_name") or source.get("name") or "未知来源",
                                    "source_id": article.get("source_id", ""),
                                    "published_at": article.get("published_at", ""),
                                    "time_basis": "发布时间" if kind == "rss" else "观察时间"})
                url_key = _canonical_url(sources[0]["url"]) if sources else ""
                title_key = _norm_title(title)
                kept = by_url.get(url_key) if url_key else None
                kept = kept or by_title.get(title_key)
                level = group.get("word", "") if not is_company else ""
                if kept:
                    kept["companies"] = sorted(set(kept["companies"] + companies))
                    kept["levels"] = sorted(set(kept["levels"] + ([level] if level else [])))
                    kept["sources"] += [s for s in sources if s["url"] not in {x["url"] for x in kept["sources"]}]
                    if len(str(article.get("summary") or "")) > len(kept["summary"]):
                        kept["summary"] = str(article.get("summary") or "")[:1500]
                        kept["summary_sources"] = sources
                        if _norm_title(kept["summary"]) not in ("", title_key):
                            kept["name_only"] = False
                    continue
                record = {"id": len(records) + 1, "title": title,
                          "summary": str(article.get("summary") or "")[:1500],
                          "companies": companies, "company_watch": bool(companies),
                          "group": group.get("word", ""), "levels": [level] if level else [],
                          "url": sources[0]["url"] if sources else "", "sources": sources,
                          "summary_sources": sources,
                          "name_only": title_key in bare_names and _norm_title(str(article.get("summary") or "")) in ("", title_key),
                          "time_verified": bool(stamp), "time": stamp.isoformat() if stamp else ""}
                records.append(record)
                by_title[title_key] = record
                if url_key:
                    by_url[url_key] = record
    company = [r for r in records if r["company_watch"]]
    industry = [r for r in records if not r["company_watch"]]
    # An explicit budget applies only to industry candidates; source raw data is still stored.
    # Rotate sources so one prolific feed cannot fill the industry budget first.
    queues = {}
    for record in sorted(industry, key=lambda r: r["time"], reverse=True):
        key = record["sources"][0]["source_id"] or record["sources"][0]["name"] if record["sources"] else record["group"]
        queues.setdefault(key, []).append(record)
    sampled = []
    while queues and len(sampled) < industry_limit:
        for key in list(queues):
            sampled.append(queues[key].pop(0))
            if not queues[key]:
                del queues[key]
            if len(sampled) >= industry_limit:
                break
    picked = company + sampled
    return picked, {"company_candidates": len(company), "industry_candidates": len(industry),
                    "industry_deferred": max(0, len(industry) - industry_limit), "out_of_window": excluded_time}


def _pending(item):
    return {"ids": [item["id"]], "subject": item["group"] or "待核实主体", "companies": item["companies"],
            "level": next((x for x in item["levels"] if x in LEVELS), ""),
            "company_tier": "emerging", "country": "other", "event_type": "待核实",
            "materiality": "pending", "market_only": False,
            "facts": "本条尚未完成事实整理，请查阅原文；不进入事实综述。", "fact_items": []}


def _score_pair(client, items, cache):
    payload = [{k: item[k] for k in ("id", "title", "summary", "company_watch", "group")} for item in items]
    key = sha256((str(client.model) + _SCORE_PROMPT + json.dumps(payload, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()
    path = cache / f"score-{key}.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if value and set(value) == {str(item["id"]) for item in items} and all(
                isinstance(pair, list) and len(pair) == 2 and all(type(n) is int and 0 <= n <= 100 for n in pair)
                for pair in value.values()):
            return {int(k): v for k, v in value.items()}
    except (OSError, ValueError, TypeError):
        pass
    first, second = _score_once(client, items), _score_once(client, items)
    if first is None or second is None:
        return {}
    result = {item["id"]: [first[item["id"]], second[item["id"]]] for item in items}
    cache.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result), encoding="utf-8")
    return result


def _extract(client, items, config, cache_dir):
    system, template = load_prompt_template(config.get("extraction_prompt", "finance_bp_events.txt"))
    payload = [{"id": i["id"], "title": i["title"], "summary": i["summary"],
                "company_names": i["companies"], "levels": i["levels"], "time": i["time"],
                "sources": i["sources"], "article_text": i.get("article_text", ""),
                "evidence_scope": "正文节选" if i.get("article_text") else ("RSS摘要" if i["summary"] else "仅标题")} for i in items]
    fingerprint = sha256((EDITORIAL_POLICY + str(getattr(client, "model", "")) + system + template +
                          json.dumps(payload, ensure_ascii=False, sort_keys=True)).encode()).hexdigest()
    path = cache_dir / f"{fingerprint}.json"
    try:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        pass
    allowed = {i["id"]: i for i in items}
    try:
        data = client.chat_json([{"role": "system", "content": system},
                                {"role": "user", "content": template.replace("{payload}", json.dumps(payload, ensure_ascii=False))}],
                                temperature=0.1, max_tokens=6500)
        events, seen = [], set()
        for raw in data.get("events", []):
            if not isinstance(raw, dict):
                continue
            ids = raw.get("ids", [])
            if (not isinstance(ids, list) or not ids or any(type(n) is not int or n not in allowed or n in seen for n in ids)
                    or len(set(ids)) != len(ids)):
                continue
            members = [allowed[n] for n in ids]
            companies = set(c for member in members for c in member["companies"])
            # Relevance cannot remove a company silently. Explicit noise is visible in diagnostics.
            claimed = raw.get("companies", [])
            claimed = claimed if isinstance(claimed, list) else []
            event = {"ids": ids, "subject": str(raw.get("subject") or members[0]["group"]),
                     "companies": [c for c in claimed if c in companies],
                     "level": raw.get("level") if raw.get("level") in LEVELS else "",
                     "materiality": raw.get("materiality") if raw.get("materiality") in ("substantive", "noise", "pending") else "pending",
                     "company_tier": raw.get("company_tier") if raw.get("company_tier") in ("mainstream", "vertical", "emerging") else "emerging",
                     "country": raw.get("country") if raw.get("country") in ("us", "cn", "other") else "other",
                     "market_only": raw.get("market_only") is True,
                     "event_type": str(raw.get("event_type") or ""),
                     "fact_items": _validate_fact_items(raw.get("fact_items"), members)}
            # The event paragraph is composed only from provenance-checked items;
            # the separate free-form model paragraph is not a second fact source.
            event["facts"] = (" ".join(f["statement"] for f in event["fact_items"]) if event["fact_items"]
                              else "未取得可回溯的原文事实片段，材料待核。")
            if event["materiality"] == "noise":
                event["facts"] = "本条被归入非实质或范围外材料，保留标题供核对，不进入事实综述。"
            if event["materiality"] == "substantive" and not event["fact_items"]:
                event["materiality"] = "pending"
                event["facts"] = "未取得可回溯的原文事实片段，材料待核。"
            if companies and not event["companies"] and event["materiality"] != "noise":
                event["companies"] = sorted(companies)
                event["materiality"] = "pending"
            if all(m.get("name_only") and not m.get("article_text") for m in members):
                event["materiality"] = "noise"
                event["facts"] = "只有公司名称，没有可核实的资讯事实，已排除。"
            if any(not m["time_verified"] for m in members) or not any(m["sources"] for m in members):
                event["materiality"] = "pending"
            events.append(event)
            seen.update(ids)
        events += [_pending(i) for i in items if i["id"] not in seen]
        # Cache fully validated records only; failed/partial extraction is retried next run.
        if events and all(e["materiality"] != "pending" for e in events):
            cache_dir.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
        return events
    except Exception as exc:
        print(f"[财务BP] 事实整理降级，保留 {len(items)} 条待核材料：{type(exc).__name__}")
        return [_pending(i) for i in items]


def _validate_synthesis(raw, events, cap):
    allowed = {e["event_id"]: e for e in events if e["materiality"] == "substantive"}

    def grounded(item, scope=None):
        if not isinstance(item, dict) or not isinstance(item.get("event_ids"), list):
            return None
        ids = item["event_ids"]
        if not ids or any(not isinstance(i, str) or i not in allowed for i in ids):
            return None
        if scope and any(not scope(allowed[i]) for i in ids):
            return None
        # Whitelist factual summary fields. Legacy opinion fields cannot survive
        # even when a model or an old cached payload still returns them.
        return {"text": item.get("text"), "event_ids": list(dict.fromkeys(ids))}

    output = {"company_summary": None, "industry_summary": None,
              "level_summaries": {}, "must_read": [], "company_briefs": {}}
    for key, scope in (("company_summary", lambda e: bool(e["companies"])),
                       ("industry_summary", lambda e: bool(e["level"]) or e["market_only"])):
        value = grounded(raw.get(key), scope)
        if value and isinstance(value.get("text"), str) and value["text"].strip():
            output[key] = value
    for item in raw.get("company_briefs", []) if isinstance(raw.get("company_briefs"), list) else []:
        name = item.get("company") if isinstance(item, dict) else None
        value = grounded(item, lambda e: name in e["companies"] or name == e["subject"])
        if value and isinstance(name, str) and isinstance(value.get("text"), str):
            output["company_briefs"][name] = value
    levels = raw.get("level_summaries", {})
    for level, item in levels.items() if isinstance(levels, dict) else []:
        value = grounded(item, lambda e: e["level"] == level)
        if level in LEVELS and value and isinstance(value.get("text"), str):
            output["level_summaries"][level] = value
    must_read = raw.get("must_read", [])
    if isinstance(must_read, list):
        output["must_read"] = list(dict.fromkeys(i for i in must_read if isinstance(i, str) and i in allowed))[:cap]
    return output


def build_finance_digest(stats, rss_stats, ai_config, config, registry, feeds, now,
                         evening=False, health=None, output_dir="output"):
    window = report_window(now, evening)
    items, counts = collect_articles(stats, rss_stats, registry, window, int(config.get("industry_candidate_limit", 120)))
    client = AIClient(ai_config)
    cache = Path(output_dir) / "bp_cache"
    size = max(4, min(40, int(config.get("batch_size", 24))))
    extracted, scores = [], {}
    for offset in range(0, len(items), size):
        batch = items[offset:offset + size]
        if client.api_key:
            try:
                scores.update(_score_pair(client, batch, cache))
            except Exception as exc:
                print(f"[财务BP] 阅读优先级评分降级：{type(exc).__name__}")
    if client.api_key:
        from trendradar.crawler.article_evidence import enrich_articles
        for item in items:
            item["priority"] = sum(scores[item["id"]]) // 2 if item["id"] in scores else None
        enrich_articles(items, int(config.get("full_text_budget", 12)), int(config.get("full_text_timeout", 8)),
                        cache / "articles")
    for offset in range(0, len(items), size):
        batch = items[offset:offset + size]
        if client.api_key:
            extracted.extend(_extract(client, batch, config, cache))
        else:
            extracted.extend(_pending(i) for i in batch)
    by_id = {i["id"]: i for i in items}
    # Cross-batch grouping uses the existing conservative independent merge review.
    representations = [{"id": n, "title": e["facts"], "summary": " ".join(f["statement"] for f in e["fact_items"]),
                         "url": f"https://event.local/{n}"} for n, e in enumerate(extracted, 1)
                       if e["materiality"] == "substantive"]
    clusters = _cluster_with_ai(client, representations, exact_fallback=True) if client.api_key else [[i["id"]] for i in representations]
    merged_indices, merged = set(), []
    for cluster in clusters:
        group = [extracted[n - 1] for n in cluster]
        if len(group) == 1:
            merged.append(group[0])
        else:
            members = [by_id[n] for n in dict.fromkeys(n for e in group for n in e["ids"])]
            # Re-summarize all original evidence, not just the first source's facts.
            merged.extend(_extract(client, members, config, cache))
        merged_indices.update(n - 1 for n in cluster)
    merged += [e for n, e in enumerate(extracted) if n not in merged_indices]
    events = []
    for event in merged:
        members = [by_id[n] for n in event["ids"]]
        sources = list({s["url"]: s for member in members for s in member["sources"]}.values())
        score_rows = [scores[m["id"]] for m in members if m["id"] in scores]
        score = max((sum(pair) // 2 for pair in score_rows), default=None)
        identity = "|".join(sorted(_canonical_url(s["url"]) for s in sources)) or "|".join(m["title"] for m in members)
        events.append({**event, "event_id": "e-" + sha256(identity.encode()).hexdigest()[:12],
                       "title": members[0]["title"], "sources": sources,
                       "score": score, "scores": score_rows,
                       "certainty": "多篇报道待核独立性" if len(sources) > 1 else "单一报道",
                       "candidate_companies": sorted(set(c for m in members for c in m["companies"])),
                       "evidence_scope": "正文节选" if any(m.get("article_text") for m in members) else
                           ("RSS摘要" if any(m["summary"] for m in members) else "仅标题"),
                       "time_verified": all(m["time_verified"] for m in members)})
    events.sort(key=lambda e: (e["materiality"] != "substantive", -(e["score"] or 0), e["event_id"]))
    substantive = [e for e in events if e["materiality"] == "substantive"]
    # Industry scores never govern inclusion of a substantive monitored-company event.
    selected = [e for e in substantive if e["companies"] or e["score"] is None
                or e["score"] >= int(config.get("industry_min_score", 60))]
    queues = {}
    for event in selected:
        key = ("company", event["companies"][0]) if event["companies"] else ("industry", event["level"] or "市场")
        queues.setdefault(key, []).append(event)
    synthesis_events = []
    limit = max(1, int(config.get("synthesis_event_limit", 100)))
    while queues and len(synthesis_events) < limit:
        for key in list(queues):
            synthesis_events.append(queues[key].pop(0))
            if not queues[key]:
                del queues[key]
            if len(synthesis_events) >= limit:
                break
    summary = _validate_synthesis({}, [], 5)
    synthesis_error = "" if client.api_key else "本期未配置 AI 接口，材料保留待核，不生成事实综述。"
    if client.api_key and synthesis_events:
        system, template = load_prompt_template(config.get("synthesis_prompt", "finance_bp_market.txt"))
        payload = [{k: e[k] for k in ("event_id", "subject", "companies", "level", "event_type", "facts", "fact_items", "certainty")}
                   for e in synthesis_events]
        for row, event in zip(payload, synthesis_events):
            row["evidence_scope"] = event["evidence_scope"]
        try:
            raw = client.chat_json([{"role": "system", "content": system}, {"role": "user", "content":
                template.replace("{window}", json.dumps(window, ensure_ascii=False)).replace("{payload}", json.dumps(payload, ensure_ascii=False))}],
                temperature=0.2, max_tokens=6000)
            summary = _validate_synthesis(raw, synthesis_events, int(config.get("must_read_limit", 5)))
            for key, present in (("company_summary", any(e["companies"] for e in synthesis_events)),
                                 ("industry_summary", any(e["level"] or e["market_only"] for e in synthesis_events))):
                if present and not summary[key]:
                    raise ValueError("missing grounded factual summary")
        except Exception as exc:
            synthesis_error = f"事实综述暂不可用（{type(exc).__name__}），可查阅事件与原文。"
    names = [c["name"] for c in registry.get("companies", [])]
    names += [c for e in events for c in e["candidate_companies"] if c not in names]
    failed = set((health or {}).get("failed_feed_ids", []))
    checked = set((health or {}).get("checked_feed_ids", []))
    company_states = []
    for name in dict.fromkeys(names):
        covered_feeds = [f for f in feeds if f.get("company") == name and f.get("enabled", True)]
        active_feeds = [f for f in covered_feeds if f["id"] in checked and f["id"] not in failed]
        matches = [e for e in events if name in e["companies"] and e["materiality"] == "substantive"]
        pending = [e for e in events if name in e["candidate_companies"] and e["materiality"] == "pending"]
        state = "有实质更新" if matches else ("材料待核" if pending else "本期未检出实质更新")
        if not active_feeds:
            state = "来源异常或未配置" if not matches else "有实质更新 · 来源覆盖不足"
        company_states.append({"name": name, "status": state, "event_ids": [e["event_id"] for e in matches],
                               "pending_ids": [e["event_id"] for e in pending],
                               "coverage": f"{len(active_feeds)}/{len(covered_feeds)} 个发现渠道可用；一手公告/监管/招标尚未保证完整覆盖"})
    digest = {"version": 2, "editorial_policy": EDITORIAL_POLICY,
              "window": window, "events": events, "selected_event_ids": [e["event_id"] for e in selected],
              "companies": [] if evening else company_states, "summary": summary, "synthesis_error": synthesis_error,
              "counts": {**counts, "events": len(substantive), "pending": sum(e["materiality"] == "pending" for e in events),
                         "synthesis_events": len(synthesis_events),
                         "noise": sum(e["materiality"] == "noise" for e in events)},
              "health": health or {}, "ai_available": bool(client.api_key)}
    # Editions never suppress one another. Morning always rebuilds its own rolling 24h window.
    directory = Path(output_dir) / "briefings" / now.strftime("%Y-%m-%d")
    directory.mkdir(parents=True, exist_ok=True)
    (directory / (window["edition"] + ".json")).write_text(json.dumps(digest, ensure_ascii=False, indent=2), encoding="utf-8")
    cutoff = now.timestamp() - int(config.get("cache_days", 14)) * 86400
    if cache.exists():
        for path in cache.rglob("*.json"):
            if path.stat().st_mtime < cutoff:
                path.unlink()
    return digest
