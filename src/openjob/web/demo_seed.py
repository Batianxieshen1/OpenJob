"""离线演示模式（openjob web --demo）工作区初始化器。

在临时隔离目录构建一套完整的脱敏虚构数据，零外部访问、绝不触碰用户真实 config.yaml 与 data/openjob.db，
让新用户 3 秒跑起并亲手体验全站 8 个页面（工作台、岗位池、双栏确认、简历 Diff、市场分析/周报、
监测体检、回复工作台与约面准备卡）。
"""

from __future__ import annotations

import atexit
import json
import shutil
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

import yaml

from openjob.ai.interview_prep import render_interview_prep_markdown
from openjob.db import (
    get_db,
    insert_base_resume,
    record_job_source_observation,
    upsert_interview_prep,
)


_DEMO_BASE_RESUME_MD = """# 林明（演示简历）
目标方向：AI 产品经理 / 数据产品经理 | 城市：杭州 / 上海

## 教育背景
**示范理工大学** · 数据科学与大数据技术（本科，2021.09 - 2025.06）

## 实习经历
### 云端数智科技 · AI 产品实习生（2024.06 - 2024.11）
- 负责智能客服 Agent 知识库与评测闭环搭建，梳理 180 条真实用户高频场景，推动问答准确率从 74% 提升至 89%。
- 设计多轮意图识别与转人工兜底规则，联动算法和前端完成 3 期迭代，人工介入率下降 22%。

### 澄澈数据 · 数据产品实习生（2024.01 - 2024.05）
- 使用 SQL 与 Python 搭建留存与转化核心指标看板，覆盖 12 个业务口径并统一数据字典，周报产出耗时缩短 60%。
- 配合业务方设计 4 轮新客引导 A/B 实验，次日留存提升 3.8 个百分点。

## 核心技能
- 产品与协作：PRD 撰写、原型设计（Figma）、需求排期、用户访谈、A/B 实验设计
- 数据与 AI：SQL、Python（Pandas）、LLM Prompt 工程、RAG 效果评测、指标体系建设
"""


def _demo_config() -> dict:
    return {
        "ai": {
            "service": "deepseek",
            "provider": "openai_compatible",
            "base_url": "https://api.deepseek.com",
            "model": "deepseek-chat",
            "api_key": "",
        },
        "browser": {
            "engine": "auto",
            "proxy_port": 3456,
        },
        "profile": {
            "resume_path": "data/resumes/demo_pm_base.md",
            "education": "本科",
            "graduation_year": 2025,
            "deal_breakers": ["外包", "电销", "纯陌生开发"],
            "company_blacklist": ["示例外包集团"],
        },
        "search": {
            "keywords": ["AI产品经理", "数据产品经理", "策略产品经理"],
            "cities": ["杭州", "上海", "深圳"],
            "platforms": ["boss", "zhilian"],
            "salary_min": 15,
        },
        "scoring": {
            "threshold": 71,
        },
        "throttle": {
            "daily_limit": 30,
            "send_windows": ["09:00-18:00"],
            "interval_min": 18,
            "interval_max": 42,
        },
        "ui": {
            "onboarding_completed": True,
        },
    }


