"""Generate a clearly labelled offline UI example without keys or email."""
import argparse
from datetime import datetime
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from trendradar.ai.finance_bp import report_window
from trendradar.core.company_sources import load_bp_config
from trendradar.report.finance_bp import render_finance_html, render_finance_email


def demo_digest():
    from zoneinfo import ZoneInfo
    now = datetime(2026, 12, 2, 8, 0, tzinfo=ZoneInfo("Asia/Shanghai"))
    specs = [
        ("工商银行", ["工商银行"], "", "cn", "substantive", "演示｜银行披露经营与资产质量变化",
         "示例材料包含收入结构、信用成本和现金流变化。这里展示的是与 AI 无关、但仍应进入公司监控的财务事件；正式运行会保留原文中的数字与比较口径。",
         "预算能力取决于盈利与资产质量的共同变化，不能仅根据收入增长推断IT采购增长。", "核对下一期费用预算、信用成本与现金流披露。"),
        ("腾讯", ["腾讯"], "大模型厂商", "cn", "substantive", "演示｜腾讯公布企业模型服务与客户部署进展",
         "示例展示模型服务进入客户部署阶段的事件，合并公司披露与媒体报道。部署、签约和确认收入属于不同阶段，正文会分别标明。",
         "客户部署可能提高推理需求，但付费规模、折扣和续约率尚不明，不能直接外推利润。", "核对付费客户数、客单价、续约和回款周期。"),
        ("NVIDIA", [], "AI 芯片及硬件", "us", "substantive", "Demo | NVIDIA outlines capacity and delivery plans",
         "这里演示英文标题保持原文、事实摘要使用中文的呈现。供应计划与实际交付分别记录，多个来源的新增细节合并进同一事件。",
         "供给约束缓解可能加速交付，也可能改变议价能力；净影响需结合客户订单及库存判断。", "跟踪实际出货、交付周期和下游库存。"),
        ("OpenAI", [], "大模型厂商", "us", "substantive", "Demo | OpenAI updates enterprise API pricing",
         "示例事件说明服务价格与商业条款发生变化。正式日报会列出变化前后的同口径价格、适用范围和生效日期；没有对照数据时明确缺失。",
         "单位推理价格下降不必然扩大收入，需观察用量增长能否超过降价，以及渠道是否让渡利润。", "跟踪调用量、企业付费转化与单位毛利。"),
        ("新兴企业", [], "AI 应用", "other", "substantive", "演示｜新兴应用公司披露客户试点",
         "这条演示新兴公司的信息默认折叠。试点属于需求验证，尚不等于正式采购或规模化收入。",
         "只有试点转正式付费、续约与交付成本得到验证，才能判断可获得市场。", "核对试点转付费比例与项目交付周期。"),
    ]
    events = []
    for n, (subject, companies, level, country, materiality, title, facts, impact, watch) in enumerate(specs, 1):
        events.append({"event_id": f"e-demo-{n}", "subject": subject, "companies": companies,
            "candidate_companies": companies, "level": level, "country": country,
            "company_tier": "emerging" if n == 5 else "mainstream", "materiality": materiality,
            "market_only": False, "title": title, "facts": facts, "impact": impact,
            "watch_next": watch, "event_type": "经营财务" if n == 1 else "商业进展",
            "score": 90 - n * 3, "certainty": "示例证据", "evidence_scope": "演示摘要",
            "sources": [{"title": title, "name": "演示来源", "url": f"https://example.com/demo/{n}"}]})
    _, registry = load_bp_config()
    states = []
    for company in registry["companies"]:
        ids = [e["event_id"] for e in events if company["name"] in e["companies"]]
        states.append({"name": company["name"], "status": "有实质更新" if ids else "本期未检出实质更新",
                       "event_ids": ids, "pending_ids": [], "coverage": "演示状态；不代表实际来源覆盖"})
    return {"version": 1, "demo": True, "window": report_window(now), "events": events,
        "companies": states, "selected_event_ids": [e["event_id"] for e in events],
        "counts": {"company_candidates": 4, "industry_candidates": 6, "events": 5,
                   "pending": 0, "noise": 0, "out_of_window": 0, "industry_deferred": 0},
        "health": {"rss_sources": 0, "rss_failed": 0},
        "summary": {
            "company_conclusion": {"text": "演示：本期公司变化集中在银行经营与模型商业化两条线。银行财报需要结合信用成本和预算能力阅读；模型客户部署则需进一步核实付费与回款。公司监控保留与 AI 无关的实质事件，避免错过客户经营和决策环境的变化。", "event_ids": ["e-demo-1", "e-demo-2"]},
            "industry_conclusion": {"text": "演示：供给交付与单位价格同时变化，市场空间判断要从客户预算、部署量、单位价值量和利润留存拆开看。技术供给增加并不自动等于收入增长；价格下行后的用量弹性、正式订单和回款，才是需要继续验证的变量。", "event_ids": ["e-demo-3", "e-demo-4"]},
            "must_read": ["e-demo-1", "e-demo-3", "e-demo-4"],
            "market_space": [{"observation": "演示判断｜供给扩张与价格下行可能同时发生，收入空间需分别验证",
                "mechanism": "部署量增长可能推高需求，单位价格下降则压低每单位收入；最终还取决于供应商份额、服务成本和客户付费。",
                "boundary": "本期材料没有足够的客户预算、实际出货或付费数据，不能据此计算市场规模或增速。总投资额也不等于可获得订单。",
                "next_check": "对照客户预算、实际交付、同口径单价、付费转化和毛利，检查假设是否成立。",
                "event_ids": ["e-demo-3", "e-demo-4"]}],
            "level_summaries": {"AI 芯片及硬件": {"text": "演示：本层关注供给兑现与交付周期；判断景气需同时核对实际订单、库存与价格。", "event_ids": ["e-demo-3"]},
                "大模型厂商": {"text": "演示：本层关注价格与商业化，正式客户部署和实际回款比发布数量更能解释市场空间。", "event_ids": ["e-demo-2", "e-demo-4"]}}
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
