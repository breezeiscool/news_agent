import json
from datetime import datetime
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from unittest.mock import MagicMock
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import yaml

from trendradar.ai.client import AIClient
from trendradar.ai.finance_bp import collect_articles, report_window, build_finance_digest, _validate_synthesis, _validate_fact_items
from trendradar.core.company_sources import load_bp_config, company_feeds, registry_for_groups, discovery_stats
from trendradar.core.scheduler import Scheduler
from trendradar.report.finance_bp import render_finance_html, render_finance_email

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 2, 8, tzinfo=ZoneInfo("Asia/Shanghai"))
REGISTRY = {"companies": [{"name": "工商银行", "aliases": ["ICBC"]}, {"name": "腾讯", "aliases": ["Tencent"]}]}


def stat(name, category, items):
    return {"word": name, "category": category, "count": len(items), "titles": items}


def article(title, n, **extra):
    return {"title": title, "url": f"https://example.com/{n}", "published_at": "2026-12-01T16:00:00+08:00",
            "source_name": "公司公告", "source_id": "official", "summary": "已披露的财报或产品事实。", **extra}


class FakeClient:
    api_key = "test"
    model = "deepseek/test"

    def __init__(self, _config):
        pass

    def chat_json(self, messages, **kwargs):
        text = messages[-1]["content"]
        payload = json.loads(text[text.index("["):])
        if "事实编辑" in messages[0]["content"]:
            return {"events": [{"ids": [i["id"]], "subject": i["company_names"][0] if i["company_names"] else "OpenAI",
                "companies": i["company_names"], "materiality": "substantive", "facts": i["title"],
                "impact": "可能改变需求，需后续订单验证。", "watch_next": "检查下一期订单披露。",
                "fact_items": [{"category": "财报与回款", "statement": i["title"], "article_id": i["id"], "quote": i["title"]}],
                "level": "" if i["company_names"] else "大模型厂商", "company_tier": "mainstream", "country": "us"}
                for i in payload]}
        company = [i["event_id"] for i in payload if i["companies"]]
        industry = [i["event_id"] for i in payload if i["level"]]
        return {"company_summary": {"text": "银行披露经营数据。", "event_ids": company},
                "industry_summary": {"text": "OpenAI披露产品变化。", "event_ids": industry},
                "must_read": company[:1] + industry[:1], "market_space": []}