def _demo_jobs() -> list[dict]:
    return [
        {
            "id": "demo-job-1",
            "title": "AI 产品经理（大模型 Agent 方向）",
            "company": "星河智算",
            "salary": "22-35K·15薪",
            "city": "杭州",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：\n"
                "1. 负责企业级大模型 Agent 工作台产品规划，设计多工具调用与人工确认审批流；\n"
                "2. 建立 RAG 知识库与 Prompt 评测体系，持续跟踪回答准确率与任务完成率；\n"
                "3. 联动算法与研发团队推进周度迭代，通过 A/B 实验验证关键转化指标。\n"
                "任职要求：本科及以上，具备 AI 产品或数据产品项目经验，熟悉 SQL/Python 与大模型评测方法。"
            ),
            "hr_name": "林女士",
            "hr_title": "高级招聘专家",
            "hr_active": "刚刚活跃",
            "company_size": "500-999人",
            "company_industry": "人工智能 / 企业服务",
            "company_intro": "星河智算专注企业级大模型 Agent 与知识工程基础设施，服务多家制造与互联网客户（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-1.html",
            "score": 92,
            "score_reason": "职责匹配 37/40（具备智能客服 Agent 知识库与评测闭环实战）；可迁移证据 23/25（指标量化清晰）；硬要求 14/15；工具行业 9/10；实际可行性 9/10。优势：Agent 评测提效经历高度契合；缺口：缺少超大规模多租户 B 端商业化定价经验。",
            "greeting": "您好林女士，我之前主导过智能客服 Agent 知识库与评测体系搭建，把 180 条高频场景准确率从 74% 提到 89%。看到星河智算也在推进企业级 Agent 工作台，这块我有直接实践，希望能进一步沟通。",
            "status": "interview",
            "source_platform": "boss",
            "source_channel": "search",
            "days_ago": 3,
        },
        {
            "id": "demo-job-2",
            "title": "数据产品经理（指标中台与实验平台）",
            "company": "云帆数科",
            "salary": "18-28K·14薪",
            "city": "杭州",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：\n"
                "1. 负责公司指标中台与 BI 看板产品建设，统一核心留存与转化口径；\n"
                "2. 规划并迭代内部 A/B 实验平台，降低业务方做显著性分析的门槛；\n"
                "3. 使用 SQL / Python 洞察指标异常波动，输出可执行业务建议。"
            ),
            "hr_name": "陈先生",
            "hr_title": "数据产品负责人",
            "hr_active": "今日活跃",
            "company_size": "1000-9999人",
            "company_industry": "数据服务 / 云计算",
            "company_intro": "云帆数科提供零售与金融行业的数据中台与智能决策产品（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-2.html",
            "score": 88,
            "score_reason": "职责匹配 35/40（做过核心指标看板、统一数据字典与 A/B 实验）；可迁移证据 22/25；硬要求 14/15；工具行业 9/10；实际可行性 8/10。缺口：缺少海量数据仓库 Hive 调优经验。",
            "greeting": "",
            "status": "ready",
            "source_platform": "boss",
            "source_channel": "recommendation",
            "days_ago": 1,
        },
        {
            "id": "demo-job-3",
            "title": "策略产品经理（搜索与推荐）",
            "company": "极光互动",
            "salary": "20-30K",
            "city": "上海",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：\n"
                "1. 负责内容社区搜索与推荐策略迭代，优化点击率与次日留存；\n"
                "2. 结合用户研究和 SQL 归因定位长尾意图未满足问题；\n"
                "3. 设计冷启动与分人群实验方案，推动算法落地。"
            ),
            "hr_name": "周女士",
            "hr_title": "招聘经理",
            "hr_active": "10分钟前活跃",
            "company_size": "500-999人",
            "company_industry": "移动互联网 / 社交社区",
            "company_intro": "极光互动打造垂直兴趣社区与内容推荐引擎（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-3.html",
            "score": 83,
            "score_reason": "职责匹配 32/40（具备多轮意图识别与 A/B 实验经验）；可迁移证据 21/25；硬要求 13/15；工具行业 9/10；实际可行性 8/10。缺口：缺少大型推荐排序召回策略直接经验。",
            "greeting": "",
            "status": "ready",
            "source_platform": "boss",
            "source_channel": "search",
            "days_ago": 1,
        },
        {
            "id": "demo-job-4",
            "title": "B 端工作台产品经理（AI 效率工具）",
            "company": "明镜云软件",
            "salary": "16-24K",
            "city": "杭州",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：\n"
                "1. 负责 SaaS 协同工作台核心流程重构与权限建模；\n"
                "2. 探索 LLM 智能助手在审批、总结与检索中的实用落地；\n"
                "3. 产出高质量 PRD 与 Figma 原型并跟踪交付体验。"
            ),
            "hr_name": "赵先生",
            "hr_title": "产品总监",
            "hr_active": "刚刚活跃",
            "company_size": "100-499人",
            "company_industry": "SaaS / 企业软件",
            "company_intro": "明镜云软件聚焦中小团队协同审批与项目工作台 SaaS（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-4.html",
            "score": 85,
            "score_reason": "职责匹配 34/40（熟悉复杂工作台与 AI 助手落地）；可迁移证据 21/25；硬要求 14/15；工具行业 8/10；实际可行性 8/10。",
            "greeting": "您好赵先生，我有 AI 助手与数据看板工作台落地经验，熟悉 Figma 原型和 PRD 拆解，看到明镜云在探索 LLM 效率工具，很希望能聊聊。",
            "status": "replied",
            "source_platform": "boss",
            "source_channel": "search",
            "days_ago": 2,
        },
        {
            "id": "demo-job-5",
            "title": "AI 应用产品经理（研发效能方向）",
            "company": "深潜实验室",
            "salary": "24-36K·16薪",
            "city": "深圳",
            "experience": "1-3年",
            "education": "硕士优先",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：\n"
                "1. 打造内部代码与知识库 RAG 助手，提升研发文档检索与排障效率；\n"
                "2. 建立评测数据集与持续监控指标，量化 AI 提效 ROI。"
            ),
            "hr_name": "苏女士",
            "hr_title": "HRBP",
            "hr_active": "今日活跃",
            "company_size": "100-499人",
            "company_industry": "人工智能 / 研发工具",
            "company_intro": "深潜实验室专注工程智能化与开发者工具研发（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-5.html",
            "score": 87,
            "score_reason": "职责匹配 35/40（RAG 评测与问答提效经验直接命中）；可迁移证据 22/25；硬要求 12/15（硕士优先但非硬性）；工具行业 9/10；实际可行性 9/10。",
            "greeting": "",
            "status": "ready",
            "source_platform": "boss",
            "source_channel": "recommendation",
            "days_ago": 0,
        },
        {
            "id": "demo-job-6",
            "title": "增长产品经理（用户留存与转化）",
            "company": "拾光科技",
            "salary": "18-26K",
            "city": "上海",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：围绕新客首日转化与 7 日留存设计增长实验，使用 SQL 复盘漏斗并推动产品改版。"
            ),
            "hr_name": "孙先生",
            "hr_title": "增长负责人",
            "hr_active": "昨日活跃",
            "company_size": "100-499人",
            "company_industry": "消费互联网",
            "company_intro": "拾光科技致力于轻量影像与生活记录工具产品（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-6.html",
            "score": 80,
            "score_reason": "职责匹配 31/40（有新客引导实验与留存分析成果）；可迁移证据 20/25；硬要求 14/15；工具行业 8/10；实际可行性 7/10。",
            "greeting": "您好孙先生，我之前通过 4 轮新客引导 A/B 实验将次日留存提升 3.8 个百分点，也熟悉 SQL 漏斗拆解，看到贵司在招增长产品经理很想进一步了解。",
            "status": "approved",
            "source_platform": "boss",
            "source_channel": "search",
            "days_ago": 2,
        },
        {
            "id": "demo-job-7",
            "title": "商业化数据产品经理",
            "company": "青藤数据",
            "salary": "17-25K",
            "city": "北京",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：负责商业化报表、客户看板与投放归因分析，与销售和研发协同推进数据产品化。"
            ),
            "hr_name": "李女士",
            "hr_title": "招聘专员",
            "hr_active": "3日内活跃",
            "company_size": "500-999人",
            "company_industry": "企业服务 / 营销科技",
            "company_intro": "青藤数据提供全渠道营销归因与客户增长分析平台（内置演示数据）。",
            "url": "https://jobs.zhaopin.com/demo-job-7.htm",
            "score": 78,
            "score_reason": "职责匹配 30/40（看板与指标口径经验扎实）；可迁移证据 19/25；硬要求 14/15；工具行业 8/10；实际可行性 7/10。",
            "greeting": "您好，我在数据产品实习中主导过核心指标看板与口径治理，看到青藤数据在招商业化数据产品经理，希望能了解岗位细节。",
            "status": "sent",
            "source_platform": "zhilian",
            "source_channel": "search",
            "days_ago": 4,
        },
        {
            "id": "demo-job-8",
            "title": "大客户商务拓展与产品方案",
            "company": "远景互联",
            "salary": "12-20K",
            "city": "杭州",
            "experience": "1-3年",
            "education": "本科",
            "recruitment_type": "full_time",
            "jd": (
                "岗位职责：独立完成陌生客户电话开拓、年度回款指标达成及售前方案演示。"
            ),
            "hr_name": "王先生",
            "hr_title": "商务经理",
            "hr_active": "本周活跃",
            "company_size": "100-499人",
            "company_industry": "软件外包 / 企业服务",
            "company_intro": "远景互联主营区域政企信息化交付业务（内置演示数据）。",
            "url": "https://www.zhipin.com/job_detail/demo-job-8.html",
            "score": 62,
            "score_reason": "触发弱迁移封顶（核心职责为陌生开发与回款业绩，简历无对应证据，原始 71 分封顶至 62 分）。",
            "greeting": "",
            "status": "filtered",
            "source_platform": "boss",
            "source_channel": "search",
            "days_ago": 5,
        },
    ]


