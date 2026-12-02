# coding=utf-8
"""
AI 分析器模块

调用 AI 大模型对热点新闻进行深度分析
基于 LiteLLM 统一接口，支持 100+ AI 提供商
"""

import json
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, NamedTuple, Optional

from trendradar.ai.client import AIClient
from trendradar.ai.prompt_loader import load_prompt_template


@dataclass
class AIAnalysisResult:
    """AI 分析结果"""
    # 新版 5 核心板块
    core_trends: str = ""                # 核心热点与舆情态势
    sentiment_controversy: str = ""      # 舆论风向与争议
    signals: str = ""                    # 异动与弱信号
    rss_insights: str = ""               # RSS 深度洞察
    outlook_strategy: str = ""           # 研判与策略建议
    standalone_summaries: Dict[str, str] = field(default_factory=dict)  # 独立展示区概括 {源ID: 概括}
    industry_summaries: Dict[str, str] = field(default_factory=dict)   # （旧版兼容）行业区关键词聚类总结
    industry_clusters: List[Dict] = field(default_factory=list)         # 行业区按公司主体聚合 [{group, company, summary, titles}]
    industry_level_summaries: Dict[str, str] = field(default_factory=dict)  # 产业层级总结 {"层级名": 2-3句}
    cfo_top_signals: List[Dict] = field(default_factory=list)           # CFO 商业信号 Top 5
    company_summaries: List[Dict] = field(default_factory=list)          # 有动态公司的逐公司摘要与证据
    finance_digest: Optional[Dict] = None  # 方案 B：网页/邮件共享的事件与财务 BP 判断

    # 基础元数据
    raw_response: str = ""               # 原始响应
    success: bool = False                # 是否成功
    skipped: bool = False                # 是否因无内容跳过（非失败）
    error: str = ""                      # 错误信息

    # 新闻数量统计
    total_news: int = 0                  # 总新闻数（热榜+RSS）
    analyzed_news: int = 0               # 实际分析的新闻数
    max_news_limit: int = 0              # 分析上限配置值
    hotlist_count: int = 0               # 热榜新闻数（总数）
    rss_count: int = 0                   # RSS 新闻数（总数）
    hotlist_analyzed: int = 0            # 热榜实际分析数
    rss_analyzed: int = 0               # RSS 实际分析数
    standalone_analyzed: int = 0        # 独立展示区实际分析数
    ai_mode: str = ""                    # AI 分析使用的模式 (daily/current/incremental)
    include_rss: bool = True             # 是否启用 RSS 分析
    include_standalone: bool = False     # 是否启用独立展示区分析


class PreparedNewsContent(NamedTuple):
    news_content: str
    rss_content: str
    hotlist_total: int
    rss_total: int
    analyzed_count: int
    hotlist_analyzed: int
    rss_analyzed: int
    selected_hotlist_stats: List[Dict]
    selected_rss_stats: List[Dict]


