"""Read-only published school-site law references and a bounded estimate rule."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import re
from unicodedata import normalize

import httpx

from core.school_site_charge import (
    SCHOOL_SITE_ESTIMATE_EFFECTIVE_FROM,
    SCHOOL_SITE_ESTIMATE_NEXT_EDITION,
    SCHOOL_SITE_ESTIMATE_OFFICIAL_ID,
    SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND,
    SCHOOL_SITE_ESTIMATE_VERSION,
)

from use_cases.public_law_history import (
    LAW_BASE as _BASE,
    _MAX_BYTES,  # noqa: F401 - public viewer response limit used by existing tests
    _OfficialPage,
    _html,
    published_law_edition,
)


_LAW_ID = SCHOOL_SITE_ESTIMATE_OFFICIAL_ID
_TITLE = "학교용지 확보 등에 관한 특례법"
_BODY_ID_FIELDS = {"lsId", "lsNm", "lsiSeq", "ancNo", "ancYd", "efYd"}
_ARTICLE_SECTION = re.compile(
    r'<a\b[^>]*\bid="J5:2"[^>]*>\s*</a>(.*?)<a\b[^>]*\bid="J5:3"', re.DOTALL,
)
_TRANSITION_SECTION = re.compile(
    r'<label\b[^>]*\bfor="chk11264293"[^>]*>(.*?)<div\b[^>]*\bid="ar11264293"[^>]*>(.*?)</div>', re.DOTALL,
)
_HOUSING_ROW = re.compile(r'<p\b[^>]*\bclass="pty1_de2h"[^>]*>(.*?)</p>', re.DOTALL)
_HOUSING_FORMULA = "1.공동주택:세대별공동주택분양가격×1천분의4"
_TRANSITION_TEXT = (
    "제2조(부담금부과·징수및산정기준에관한적용례)"
    "제2조제2호,제5조및제5조의2의개정규정에따른부담금부과·징수는"
    "이법시행이후최초로분양공고승인된개발사업분"
    "(사업계획변경에의하여이법적용대상이된경우를포함한다)부터적용한다."
)


class _TextFragment(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []

    def handle_data(self, data):
        self.parts.append(data)


def _visible_text(fragment: str) -> str:
    parser = _TextFragment()
    parser.feed(fragment)
    text = " ".join(parser.parts).replace("ㆍ", "·")
    return " ".join(normalize("NFKC", text).split())


def _public_estimate_rule(client: httpx.Client) -> dict | None:
    """Read the published text of the sole approved estimate version."""
    url = f"{_BASE}/lsInfoR.do?lsiSeq={SCHOOL_SITE_ESTIMATE_VERSION}&efYd=20250621"
    try:
        document = _html(client, url)
    except (httpx.HTTPError, ValueError):
        return None
    page = _OfficialPage(_BODY_ID_FIELDS)
    page.feed(document)
    if page.invalid_identity or page.identifiers != {
        "lsId": _LAW_ID, "lsNm": _TITLE, "lsiSeq": SCHOOL_SITE_ESTIMATE_VERSION,
        "ancNo": "20568", "ancYd": "20241220", "efYd": "20250621",
    }:
        return None
    article = _ARTICLE_SECTION.findall(document)
    transition = _TRANSITION_SECTION.findall(document)
    if len(article) != 1 or len(transition) != 1:
        return None
    article_text = _visible_text(article[0])
    transition_label, transition_body = map(_visible_text, transition[0])
    transition_text = transition_body.replace(" ", "")
    housing_rows = [_visible_text(row).replace(" ", "") for row in _HOUSING_ROW.findall(article[0])]
    if (
        "제5조의2(부담금의산정기준)" not in article_text.replace(" ", "")
        or housing_rows.count(_HOUSING_FORMULA) != 1
        or "부칙<법률제20568호,2024.12.20.>" not in transition_label.replace(" ", "")
        or transition_text != _TRANSITION_TEXT
    ):
        return None
    return {
        "source": "public_official_text",
        "officialId": _LAW_ID,
        "officialVersionId": SCHOOL_SITE_ESTIMATE_VERSION,
        "effectiveFrom": SCHOOL_SITE_ESTIMATE_EFFECTIVE_FROM,
        "analysisOnly": True,
        "ratePerThousand": SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND,
        "requiredEvent": "sale_notice_approval",
        "article": {
            "path": "제5조의2 제2항 제1호",
            "contentHash": "sha256:" + sha256(article_text.encode("utf-8")).hexdigest(),
            "url": f"{url}#J5:2",
        },
        "transition": {
            "path": "법률 제20568호 부칙 제2조",
            "contentHash": "sha256:" + sha256(transition_text.encode("utf-8")).hexdigest(),
            "url": f"{url}#ar11264293",
        },
    }


def school_site_public_reference(as_of: date, *, include_charge_estimate: bool = False) -> dict | None:
    """Resolve public edition links and, when requested, its limited estimate evidence."""
    estimate_rule = None
    try:
        with httpx.Client(timeout=3.0, follow_redirects=False, trust_env=False) as client:
            today = datetime.now(timezone(timedelta(hours=9))).date()
            selected = published_law_edition(
                client, law_id=_LAW_ID, title=_TITLE, issuer="법률", as_of=as_of, today=today,
            )
            if selected is None:
                return None
            reference, notice = selected
            if (
                include_charge_estimate and reference["officialVersionId"] == SCHOOL_SITE_ESTIMATE_VERSION
                and notice == "20568" and reference["effectiveFrom"] == SCHOOL_SITE_ESTIMATE_EFFECTIVE_FROM
                and as_of.isoformat() < SCHOOL_SITE_ESTIMATE_NEXT_EDITION
            ):
                estimate_rule = _public_estimate_rule(client)
    except (httpx.HTTPError, ValueError):
        return None

    if estimate_rule:
        reference["estimateRule"] = estimate_rule
    return reference
