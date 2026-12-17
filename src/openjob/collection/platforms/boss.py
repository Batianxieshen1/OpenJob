"""BOSS直聘 collector kept separate from the shared collection layer."""

from __future__ import annotations

import hashlib
import json
import random
import re
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from openjob.ai.prefilter import quick_score
from openjob.browser import close_tab, evaluate, navigate, new_tab, scroll, wait_for_load
from openjob.collection.base import CollectionError, CollectorHooks
from openjob.collection.company_profile import (
    JS_EXTRACT_COMPANY_INTRO,
    absolute_company_url,
    clean_company_intro,
    fetch_company_logo,
    parse_json_payload,
    save_hr_avatar_file,
    save_logo_file,
)
from openjob.collection.models import JobCandidate, PlatformCollectionRequest, PlatformCollectionResult
from openjob.collection.models import classify_recruitment_type
from openjob.collection.platforms.boss_recommend import (
    JS_EXTRACT_RECOMMEND_LIST,
    normalize_recommendation_card,
    parse_recommendation_payload,
    recommendation_page_url,
    recommendation_should_continue,
)
from openjob.config import CITY_CODES
from openjob.db import add_risk_event
from openjob.platform_safety import PlatformAccessGuard, PlatformSafetyStop
from openjob.throttle import PageThrottle


SEARCH_URL = "https://www.zhipin.com/web/geek/job?query={keyword}&city={city_code}"

JS_CHECK_LOGIN = """
(() => {
    // 双信号：header 的『登录/注册』按钮（未登录才渲染）+ 当前 URL
    const loginBtn = Array.from(document.querySelectorAll('a,button'))
        .find(e => ['登录', '登录/注册'].includes((e.textContent || '').trim()));
    return JSON.stringify({ login_btn: !!loginBtn, url: window.location.href });
})()
"""

JS_EXTRACT_LIST = """
(() => {
    const wraps = document.querySelectorAll('.job-card-wrap');
    const jobs = [];
    wraps.forEach((wrap) => {
        const box = wrap.querySelector('.job-card-box') || wrap;
        const nameEl = box.querySelector('.job-name');
        const salaryEl = box.querySelector('.job-salary');
        const tags = box.querySelectorAll('.tag-list li');
        const companyEl = box.querySelector('.boss-name') || box.querySelector('.company-name');
        const locationEl = box.querySelector('.company-location');
        const href = nameEl ? nameEl.getAttribute('href') : '';
        if (!nameEl || !href) return;
        jobs.push({
            title: nameEl.textContent.trim(), salary: salaryEl ? salaryEl.textContent.trim() : '',
            experience: tags[0] ? tags[0].textContent.trim() : '',
            education: tags[1] ? tags[1].textContent.trim() : '',
            company: companyEl ? companyEl.textContent.trim() : '',
            location: locationEl ? locationEl.textContent.trim() : '', url: href
        });
    });
    return JSON.stringify(jobs);
})()
"""

JS_EXTRACT_DETAIL = """
(() => {
    const info = {};
    info.title = document.querySelector('.info-primary .name h1')?.textContent?.trim()
        || document.querySelector('.name h1')?.textContent?.trim()
        || document.title.split('-')[0]?.trim();
    info.salary = document.querySelector('.info-primary .salary')?.textContent?.trim()
        || document.querySelector('.salary')?.textContent?.trim() || '';
    const tagItems = document.querySelectorAll('.info-primary .tag-list span');
    const tagTexts = Array.from(tagItems).map(t => t.textContent.trim());
    info.experience = tagTexts[0] || '';
    info.education = tagTexts[1] || '';
    const pageText = document.body?.innerText || '';
    info.recruitment_type = /校招|校园招聘|应届|毕业生|管培生|实习生/.test(pageText)
        ? 'campus'
        : (/社招|社会招聘/.test(pageText) ? 'experienced' : 'unknown');
    info.jd = document.querySelector('.job-sec-text')?.textContent?.trim() || '';
    const companyLinks = document.querySelectorAll('.sider-company .company-info a');
    info.company = '';
    for (const link of companyLinks) {
        const text = link.textContent.trim();
        if (text && !text.includes('http')) { info.company = text; break; }
    }
    if (!info.company) {
        const titleMatch = document.title.match(/_(.+?)招聘/);
        info.company = titleMatch ? titleMatch[1] : '';
    }
    const companyTags = document.querySelectorAll('.sider-company .res-industry-item, .company-info-item');
    info.company_size = ''; info.company_industry = '';
    companyTags.forEach(tag => {
        const text = tag.textContent.trim();
        if (text.includes('人')) info.company_size = text;
        else if (!info.company_industry) info.company_industry = text;
    });
    // 公司画像（S0 勘察）：公司卡 Logo 与 /gongsi/ 公司主页链接
    const logoImg = document.querySelector('.sider-company .company-info img');
    let logoSrc = logoImg ? (logoImg.getAttribute('src') || '') : '';
    // 大厂版式：侧栏公司卡的 src 可能是 banner 封面/默认灰图，真头像在主体区
    // （chatphoto / upload/avatar 路径）。回退一次全页扫描，横幅与静态图不作 Logo。
    if (/[/]mcs[/]banner[/]|beijin[/]icon[/]|[/]static[/]/.test(logoSrc)) {
        // 只认 chatphoto（Boss 公司聊天头像的专用路径）。/upload/avatar/ 是个人头像
        // （登录用户自己 + HR），绝不能当公司 Logo（2026-10-20 用户实测：13 家公司
        // 挂上了自己的卡通头像）。
        const alt = Array.from(document.querySelectorAll('img'))
            .map(i => (i.getAttribute('src') || ''))
            .find(src => src.includes('chatphoto'));
        if (alt) { logoSrc = alt; }
    }
    info.company_logo = logoSrc;
    const companyAnchor = document.querySelector('.sider-company .company-info a[href*="/gongsi/"]');
    info.company_page_url = companyAnchor ? (companyAnchor.getAttribute('href') || '') : '';
    // HR 区块（2026-10-05 S0 勘察重写）：旧代码在 .boss-info-attr（公司·职位行）里找
    // .name/.title 子元素——找错容器，hr_name/hr_title 静默全空。正确结构：
    // .job-boss-info > .detail-figure img（头像）+ h2.name（姓名，混有 vip 图标与活跃时间）
    const bossBox = document.querySelector('.job-boss-info');
    info.hr_name = ''; info.hr_title = ''; info.hr_active = ''; info.hr_avatar = '';
    if (bossBox) {
        const nameEl = bossBox.querySelector('h2.name');
        if (nameEl) {
            const nameClone = nameEl.cloneNode(true);
            nameClone.querySelectorAll('.boss-active-time, i, span').forEach(el => el.remove());
            info.hr_name = nameClone.textContent.trim();
        }
        const activeEl = bossBox.querySelector('.boss-active-time');
        info.hr_active = activeEl ? activeEl.textContent.trim() : '';
        const avatarImg = bossBox.querySelector('.detail-figure img');
        info.hr_avatar = avatarImg ? (avatarImg.getAttribute('src') || '') : '';
    }
    const attrEl = document.querySelector('.boss-info-attr');
    if (attrEl) {
        // "公司·职位"结构：取末段为职位（无分隔符时留空，宁缺毋脏）
        const attrParts = attrEl.textContent.trim().split('·');
        info.hr_title = attrParts.length >= 2 ? attrParts[attrParts.length - 1].trim() : '';
    }
    info.url = window.location.pathname;
    return JSON.stringify(info);
})()
"""

