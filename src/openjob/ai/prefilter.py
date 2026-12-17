"""Pre-filter module - hard filtering before LLM evaluation."""

import re

from openjob.job_filters import matching_blocked_company, matching_deal_breaker, parse_monthly_salary_k


_INTERNSHIP_CJK_KEYWORDS = ("实习", "管培")
_INTERNSHIP_EN_PATTERN = re.compile(r"\bintern(?:ship)?\b", re.IGNORECASE)
_ANONYMOUS_COMPANY_PATTERN = re.compile(
    r"^(?:[\u4e00-\u9fff]{2,4})?某.+(?:公司|企业|集团)$"
)


def quick_score(job: dict, config: dict) -> tuple[int, str]:
    """Apply hard filters before LLM scoring."""
    profile = config.get("profile", {})
    deal_breakers = profile.get("deal_breakers", [])
    jd_deal_breakers = profile.get("jd_deal_breakers", [])
    blocked_companies = profile.get("blocked_companies", [])
    title = job.get("title") or ""
    jd = job.get("jd") or ""
    company = str(job.get("company") or "").strip()

    blocked_company = matching_blocked_company(company, blocked_companies)
    if blocked_company:
        return 0, f"触发公司屏蔽: {blocked_company}"

    if _ANONYMOUS_COMPANY_PATTERN.search(company):
        return 0, "匿名公司岗位"

    breaker = matching_deal_breaker(title, deal_breakers)
    if breaker:
        return 0, f"触发排除词: {breaker}"

    jd_breaker = matching_deal_breaker(jd, jd_deal_breakers)
    if jd_breaker:
        return 0, f"触发JD排除词: {jd_breaker}"

    if not profile.get("allow_internship", False) and _contains_internship_signal(job):
        return 0, "实习/管培岗位"

    salary_min = _as_number(profile.get("salary_min", 0))
    salary_max = _parse_salary_max_k(job.get("salary") or "")
    if salary_min > 0 and salary_max is not None and salary_max < salary_min:
        return 0, f"薪资低于硬性要求: {_format_k(salary_max)}K < {_format_k(salary_min)}K"

    return 100, "预筛通过"


def _contains_internship_signal(job: dict) -> bool:
    title = str(job.get("title") or "")
    if any(keyword in title for keyword in _INTERNSHIP_CJK_KEYWORDS):
        return True
    return bool(_INTERNSHIP_EN_PATTERN.search(title))


def _parse_salary_max_k(salary: str) -> float | None:
    parsed = parse_monthly_salary_k(salary)
    return parsed[1] if parsed is not None else None


def _as_number(value: object) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return 0


def _format_k(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)