def prepare_demo_workspace(demo_root: Path | None = None) -> Path:
    """Create and seed an isolated demo workspace directory without touching user files."""
    if demo_root is None:
        root = Path(tempfile.mkdtemp(prefix="openjob-demo-"))
        atexit.register(lambda p=root: shutil.rmtree(p, ignore_errors=True))
    else:
        root = Path(demo_root).resolve()
        root.mkdir(parents=True, exist_ok=True)

    data_dir = root / "data"
    resumes_dir = data_dir / "resumes"
    resumes_dir.mkdir(parents=True, exist_ok=True)

    # 1. 写入演示 config.yaml 和示例底稿文件
    (root / "config.yaml").write_text(
        yaml.safe_dump(_demo_config(), allow_unicode=True, sort_keys=False),
        encoding="utf-8",
    )
    (resumes_dir / "demo_pm_base.md").write_text(_DEMO_BASE_RESUME_MD, encoding="utf-8")

    # 2. 初始化隔离 SQLite 并写入演示数据
    db_path = data_dir / "openjob.db"
    db = get_db(db_path)
    try:
        insert_base_resume(
            db,
            base_id="demo-base-pm",
            name="AI & 数据产品通用底稿（演示）",
            direction="AI 产品 / 数据产品",
            content_md=_DEMO_BASE_RESUME_MD,
            is_default=True,
        )

        now = datetime.now()
        jobs = _demo_jobs()
        for job in jobs:
            created = (now - timedelta(days=job["days_ago"], hours=2)).strftime("%Y-%m-%d %H:%M:%S")
            updated = (now - timedelta(hours=max(1, job["days_ago"] * 3))).strftime("%Y-%m-%d %H:%M:%S")
            db.execute(
                """
                INSERT OR REPLACE INTO jobs (
                    id, title, company, salary, city, experience, education, recruitment_type,
                    jd, hr_name, hr_title, hr_active, company_size, company_industry, company_intro,
                    url, score, score_reason, greeting, status,
                    source_platform, source_channel, greeting_fact_status,
                    greeting_source_json, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job["id"],
                    job["title"],
                    job["company"],
                    job["salary"],
                    job["city"],
                    job["experience"],
                    job["education"],
                    job["recruitment_type"],
                    job["jd"],
                    job["hr_name"],
                    job["hr_title"],
                    job["hr_active"],
                    job["company_size"],
                    job["company_industry"],
                    job["company_intro"],
                    job["url"],
                    job["score"],
                    job["score_reason"],
                    job["greeting"],
                    job["status"],
                    job["source_platform"],
                    job["source_channel"],
                    "verified" if job["greeting"] else "unverified",
                    json.dumps(
                        {
                            "style": {
                                "length": len(job["greeting"]),
                                "ends_with_question": job["greeting"].endswith(("？", "?")),
                            }
                        },
                        ensure_ascii=False,
                    )
                    if job["greeting"]
                    else None,
                    created,
                    updated,
                ),
            )
            record_job_source_observation(
                db,
                job_id=job["id"],
                source_platform=job["source_platform"],
                source_channel=job["source_channel"],
                source_keyword="AI产品经理",
                source_city=job["city"],
            )

        # 给星河智算补一条推荐页双来源观察，展示「搜索流 + 推荐页」双徽标
        record_job_source_observation(
            db,
            job_id="demo-job-1",
            source_platform="boss",
            source_channel="recommendation",
            source_keyword="",
            source_city="杭州",
        )

        # 3. 写入近 7 天活动历史，让首页趋势图、求职周报与监测页都鲜活饱满
        history_seed = [
            ("demo-job-1", "scraped", "搜索流采集入库（演示）", 4),
            ("demo-job-1", "scored", "AI 五维评分 92 分", 4),
            ("demo-job-1", "sent", "人工确认后发送招呼语", 3),
            ("demo-job-1", "replied", "HR 邀请约面：周四下午 3 点视频面试", 1),
            ("demo-job-4", "scraped", "搜索流采集入库（演示）", 3),
            ("demo-job-4", "scored", "AI 五维评分 85 分", 3),
            ("demo-job-4", "sent", "人工确认后发送招呼语", 2),
            ("demo-job-4", "replied", "HR 询问最新简历", 1),
            ("demo-job-6", "scraped", "搜索流采集入库（演示）", 2),
            ("demo-job-6", "scored", "AI 五维评分 80 分", 2),
            ("demo-job-7", "scraped", "智联招聘采集入库（演示）", 5),
            ("demo-job-7", "scored", "AI 五维评分 78 分", 5),
            ("demo-job-7", "sent", "手动投递已标记", 4),
            ("demo-job-2", "scraped", "推荐页采集入库（演示）", 1),
            ("demo-job-2", "scored", "AI 五维评分 88 分", 1),
            ("demo-job-3", "scraped", "搜索流采集入库（演示）", 1),
            ("demo-job-3", "scored", "AI 五维评分 83 分", 1),
            ("demo-job-5", "scraped", "推荐页采集入库（演示）", 0),
            ("demo-job-5", "scored", "AI 五维评分 87 分", 0),
            ("demo-job-1", "sent", "今日确认并发送补充沟通（演示）", 0),
            ("demo-job-4", "sent", "今日确认并发送招呼语（演示）", 0),
        ]
        for job_id, action, detail, days_ago in history_seed:
            ts = (now - timedelta(days=days_ago, hours=1)).strftime("%Y-%m-%d %H:%M:%S")
            db.execute(
                "INSERT INTO history (job_id, action, detail, created_at) VALUES (?, ?, ?, ?)",
                (job_id, action, detail, ts),
            )

        # 4. 写入 3 条回复工作台会话（含 1 条疑似面试邀约 + 1 条未匹配待关联会话）
        convs = [
            (
                "boss",
                "demo-conv-1",
                "林女士",
                "星河智算",
                "您好！业务负责人看了您的智能客服 Agent 评测经历，非常契合我们方向，方便周四下午 3 点安排视频面试吗？",
                "demo-job-1",
                "matched",
                "pending",
                1,
            ),
            (
                "boss",
                "demo-conv-2",
                "赵先生",
                "明镜云软件",
                "同学你好，看到你投递了我们的 B 端工作台产品岗位，方便发一份最新简历进一步沟通吗？",
                None,
                "unmatched",
                "pending",
                2,
            ),
            (
                "boss",
                "demo-conv-3",
                "陈先生",
                "云帆数科",
                "看了下你做过指标看板和 A/B 实验，方便简单介绍下之前统一 12 个业务口径的推进过程吗？",
                "demo-job-2",
                "matched",
                "pending",
                4,
            ),
        ]
        for plat, fp, hr, comp, snippet, jid, mstat, hstat, hrs_ago in convs:
            ts = (now - timedelta(hours=hrs_ago)).strftime("%Y-%m-%d %H:%M:%S")
            db.execute(
                """
                INSERT OR REPLACE INTO conversations (
                    platform, fingerprint, hr_name, company, last_message_snippet,
                    job_id, match_status, handle_status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (plat, fp, hr, comp, snippet, jid, mstat, hstat, ts, ts),
            )

        # 5. 写入 1 份可直接试玩字符级行内 Diff 与微调的定制简历版本（关联星河智算）
        tailored_md = _DEMO_BASE_RESUME_MD.replace(
            "负责智能客服 Agent 知识库与评测闭环搭建，梳理 180 条真实用户高频场景，推动问答准确率从 74% 提升至 89%。",
            "主导企业级客服 Agent RAG 知识库与 Prompt 评测闭环建设，构建 180 条真实场景评测集，推动问答准确率从 74% 提升至 89%。",
        ).replace(
            "设计多轮意图识别与转人工兜底规则，联动算法和前端完成 3 期迭代，人工介入率下降 22%。",
            "设计多轮意图识别与人工确认兜底审批流，联动算法和研发推进 3 期周度迭代，人工介入率下降 22%。",
        )
        diff_blocks = [
            {
                "section": "实习经历 · 云端数智科技",
                "original": "负责智能客服 Agent 知识库与评测闭环搭建，梳理 180 条真实用户高频场景，推动问答准确率从 74% 提升至 89%。",
                "revised": "主导企业级客服 Agent RAG 知识库与 Prompt 评测闭环建设，构建 180 条真实场景评测集，推动问答准确率从 74% 提升至 89%。",
                "reason": "贴合 JD「RAG 知识库与 Prompt 评测体系」关键词，所有事实与 180 条 / 74%→89% 指标均严格溯源原底稿。",
                "adopted": True,
            },
            {
                "section": "实习经历 · 云端数智科技",
                "original": "设计多轮意图识别与转人工兜底规则，联动算法和前端完成 3 期迭代，人工介入率下降 22%。",
                "revised": "设计多轮意图识别与人工确认兜底审批流，联动算法和研发推进 3 期周度迭代，人工介入率下降 22%。",
                "reason": "呼应 JD「人工确认审批流」与「周度迭代」，零虚构新增经历。",
                "adopted": True,
            },
        ]
        db.execute(
            """
            INSERT OR REPLACE INTO resumes (
                id, job_id, version, status, jd_analysis_json, match_report_json,
                diff_json, base_md, base_resume_id, content_md, risk_flags_json,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)
            """,
            (
                "demo-resume-v1",
                "demo-job-1",
                1,
                "review",
                json.dumps(
                    {
                        "role_summary": "企业级大模型 Agent 工作台产品经理，侧重工具编排、RAG 评测与 A/B 指标验证",
                        "must_have": ["大模型 Agent", "RAG / Prompt 评测", "跨团队迭代", "SQL / Python"],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(
                    {
                        "overall_fit": 92,
                        "matched_keywords": ["Agent", "知识库", "评测体系", "多轮意图", "SQL", "A/B 实验"],
                        "gaps": ["多租户 B 端商业化定价经验"],
                    },
                    ensure_ascii=False,
                ),
                json.dumps(diff_blocks, ensure_ascii=False),
                _DEMO_BASE_RESUME_MD,
                "demo-base-pm",
                tailored_md,
                "[]",
            ),
        )
        db.execute(
            "UPDATE jobs SET resume_id = ?, resume_status = ? WHERE id = ?",
            ("demo-resume-v1", "review", "demo-job-1"),
        )

        # 6. 为约面岗位预置 1 份精美的「约面准备卡」
        star_job = jobs[0]
        demo_prep = {
            "source": "demo",
            "opening_pitch": (
                "面试官您好，我重点关注星河智算「AI 产品经理（大模型 Agent 方向）」。"
                "此前在云端数智主导过智能客服 Agent 知识库与评测体系搭建，梳理 180 条真实用户高频场景，将问答准确率从 74% 提升至 89%，并通过人工兜底流把介入率降低 22%。"
                "看到团队正在打磨企业级 Agent 工作台与评测闭环，我的实战经验可以直接迁移上手。"
            ),
            "core_questions": [
                {
                    "question": "你搭建 180 条 Agent 评测集时，badcase 是怎么分类、如何定义准确率口径的？",
                    "focus": "考察你是否真正做过可落地的 AI 评测，而非停留在概念层",
                    "angle": "按「检索召回缺失 / Prompt 遵循偏差 / 工具参数错误 / 拒答边界」四类拆解，并举例说明哪一类修复带来了最大准确率跃升。",
                },
                {
                    "question": "企业级 Agent 涉及外部动作时，你如何设计「人工确认审批流」避免误操作，又不让用户觉得繁琐？",
                    "focus": "直击 JD 核心职责与产品权衡能力",
                    "angle": "按风险分级：只读检索全自动，写操作/对外发送强制进确认闸门，并配合键盘流与批量预检降低审核成本。",
                },
                {
                    "question": "从 74% 提到 89% 的过程中，你和算法团队在优化方向上有过分歧吗？怎么推进的？",
                    "focus": "验证跨角色协作与数据驱动决策能力",
                    "angle": "讲清如何用 badcase 占比分布对齐优先级——先修高频知识切片与召回，再调 Prompt，最后才评估模型微调成本。",
                },
                {
                    "question": "如果新功能上线后准确率升了但平均响应耗时翻倍，你会怎么做取舍？",
                    "focus": "考察护栏指标意识与工程边界理解",
                    "angle": "引入护栏指标（P95 延迟与单次 Token 成本），用分层路由（简单意图走轻量模型，复杂推理走强模型）做平衡。",
                },
            ],
            "gap_defenses": [
                {
                    "gap": "缺少超大规模多租户 B 端商业化定价经验",
                    "strategy": "坦诚承认尚未独立操盘过 B 端定价，但结合数据产品实习中的指标建模与 ROI 测算思路，展示你能基于调用量/席位成本快速建立商业化核算模型。",
                },
                {
                    "gap": "工作年限偏年轻，是否能独立扛起完整模块",
                    "strategy": "用 3 期完整迭代落地（从需求梳理、评测集建设到上线复盘）的端到端交付证据说明执行闭环与主动推进能力。",
                },
            ],
            "reverse_questions": [
                "目前星河智算企业级 Agent 工作台落地客户时，最卡脖子的瓶颈是在效果稳定性、工具接入，还是客户审批习惯？",
                "团队当前对大模型产品的评测和迭代节奏是怎样的？新成员前 90 天最重要的交付目标是什么？",
                "结合今天的交流，您觉得我在哪些能力维度上还可以补充案例，或者入职前最建议提前补课的方向是什么？",
            ],
            "notes": "周四 15:00 视频面（提前 10 分钟测麦；把 180 条评测集分类表在脑中再过一遍）。",
        }
        upsert_interview_prep(
            db,
            "demo-job-1",
            source="demo",
            opening_pitch=demo_prep["opening_pitch"],
            core_questions=demo_prep["core_questions"],
            gap_defenses=demo_prep["gap_defenses"],
            reverse_questions=demo_prep["reverse_questions"],
            notes=demo_prep["notes"],
            markdown=render_interview_prep_markdown(star_job, demo_prep),
        )

        db.commit()
    finally:
        db.close()

    return root