JS_DETECT_COLLECTION_RISK = """
(() => {
    const text = (document.body?.innerText || '').slice(0, 10000);
    const url = String(location.href || '');
    const title = String(document.title || '');
    const hasExpectedContent = Boolean(document.querySelector(
        '.job-card-wrap, .job-sec-text, .job-detail, .job-primary, li.item-boss, .job-name-text, .job-sec'
    ));
    const captcha = document.querySelector(
        '.geetest_panel, .captcha, [class*="captcha"], [id*="captcha"], iframe[src*="captcha"], iframe[src*="verify"]'
    );
    if (captcha) return JSON.stringify({risk: 'captcha', evidence: 'captcha_element'});
    if (/captcha|security-check|\\/verify/i.test(url)) return JSON.stringify({risk: 'captcha', evidence: 'captcha_url'});
    if (/\\/web\\/user\\/(?:login|\\?ka=header-login)/i.test(url)) return JSON.stringify({risk: 'login_required', evidence: 'login_url'});
    if (/(?:^|[\\/?#=_-])(?:403|forbidden|access-denied)(?:$|[\\/?#=&_-])/i.test(url)) {
        return JSON.stringify({risk: 'blocked', evidence: 'blocked_url'});
    }
    if (/^(?:403(?:\\s+forbidden)?|forbidden|access denied|访问被拒绝|账号异常|账号受限)/i.test(title.trim())) {
        return JSON.stringify({risk: 'blocked', evidence: 'blocked_title'});
    }
    if (!hasExpectedContent && /验证码|安全验证|完成验证/.test(text)) {
        return JSON.stringify({risk: 'captcha', evidence: 'captcha_page'});
    }
    if (!hasExpectedContent && /(?:^|\\n)\\s*403(?:\\s+forbidden)?\\s*(?:\\n|$)|访问被拒绝|账号异常|账号受限/i.test(text)) {
        return JSON.stringify({risk: 'blocked', evidence: 'blocked_page'});
    }
    if (!hasExpectedContent && /操作频繁|访问频繁|请求频繁|稍后再试|频率限制/.test(text)) {
        return JSON.stringify({risk: 'rate_limit', evidence: 'rate_limit_page'});
    }
    return JSON.stringify({risk: null});
})()
"""


def generate_boss_job_id(url: str) -> str:
    match = re.search(r"/job_detail/([^.]+)", str(url or ""))
    if match:
        return match.group(1)
    return hashlib.md5(str(url or "").encode()).hexdigest()[:16]


def _wait_or_stop(stop_event, seconds: float, sleep: Callable[[float], None] = time.sleep) -> bool:
    if stop_event is not None:
        return stop_event.wait(seconds)
    sleep(seconds)
    return False


def _inspect_risk_once(browser: "BossBrowser", target_id: str) -> dict[str, str] | None:
    """单次风险探测（采集器与公司回填共用）；无风险返回 None。"""
    raw = browser.evaluate(target_id, JS_DETECT_COLLECTION_RISK)
    try:
        value = json.loads(raw) if isinstance(raw, str) else (raw or {})
    except (json.JSONDecodeError, TypeError):
        value = {}
    if not isinstance(value, dict) or not value.get("risk"):
        return None
    return {
        "kind": str(value.get("risk")),
        "evidence": str(value.get("evidence") or "unspecified"),
    }


def _confirm_risk(
    browser: "BossBrowser",
    target_id: str,
    *,
    stop_event=None,
    delay_multiplier: float = 1.5,
    sleep: Callable[[float], None] = time.sleep,
) -> dict[str, str] | None:
    """风险双检：间隔一次延时后复测，两次同型才判定为真（沿用采集器语义）。"""
    first = _inspect_risk_once(browser, target_id)
    if first is None:
        return None
    if _wait_or_stop(stop_event, 1.0 * delay_multiplier, sleep):
        return {"kind": "user_stopped", "evidence": ""}
    second = _inspect_risk_once(browser, target_id)
    if second is None or second["kind"] != first["kind"]:
        return None
    return second


def _positive_int(value: object, default: int) -> int:
    try:
        return max(int(value), 1)
    except (TypeError, ValueError):
        return default


def _bounded_float(value: object, default: float, minimum: float, maximum: float) -> float:
    try:
        return min(max(float(value), minimum), maximum)
    except (TypeError, ValueError):
        return default


