"""Desktop-first reading views over the single finance BP event ledger."""
from collections import defaultdict
from datetime import datetime
from urllib.parse import urlsplit

from trendradar.report.helpers import html_escape
from trendradar.ai.finance_bp import LEVELS, FACT_CATEGORIES


def _e(value):
    return html_escape(str(value or ""))


def _url(value):
    try:
        return _e(value) if urlsplit(str(value or "")).scheme in ("http", "https") else ""
    except ValueError:
        return ""


def _refs(ids, label="依据"):
    return '<span class="refs">' + label + " " + " ".join(
        f'<a href="#{_e(eid)}">[{n}]</a>' for n, eid in enumerate(ids, 1)) + "</span>"


def _fact_details(event):
    rows = ""
    for item in event.get("fact_items", []):
        scope = " · ".join(filter(None, (item.get("category"), item.get("period"), item.get("stage"),
                          item.get("measurement"), ((item.get("time_basis") or "记录时间") + " " +
                          item["reported_at"][:16].replace("T", " ")) if item.get("reported_at") else "")))
        sources = " · ".join(f'<a href="{_url(s.get("url"))}" target="_blank" rel="noopener noreferrer">{_e(s.get("name"))}</a>'
                             for s in item.get("sources", []) if _url(s.get("url")))
        rows += (f'<div class="fact-evidence"><div class="meta">{_e(scope)}</div>'
                 f'<blockquote>{_e(item["quote"])}</blockquote><div class="meta">原文片段 · {sources}</div></div>')
    return f'<details class="evidence-details"><summary>核对原文片段与数据口径</summary>{rows}</details>' if rows else ""


def _fact_board(events):
    """Organize extracted evidence, never generate causal connections or forecasts."""
    all_rows = [(event, item) for event in events for item in event.get("fact_items", [])]
    rows = ""
    for category in FACT_CATEGORIES:
        group = [(e, f) for e, f in all_rows if f["category"] == category]
        if not group:
            continue
        cells = ""
        for event, item in group:
            scope = " / ".join(filter(None, (item.get("period"), item.get("stage")))) or "本条片段未提供"
            # Never reconstruct a price/amount from disconnected number and
            # currency tokens: that loses billion/million and rate denominators.
            amount = item.get("measurement") or "本条片段未提供完整数值口径"
            cells += (f'<tr><td>{_e(event["subject"])}</td><td>{_e(item["statement"])}</td>'
                      f'<td>{_e(scope)}</td><td>{_e(amount)}</td>'
                      f'<td><a href="#{_e(event["event_id"])}" title="{_e(item["quote"])}">原文依据 ↗</a></td></tr>')
        rows += (f'<details class="fact-category"><summary>{category} · {len(group)} 条</summary>'
                 '<div class="table-scroll"><table><thead><tr><th>主体</th><th>已披露事实</th>'
                 f'<th>期间 / 阶段</th><th>原始数值 / 单位</th><th>出处</th></tr></thead><tbody>{cells}</tbody></table></div></details>')
    return ('<details class="panel fact-board"><summary class="section-title"><h2>事实对照</h2>'
            f'<span>{len(all_rows)} 条原文片段 · 按客观信息类型展开</span></summary>'
            '<p class="time-explainer">把相关材料放在一起，不表示它们具有因果关系。不同主体、期间、币种、单位及事件阶段不直接比较；未提供不等于零。金额不自动等同订单或收入。原文片段可核对，报道本身不代表独立核实。</p>'
            + rows + '</details>') if rows else ""