class FinanceBPTests(unittest.TestCase):
    def setUp(self):
        self.config = {"full_text_budget": 0, "batch_size": 4, "industry_candidate_limit": 1, "industry_min_score": 60}
        self.company = stat("工商银行", "公司监控", [article("工商银行披露利润与现金流变化", n) for n in range(7)])
        # Distinct headlines are distinct facts; change the shared title used above.
        for n, item in enumerate(self.company["titles"]):
            item["title"] += str(n)

    def run_digest(self, hot=None, rss=None, **kwargs):
        with tempfile.TemporaryDirectory() as tmp, patch("trendradar.ai.finance_bp.AIClient", FakeClient), \
             patch("trendradar.ai.finance_bp._score_once", side_effect=lambda c, rows: {i["id"]: 10 if i["company_watch"] else 90 for i in rows}), \
             patch("trendradar.ai.finance_bp._cluster_with_ai", side_effect=lambda c, rows, **kw: [[i["id"]] for i in rows]):
            return build_finance_digest(hot or [], rss or [], {}, self.config, REGISTRY, [], NOW, output_dir=tmp, **kwargs)

    def test_company_recall_is_independent_of_industry_budget_and_scores(self):
        digest = self.run_digest(rss=[self.company, stat("大模型厂商", "行业动态", [article("OpenAI更新商业产品价格", 90)])])
        companies = [e for e in digest["events"] if e["companies"]]
        self.assertEqual(len(companies), 7)
        self.assertTrue(all(e["event_id"] in digest["selected_event_ids"] for e in companies))
        self.assertTrue(all(e["score"] == 10 for e in companies))
        self.assertEqual(digest["summary"]["company_summary"]["text"], "银行披露经营数据。")

    def test_unknown_time_and_failed_batch_remain_pending(self):
        with patch.object(FakeClient, "chat_json", side_effect=ValueError("bad response")):
            digest = self.run_digest(rss=[stat("工商银行", "公司监控", [article("工商银行公布重要人事调整", 1, published_at="")])])
        self.assertEqual(digest["counts"]["pending"], 1)
        self.assertEqual(digest["summary"]["must_read"], [])
        self.assertEqual(digest["events"][0]["candidate_companies"], ["工商银行"])
        self.assertEqual(len(digest["events"][0]["sources"]), 1)

    def test_name_only_is_not_a_substantive_event_even_if_model_accepts_it(self):
        digest = self.run_digest(rss=[stat("工商银行", "公司监控", [article("工商银行", 1, summary="")])])
        self.assertEqual(digest["counts"]["noise"], 1)
        self.assertEqual(digest["counts"]["events"], 0)
        self.assertEqual(digest["summary"]["must_read"], [])

    def test_summary_context_budget_never_truncates_company_ledger(self):
        self.config["synthesis_event_limit"] = 2
        digest = self.run_digest(rss=[self.company, stat("大模型厂商", "行业动态", [article("OpenAI调整商业产品价格", 90)])])
        self.assertEqual(digest["counts"]["synthesis_events"], 2)
        self.assertEqual(sum(bool(e["companies"]) for e in digest["events"]), 7)
        self.assertTrue(digest["summary"]["company_summary"])
        self.assertTrue(digest["summary"]["industry_summary"])

    def test_strict_window_and_evening_does_not_consume_morning(self):
        stats = [stat("大模型厂商", "行业动态", [article("OpenAI公布产品变化", 1, published_at="2026-12-02T07:59:00+08:00"),
                 article("OpenAI公布第二个产品变化", 2, published_at="2026-12-02T09:00:00+08:00")])]
        evening_time = NOW.replace(hour=21, minute=30)
        rows, _ = collect_articles([], stats, REGISTRY, report_window(evening_time, True))
        self.assertEqual([i["url"] for i in rows], ["https://example.com/2"])
        rows, _ = collect_articles([], stats, REGISTRY, report_window(evening_time, False))
        self.assertEqual(len(rows), 2)

    def test_exact_dedupe_preserves_original_urls_and_multiple_company_memberships(self):
        common = article("工商银行与腾讯签订战略合作", 1)
        rows, _ = collect_articles([], [stat("工商银行", "公司监控", [common]),
             stat("腾讯", "公司监控", [{**common, "url": "https://other.example/2", "source_name": "媒体"}])], REGISTRY, report_window(NOW))
        self.assertEqual(len(rows), 1)
        self.assertEqual(set(rows[0]["companies"]), {"工商银行", "腾讯"})
        self.assertEqual(len(rows[0]["sources"]), 2)

    def test_fabricated_citations_and_cross_domain_conclusions_are_dropped(self):
        company = {"event_id": "e-c", "companies": ["工商银行"], "level": "", "market_only": False, "materiality": "substantive"}
        raw = {"company_summary": {"text": "捏造", "event_ids": ["e-fake"]},
               "industry_summary": {"text": "混入公司", "event_ids": ["e-c"]}, "must_read": ["e-fake", "e-c", "e-c"]}
        value = _validate_synthesis(raw, [company], 5)
        self.assertIsNone(value["company_summary"])
        self.assertIsNone(value["industry_summary"])
        self.assertEqual(value["must_read"], ["e-c"])

    def test_legacy_opinions_are_discarded_in_ledger_and_both_views(self):
        digest = self.run_digest(rss=[self.company])
        self.assertTrue(all("impact" not in e and "watch_next" not in e for e in digest["events"]))
        digest["events"][0].update(impact="隐藏观点不应展示", watch_next="隐藏建议不应展示")
        digest["summary"].update(market_space=[{"observation": "旧市场判断不应展示"}],
                                 company_conclusion={"text": "旧结论不应展示", "event_ids": []})
        for page in (render_finance_html(digest, {}, NOW), render_finance_email(digest, "https://example.com")):
            for phrase in ("隐藏观点", "隐藏建议", "旧市场判断", "旧结论", "BP 解读", "传导机制"):
                self.assertNotIn(phrase, page)
        self.assertNotIn("market_space", _validate_synthesis(digest["summary"], digest["events"], 5))

    def test_fact_spans_and_data_scope_must_be_present_in_cited_article(self):
        quote = "Plans for Q4: USD 10 million; signed contracts not disclosed."
        members = [{"id": 1, "title": "Company plans investment", "summary": quote, "time": NOW.isoformat(), "sources": []}]
        fact = {"category": "需求与预算", "statement": "公司披露投资计划。", "article_id": 1,
                "quote": quote, "period": "Q4", "stage": "signed", "amount": "99", "unit": "CNY"}
        verified = _validate_fact_items([fact], members)[0]
        self.assertEqual(verified["period"], "Q4")
        self.assertEqual(verified["amount"], "")
        self.assertEqual(verified["unit"], "")
        self.assertEqual(_validate_fact_items([{**fact, "amount": "1", "unit": "USD"}], members)[0]["amount"], "")
        measurement = "USD 10 million"
        self.assertEqual(_validate_fact_items([{**fact, "measurement": measurement}], members)[0]["measurement"], measurement)
        self.assertEqual(_validate_fact_items([{**fact, "quote": "Fabricated USD 99 million contract"}], members), [])
        self.assertEqual(_validate_fact_items([{**fact, "article_id": 999}], members), [])

    def test_clustering_failure_keeps_similar_but_different_financial_facts_separate(self):
        from trendradar.ai.curation import _cluster_with_ai
        client = MagicMock()
        client.chat.side_effect = ValueError("unavailable")
        items = [{"id": n, "title": "某公司公布最新一季度项目采购计划人民币金额" + amount,
                  "summary": "", "url": f"https://example.com/{n}"} for n, amount in ((1, "10亿元"), (2, "20亿元"))]
        self.assertEqual(_cluster_with_ai(client, items, exact_fallback=True), [[1], [2]])

    def test_unsupported_fact_extraction_is_pending_not_promoted_to_summary(self):
        original = FakeClient.chat_json
        def fabricated(client, messages, **kwargs):
            value = original(client, messages, **kwargs)
            for event in value.get("events", []):
                event["fact_items"][0]["quote"] = "不存在的已签约99亿元订单"
            return value
        with patch.object(FakeClient, "chat_json", fabricated):
            digest = self.run_digest(rss=[self.company])
        self.assertEqual(digest["counts"]["events"], 0)
        self.assertEqual(digest["counts"]["pending"], 7)
        self.assertEqual(digest["summary"]["must_read"], [])

    def test_longer_duplicate_summary_keeps_its_actual_source(self):
        first = article("腾讯公布产品", 1, summary="短摘要")
        second = article("腾讯公布产品", 2, summary="较长摘要：腾讯于12月1日启动试点。", source_name="第二来源")
        rows, _ = collect_articles([], [stat("腾讯", "公司监控", [first, second])], REGISTRY, report_window(NOW))
        fact = {"category": "订单与合作", "statement": "腾讯启动试点。", "article_id": rows[0]["id"], "quote": "腾讯于12月1日启动试点。"}
        verified = _validate_fact_items([fact], rows)[0]
        self.assertEqual(verified["sources"][0]["url"], second["url"])

    def test_web_and_email_share_ledger_and_escape_model_text(self):
        digest = self.run_digest(rss=[stat("工商银行", "公司监控", [article("工商银行披露财报 <script>", 1)])])
        digest["summary"]["must_read"] = [digest["events"][0]["event_id"]]
        web = render_finance_html(digest, {"history_nav": [{"date": "2026-12-02", "file": "08-00.html"}]}, NOW)
        email = render_finance_email(digest, "https://brief.example/2026-12-02.html")
        self.assertIn("&lt;script&gt;", web)
        self.assertNotIn("<script>", email)
        self.assertLess(len(email.encode()), 20_000)
        self.assertIn('id="industry"', web)
        self.assertNotIn('class="panel industry" id="industry" open', web)
        self.assertIn("最新日报", web)
        self.assertIn("https://brief.example/2026-12-02.html#e-", email)

    def test_duplicate_shared_event_has_one_dom_target(self):
        digest = self.run_digest(rss=[stat("工商银行", "公司监控", [article("工商银行与腾讯签订战略合作", 1)])])
        event = digest["events"][0]
        page = render_finance_html(digest, {}, NOW)
        self.assertEqual(page.count(f'id="{event["event_id"]}"'), 1)

    def test_registry_has_22_discovery_feeds_and_audience_is_respected(self):
        config, registry = load_bp_config()
        self.assertEqual(len(registry["companies"]), 22)
        self.assertEqual(len(company_feeds(config, registry)), 22)
        industry_groups = [{"category": "行业动态", "group_key": "大模型厂商"}]
        self.assertEqual(registry_for_groups(registry, industry_groups)["companies"], [])
        self.assertEqual(discovery_stats([{"feed_id": "company-discovery-01"}], company_feeds(config, registry), industry_groups), [])

    def test_json_client_retries_blank_once(self):
        client = AIClient({"MODEL": "deepseek/deepseek-chat", "API_KEY": "test"})
        with patch.object(client, "chat", side_effect=["   ", '{"events":[]}']) as chat:
            self.assertEqual(client.chat_json([{"role": "user", "content": "json"}]), {"events": []})
            self.assertEqual(chat.call_count, 2)

    def test_preopen_tracks_us_dst_and_no_extra_pushes(self):
        timeline = yaml.safe_load((ROOT / "config/timeline.yaml").read_text())
        for instant, expected in ((datetime(2026, 7, 28, 20, 30), True), (datetime(2026, 12, 2, 21, 30), True),
                                  (datetime(2026, 12, 2, 20, 30), False), (datetime(2026, 12, 2, 12), False),
                                  (datetime(2026, 12, 25, 21, 30), False)):
            instant = instant.replace(tzinfo=ZoneInfo("Asia/Shanghai"))
            scheduler = Scheduler({"enabled": True, "preset": "twice_daily"}, timeline, None, lambda: instant)
            result = scheduler.resolve()
            self.assertEqual(result.push, expected)
            if expected:
                self.assertEqual(result.period_key, "evening_industry")

    def test_schedule_is_applied_before_rss_collection(self):
        from trendradar.__main__ import NewsAnalyzer
        app = NewsAnalyzer.__new__(NewsAnalyzer)
        schedule = SimpleNamespace(collect=True, report_mode="daily", frequency_file="industry.txt", lookback_days=1)
        app.ctx = MagicMock()
        app.ctx.create_scheduler.return_value.resolve.return_value = schedule
        app._initialize_and_check_config = lambda: True
        app._crawl_data = lambda: ({}, {}, [])
        def rss():
            self.assertEqual(app.frequency_file, "industry.txt")
            self.assertEqual(app.lookback_days, 1)
            return [], [], [], set()
        app._crawl_rss_data = rss
        app._execute_mode_strategy = MagicMock()
        app.run()
        app._execute_mode_strategy.assert_called_once()

    def test_html_disguised_as_rss_is_reported_as_failure(self):
        from trendradar.crawler.rss.parser import RSSParser
        with self.assertRaises(ValueError):
            RSSParser().parse("<!doctype html><html><body>Unavailable</body></html>")

    def test_failed_delivery_retry_reuses_full_digest_instead_of_losing_analysis(self):
        from trendradar.__main__ import NewsAnalyzer
        digest = self.run_digest(rss=[self.company])
        app = NewsAnalyzer.__new__(NewsAnalyzer)
        app.ctx = MagicMock()
        app.ctx.config = {"AI_ANALYSIS": {"ENABLED": True}, "FINANCE_BP": {"enabled": True}}
        app.ctx.format_date.return_value = "2026-12-02"
        app.ctx.create_scheduler.return_value.already_executed.return_value = True
        schedule = SimpleNamespace(analyze=True, once_analyze=True, period_key="morning_24h", period_name="晨报")
        with patch.object(Path, "read_text", return_value=json.dumps(digest)), \
             patch("trendradar.ai.finance_bp.build_finance_digest") as rebuild:
            result = app._run_ai_analysis([], [], "daily", "晨报", {}, schedule=schedule)
        rebuild.assert_not_called()
        self.assertTrue(result.success)
        self.assertEqual(result.finance_digest["events"], digest["events"])

    def test_retry_never_reuses_a_previous_opinion_policy_digest(self):
        from trendradar.__main__ import NewsAnalyzer
        digest = self.run_digest(rss=[self.company])
        app = NewsAnalyzer.__new__(NewsAnalyzer)
        app.ctx = MagicMock()
        app.ctx.config = {"AI_ANALYSIS": {"ENABLED": True}, "FINANCE_BP": {"enabled": True}}
        app.ctx.format_date.return_value = "2026-12-02"
        app.ctx.load_frequency_words.return_value = ([], [], [])
        app.ctx.create_scheduler.return_value.already_executed.return_value = True
        app.frequency_file = "config/frequency_words.txt"
        app._rss_failed_ids = app._rss_checked_ids = []
        app._rss_source_total = app._rss_source_failed = 0
        schedule = SimpleNamespace(analyze=True, once_analyze=True, period_key="morning_24h", period_name="晨报")
        old = {**digest, "editorial_policy": "opinion-policy-v0"}
        with patch.object(Path, "read_text", return_value=json.dumps(old)), \
             patch("trendradar.ai.finance_bp.build_finance_digest", return_value=digest) as rebuild:
            result = app._run_ai_analysis([], [], "daily", "晨报", {}, schedule=schedule)
        rebuild.assert_called_once()
        self.assertEqual(result.finance_digest["editorial_policy"], "facts-only-v1")


if __name__ == "__main__":
    unittest.main()
