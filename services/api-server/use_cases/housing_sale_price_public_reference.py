"""Dated public statute editions for the housing sale-price preview."""

from datetime import date, datetime, timedelta, timezone
from html import unescape
import re
from typing import Iterable

import httpx

from use_cases.public_law_history import LAW_BASE, _OfficialPage, _TAG, _html, published_law_edition


_STATUTES = {
    "주택법": ("001809", "법률"),
    "주택법 시행령": ("004949", "대통령령"),
    "공동주택 분양가격의 산정 등에 관한 규칙": ("010497", "국토교통부령"),
}
BASIC_BUILDING_COST_NOTICE_TITLE = "분양가상한제 적용주택의 기본형건축비 및 가산비용"


_NOTICE_ID = "34235"
_NOTICE_VERSION = "2100000285100"
_NOTICE_PORTAL = "https://www.law.go.kr/admRulLsInfoP.do"
_NOTICE_HISTORY_ANCHOR = re.compile(
    r"""<a\b[^>]*onclick="admRulViewHst\('[YN]','([1-9][0-9]{0,19})'\);return false;"[^>]*>(.*?)</a>""",
    re.DOTALL,
)
_NOTICE_HEADER = re.compile(
    r"^\d+\.\s+(.*?)\s+\[시행 (\d{4})\. (\d{1,2})\. (\d{1,2})\.\] "
    r"\[([^,]+), (\d{4})\. (\d{1,2})\. (\d{1,2})\.,"
)


def _published_building_cost_notice(client: httpx.Client, as_of: date, today: date) -> dict | None:
    history = _html(client, f"{LAW_BASE}/admRulHstListR.do?admRulSeq={_NOTICE_VERSION}")
    anchors = _NOTICE_HISTORY_ANCHOR.findall(history)
    if not anchors or len(anchors) != history.count('onclick="admRulViewHst('):
        return None
    rows = set()
    for version, body in anchors:
        label = " ".join(_TAG.sub(" ", unescape(body)).split())
        fields = _NOTICE_HEADER.match(label)
        if fields is None:
            return None
        title, year, month, day, notice, pub_year, pub_month, pub_day = fields.groups()
        effective = date(int(year), int(month), int(day))
        published = date(int(pub_year), int(pub_month), int(pub_day))
        if published > today:
            return None
        rows.add((effective, published, version, title, notice))
    applicable = [row for row in rows if row[0] <= as_of]
    if not applicable:
        return None
    start = max(row[0] for row in applicable)
    selected = [row for row in applicable if row[0] == start]
    if len(selected) != 1 or (not any(row[0] > start for row in rows) and as_of > max(today, start)):
        return None
    _, published, version, title, notice = selected[0]
    if title != BASIC_BUILDING_COST_NOTICE_TITLE or published > start:
        return None
    url = f"{_NOTICE_PORTAL}?admRulSeq={version}"
    detail = _html(client, url)
    page = _OfficialPage({"admRulId", "admRulSeq"})
    page.feed(detail)
    if page.invalid_identity or page.identifiers != {"admRulId": _NOTICE_ID, "admRulSeq": version}:
        return None
    visible_date = f"{start.year}. {start.month}. {start.day}."
    headline = _TAG.sub("", unescape(detail))
    if f"{title} [시행 {visible_date}] [{notice}," not in headline:
        return None
    return {
        "officialVersionId": version,
        "effectiveFrom": start.isoformat(),
        "url": url,
        "officialId": _NOTICE_ID,
    }


def housing_sale_price_public_editions(titles: Iterable[str], as_of: date) -> list[dict]:
    """Use only fixed official identities and publish no raw provider data."""

    missing = [title for title in titles if title in _STATUTES or title == BASIC_BUILDING_COST_NOTICE_TITLE]
    if not missing:
        return []
    today = datetime.now(timezone(timedelta(hours=9))).date()
    references = []
    with httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False) as client:
        for title in missing:
            try:
                if title == BASIC_BUILDING_COST_NOTICE_TITLE:
                    reference = _published_building_cost_notice(client, as_of, today)
                else:
                    law_id, issuer = _STATUTES[title]
                    selected = published_law_edition(
                        client, law_id=law_id, title=title, issuer=issuer, as_of=as_of, today=today,
                        strict_history_chronology=False,
                    )
                    reference = {**selected[0], "officialId": law_id} if selected is not None else None
            except (httpx.HTTPError, ValueError):
                continue
            if reference:
                references.append({
                    **reference,
                    "title": title,
                    "locator": reference["url"],
                    "sourceAuthority": "law_go_kr",
                    "verificationStatus": "published_edition",
                    "requestedAsOfDate": as_of.isoformat(),
                })
    return references


def basic_building_cost_notice_candidate(as_of: date) -> dict:
    """Pinned official notice for discovery with an independently published date."""

    url = f"{_NOTICE_PORTAL}?admRulSeq={_NOTICE_VERSION}"
    return {
        "title": BASIC_BUILDING_COST_NOTICE_TITLE,
        "officialId": _NOTICE_ID,
        "officialVersionId": _NOTICE_VERSION,
        "publishedEffectiveDate": "2026-09-15",
        "requestedAsOfDate": as_of.isoformat(),
        "sourceAuthority": "central_government",
        "verificationStatus": "untrusted_candidate",
        "url": url,
        "locator": url,
    }