def _event(event):
    eid = _e(event["event_id"])
    sources = event.get("sources", [])
    original = _url(sources[0].get("url")) if sources else ""
    heading = f'<a href="{original}" target="_blank" rel="noopener noreferrer">{_e(event["title"])}</a>' if original else _e(event["title"])
    pending = event["materiality"] == "pending"
    meta = " · ".join(filter(None, (event.get("subject"), event.get("event_type"), "待核材料" if pending else event.get("certainty"), event.get("evidence_scope"))))
    citations = "".join(f'<a href="{_url(s["url"])}" target="_blank" rel="noopener noreferrer" '
                        f'title="{_e(s["title"])}">[{n}] {_e(s["name"])}'
                        f'<span class="citation-title">{_e(s["title"])}</span></a>'
                        for n, s in enumerate(sources, 1) if _url(s.get("url")))
    body = f'<p class="facts">{_e(event["facts"])}</p>'
    if not pending:
        body += _fact_details(event)
    return (f'<article class="event {"pending" if pending else ""}" id="{eid}">'
            f'<div class="meta">{_e(meta)}</div><h3>{heading}</h3>{body}'
            f'<div class="citations">原文证据 {citations}</div></article>')


def render_finance_html(digest, report_data, now=None):
    now = now or datetime.now()
    events = {e["event_id"]: e for e in digest["events"]}
    summary = digest["summary"]
    selected = set(digest.get("selected_event_ids", []))
    industry = [e for e in events.values() if e["event_id"] in selected and (e["level"] or e["market_only"])]
    company_event_ids = {eid for c in digest["companies"] for eid in c["event_ids"]}
    window = digest["window"]
    conclusions = ""
    for key, label, anchor in (("company_summary", "重点公司 · 事实摘要", "companies"), ("industry_summary", "AI 行业 · 事实摘要", "industry")):
        if key == "company_summary" and window["edition"] == "evening":
            continue
        value = summary.get(key)
        text = value["text"] if value else "本期尚无足够的带原文依据材料生成摘要，可查阅下方事件与覆盖状态。"
        conclusions += f'<div class="conclusion"><a class="eyebrow" href="#{anchor}">{label}</a><p>{_e(text)}</p>'
        if value:
            conclusions += _refs(value["event_ids"])
        conclusions += "</div>"
    must_read = ""
    for n, eid in enumerate(summary.get("must_read", []), 1):
        if eid in events:
            event = events[eid]
            must_read += f'<li><span class="rank">{n:02d}</span><a href="#{_e(eid)}">{_e(event["title"])}</a></li>'
    must_read = f'<aside class="must-read"><div class="eyebrow">重点事件索引</div><ol>{must_read}</ol></aside>' if must_read else ""
    market = _fact_board([e for e in events.values() if e["event_id"] in selected and e["materiality"] == "substantive"])
    nav, companies = "", ""
    rendered = set()
    def company_entry(eid):
        if eid in rendered:
            return f'<p class="shared-event"><a href="#{_e(eid)}">{_e(events[eid]["title"])}</a><span>共同事件 · 查看同一份证据 ↗</span></p>'
        rendered.add(eid)
        return _event(events[eid])
    for n, company in enumerate(digest["companies"]):
        active = bool(company["event_ids"])
        target = f"company-{n}" if active or company["pending_ids"] else f"company-state-{n}"
        nav += (f'<a class="company-link {"active" if active else "muted"}" href="#{target}">'
                f'<span>{_e(company["name"])}</span><small>{len(company["event_ids"]) or "—"}</small></a>')
        if not active and not company["pending_ids"]:
            continue
        content = "".join(company_entry(eid) for eid in company["event_ids"] if eid in events)
        pending = "".join(company_entry(eid) for eid in company["pending_ids"] if eid in events)
        if pending:
            content += f'<details class="pending-material"><summary>待核材料 · {len(company["pending_ids"])}</summary>{pending}</details>'
        brief = summary.get("company_briefs", {}).get(company["name"])
        if brief and len(company["event_ids"]) > 1:
            content = f'<p class="level-summary">{_e(brief["text"])} {_refs(brief["event_ids"])}</p>' + content
        companies += (f'<section class="company-group" id="company-{n}"><div class="company-heading"><h3>{_e(company["name"])}</h3>'
                      f'<span>{_e(company["status"])}</span></div>{content}</section>')
    states = "".join(f'<tr id="company-state-{n}"><td>{_e(c["name"])}</td><td>{_e(c["status"])}</td><td>{_e(c["coverage"])}</td></tr>' for n, c in enumerate(digest["companies"]))
    company_section = ""
    if digest["companies"]:
        company_section = (f'<section class="panel" id="companies"><div class="section-title"><h2>公司监控</h2>'
                           f'<span>{len(digest["companies"])} 组关注名单 · 保留全部实质事件</span></div>'
                           f'<div class="company-layout"><nav class="company-directory" aria-label="公司目录">{nav}'
                           '<p class="directory-note">灰色表示本期未检出实质更新或材料待核，不代表公司没有动态。完整采集状态见下方覆盖表。</p></nav>'
                           f'<div>{companies or "<p class=empty>本期未检出可确认的公司事件，请查看覆盖状态。</p>"}</div></div>'
                           f'<details class="coverage"><summary>查看全部公司状态与来源覆盖</summary><div class="table-scroll"><table><thead><tr><th>公司</th><th>本期状态</th><th>覆盖范围</th></tr></thead><tbody>{states}</tbody></table></div></details></section>')
    # A shared event is rendered once; the other section links to that exact ledger entry.
    def industry_entry(event):
        if event["event_id"] in company_event_ids:
            return (f'<p class="shared-event"><a href="#{_e(event["event_id"])}">{_e(event["title"])}</a>'
                    '<span>同属公司监控 · 查看同一份事件与证据 ↗</span></p>')
        return _event(event)
    levels_html = ""
    for level in LEVELS:
        rows = [e for e in industry if e["level"] == level and not e["market_only"]]
        if not rows:
            continue
        level_summary = summary.get("level_summaries", {}).get(level)
        introduction = (f'<p class="level-summary">{_e(level_summary["text"])} {_refs(level_summary["event_ids"])}</p>' if level_summary
                        else '<p class="level-summary muted">本层级暂无事实汇总；以下逐项查看事件证据。</p>')
        mainstream = [e for e in rows if e["company_tier"] == "mainstream"]
        mainstream.sort(key=lambda e: ({"us": 0, "cn": 1}.get(e["country"], 2), -(e["score"] or 0)))
        by_subject = defaultdict(list)
        for event in mainstream:
            by_subject[event["subject"]].append(event)
        body = ""
        for subject, group in by_subject.items():
            brief = summary.get("company_briefs", {}).get(subject)
            overview = f'<p class="level-summary">{_e(brief["text"])} {_refs(brief["event_ids"])}</p>' if brief and len(group) > 1 else ""
            body += f'<section class="industry-company"><h4>{_e(subject)}</h4>{overview}' + "".join(industry_entry(e) for e in group) + "</section>"
        for tier, label in (("vertical", "垂直领域公司"), ("emerging", "新兴与其他公司")):
            group = [e for e in rows if e["company_tier"] == tier]
            if group:
                body += f'<details class="secondary"><summary>{label} · {len(group)} 个事件</summary>' + "".join(industry_entry(e) for e in group) + "</details>"
        levels_html += f'<section class="industry-level"><h3>{level}</h3>{introduction}{body}</section>'
    market_rows = [e for e in industry if e["market_only"]]
    if market_rows:
        levels_html += '<details class="secondary"><summary>投资市场与交易情绪</summary>' + "".join(industry_entry(e) for e in market_rows) + '</details>'
    industry_section = (f'<details class="panel industry" id="industry"><summary class="section-title"><h2>行业动态</h2>'
                        f'<span>四层级 · {len(industry)} 个事件 · 点击展开</span></summary>'
                        f'{levels_html or "<p class=empty>本期没有达到展示标准的行业事件。</p>"}</details>')
    extras = [e for e in events.values() if e["materiality"] != "noise" and not e["companies"] and e not in industry]
    archive = ('<details class="panel"><summary>其他候选与待核材料</summary>' + "".join(_event(e) for e in extras) + '</details>') if extras else ""
    noise = [e for e in events.values() if e["materiality"] == "noise"]
    noise_html = '<details><summary>已排除的非实质材料与原因</summary>' + ''.join(f'<p>{_e(e["title"])}：{_e(e["facts"])}</p>' for e in noise) + '</details>' if noise else ''
    counts = digest["counts"]
    health = digest.get("health", {})
    notice = '<p class="notice">排版演示 · 公司事件、金额与原文片段均为虚构，不是真实新闻。</p>' if digest.get("demo") else ""
    if digest.get("synthesis_error"):
        notice += f'<p class="notice">{_e(digest["synthesis_error"])}</p>'
    history = "".join(f'<a data-date="{_e(h["date"])}" data-file="{_e(h["file"])}">{_e(h["date"])}</a>' for h in report_data.get("history_nav", [])[:14])
    return fr'''<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>市场与公司日报 · {_e(now.strftime("%Y-%m-%d"))}</title>
<style>
:root{{--paper:#fff;--ink:#172936;--muted:#647786;--line:#dde5eb;--blue:#215b86;--soft:#f1f6fa;--body-line:1.65}}
*{{box-sizing:border-box}}html{{scroll-behavior:smooth;scroll-padding-top:20px}}body{{margin:0;background:#f5f7f9;color:var(--ink);font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","PingFang SC","Microsoft YaHei",sans-serif;font-size:15px;line-height:var(--body-line)}}
a{{color:var(--blue);text-decoration:none}}a:hover{{text-decoration:underline}}a:focus-visible,summary:focus-visible,button:focus-visible{{outline:2px solid #437ba4;outline-offset:4px}}button{{font:inherit;cursor:pointer}}.shell{{max-width:1220px;margin:auto;padding:32px 36px 40px}}.masthead{{border-top:4px solid #163e5c;border-bottom:1px solid var(--line);padding:20px 0;display:flex;justify-content:space-between;align-items:center;gap:20px}}h1,h2,h3,h4,p{{margin:0}}h1{{font-size:30px;font-weight:650;letter-spacing:-.7px;line-height:1.3}}.eyebrow{{font-size:12px;font-weight:650;letter-spacing:1px;color:var(--blue)}}.edition{{margin-top:8px;color:var(--muted);font-size:12px}}.reading-toggle{{background:white;border:1px solid #bfd0df;padding:7px 12px;color:var(--blue);font-size:12px}}.time-explainer{{font-size:12px;color:var(--muted);padding:12px 0;border-bottom:1px solid var(--line)}}.date-nav{{display:flex;gap:16px;overflow:auto;padding:12px 0;font-size:12px;white-space:nowrap}}.date-nav a{{cursor:pointer}}.date-nav .latest{{font-weight:650}}
.panel{{background:var(--paper);border:1px solid var(--line);border-top:3px solid #7898b0;margin:24px 0;padding:24px 28px}}.section-title{{display:flex;align-items:baseline;justify-content:space-between;gap:12px;border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:16px}}.section-title h2{{font-size:20px;line-height:1.4}}.section-title>span{{font-size:12px;color:var(--muted)}}.opening{{display:grid;grid-template-columns:minmax(0,1fr) 280px;gap:30px}}.opening:has(.conclusions:only-child){{grid-template-columns:1fr}}.conclusion+.conclusion{{border-top:1px solid var(--line);padding-top:16px;margin-top:16px}}.conclusion p{{margin-top:6px}}.refs{{font-size:12px;color:var(--muted);display:inline-block;margin-top:6px}}.refs a{{padding:3px}}.must-read{{border-left:1px solid var(--line);padding-left:24px}}.must-read ol{{padding:0;margin:8px 0;list-style:none}}.must-read li{{display:flex;gap:10px;border-bottom:1px solid var(--line);padding:10px 0;font-size:13px;line-height:1.6}}.rank{{color:#8a9bab;font-variant-numeric:tabular-nums}}
.fact-board{{border-top-color:#426f8d;background:linear-gradient(110deg,#f7fafc,#fff 70%)}}.fact-board>summary{{display:list-item}}.fact-board>summary h2{{display:inline;margin-right:18px}}.fact-board:not([open])>summary{{margin:0;padding:0;border:0}}.fact-category{{padding:12px 0;border-top:1px solid var(--line)}}.fact-category table{{table-layout:fixed;min-width:650px}}.fact-category th:nth-child(2){{width:40%}}.evidence-details{{margin-top:8px;color:var(--muted);font-size:12px}}.fact-evidence{{padding:10px 12px;margin-top:8px;background:var(--soft);border-left:2px solid #8da9bc}}blockquote{{margin:6px 0;font-size:13px;line-height:var(--body-line);overflow-wrap:anywhere;color:var(--ink)}}
.company-layout{{display:grid;grid-template-columns:190px minmax(0,1fr);gap:28px}}.company-directory{{align-self:start;position:sticky;top:16px;border-right:1px solid var(--line);padding-right:18px}}.company-link{{display:flex;justify-content:space-between;padding:4px 0;font-size:13px;line-height:1.6}}.company-link.active{{font-weight:600}}.company-link.muted{{color:#8795a1}}.company-link small{{font-variant-numeric:tabular-nums}}.directory-note{{color:var(--muted);font-size:11px;line-height:1.6;margin-top:14px}}.company-group+.company-group{{margin-top:24px;padding-top:20px;border-top:2px solid #d3e0e9}}.company-heading{{display:flex;align-items:baseline;gap:14px;padding-bottom:8px}}.company-heading h3{{font-size:18px}}.company-heading span{{font-size:12px;color:var(--muted)}}.event{{padding:13px 0;border-bottom:1px solid var(--line);scroll-margin-top:20px}}.event:target{{background:#edf4f9;outline:8px solid #edf4f9}}.meta{{font-size:11px;color:var(--muted);margin-bottom:4px}}.event h3{{font-size:16px;font-weight:600;line-height:1.55;margin-bottom:8px}}.event h3 a{{color:var(--ink)}}.facts{{font-size:14px;line-height:var(--body-line)}}.interpretation,.next{{font-size:13px;line-height:var(--body-line);margin-top:6px}}.next{{color:var(--muted)}}.citations{{display:flex;gap:8px;flex-wrap:wrap;font-size:11px;color:var(--muted);margin-top:8px}}.citations a{{position:relative}}.citation-title{{display:none;position:absolute;left:0;bottom:100%;width:300px;padding:10px;background:#193b53;color:white;font-size:12px;z-index:3;box-shadow:0 2px 10px #0002}}.citations a:hover .citation-title,.citations a:focus .citation-title{{display:block}}
summary{{cursor:pointer;list-style-position:inside;font-size:13px}}summary::marker{{color:#7090a8}}details.industry>summary{{display:list-item}}details.industry:not([open])>summary{{margin-bottom:0;padding-bottom:0;border-bottom:0}}details.industry>summary h2{{display:inline;font-size:20px;margin-right:20px}}.industry{{border-top-color:#9aafc2}}.industry-level+.industry-level{{border-top:2px solid #d6e2ea;margin-top:28px;padding-top:22px}}.industry-level>h3{{font-size:18px;margin-bottom:12px}}.level-summary{{background:var(--soft);padding:14px 16px;font-size:14px;margin-bottom:14px}}.industry-company h4{{font-size:15px;margin:14px 0 0;color:var(--blue)}}.secondary,.pending-material{{border-top:1px solid var(--line);padding-top:12px;margin-top:12px}}.pending{{background:#f8fafb}}.shared-event{{font-size:14px;padding:12px 0;border-bottom:1px solid var(--line)}}.shared-event span{{display:block;color:var(--muted);font-size:11px;margin-top:4px}}.coverage{{margin-top:20px;padding-top:14px;border-top:1px solid var(--line)}}.table-scroll{{overflow:auto}}table{{width:100%;border-collapse:collapse;font-size:12px;margin-top:12px}}th,td{{text-align:left;padding:8px;border-bottom:1px solid var(--line);vertical-align:top}}.empty,.muted{{color:var(--muted)}}.notice{{padding:12px 16px;background:#eef4f8;font-size:13px;margin:12px 0}}footer{{font-size:12px;color:var(--muted);padding:12px 0}}footer p{{margin:6px 0}}
body.phone-reading .shell{{max-width:780px}}body.phone-reading .opening,body.phone-reading .company-layout{{grid-template-columns:1fr}}body.phone-reading .company-directory{{position:static;display:flex;flex-wrap:wrap;gap:4px 18px;border-right:0;border-bottom:1px solid var(--line);padding-bottom:14px}}body.phone-reading .company-link{{gap:10px}}body.phone-reading .must-read{{border-left:0;border-top:1px solid var(--line);padding:16px 0 0}}
@media(max-width:800px){{.shell{{padding:16px}}.masthead{{align-items:start}}h1{{font-size:25px}}.panel{{padding:18px;margin:18px 0}}.opening,.company-layout{{grid-template-columns:1fr}}.company-directory{{position:static;display:flex;flex-wrap:wrap;gap:3px 16px;border-right:0}}.company-link{{gap:12px}}.directory-note{{width:100%}}.must-read{{border-left:0;border-top:1px solid var(--line);padding:16px 0 0}}.section-title{{display:block}}.section-title>span{{display:block;margin-top:6px}}}}@media print{{.reading-toggle,.date-nav{{display:none}}.shell{{max-width:none;padding:0}}.company-directory{{position:static}}}}
</style></head><body><main class="shell"><header class="masthead"><div><div class="eyebrow">COMPANY & MARKET INTELLIGENCE</div><h1>市场与公司日报</h1><div class="edition">{_e(window['label'])} · {_e(window['start'][:16].replace('T',' '))} — {_e(window['end'][:16].replace('T',' '))} 北京时间</div></div><button class="reading-toggle" type="button" aria-pressed="false">切换手机阅读</button></header>
<p class="time-explainer">阅读说明：原文证据旁的 [数字] 是引用序号，不是热度或排名。{_e(window['time_note'])}</p>
<nav class="date-nav" aria-label="报告日期"><a class="latest">最新日报 ↗</a>{history}</nav>{notice}
<section class="panel opening"><div class="conclusions">{conclusions}</div>{must_read}</section>{market}{company_section}{industry_section}{archive}
<footer><details><summary>数据范围与采集状态</summary><p>公司候选 {counts['company_candidates']} 条 · 行业候选 {counts['industry_candidates']} 条 · 实质事件 {counts['events']} 个 · 综述参考 {counts.get('synthesis_events',counts['events'])} 个事件 · 待核 {counts['pending']} 条 · 窗口外排除 {counts['out_of_window']} 条。行业候选超出分析预算 {counts['industry_deferred']} 条。</p><p>RSS 渠道 {health.get('rss_sources',0)} 个，本轮失败 {health.get('rss_failed',0)} 个。发现渠道可用不等于全量覆盖；报道数量不代表独立验证。AI 仅整理与呈现材料，不提供判断意见；原文片段可核对不等于报道已经独立核实。</p>{noise_html}</details><p>由 Coco Wang 制作</p></footer></main>
<script>
const toggle=document.querySelector('.reading-toggle');toggle.addEventListener('click',()=>{{const on=document.body.classList.toggle('phone-reading');toggle.setAttribute('aria-pressed',String(on));toggle.textContent=on?'切换电脑阅读':'切换手机阅读';}});
const marker='/output/html/';const href=location.href.split('#')[0];let base;
if(href.includes(marker))base=new URL(href.split(marker)[0]+marker);
else if(/\/(?:\d{{4}}-\d{{2}}-\d{{2}}|latest)\/[^/]+\.html$/.test(new URL(href).pathname))base=new URL('../',href);
else if(new URL(href).pathname.endsWith('/output/index.html'))base=new URL('html/',new URL('.',href));
else base=new URL('output/html/',new URL('.',href));
document.querySelector('.latest').href={'href' if digest.get('demo') else "new URL('latest/daily.html',base)"};
document.querySelectorAll('[data-date]').forEach(a=>{{a.href=new URL(a.dataset.date+'/'+a.dataset.file,base);}});
function reveal(id){{const target=document.getElementById(id);if(!target)return;let p=target.parentElement;while(p){{if(p.tagName==='DETAILS')p.open=true;p=p.parentElement;}}target.scrollIntoView({{block:'start'}});}}
document.addEventListener('click',e=>{{const a=e.target.closest('a[href^="#"]');if(a){{const id=a.getAttribute('href').slice(1);if(document.getElementById(id)){{e.preventDefault();history.replaceState(null,'','#'+id);reveal(id);}}}}}});if(location.hash)reveal(location.hash.slice(1));
</script></body></html>'''


