"""Shared job filtering helpers."""

import re


def matching_deal_breaker(text: str, deal_breakers: list[str]) -> str | None:
    """Return the first deal-breaker keyword found in text."""
    text_lower = str(text or "").lower()
    for keyword in deal_breakers or []:
        cleaned_keyword = str(keyword or "").strip()
        if cleaned_keyword and cleaned_keyword.lower() in text_lower:
            return cleaned_keyword
    return None


def matching_blocked_company(company: str, blocked_companies: list[str]) -> str | None:
    """Return the first blocked-company rule contained in a company name."""
    company_lower = str(company or "").strip().lower()
    for rule in blocked_companies or []:
        cleaned_rule = str(rule or "").strip()
        if cleaned_rule and cleaned_rule.lower() in company_lower:
            return cleaned_rule
    return None


def _unit_to_k(value: float, unit: str) -> float:
    u = unit.lower()
    if u in {"k", "千", "千元"}:
        return value
    if u in {"万", "万元", "w"}:
        return value * 10.0
    if u in {"元", ""}:
        return value / 1000.0 if value >= 500 else value
    return value


def parse_monthly_salary_k(salary: str) -> tuple[float, float] | None:
    """Parse common monthly salary labels (K / 千 / 万 / 元/月) into a comparable K range."""
    normalized = str(salary or "").strip().replace(",", "")
    if not normalized:
        return None
    if re.search(r"元\s*/\s*(?:天|日|时|小时)", normalized) or re.search(r"/(?:天|日|时|小时)", normalized):
        return None

    # 范围：10-15K、8千-1.2万、1.5-2.5万/月、8000-12000元/月
    range_match = re.search(
        r"(\d+(?:\.\d+)?)\s*([kKwW千万]?)(?:元)?\s*[-–~至]\s*(\d+(?:\.\d+)?)\s*([kKwW千万]|元\s*/\s*月|元)",
        normalized,
    )
    if range_match:
        v1 = float(range_match.group(1))
        u1 = range_match.group(2)
        v2 = float(range_match.group(3))
        u2_raw = range_match.group(4)
        u2 = "元" if u2_raw.startswith("元") else u2_raw
        eff_u1 = u1 or u2
        low = _unit_to_k(v1, eff_u1)
        high = _unit_to_k(v2, u2)
        return (min(low, high), max(low, high))

    single_match = re.search(r"(\d+(?:\.\d+)?)\s*([kKwW千万]|元\s*/\s*月)(?!\w)", normalized)
    if single_match:
        unit_raw = single_match.group(2)
        unit = "元" if unit_raw.startswith("元") else unit_raw
        value = _unit_to_k(float(single_match.group(1)), unit)
        return value, value
    return None