class AIAnalyzer:
    """AI 分析器"""

    def __init__(
        self,
        ai_config: Dict[str, Any],
        analysis_config: Dict[str, Any],
        get_time_func: Callable,
        debug: bool = False,
    ):
        """
        初始化 AI 分析器

        Args:
            ai_config: AI 模型配置（LiteLLM 格式）
            analysis_config: AI 分析功能配置（language, prompt_file 等）
            get_time_func: 获取当前时间的函数
            debug: 是否开启调试模式
        """
        self.ai_config = ai_config
        self.analysis_config = analysis_config
        self.get_time_func = get_time_func
        self.debug = debug

        # 创建 AI 客户端（基于 LiteLLM）
        self.client = AIClient(ai_config)

        # 验证配置
        valid, error = self.client.validate_config()
        if not valid:
            print(f"[AI] 配置警告: {error}")

        # 从分析配置获取功能参数
        self.max_news = analysis_config.get("MAX_NEWS_FOR_ANALYSIS", 50)
        self.include_rss = analysis_config.get("INCLUDE_RSS", True)
        self.include_rank_timeline = analysis_config.get("INCLUDE_RANK_TIMELINE", False)
        self.include_standalone = analysis_config.get("INCLUDE_STANDALONE", False)
        self.language = analysis_config.get("LANGUAGE", "Chinese")

        # 加载提示词模板
        self.system_prompt, self.user_prompt_template = load_prompt_template(
            analysis_config.get("PROMPT_FILE", "ai_analysis_prompt.txt"),
            label="AI",
        )

    def analyze(
        self,
        stats: List[Dict],
        rss_stats: Optional[List[Dict]] = None,
        report_mode: str = "daily",
        report_type: str = "当日汇总",
        platforms: Optional[List[str]] = None,
        keywords: Optional[List[str]] = None,
        standalone_data: Optional[Dict] = None,
    ) -> AIAnalysisResult:
        """
        执行 AI 分析

        Args:
            stats: 热榜统计数据
            rss_stats: RSS 统计数据
            report_mode: 报告模式
            report_type: 报告类型
            platforms: 平台列表
            keywords: 关键词列表

        Returns:
            AIAnalysisResult: 分析结果
        """
        
        # 打印配置信息方便调试
        model = self.ai_config.get("MODEL", "unknown")
        api_key = self.client.api_key or ""
        api_base = self.ai_config.get("API_BASE", "")
        masked_key = f"{api_key[:5]}******" if len(api_key) >= 5 else "******"
        model_display = model.replace("/", "/\u200b") if model else "unknown"

        print(f"[AI] 模型: {model_display}")
        print(f"[AI] Key : {masked_key}")

        if api_base:
            print(f"[AI] 接口: 存在自定义 API 端点")

        timeout = self.ai_config.get("TIMEOUT", 120)
        max_tokens = self.ai_config.get("MAX_TOKENS", 5000)
        print(f"[AI] 参数: timeout={timeout}, max_tokens={max_tokens}")

        if not self.client.api_key:
            return AIAnalysisResult(
                success=False,
                error="未配置 AI API Key，请在 config.yaml 或环境变量 AI_API_KEY 中设置"
            )

        # 准备新闻内容并获取统计数据
        prepared = self._prepare_news_content(stats, rss_stats)
        total_news = prepared.hotlist_total + prepared.rss_total

        if not prepared.news_content and not prepared.rss_content:
            return AIAnalysisResult(
                success=False,
                skipped=True,
                error="本轮无新增热点内容，跳过 AI 分析",
                total_news=total_news,
                hotlist_count=prepared.hotlist_total,
                rss_count=prepared.rss_total,
                analyzed_news=0,
                max_news_limit=self.max_news
            )

        # 构建提示词
        current_time = self.get_time_func().strftime("%Y-%m-%d %H:%M:%S")

        # 提取关键词（只取有命中新闻的词组；零命中公司不进入 AI 视野，
        # 否则 AI 会在摘要里逐个"交代"无动态公司，与页面灰色名单重复）
        if not keywords:
            keywords = (
                [s.get("word", "") for s in stats if s.get("word") and s.get("titles")]
                if stats
                else []
            )

        # 使用安全的字符串替换，避免模板中其他花括号（如 JSON 示例）被误解析
        user_prompt = self.user_prompt_template
        user_prompt = user_prompt.replace("{report_mode}", report_mode)
        user_prompt = user_prompt.replace("{report_type}", report_type)
        user_prompt = user_prompt.replace("{current_time}", current_time)
        user_prompt = user_prompt.replace("{news_count}", str(prepared.hotlist_total))
        user_prompt = user_prompt.replace("{rss_count}", str(prepared.rss_total))
        user_prompt = user_prompt.replace("{platforms}", ", ".join(platforms) if platforms else "多平台")
        user_prompt = user_prompt.replace("{keywords}", ", ".join(keywords[:20]) if keywords else "无")
        user_prompt = user_prompt.replace("{news_content}", prepared.news_content)
        user_prompt = user_prompt.replace("{rss_content}", prepared.rss_content)
        user_prompt = user_prompt.replace("{language}", self.language)
        user_prompt = user_prompt.replace(
            "{industry_clusters}", self._prepare_industry_clusters(
                prepared.selected_hotlist_stats, prepared.selected_rss_stats
            )
        )

        # 构建独立展示区内容
        standalone_content = ""
        standalone_count = 0
        if self.include_standalone and standalone_data:
            standalone_content, standalone_count = self._prepare_standalone_content(standalone_data)
        user_prompt = user_prompt.replace("{standalone_content}", standalone_content)

        if self.debug:
            print("\n" + "=" * 80)
            print("[AI 调试] 发送给 AI 的完整提示词")
            print("=" * 80)
            if self.system_prompt:
                print("\n--- System Prompt ---")
                print(self.system_prompt)
            print("\n--- User Prompt ---")
            print(user_prompt)
            print("=" * 80 + "\n")

        # 调用 AI API（使用 LiteLLM）
        try:
            response = self._call_ai(user_prompt)
            result = self._parse_response(response)

            # JSON 解析失败时的重试兜底（仅重试一次）
            if result.error and "JSON 解析错误" in result.error:
                print(f"[AI] JSON 解析失败，尝试让 AI 修复...")
                retry_result = self._retry_fix_json(response, result.error)
                if retry_result and retry_result.success and not retry_result.error:
                    print("[AI] JSON 修复成功")
                    retry_result.raw_response = response
                    result = retry_result
                else:
                    print("[AI] JSON 修复失败，使用原始文本兜底")

            # 如果配置未启用 RSS 分析，强制清空 AI 返回的 RSS 洞察
            if not self.include_rss:
                result.rss_insights = ""

            # 如果配置未启用 standalone 分析，强制清空
            if not self.include_standalone:
                result.standalone_summaries = {}

            # 仅让有原文证据的结构化条目进入网页，避免模型生成的标题无法回溯。
            self._validate_evidence(
                result, prepared.selected_hotlist_stats, prepared.selected_rss_stats
            )

            # 填充统计数据
            result.total_news = total_news
            result.hotlist_count = prepared.hotlist_total
            result.rss_count = prepared.rss_total
            result.analyzed_news = prepared.analyzed_count
            result.hotlist_analyzed = prepared.hotlist_analyzed
            result.rss_analyzed = prepared.rss_analyzed
            result.standalone_analyzed = standalone_count
            result.max_news_limit = self.max_news
            result.include_rss = self.include_rss
            result.include_standalone = self.include_standalone
            return result
        except Exception as e:
            error_type = type(e).__name__
            error_msg = str(e)

            # 截断过长的错误消息
            if len(error_msg) > 200:
                error_msg = error_msg[:200] + "..."
            friendly_msg = f"AI 分析失败 ({error_type}): {error_msg}"

            return AIAnalysisResult(
                success=False,
                error=friendly_msg
            )

    @staticmethod
    def _validate_evidence(
        result: AIAnalysisResult,
        selected_hotlist_stats: List[Dict],
        selected_rss_stats: List[Dict],
    ) -> None:
        """只保留输入中真实存在的标题和公司组；无证据的信号不展示。"""
        selected = selected_hotlist_stats + selected_rss_stats
        all_titles = {
            title.get("title", "")
            for stat in selected
            for title in stat.get("titles", [])
            if isinstance(title, dict) and title.get("title")
        }
        company_titles = {}
        industry_titles = {}
        for stat in selected:
            category = stat.get("category") or ""
            target = company_titles if any(part in category for part in ("公司", "客户", "监控")) else industry_titles
            target.setdefault(stat.get("word"), set()).update(
                title.get("title") for title in stat.get("titles", [])
                if isinstance(title, dict) and title.get("title")
            )

        validated_companies = []
        seen_companies = set()
        for item in result.company_summaries:
            company = item["company"]
            if company in seen_companies:
                continue
            titles = [title for title in item["titles"] if title in company_titles.get(company, set())]
            if titles:
                validated_companies.append({**item, "titles": list(dict.fromkeys(titles))})
                seen_companies.add(company)
        result.company_summaries = validated_companies

        all_industry_titles = set().union(*industry_titles.values()) if industry_titles else set()
        validated_clusters = []
        for cluster in result.industry_clusters:
            allowed = all_industry_titles if cluster.get("section") == "market" else industry_titles.get(cluster.get("group"), set())
            titles = [title for title in cluster.get("titles", []) if title in allowed]
            if titles:
                validated_clusters.append({**cluster, "titles": list(dict.fromkeys(titles))})
        result.industry_clusters = validated_clusters
        result.industry_level_summaries = {
            group: summary for group, summary in result.industry_level_summaries.items()
            if group in industry_titles
        }

        validated_signals = []
        for item in result.cfo_top_signals:
            titles = [title for title in item["titles"] if title in all_titles]
            if titles:
                validated_signals.append({**item, "titles": list(dict.fromkeys(titles))})
        result.cfo_top_signals = validated_signals[:5]

    def _prepare_industry_clusters(
        self,
        stats: List[Dict],
        rss_stats: Optional[List[Dict]] = None,
    ) -> str:
        """构建行业区"公司/主题聚类"清单（供 AI 逐簇生成一段话总结）

        聚类键为 "组名/命中词"（与前端渲染的聚类键一致），
        AI 需以该键为 key 返回 industry_summaries。
        """
        def _is_company_cat(name):
            return bool(name) and any(h in name for h in ("公司", "客户", "监控"))

        # 按层级（词组）列出全部行业条目，供 AI 判断每条的公司主体并聚合
        by_group = {}
        seen_titles = set()
        for stat_list in (stats or [], rss_stats or []):
            for stat in stat_list:
                cat = stat.get("category")
                if not cat or _is_company_cat(cat):
                    continue
                word = stat.get("word", "")
                for t in stat.get("titles", []):
                    if not isinstance(t, dict):
                        continue
                    title = t.get("title", "")
                    if not title or title in seen_titles:
                        continue
                    seen_titles.add(title)
                    by_group.setdefault(word, []).append(t)

        lines = []
        for word, items in by_group.items():
            lines.append(f"\n[层级：{word}] ({len(items)}条)")
            for t in items:
                source = t.get("source_name", "")
                lines.append(f"- [{source}] {t.get('title', '')}")
        return "\n".join(lines) if lines else "（本次无行业动态条目，industry_clusters 返回空数组即可）"

    def _prepare_news_content(
        self,
        stats: List[Dict],
        rss_stats: Optional[List[Dict]] = None,
    ) -> PreparedNewsContent:
        hotlist_total = sum(len(s.get("titles", [])) for s in stats or [])
        rss_total = sum(len(s.get("titles", [])) for s in rss_stats or [])

        def is_company(category: str) -> bool:
            return any(part in (category or "") for part in ("公司", "客户", "监控"))

        # 四条轮转队列使公司/行业、热榜/RSS 都有进入分析的机会；
        # 每组逐轮取一条，避免首个高频公司耗尽整轮配额。
        lanes = {key: OrderedDict() for key in (
            "company_hot", "company_rss", "industry_hot", "industry_rss"
        )}
        for source_kind, stat_list in (("hot", stats or []), ("rss", rss_stats or [])):
            if source_kind == "rss" and not self.include_rss:
                continue
            for stat in stat_list:
                word = stat.get("word", "")
                if not word:
                    continue
                key = f"{'company' if is_company(stat.get('category')) else 'industry'}_{source_kind}"
                group = (stat.get("category") or "", word)
                queue = lanes[key].setdefault(group, deque())
                queue.extend(t for t in stat.get("titles", []) if isinstance(t, dict) and t.get("title"))

        selected = {"hot": OrderedDict(), "rss": OrderedDict()}
        seen_titles = set()
        lane_order = ("company_hot", "industry_rss", "company_rss", "industry_hot")
        while len(seen_titles) < self.max_news and any(lanes.values()):
            progressed = False
            for lane in lane_order:
                if not lanes[lane]:
                    continue
                group, queue = lanes[lane].popitem(last=False)
                while queue:
                    item = queue.popleft()
                    normalized = " ".join(item["title"].casefold().split())
                    # 同一篇文章在不同监控公司/产业层级下可分别提供证据；
                    # 只在同一个词组内合并热榜和 RSS 的重复标题。
                    dedupe_key = (group, normalized)
                    if dedupe_key in seen_titles:
                        continue
                    seen_titles.add(dedupe_key)
                    kind = "rss" if lane.endswith("rss") else "hot"
                    selected[kind].setdefault(group, []).append(item)
                    progressed = True
                    break
                if queue:
                    lanes[lane][group] = queue
                if len(seen_titles) >= self.max_news:
                    break
            if not progressed:
                break

        def make_stats(kind):
            return [
                {"category": category, "word": word, "titles": titles}
                for (category, word), titles in selected[kind].items()
            ]

        selected_hotlist_stats = make_stats("hot")
        selected_rss_stats = make_stats("rss")
        news_lines = []
        for stat in selected_hotlist_stats:
            news_lines.append(f"\n**{stat['category']} / {stat['word']}**")
            for item in stat["titles"]:
                source = item.get("source_name") or item.get("source") or "未知来源"
                line = f"- [{source}] {item['title']}"
                if item.get("time_display"):
                    line += f" | {item['time_display']}"
                news_lines.append(line)

        rss_lines = []
        for stat in selected_rss_stats:
            rss_lines.append(f"\n**{stat['category']} / {stat['word']}**")
            for item in stat["titles"]:
                source = item.get("source_name") or item.get("feed_name") or "未知来源"
                line = f"- [{source}] {item['title']}"
                if item.get("time_display"):
                    line += f" | {item['time_display']}"
                summary = (item.get("summary") or "").strip()
                if summary and summary != item["title"]:
                    line += f" | 摘要:{summary[:220]}"
                rss_lines.append(line)

        hot_count = sum(len(s["titles"]) for s in selected_hotlist_stats)
        rss_count = sum(len(s["titles"]) for s in selected_rss_stats)
        return PreparedNewsContent(
            news_content="\n".join(news_lines),
            rss_content="\n".join(rss_lines),
            hotlist_total=hotlist_total,
            rss_total=rss_total,
            analyzed_count=hot_count + rss_count,
            hotlist_analyzed=hot_count,
            rss_analyzed=rss_count,
            selected_hotlist_stats=selected_hotlist_stats,
            selected_rss_stats=selected_rss_stats,
        )

    def _call_ai(self, user_prompt: str) -> str:
        """调用 AI API（使用 LiteLLM）"""
        messages = []
        if self.system_prompt:
            messages.append({"role": "system", "content": self.system_prompt})
        messages.append({"role": "user", "content": user_prompt})

        return self.client.chat(messages)

    def _retry_fix_json(self, original_response: str, error_msg: str) -> Optional[AIAnalysisResult]:
        """
        JSON 解析失败时，请求 AI 修复 JSON（仅重试一次）

        使用轻量 prompt，不重复原始分析的 system prompt，节省 token。

        Args:
            original_response: AI 原始响应（JSON 格式有误）
            error_msg: JSON 解析的错误信息

        Returns:
            修复后的分析结果，失败时返回 None
        """
        messages = [
            {
                "role": "system",
                "content": (
                    "你是一个 JSON 修复助手。用户会提供一段格式有误的 JSON 和错误信息，"
                    "你需要修复 JSON 格式错误并返回正确的 JSON。\n"
                    "常见问题：字符串值内的双引号未转义、缺少逗号、字符串未正确闭合等。\n"
                    "只返回纯 JSON，不要包含 markdown 代码块标记（如 ```json）或任何说明文字。"
                ),
            },
            {
                "role": "user",
                "content": (
                    f"以下 JSON 解析失败：\n\n"
                    f"错误：{error_msg}\n\n"
                    f"原始内容：\n{original_response}\n\n"
                    f"请修复以上 JSON 中的格式问题（如值中的双引号改用中文引号「」或转义 \\\"、"
                    f"缺少逗号、不完整的字符串等），保持原始内容语义不变，只修复格式。"
                    f"直接返回修复后的纯 JSON。"
                ),
            },
        ]

        try:
            response = self.client.chat(messages)
            return self._parse_response(response)
        except Exception as e:
            print(f"[AI] 重试修复 JSON 异常: {type(e).__name__}: {e}")
            return None

    def _format_time_range(self, first_time: str, last_time: str) -> str:
        """格式化时间范围（简化显示，只保留时分）"""
        def extract_time(time_str: str) -> str:
            if not time_str:
                return "-"
            # 尝试提取 HH:MM 部分
            if " " in time_str:
                parts = time_str.split(" ")
                if len(parts) >= 2:
                    time_part = parts[1]
                    if ":" in time_part:
                        return time_part[:5]  # HH:MM
            elif ":" in time_str:
                return time_str[:5]
            # 处理 HH-MM 格式
            result = time_str[:5] if len(time_str) >= 5 else time_str
            if len(result) == 5 and result[2] == '-':
                result = result.replace('-', ':')
            return result

        first = extract_time(first_time)
        last = extract_time(last_time)

        if first == last or last == "-":
            return first
        return f"{first}~{last}"

    def _format_rank_timeline(self, rank_timeline: List[Dict]) -> str:
        """格式化排名时间线"""
        if not rank_timeline:
            return "-"

        parts = []
        for item in rank_timeline:
            time_str = item.get("time", "")
            if len(time_str) == 5 and time_str[2] == '-':
                time_str = time_str.replace('-', ':')
            rank = item.get("rank")
            if rank is None:
                parts.append(f"0({time_str})")
            else:
                parts.append(f"{rank}({time_str})")

        return "→".join(parts)

    def _prepare_standalone_content(self, standalone_data: Dict) -> tuple:
        """
        将独立展示区数据转为文本，注入 AI 分析 prompt

        Args:
            standalone_data: 独立展示区数据 {"platforms": [...], "rss_feeds": [...]}

        Returns:
            tuple: (格式化的文本内容, 独立展示区条目数)
        """
        lines = []

        # 热榜平台
        for platform in standalone_data.get("platforms", []):
            platform_id = platform.get("id", "")
            platform_name = platform.get("name", platform_id)
            items = platform.get("items", [])
            if not items:
                continue

            lines.append(f"### [{platform_name}]")
            for item in items:
                title = item.get("title", "")
                if not title:
                    continue

                line = f"- {title}"

                # 排名信息
                ranks = item.get("ranks", [])
                if ranks:
                    min_rank = min(ranks)
                    max_rank = max(ranks)
                    rank_str = f"{min_rank}" if min_rank == max_rank else f"{min_rank}-{max_rank}"
                    line += f" | 排名:{rank_str}"

                # 时间范围
                first_time = item.get("first_time", "")
                last_time = item.get("last_time", "")
                if first_time:
                    time_str = self._format_time_range(first_time, last_time)
                    line += f" | 时间:{time_str}"

                # 出现次数
                count = item.get("count", 1)
                if count > 1:
                    line += f" | 出现:{count}次"

                # 排名轨迹（如果启用）
                if self.include_rank_timeline:
                    rank_timeline = item.get("rank_timeline", [])
                    if rank_timeline:
                        timeline_str = self._format_rank_timeline(rank_timeline)
                        line += f" | 轨迹:{timeline_str}"

                lines.append(line)
            lines.append("")

        # RSS 源
        for feed in standalone_data.get("rss_feeds", []):
            feed_id = feed.get("id", "")
            feed_name = feed.get("name", feed_id)
            items = feed.get("items", [])
            if not items:
                continue

            lines.append(f"### [{feed_name}]")
            for item in items:
                title = item.get("title", "")
                if not title:
                    continue

                line = f"- {title}"
                published_at = item.get("published_at", "")
                if published_at:
                    line += f" | {published_at}"

                lines.append(line)
            lines.append("")

        standalone_count = sum(
            len(p.get("items", [])) for p in standalone_data.get("platforms", [])
        ) + sum(
            len(f.get("items", [])) for f in standalone_data.get("rss_feeds", [])
        )
        return "\n".join(lines), standalone_count

    def _parse_response(self, response: str) -> AIAnalysisResult:
        """解析 AI 响应"""
        result = AIAnalysisResult(raw_response=response)

        if not response or not response.strip():
            result.error = "AI 返回空响应"
            return result

        # 提取 JSON 文本（去掉 markdown 代码块标记）
        json_str = response

        if "```json" in response:
            parts = response.split("```json", 1)
            if len(parts) > 1:
                code_block = parts[1]
                end_idx = code_block.find("```")
                if end_idx != -1:
                    json_str = code_block[:end_idx]
                else:
                    json_str = code_block
        elif "```" in response:
            parts = response.split("```", 2)
            if len(parts) >= 2:
                json_str = parts[1]

        json_str = json_str.strip()
        if not json_str:
            result.error = "提取的 JSON 内容为空"
            result.core_trends = response[:500] + "..." if len(response) > 500 else response
            result.success = True
            return result

        # 第一步：标准 JSON 解析
        data = None
        parse_error = None

        try:
            data = json.loads(json_str)
        except json.JSONDecodeError as e:
            parse_error = e

        # 第二步：json_repair 本地修复
        if data is None:
            try:
                from json_repair import repair_json
                repaired = repair_json(json_str, return_objects=True)
                if isinstance(repaired, dict):
                    data = repaired
                    print("[AI] JSON 本地修复成功（json_repair）")
            except Exception:
                pass

        # 两步都失败，记录错误（后续由 analyze 方法的重试机制处理）
        if data is None:
            if parse_error:
                error_context = json_str[max(0, parse_error.pos - 30):parse_error.pos + 30] if json_str and parse_error.pos else ""
                result.error = f"JSON 解析错误 (位置 {parse_error.pos}): {parse_error.msg}"
                if error_context:
                    result.error += f"，上下文: ...{error_context}..."
            else:
                result.error = "JSON 解析失败"
            # 兜底：使用已提取的 json_str（不含 markdown 标记），避免推送中出现 ```json
            result.core_trends = json_str[:500] + "..." if len(json_str) > 500 else json_str
            result.success = True
            return result

        # 解析成功，提取字段
        try:
            result.core_trends = data.get("core_trends", "")
            industry_summaries = data.get("industry_summaries")
            result.industry_summaries = (
                {str(k): str(v) for k, v in industry_summaries.items() if v}
                if isinstance(industry_summaries, dict)
                else {}
            )
            industry_clusters = data.get("industry_clusters")
            parsed_clusters = []
            if isinstance(industry_clusters, list):
                for c in industry_clusters:
                    if not isinstance(c, dict):
                        continue
                    titles = c.get("titles")
                    if not (c.get("company") and c.get("summary") and isinstance(titles, list)):
                        continue
                    section = str(c.get("section", "other")).lower()
                    if section not in ("us", "cn", "other", "market", "vertical", "emerging"):
                        section = "other"
                    parsed_clusters.append({
                        "group": str(c.get("group", "")),
                        "company": str(c["company"]),
                        "summary": str(c["summary"]),
                        "titles": [str(t) for t in titles if t],
                        "section": section,
                    })
            result.industry_clusters = parsed_clusters
            level_summaries = data.get("industry_level_summaries")
            result.industry_level_summaries = (
                {str(k): str(v) for k, v in level_summaries.items() if v}
                if isinstance(level_summaries, dict)
                else {}
            )
            raw_company_summaries = data.get("company_summaries")
            if isinstance(raw_company_summaries, list):
                result.company_summaries = [
                    {
                        "company": item["company"].strip(),
                        "summary": item["summary"].strip(),
                        "titles": [title.strip() for title in item["titles"] if isinstance(title, str) and title.strip()],
                    }
                    for item in raw_company_summaries
                    if isinstance(item, dict)
                    and isinstance(item.get("company"), str)
                    and isinstance(item.get("summary"), str)
                    and isinstance(item.get("titles"), list)
                    and item["company"].strip()
                    and item["summary"].strip()
                ]
            # CFO 轻量机会雷达：仅保留结构完整、评分有效的前 5 条，
            # 并在本地重新排序，避免依赖模型输出顺序。
            allowed_event_types = {
                "招标采购", "预算资本开支", "项目扩建", "合作签约", "产品技术",
                "经营财务", "融资并购", "政策监管", "供应链价格", "竞争风险", "其他",
            }
            allowed_directions = {"机会", "风险", "观察"}
            parsed_cfo_signals = []
            raw_cfo_signals = data.get("cfo_top_signals")
            if isinstance(raw_cfo_signals, list):
                for signal in raw_cfo_signals:
                    if not isinstance(signal, dict):
                        continue
                    subject = str(signal.get("subject", "")).strip()
                    summary = str(signal.get("summary", "")).strip()
                    relevance = str(signal.get("cfo_relevance", "")).strip()
                    if not (subject and summary and relevance):
                        continue
                    try:
                        score = int(float(signal.get("score", 0)))
                    except (TypeError, ValueError):
                        continue
                    score = max(0, min(100, score))
                    event_type = str(signal.get("event_type", "其他")).strip()
                    if event_type not in allowed_event_types:
                        event_type = "其他"
                    direction = str(signal.get("direction", "观察")).strip()
                    if direction not in allowed_directions:
                        direction = "观察"
                    titles = signal.get("titles", [])
                    parsed_cfo_signals.append({
                        "subject": subject,
                        "event_type": event_type,
                        "direction": direction,
                        "score": score,
                        "summary": summary,
                        "cfo_relevance": relevance,
                        "titles": [str(t) for t in titles if t] if isinstance(titles, list) else [],
                    })
            result.cfo_top_signals = sorted(
                parsed_cfo_signals, key=lambda item: item["score"], reverse=True
            )[:5]
            result.sentiment_controversy = data.get("sentiment_controversy", "")
            result.signals = data.get("signals", "")
            result.rss_insights = data.get("rss_insights", "")
            result.outlook_strategy = data.get("outlook_strategy", "")

            # 解析独立展示区概括
            summaries = data.get("standalone_summaries", {})
            if isinstance(summaries, dict):
                result.standalone_summaries = {
                    str(k): str(v) for k, v in summaries.items()
                }

            result.success = True
        except (KeyError, TypeError, AttributeError) as e:
            result.error = f"字段提取错误: {type(e).__name__}: {e}"
            result.core_trends = json_str[:500] + "..." if len(json_str) > 500 else json_str
            result.success = True

        return result