def render_finance_email(digest, report_url):
    """A small table-based email, safe for Outlook's Word rendering engine."""
    font = "font-family:Arial,'Microsoft YaHei',sans-serif;"
    cell = font + "padding:12px 24px;font-size:14px;line-height:1.7;color:#203544;"
    summary = digest["summary"]
    rows = '<tr><td bgcolor="#1c4664" style="' + cell + 'color:white;font-size:21px;font-weight:bold;">市场与公司日报</td></tr>'
    rows += f'<tr><td style="{cell}font-size:12px;color:#647786;">{_e(digest["window"]["label"])} · {_e(digest["window"]["end"][:16].replace("T", " "))} 北京时间</td></tr>'
    if digest.get("demo"):
        rows += f'<tr><td style="{cell}background:#eef4f8;">排版演示：公司事件、金额与原文片段均为虚构，不是真实新闻。</td></tr>'
    for key, label in (("company_summary", "重点公司摘要"), ("industry_summary", "行业动态摘要")):
        if key == "company_summary" and digest["window"]["edition"] == "evening":
            continue
        value = summary.get(key)
        text = value["text"] if value else "本期没有足够的带原文依据材料生成摘要，请查阅网页中的事件与覆盖状态。"
        rows += f'<tr><td style="{cell}"><strong style="color:#215b86;">{label}</strong><br>{_e(text)}</td></tr>'
    events = {e["event_id"]: e for e in digest["events"]}
    for eid in summary.get("must_read", [])[:5]:
        if eid not in events:
            continue
        event = events[eid]
        link = _url(report_url)
        link = (link + "#" + _e(eid)) if link else ""
        title = f'<a href="{link}" style="color:#215b86;">{_e(event["title"])}</a>' if link else _e(event["title"])
        rows += f'<tr><td style="{cell}border-top:1px solid #e2e8ed;"><strong>{title}</strong><br>{_e(event["facts"][:180])}</td></tr>'
    if _url(report_url):
        rows += f'<tr><td style="{cell}"><a href="{_url(report_url)}" style="color:#215b86;font-weight:bold;">打开完整电脑网页报告 →</a><br><span style="font-size:12px;color:#647786;">公司状态、事实对照、原文片段和链接均在网页；判断留给读者。</span></td></tr>'
    rows += f'<tr><td style="{cell}font-size:11px;color:#647786;">由 Coco Wang 制作</td></tr>'
    return ('<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>市场与公司日报</title></head>'
            '<body style="margin:0;background:#f2f5f8;"><table role="presentation" width="100%" cellpadding="0" cellspacing="0"><tr><td align="center" style="padding:20px 8px;">'
            '<table role="presentation" width="640" cellpadding="0" cellspacing="0" bgcolor="#ffffff" style="width:100%;max-width:640px;border:1px solid #dde5eb;">'
            + rows + '</table></td></tr></table></body></html>')