@dataclass
class BossBrowser:
    new_tab: Callable[..., str | None] = new_tab
    close_tab: Callable[[str], bool] = close_tab
    evaluate: Callable[..., Any] = evaluate
    navigate: Callable[..., bool] = navigate
    scroll: Callable[..., bool] = scroll
    wait_for_load: Callable[..., bool] = wait_for_load


class BossCollector:
    platform = "boss"

    def __init__(
        self,
        *,
        browser: BossBrowser | None = None,
        throttle_factory: Callable[..., Any] = PageThrottle,
        sleep: Callable[[float], None] = time.sleep,
        randint: Callable[[int, int], int] | None = None,
        config: dict[str, Any] | None = None,
        safety_conn: Any | None = None,
        data_dir: Path | str | None = None,
    ):
        self.browser = browser or BossBrowser()
        self.throttle_factory = throttle_factory
        self.sleep = sleep
        self.randint = randint or random.SystemRandom().randint
        self.config = config or {}
        self.safety_conn = safety_conn
        # Logo 落盘目录（data/）：None 时不转存，仅记录图床 URL（测试/降级路径）
        self.data_dir = Path(data_dir) if data_dir else None

    def _stocked_profile(self, company: str) -> tuple[str, str, str] | None:
        """跨运行库存：库里已有该公司画像则复用（旧岗位采集过 → 新岗位零额外访问）。"""
        if self.safety_conn is None:
            return None
        try:
            row = self.safety_conn.execute(
                "SELECT "
                "(SELECT company_intro FROM jobs WHERE company = ? AND deleted_at IS NULL "
                "AND company_intro != '' ORDER BY created_at DESC LIMIT 1) AS intro, "
                "(SELECT company_intro_url FROM jobs WHERE company = ? AND deleted_at IS NULL "
                "AND company_intro_url IS NOT NULL AND company_intro_url != '' "
                "ORDER BY created_at DESC LIMIT 1) AS intro_url, "
                "(SELECT company_logo_path FROM jobs WHERE company = ? AND deleted_at IS NULL "
                "AND company_logo_path != '' ORDER BY created_at DESC LIMIT 1) AS logo",
                (company, company, company),
            ).fetchone()
        except sqlite3.Error:
            return None
        if not row:
            return None
        return str(row[0] or ""), str(row[1] or ""), str(row[2] or "")

    def _logo_file_exists(self, logo_path: str) -> bool:
        if not logo_path or self.data_dir is None:
            return False
        try:
            return (Path(self.data_dir) / logo_path).is_file()
        except OSError:
            return False

    def _stocked_hr_avatar(self, company: str, hr_name: str) -> str:
        """跨运行库存：同公司同名 HR 的头像路径（旧岗位采过 → 新岗位零额外访问）。"""
        if self.safety_conn is None or not hr_name:
            return ""
        try:
            row = self.safety_conn.execute(
                "SELECT hr_avatar_path FROM jobs WHERE company = ? AND hr_name = ? "
                "AND deleted_at IS NULL AND hr_avatar_path != '' "
                "ORDER BY created_at DESC LIMIT 1",
                (company, hr_name),
            ).fetchone()
        except sqlite3.Error:
            return ""
        return str(row[0] or "") if row else ""

    def _hr_avatar_file_exists(self, avatar_path: str) -> bool:
        if not avatar_path or self.data_dir is None:
            return False
        try:
            return (Path(self.data_dir) / avatar_path).is_file()
        except OSError:
            return False

    @staticmethod
    def resolve_city_code(city: str, request: PlatformCollectionRequest) -> str | None:
        return str(request.city_codes.get(city) or CITY_CODES.get(city) or "") or None

    def collect(self, request: PlatformCollectionRequest, hooks: CollectorHooks) -> PlatformCollectionResult:
        collection_cfg = self.config.get("collection", {}) if isinstance(self.config.get("collection"), dict) else {}
        delay_multiplier = _bounded_float(
            collection_cfg.get("collection_delay_multiplier", 1.5),
            1.5,
            1.0,
            5.0,
        )
        throttle = self.throttle_factory(
            delay_min=2.0 * delay_multiplier,
            delay_max=5.0 * delay_multiplier,
        )
        guard = PlatformAccessGuard(self.safety_conn, self.config, "collection", "boss") if self.safety_conn is not None else None
        search_limit = _positive_int(collection_cfg.get("daily_search_page_limit", 60), 60)
        detail_limit = _positive_int(collection_cfg.get("daily_detail_page_limit", 150), 150)
        enrich_logo = bool(collection_cfg.get("enrich_logo", True))
        enrich_intro = bool(collection_cfg.get("enrich_intro", True))
        company_page_limit = _positive_int(collection_cfg.get("company_daily_page_limit", 30), 30)
        intro_max_chars = _positive_int(collection_cfg.get("company_intro_max_chars", 2000), 2000)
        failure_limit = _positive_int(collection_cfg.get("max_consecutive_page_failures", 3), 3)
        risk_pause_min = _positive_int(collection_cfg.get("risk_pause_min_minutes", 5), 5)
        risk_pause_max = max(
            risk_pause_min,
            _positive_int(collection_cfg.get("risk_pause_max_minutes", 10), 10),
        )
        worker_target: str | None = None
        page_failures = 0
        _precheck_evidence_url = ""

        def precheck_logged_in() -> bool:
            """采集启动前登录态预检（2026-10-25）：未登录时 12 关键词×2 城全被重定向，
            空转一整轮还反复撞验证码。未登录立即返回 False 秒停整轮。
            预检失败（页面打不开/解析异常）一律视为已登录——只做快路径，不误杀。

            判定（2026-11-01 双信号版）：单一探测各有假阳性/假阴性史——
            DOM『登录』按钮（10-26 已登录误报：招聘者入口）、/web/user/ 重定向
            （11-01 未登录漏报：该页不总是跳转）。改为双信号取交集：
              A. 首页 header 出现『登录/注册』按钮（未登录才渲染）
              B. 搜索页被重定向离开 /web/geek/job（未登录才发生）
            两者同时成立才判未登录；任一不确定 → 视为已登录继续（confirm_risk 兜底）。"""
            nonlocal _precheck_evidence_url
            probe: str | None = None
            try:
                opened = self.browser.new_tab("https://www.zhipin.com/", background=True)
                if not opened:
                    return True
                probe = str(opened)
                if _wait_or_stop(hooks.stop_event, 3 * delay_multiplier, self.sleep):
                    return True
                self.browser.wait_for_load(probe, timeout=10)
                result = self.browser.evaluate(probe, JS_CHECK_LOGIN)
                state = json.loads(result) if result else {}
                if not state.get("login_btn", False):
                    return True  # 信号 A 不成立（无登录按钮）→ 已登录
                # 信号 A 成立（有登录按钮）→ 用搜索页重定向做信号 B 二次确认
                kw, city_code = combos[0][2], combos[0][1]
                search_probe = SEARCH_URL.format(keyword=quote(kw), city_code=city_code)
                self.browser.navigate(probe, search_probe)
                if _wait_or_stop(hooks.stop_event, 3 * delay_multiplier, self.sleep):
                    return True
                self.browser.wait_for_load(probe, timeout=10)
                result2 = self.browser.evaluate(probe, JS_CHECK_LOGIN)
                state2 = json.loads(result2) if result2 else {}
                url2 = str(state2.get("url") or "")
                if "/web/geek/job" in url2:
                    return True  # 信号 B 不成立（搜索页未被重定向）→ 已登录
                _precheck_evidence_url = url2[:80]
                return False
            except Exception:
                return True
            finally:
                if probe:
                    try:
                        self.browser.close_tab(probe)
                    except Exception:
                        pass

        def limited(reason: str) -> PlatformCollectionResult:
            return PlatformCollectionResult(
                self.platform, "completed_with_shortage", reason,
                f"BOSS 采集已达安全上限：{reason}",
            )

        def risk(kind: str, evidence: str = "") -> PlatformCollectionResult:
            labels = {
                "captcha": "BOSS 采集检测到验证码",
                "blocked": "BOSS 当前采集页连续检测到请求拦截（不代表账号封禁）",
                "rate_limit": "BOSS 采集检测到频率限制",
                "login_required": "BOSS 登录状态已失效",
            }
            pause_minutes = self.randint(risk_pause_min, risk_pause_max)
            label = labels.get(kind, "BOSS 采集检测到风险")
            evidence_note = f"；证据 {evidence}" if evidence else ""
            if self.safety_conn is not None:
                add_risk_event(
                    self.safety_conn,
                    f"collection_{kind}",
                    f"{label}{evidence_note}；冷却 {pause_minutes} 分钟",
                )
            if guard is not None:
                guard.lock(kind, minutes=pause_minutes)
            return PlatformCollectionResult(
                self.platform,
                "blocked",
                kind,
                f"{label}{evidence_note}；本轮已停止，冷却 {pause_minutes} 分钟后可重新开始",
            )

        def inspect_risk(target_id: str) -> dict[str, str] | None:
            return _inspect_risk_once(self.browser, target_id)

        def confirm_risk(target_id: str) -> dict[str, str] | None:
            return _confirm_risk(
                self.browser,
                target_id,
                stop_event=hooks.stop_event,
                delay_multiplier=delay_multiplier,
                sleep=self.sleep,
            )

        def page_failure_stop() -> PlatformCollectionResult:
            if self.safety_conn is not None:
                add_risk_event(
                    self.safety_conn,
                    "collection_consecutive_page_failures",
                    "BOSS 连续页面失败，本轮采集已结束；未写入账号风险锁",
                )
            return PlatformCollectionResult(
                self.platform,
                "completed_with_shortage",
                "consecutive_page_failures",
                "BOSS 连续页面失败，本轮采集已结束；其他平台可继续",
            )

        # 公司画像采集（公司形象增强方案）：每公司至多一次 Logo 转存 + 一次公司主页访问。
        # 任何失败都不阻塞岗位入库：简介留空，等 company-enrich 回填兜底。
        company_intro_cache: dict[str, tuple[str, str]] = {}
        company_logo_cache: dict[str, str] = {}
        hr_avatar_cache: dict[str, str] = {}

        def _enrich_company_profile(candidate: JobCandidate) -> str | tuple[str, str] | None:
            """返回 None=完成；"stopped"=用户停止；(kind, evidence)=公司页风险信号
            （与详情页风险同待遇：中止本轮并冷却）。"""
            company = candidate.company
            if not company:
                return None
            # 跨运行库存复用：库里已有简介/Logo 文件 → 直接播种缓存，省一次图床 GET 与公司页额度
            stocked = self._stocked_profile(company)
            if stocked:
                stocked_intro, stocked_intro_url, stocked_logo = stocked
                if stocked_intro and company not in company_intro_cache:
                    company_intro_cache[company] = (stocked_intro, stocked_intro_url)
                if stocked_logo and self._logo_file_exists(stocked_logo) and company not in company_logo_cache:
                    company_logo_cache[company] = stocked_logo
            if enrich_logo and self.data_dir is not None:
                # 双保险：个人头像路径（登录用户/HR）绝不能进公司 Logo 槽位
                if "/upload/avatar/" in str(candidate.company_logo_url or ""):
                    candidate.company_logo_url = ""
                # 库存命中（含旧岗位采过的公司）直接挂取，不依赖本页是否恰好暴露 Logo URL
                if company in company_logo_cache:
                    candidate.company_logo_path = company_logo_cache[company]
                elif str(candidate.company_logo_url or ""):
                    fetched = fetch_company_logo(str(candidate.company_logo_url))
                    if fetched is not None:
                        company_logo_cache[company] = save_logo_file(self.data_dir, company, fetched[0], fetched[1])
                    else:
                        # 黑名单（默认图/横幅）或下载失败：缓存空串占位，
                        # 否则下行无条件取缓存会 KeyError 并炸掉整轮采集（2026-10-13 凡岛）
                        company_logo_cache[company] = ""
                    candidate.company_logo_path = company_logo_cache[company] or None
            # HR 头像（阶段2）：库存（公司+姓名）→ 本页 URL 顺路转存，与公司 Logo 同机制、
            # 同样零额外页面访问；下载失败仅留空，不阻塞岗位入库。
            if enrich_logo and self.data_dir is not None and candidate.hr_name:
                hr_key = f"{company}|{candidate.hr_name}"
                if hr_key in hr_avatar_cache:
                    candidate.hr_avatar_path = hr_avatar_cache[hr_key]
                else:
                    stocked_avatar = self._stocked_hr_avatar(company, candidate.hr_name)
                    if stocked_avatar and self._hr_avatar_file_exists(stocked_avatar):
                        hr_avatar_cache[hr_key] = stocked_avatar
                    elif str(candidate.hr_avatar_url or ""):
                        fetched_avatar = fetch_company_logo(str(candidate.hr_avatar_url))
                        hr_avatar_cache[hr_key] = (
                            save_hr_avatar_file(self.data_dir, company, candidate.hr_name, fetched_avatar[0], fetched_avatar[1])
                            if fetched_avatar is not None else ""
                        )
                    else:
                        hr_avatar_cache[hr_key] = ""
                    candidate.hr_avatar_path = hr_avatar_cache[hr_key]
            if not enrich_intro:
                return None
            if company in company_intro_cache:
                candidate.company_intro, candidate.company_intro_url = company_intro_cache[company]
                return None
            company_intro_cache[company] = ("", "")  # 先占位：本轮内失败不重试
            company_url = absolute_company_url(candidate.company_intro_url)
            if not company_url:
                return None
            try:
                if guard is not None:
                    guard.reserve("company_page", daily_limit=company_page_limit)
            except PlatformSafetyStop as exc:
                hooks.on_event(message=f"公司主页访问已达日额度，简介留待回填：{exc.reason}")
                return None
            if throttle.wait(hooks.stop_event):
                return "stopped"
            if not self.browser.navigate(worker_target, company_url):
                hooks.on_event(message="公司主页打开失败，简介留待回填")
                return None
            if _wait_or_stop(hooks.stop_event, 1.5 * delay_multiplier, self.sleep):
                return "stopped"
            self.browser.wait_for_load(worker_target, timeout=10)
            signal = confirm_risk(worker_target)
            if signal and signal["kind"] == "user_stopped":
                return "stopped"
            if signal:
                return (signal["kind"], signal["evidence"])
            payload = parse_json_payload(self.browser.evaluate(worker_target, JS_EXTRACT_COMPANY_INTRO))
            intro = clean_company_intro(str(payload.get("intro") or ""), intro_max_chars)
            company_intro_cache[company] = (intro, company_url)
            candidate.company_intro, candidate.company_intro_url = company_intro_cache[company]
            return None

        combos: list[tuple[str, str, str]] = []
        source_channels = [str(channel) for channel in getattr(request, "source_channels", None) or ["search"]
                           if str(channel) in ("search", "recommendation")]
        if not source_channels:
            source_channels = ["search"]
        if "search" in source_channels:
            for city in request.cities:
                city_code = self.resolve_city_code(city, request)
                if not city_code:
                    hooks.on_event(phase="searching", city=city, reason_code="no_valid_city", message=f"未识别的 BOSS 城市：{city}")
                    continue
                for keyword in request.keywords:
                    combos.append((city, city_code, keyword))
            if not combos:
                return PlatformCollectionResult(
                    self.platform, "completed_with_shortage", "no_valid_city", "没有有效的 BOSS 搜索组合"
                )
        if guard is not None:
            try:
                guard.ensure_unlocked()
            except PlatformSafetyStop as exc:
                return limited(exc.reason)

        # 登录态预检：未登录时跑满 12 关键词×2 城只会全部重定向 + 反复撞验证码。
        # 秒停在起点，返回 login_required（面板可见），一天最多消耗一次首页访问。
        if combos and not precheck_logged_in():
            return risk("login_required", f"precheck_url={_precheck_evidence_url[:80]}")

        source_results: dict[str, dict[str, Any]] = {}
        recommendation_phase: dict[str, dict[str, Any]] = {}

        phase_final = False

        def _record_recommendation_phase(status: str, reason_code: str, message: str, *, final: bool = False, **counts) -> None:
            nonlocal phase_final
            if phase_final:
                return  # 提前 return 已记录最终状态，不再被默认值覆盖
            recommendation_phase.clear()
            recommendation_phase.update({
                "status": status, "reason_code": reason_code, "message": message,
                "counts": {k: v for k, v in counts.items()},
            })
            phase_final = final

        def _run_detail_pipeline(candidate: JobCandidate) -> str:
            nonlocal page_failures
            """详情解析管线（搜索流/推荐流共用）。返回 outcome：
            saved / callback_stopped / stopped / risk:<kind> / limited:<reason> / filtered / failed"""
            recruitment_filter = str(getattr(request, "recruitment_filter", "") or "").strip()
            if recruitment_filter in {"campus", "experienced"}:
                classified = classify_recruitment_type(candidate.title, candidate.experience or "", "", candidate.salary or "")
                if classified != recruitment_filter:
                    hooks.on_event(message=f"招聘类型过滤（只要{('实习' if recruitment_filter == 'campus' else '正式岗')}）", increment_filtered=True)
                    return "filtered"
            if throttle.wait(hooks.stop_event):
                return "stopped"
            detail_url = f"https://www.zhipin.com{candidate.url}"
            try:
                if guard is not None: guard.reserve("detail_page", daily_limit=detail_limit)
            except PlatformSafetyStop as exc:
                return f"limited:{exc.reason}"
            detail_opened = self.browser.navigate(worker_target, detail_url)
            if not detail_opened:
                hooks.on_event(phase="loading_detail", message="BOSS 详情页首次打开失败，正在重试一次")
                retry_delay = self.randint(1, 2) * delay_multiplier
                if _wait_or_stop(hooks.stop_event, retry_delay, self.sleep):
                    return "stopped"
                try:
                    if guard is not None: guard.reserve("detail_page", daily_limit=detail_limit)
                except PlatformSafetyStop as exc:
                    return f"limited:{exc.reason}"
                detail_opened = self.browser.navigate(worker_target, detail_url)
            if not detail_opened:
                page_failures += 1
                hooks.on_parse_failed("无法打开 BOSS 详情页（已重试一次）")
                if page_failures >= failure_limit: return "page_failures_stop"
                return "failed"
            if _wait_or_stop(hooks.stop_event, 2 * delay_multiplier, self.sleep):
                return "stopped"
            self.browser.wait_for_load(worker_target, timeout=10)
            signal = confirm_risk(worker_target)
            if signal and signal["kind"] == "user_stopped":
                return "stopped"
            if signal: return f"risk:{signal['kind']}:{signal['evidence']}"
            detail_result = self.browser.evaluate(worker_target, JS_EXTRACT_DETAIL)
            try:
                detail = json.loads(detail_result) if detail_result else None
            except (json.JSONDecodeError, TypeError):
                detail = None
            if not isinstance(detail, dict):
                page_failures += 1
                hooks.on_parse_failed("BOSS 详情解析失败")
                if page_failures >= failure_limit: return "page_failures_stop"
                return "failed"
            page_failures = 0
            merged = self._merge_detail(candidate, detail, detail_url)
            if not merged.title or not merged.company or not merged.url or not merged.jd:
                hooks.on_parse_failed("BOSS 详情缺少职位、公司、链接或 JD")
                return "failed"
            profile_signal = _enrich_company_profile(merged)
            if profile_signal == "stopped":
                return "stopped"
            if isinstance(profile_signal, tuple):
                return f"risk:{profile_signal[0]}:{profile_signal[1]}"
            if not hooks.on_candidate(merged):
                return "callback_stopped"
            return "saved"

        def _collect_search_source() -> PlatformCollectionResult:
            nonlocal worker_target, page_failures
            try:
                for city, city_code, keyword in combos:
                    if hooks.stop_event is not None and hooks.stop_event.is_set():
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                    for page in range(1, request.max_pages + 1):
                        if hooks.stop_event is not None and hooks.stop_event.is_set():
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        hooks.on_event(phase="loading_list", keyword=keyword, city=city, page=page)
                        search_url = SEARCH_URL.format(keyword=quote(keyword), city_code=city_code)
                        if request.sort == "newest": search_url += "&sortType=2"
                        if page > 1: search_url += f"&page={page}"
                        try:
                            if guard is not None: guard.reserve("search_page", daily_limit=search_limit)
                        except PlatformSafetyStop as exc:
                            return limited(exc.reason)
                        opened = self.browser.new_tab(search_url, background=True) if worker_target is None else self.browser.navigate(worker_target, search_url)
                        if worker_target is None and opened:
                            worker_target = str(opened)
                        if not opened or worker_target is None:
                            page_failures += 1
                            if page_failures >= failure_limit: return page_failure_stop()
                            continue
                        if _wait_or_stop(hooks.stop_event, 3 * delay_multiplier, self.sleep):
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        self.browser.wait_for_load(worker_target, timeout=10)
                        signal = confirm_risk(worker_target)
                        if signal and signal["kind"] == "user_stopped":
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        if signal: return risk(signal["kind"], signal["evidence"])
                        self.browser.scroll(worker_target, y=2000)
                        if _wait_or_stop(hooks.stop_event, 1.5 * delay_multiplier, self.sleep):
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        self.browser.scroll(worker_target, y=4000)
                        result = self.browser.evaluate(worker_target, JS_EXTRACT_LIST)
                        try:
                            jobs = json.loads(result) if result else []
                        except (json.JSONDecodeError, TypeError):
                            jobs = None
                        if not isinstance(jobs, list):
                            page_failures += 1
                            if page_failures >= failure_limit: return page_failure_stop()
                            hooks.on_parse_failed("BOSS 列表解析失败")
                            continue
                        page_failures = 0
                        if not jobs: break
                        for raw in jobs:
                            if hooks.stop_event is not None and hooks.stop_event.is_set():
                                return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                            candidate = self._list_candidate(raw, city, city_code, keyword)
                            if not candidate or not hooks.on_list_candidate(candidate): continue
                            if self.config and quick_score(raw if isinstance(raw, dict) else {}, self.config)[0] <= 0:
                                hooks.on_event(message="BOSS 列表预筛不通过", increment_filtered=True)
                                continue
                            outcome = _run_detail_pipeline(candidate)
                            if outcome == "saved":
                                continue
                            if outcome in {"filtered", "failed"}:
                                continue
                            if outcome == "callback_stopped":
                                return PlatformCollectionResult(self.platform, "completed", "callback_stopped", "采集回调已停止")
                            if outcome == "stopped":
                                return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                            if outcome == "page_failures_stop":
                                return page_failure_stop()
                            if outcome.startswith("risk:"):
                                kind, _, evidence = outcome[5:].partition(":")
                                return risk(kind, evidence)
                            if outcome.startswith("limited:"):
                                return limited(outcome.split(":", 1)[1])
                    if page < request.max_pages and _wait_or_stop(hooks.stop_event, 0.2 * delay_multiplier, self.sleep):
                        source_results["search"] = {
                            "status": "stopped", "reason_code": "user_stopped", "message": "用户已停止",
                            "counts": {"pages": page},
                        }
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
            finally:
                if "search" not in source_results:
                    source_results["search"] = {
                        "status": "completed", "reason_code": "search_exhausted", "message": "搜索流完成",
                        "counts": {"pages": request.max_pages},
                    }
            return PlatformCollectionResult(self.platform, "completed", "search_exhausted", "BOSS 搜索结果已采集完毕")

        def _collect_recommendation_source() -> PlatformCollectionResult:
            """推荐页分页采集：与搜索流共用 worker tab、额度守卫、详情管线与停止事件。"""
            nonlocal worker_target
            rec_max_pages = int(getattr(request, "recommendation_max_scrolls", 4) or 4)
            rec_max_cards = int(getattr(request, "recommendation_max_cards", 50) or 50)
            same_limit = int(getattr(request, "recommendation_same_result_limit", 2) or 2)
            rec_page_limit = _positive_int(collection_cfg.get("daily_recommendation_page_limit", 10), 10)
            rec_page_failures = 0
            seen_urls: set[str] = set()
            same_result_rounds = 0
            total_cards = 0
            processed_cards = 0
            page_no = 1
            reason_code = "recommendation_feed_exhausted"
            message = "BOSS 推荐页已采集完毕"
            _record_recommendation_phase("running", reason_code, message, cards=0, pages=1)
            try:
                while recommendation_should_continue(
                    scroll_round=page_no - 1, max_scrolls=rec_max_pages,
                    same_result_rounds=same_result_rounds, same_result_limit=same_limit,
                    is_end_of_feed=False,
                ):
                    if hooks.stop_event is not None and hooks.stop_event.is_set():
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                    hooks.on_event(phase="loading_recommendation", page=page_no, message=f"BOSS 推荐页第 {page_no} 轮")
                    try:
                        if guard is not None: guard.reserve("recommendation_page", daily_limit=rec_page_limit)
                    except PlatformSafetyStop as exc:
                        _record_recommendation_phase("completed_with_shortage", exc.reason, f"BOSS 采集已达安全上限：{exc.reason}", final=True, cards=total_cards, pages=page_no)
                        return limited(exc.reason)
                    rec_url = recommendation_page_url(page_no)
                    opened = self.browser.new_tab(rec_url, background=True) if worker_target is None else self.browser.navigate(worker_target, rec_url)
                    if worker_target is None and opened:
                        worker_target = str(opened)
                    if not opened or worker_target is None:
                        rec_page_failures += 1
                        if rec_page_failures >= failure_limit:
                            reason_code, message = "recommendation_page_open_failed", "BOSS 推荐页连续打开失败"
                            break
                        continue
                    if _wait_or_stop(hooks.stop_event, 3 * delay_multiplier, self.sleep):
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                    self.browser.wait_for_load(worker_target, timeout=10)
                    signal = confirm_risk(worker_target)
                    if signal and signal["kind"] == "user_stopped":
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                    if signal:
                        _record_recommendation_phase("blocked", signal["kind"], f"BOSS 采集检测到风险；证据 {signal['evidence']}", final=True, cards=total_cards, pages=page_no)
                        return risk(signal["kind"], signal["evidence"])
                    self.browser.scroll(worker_target, y=2000)
                    if _wait_or_stop(hooks.stop_event, 1.0 * delay_multiplier, self.sleep):
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                    raw_payload = self.browser.evaluate(worker_target, JS_EXTRACT_RECOMMEND_LIST)
                    batch = parse_recommendation_payload(raw_payload)
                    if batch.is_end_of_feed:
                        reason_code, message = "recommendation_feed_exhausted", "BOSS 推荐页已到最后一页"
                        break
                    if not batch.has_expected_content:
                        # 解析不支持 ≠ 空结果：显式 shortage，不建风险锁，不伪装成功
                        reason_code, message = "recommendation_parser_unsupported", "BOSS 推荐页结构无法识别（可能已改版）；未采集"
                        break
                    rec_page_failures = 0
                    round_paths = {card["url"] for card in batch.cards}
                    new_in_round = len(round_paths - seen_urls)
                    seen_urls |= round_paths
                    total_cards += len(batch.cards)
                    processed_this_run = 0 if page_no == 1 else processed_cards
                    for card in batch.cards:
                        if hooks.stop_event is not None and hooks.stop_event.is_set():
                            _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        if processed_this_run >= rec_max_cards:
                            break
                        candidate = self._recommend_candidate(card)
                        if not candidate or not hooks.on_list_candidate(candidate): continue
                        processed_this_run += 1
                        processed_cards = processed_this_run
                        if self.config and quick_score(card if isinstance(card, dict) else {}, self.config)[0] <= 0:
                            hooks.on_event(message="BOSS 推荐列表预筛不通过", increment_filtered=True)
                            continue
                        outcome = _run_detail_pipeline(candidate)
                        if outcome in {"saved", "filtered", "failed"}:
                            continue
                        if outcome == "callback_stopped":
                            _record_recommendation_phase("stopped", "callback_stopped", "采集回调已停止", final=True, cards=total_cards, pages=page_no)
                            return PlatformCollectionResult(self.platform, "completed", "callback_stopped", "采集回调已停止")
                        if outcome == "stopped":
                            _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                            return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
                        if outcome == "page_failures_stop":
                            _record_recommendation_phase("completed_with_shortage", "consecutive_page_failures", "BOSS 连续页面失败", final=True, cards=total_cards, pages=page_no)
                            return page_failure_stop()
                        if outcome.startswith("risk:"):
                            kind, _, evidence = outcome[5:].partition(":")
                            _record_recommendation_phase("blocked", kind, f"BOSS 采集检测到风险；证据 {evidence}", final=True, cards=total_cards, pages=page_no)
                            return risk(kind, evidence)
                        if outcome.startswith("limited:"):
                            reason = outcome.split(":", 1)[1]
                            _record_recommendation_phase("completed_with_shortage", reason, f"BOSS 采集已达安全上限：{reason}", final=True, cards=total_cards, pages=page_no)
                            return limited(reason)
                    if processed_cards >= rec_max_cards:
                        reason_code, message = "recommendation_card_limit", f"已达到推荐页最大卡片数 {rec_max_cards}"
                        break
                    same_result_rounds = 0 if new_in_round > 0 else same_result_rounds + 1
                    if same_result_rounds >= same_limit:
                        reason_code, message = "recommendation_no_new_cards", f"连续 {same_result_rounds} 轮没有新增岗位，安全停止推荐页"
                        break
                    if page_no >= rec_max_pages:
                        reason_code, message = "recommendation_scroll_limit", f"已达到推荐页最大分页轮次 {rec_max_pages}"
                        break
                    page_no += 1
                    if _wait_or_stop(hooks.stop_event, 0.2 * delay_multiplier, self.sleep):
                        _record_recommendation_phase("stopped", "user_stopped", "用户已停止", final=True, cards=total_cards, pages=page_no)
                        return PlatformCollectionResult(self.platform, "stopped", "user_stopped", "用户已停止")
            finally:
                if not phase_final:
                    _record_recommendation_phase(
                        "completed" if reason_code == "recommendation_feed_exhausted" else "completed_with_shortage",
                        reason_code, message, final=True, cards=total_cards, pages=page_no,
                    )
                source_results["recommendation"] = dict(recommendation_phase)
            status = "completed" if reason_code == "recommendation_feed_exhausted" else "completed_with_shortage"
            return PlatformCollectionResult(self.platform, status, reason_code, message)

        outcomes: list[PlatformCollectionResult] = []
        try:
            if "search" in source_channels:
                outcome = _collect_search_source()
                outcomes.append(outcome)
                if outcome.status != "completed":
                    return PlatformCollectionResult(
                        self.platform, outcome.status, outcome.reason_code, outcome.message,
                        source_results=dict(source_results),
                    )
            if "recommendation" in source_channels:
                outcome = _collect_recommendation_source()
                outcomes.append(outcome)
                if outcome.status == "stopped" or outcome.status == "blocked":
                    stopped_result = PlatformCollectionResult(
                        self.platform, outcome.status, outcome.reason_code, outcome.message,
                        source_results=dict(source_results),
                    )
                    return stopped_result
        finally:
            if worker_target:
                self.browser.close_tab(worker_target)
        # 聚合两阶段结果：任一阶段 shortage → 总体 completed_with_shortage
        shortage = [o for o in outcomes if o.status == "completed_with_shortage"]
        if shortage:
            return PlatformCollectionResult(
                self.platform,
                "completed_with_shortage",
                shortage[0].reason_code,
                "；".join(o.message for o in outcomes if o.message),
                source_results=source_results,
            )
        final = outcomes[-1] if outcomes else PlatformCollectionResult(self.platform, "completed", "search_exhausted", "BOSS 采集完成")
        final.source_results = source_results
        return final

    @staticmethod
    def _list_candidate(raw: Any, city: str, city_code: str, keyword: str) -> JobCandidate | None:
        if not isinstance(raw, dict):
            return None
        url = str(raw.get("url") or "").strip()
        if not url:
            return None
        return JobCandidate(
            platform="boss",
            source_job_id=generate_boss_job_id(url),
            title=str(raw.get("title") or "").strip(),
            company=str(raw.get("company") or "").strip(),
            salary=str(raw.get("salary") or "").strip(),
            city=city,
            city_code=city_code,
            experience=str(raw.get("experience") or "").strip(),
            education=str(raw.get("education") or "").strip(),
            url=url,
            source_keyword=keyword,
            source_channel="search",
        )

    @staticmethod
    def _recommend_candidate(card: dict[str, Any]) -> JobCandidate | None:
        """推荐卡片 → 候选岗位：来源通道固定 recommendation，source_keyword 恒为空。"""
        normalized = normalize_recommendation_card(card)
        if not normalized:
            return None
        location = normalized.get("location") or ""
        city = location.split("·")[0].strip() if location else ""
        return JobCandidate(
            platform="boss",
            source_job_id=generate_boss_job_id(normalized["url"]),
            title=normalized["title"],
            company=normalized["company"],
            salary=normalized.get("salary") or "",
            city=city,
            city_code="",
            experience=normalized.get("experience") or "",
            education=normalized.get("education") or "",
            url=normalized["url"],
            source_keyword="",
            source_channel="recommendation",
        )

    @staticmethod
    def _merge_detail(candidate: JobCandidate, detail: dict[str, Any], detail_url: str) -> JobCandidate:
        return JobCandidate(
            platform="boss",
            source_job_id=candidate.source_job_id,
            title=str(detail.get("title") or candidate.title).strip(),
            company=str(detail.get("company") or candidate.company).strip(),
            salary=str(detail.get("salary") or candidate.salary).strip(),
            city=candidate.city,
            city_code=candidate.city_code,
            experience=str(detail.get("experience") or candidate.experience).strip(),
            education=str(detail.get("education") or candidate.education).strip(),
            recruitment_type=str(detail.get("recruitment_type") or "unknown").strip(),
            jd=str(detail.get("jd") or "").strip(),
            hr_name=str(detail.get("hr_name") or "").strip(),
            hr_title=str(detail.get("hr_title") or "").strip(),
            hr_active=str(detail.get("hr_active") or "").strip(),
            hr_avatar_url=str(detail.get("hr_avatar") or "").strip(),
            company_size=str(detail.get("company_size") or "").strip(),
            company_industry=str(detail.get("company_industry") or "").strip(),
            company_logo_url=str(detail.get("company_logo") or "").strip(),
            company_intro_url=absolute_company_url(str(detail.get("company_page_url") or "")) or "",
            url=detail_url,
            source_keyword=candidate.source_keyword,
            source_channel=candidate.source_channel,
        )
