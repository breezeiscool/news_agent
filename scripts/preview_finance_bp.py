"""Generate a clearly labelled fictional UI example without keys or email."""
import argparse
from datetime import datetime
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trendradar.ai.finance_bp import report_window, EDITORIAL_POLICY
from trendradar.core.company_sources import load_bp_config
from trendradar.report.finance_bp import render_finance_html, render_finance_email


def demo_digest():
    now = datetime(2026, 12, 2, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    # Every quote, amount and event is fictional; example.com is not a publisher.
    specs = [
        ("工商银行", ["工商银行"], "", "cn", "演示｜银行披露季度经营数据", "财报与回款",
         "Fictional example: Q3 operating expenses were CNY 3.2 billion.",
         "虚构示例：银行披露第三季度经营费用为人民币32亿元。本条示例片段未提供对照期数据。", "Q3", "", "3.2", "CNY"),
        ("腾讯", ["腾讯"], "大模型厂商", "cn", "演示｜腾讯披露企业服务试点进展", "订单与合作",
         "Fictional example: Tencent began a pilot with a corporate customer on December 1.",
         "虚构示例：腾讯于12月1日与企业客户启动试点。本条片段未提供合同额、收入或回款数据。", "December 1", "pilot", "", ""),
        ("NVIDIA", [], "AI 芯片及硬件", "us", "Demo | NVIDIA announces a delivery plan", "产能与交付",
         "Fictional example: NVIDIA plans to deliver 10,000 units for Project A in Q4.",
         "虚构示例：NVIDIA公布A项目第四季度计划交付10,000台。这里记录的是计划，不是实际出货。", "Q4", "plans", "10,000", "units"),
        ("NVIDIA", [], "AI 芯片及硬件", "us", "Demo | NVIDIA reports Project A deliveries", "产能与交付",
         "Fictional example: NVIDIA delivered 2,000 units for Project A by November 30.",
         "虚构示例：NVIDIA披露截至11月30日，A项目已交付2,000台。与上一条按同一项目并列，不推算后续出货、订单或收入。", "November 30", "delivered", "2,000", "units"),
        ("OpenAI", [], "大模型厂商", "us", "Demo | OpenAI announces enterprise API pricing", "价格与成本",
         "Fictional example: OpenAI lists USD 1 per million input tokens, effective December 1.",
         "虚构示例：OpenAI公布企业API输入价格为每百万token 1美元，12月1日生效。本条片段未提供旧价格、输出价格或实际折扣。", "December 1", "", "1", "USD"),
        ("新兴企业", [], "AI 应用", "other", "演示｜新兴应用公司发布客户试点", "订单与合作",
         "Fictional example: the application company announced a pilot with two customers.",
         "虚构示例：一家应用企业公布与两名客户启动试点。本条片段未披露付费金额。", "", "pilot", "two", "customers"),
    ]
    events = []
    for n, (subject, companies, level, country, title, category, quote, statement, period, stage, amount, unit) in enumerate(specs, 1):
        source = {"title": title, "name": "虚构演示来源", "url": f"https://example.com/demo/{n}"}
        fact = {"category": category, "statement": statement, "article_id": n, "quote": quote,
                "period": period, "stage": stage, "amount": amount, "unit": unit,
                "measurement": {1: "CNY 3.2 billion", 3: "10,000 units", 4: "2,000 units",
                                5: "USD 1 per million input tokens", 6: "two customers"}.get(n, ""),
                "reported_at": "2026-12-01T18:00:00+08:00", "sources": [source]}
        events.append({"event_id": f"e-demo-{n}", "subject": subject, "companies": companies,
            "candidate_companies": companies, "level": level, "country": country,
            "company_tier": "emerging" if n == 6 else "mainstream", "materiality": "substantive",
            "market_only": False, "title": title, "facts": statement, "fact_items": [fact], "event_type": category,
            "score": 90 - n * 3, "certainty": "虚构示例", "evidence_scope": "演示摘要", "sources": [source]})
    _, registry = load_bp_config()
    states = []
    for company in registry["companies"]:
        ids = [e["event_id"] for e in events if company["name"] in e["companies"]]
        states.append({"name": company["name"], "status": "有实质更新" if ids else "本期未检出实质更新",
                       "event_ids": ids, "pending_ids": [], "coverage": "演示状态；不代表实际来源覆盖"})
    return {"version": 2, "editorial_policy": EDITORIAL_POLICY, "demo": True,
        "window": report_window(now), "events": events, "companies": states,
        "selected_event_ids": [e["event_id"] for e in events],
        "counts": {"company_candidates": 2, "industry_candidates": 4, "events": 6,
                   "pending": 0, "noise": 0, "out_of_window": 0, "industry_deferred": 0},
        "health": {"rss_sources": 0, "rss_failed": 0},
        "summary": {
            "company_summary": {"text": "虚构演示：银行披露第三季度经营费用；腾讯披露企业客户试点。前者属于经营财务，后者属于项目进展，分别列示金额口径与事件阶段。两条片段均未提供采购预算、已确认收入或回款数据。", "event_ids": ["e-demo-1", "e-demo-2"]},
            "industry_summary": {"text": "虚构演示：NVIDIA的A项目同时有第四季度计划交付10,000台与截至11月30日实际交付2,000台两项披露，按同一项目集中列示，但不把计划当出货。OpenAI公布输入token价格及生效日期；应用企业披露试点，不与收入合并计算。", "event_ids": ["e-demo-3", "e-demo-4", "e-demo-5", "e-demo-6"]},
            "must_read": ["e-demo-1", "e-demo-3", "e-demo-5"],
            "company_briefs": {"NVIDIA": {"text": "虚构演示：A项目第四季度计划交付10,000台；截至11月30日已交付2,000台。两项披露的阶段和时间不同，保留原始口径，不推算收入。", "event_ids": ["e-demo-3", "e-demo-4"]}},
            "level_summaries": {
                "AI 芯片及硬件": {"text": "虚构演示：本层两条消息均涉及NVIDIA的A项目，分别记录计划交付与实际交付，按公司和项目集中查看。", "event_ids": ["e-demo-3", "e-demo-4"]},
                "大模型厂商": {"text": "虚构演示：腾讯披露客户试点；OpenAI披露API输入定价。试点阶段与公开价目分别记录，片段未提供合同收入和实际成交折扣。", "event_ids": ["e-demo-2", "e-demo-5"]},
                "AI 应用": {"text": "虚构演示：一家应用企业公布两名客户试点，片段未提供付费金额。", "event_ids": ["e-demo-6"]}}
        }}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="preview/finance-bp-demo.html")
    args = parser.parse_args()
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    digest = demo_digest()
    output.write_text(render_finance_html(digest, {"history_nav": []}), encoding="utf-8")
    output.with_suffix(".email.html").write_text(render_finance_email(digest, "https://example.com/finance-bp-demo.html"), encoding="utf-8")
    print(f"Offline demo: {output.resolve()}")
