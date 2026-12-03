"""Read-only published school-site law references and a bounded estimate rule."""
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from html.parser import HTMLParser
import re
from unicodedata import normalize

import httpx

from core.school_site_charge import (
    SCHOOL_SITE_ESTIMATE_OFFICIAL_ID,
    SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND,
    SchoolSiteEstimateEdition,
    school_site_estimate_edition,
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
_INITIAL_TRANSITION_ANCHORS = {"267343": "11264293", "286359": "12668597"}
_AMENDED_TRANSITION_ANCHOR = "12668599"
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


def is_21722_transition(text: str) -> bool:
    """Verify special-school, remodeling and cash-contribution application clauses."""
    compact = "".join(normalize("NFKC", text.replace("ㆍ", "·")).split())
    clauses = re.split(r"제[234]조\(", compact)
    if len(clauses) != 4:
        return False
    special, remodeling, contribution = clauses[1:]
    change_application = "(사업계획변경에따라같은개정규정의적용대상이된경우를포함한다)부터적용한다."
    return (
        special.startswith("특수학교용학교용지확보등에관한적용례)")
        and "제1조,제2조,제4조" in special and "및제8조" in special
        and "특수학교용학교용지의확보등에관한부분에한정한다" in special
        and remodeling.startswith("리모델링사업에관한적용례)")
        and "제3조의개정규정" in remodeling and "승인을받은리모델링사업" in remodeling
        and contribution.startswith("현금기부채납에관한적용례)")
        and "제4조의개정규정" in contribution and "및제5조의개정규정" in contribution
        and "현금기부채납에관한부분에한정한다" in contribution
        and all(
            "이법시행이후허가·인가또는승인을받은" in clause and clause.endswith(change_application)
            for clause in clauses[1:]
        )
    )


def _published_addendum(document: str, anchor: str, notice: str, publication: date) -> str | None:
    parts = re.findall(
        rf'<label\b[^>]*\bfor="chk{anchor}"[^>]*>(.*?)<div\b[^>]*\bid="ar{anchor}"[^>]*>(.*?)</div>',
        document, re.DOTALL,
    )
    label = f"부칙<법률제{notice}호,{publication.year}.{publication.month}.{publication.day}.>"
    if len(parts) != 1 or label not in _visible_text(parts[0][0]).replace(" ", ""):
        return None
    return _visible_text(parts[0][1]).replace(" ", "")


def _public_estimate_rule(client: httpx.Client, edition: SchoolSiteEstimateEdition) -> dict | None:
    """Read the identity-checked article and applicable publication addenda."""
    url = f"{_BASE}/lsInfoR.do?lsiSeq={edition.version_id}&efYd={edition.effective_from.replace('-', '')}"
    try:
        document = _html(client, url)
    except (httpx.HTTPError, ValueError):
        return None
    page = _OfficialPage(_BODY_ID_FIELDS)
    page.feed(document)
    if page.invalid_identity or page.identifiers != {
        "lsId": _LAW_ID, "lsNm": _TITLE, "lsiSeq": edition.version_id,
        "ancNo": edition.notice_number, "ancYd": edition.published_on.replace("-", ""),
        "efYd": edition.effective_from.replace("-", ""),
    }:
        return None
    article = _ARTICLE_SECTION.findall(document)
    if len(article) != 1:
        return None
    article_text = _visible_text(article[0])
    original_anchor = _INITIAL_TRANSITION_ANCHORS[edition.version_id]
    original_transition = _published_addendum(document, original_anchor, "20568", date(2024, 12, 20))
    housing_rows = [_visible_text(row).replace(" ", "") for row in _HOUSING_ROW.findall(article[0])]
    if (
        "제5조의2(부담금의산정기준)" not in article_text.replace(" ", "")
        or housing_rows.count(_HOUSING_FORMULA) != 1
        or original_transition != _TRANSITION_TEXT
    ):
        return None
    result = {
        "source": "public_official_text",
        "officialId": _LAW_ID,
        "officialVersionId": edition.version_id,
        "effectiveFrom": edition.effective_from,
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
            "contentHash": "sha256:" + sha256(original_transition.encode("utf-8")).hexdigest(),
            "url": f"{url}#ar{original_anchor}",
        },
    }
    if edition.notice_number == "21722":
        amendment = _published_addendum(
            document, _AMENDED_TRANSITION_ANCHOR, edition.notice_number, date.fromisoformat(edition.published_on),
        )
        if amendment is None or not is_21722_transition(amendment):
            return None
        result["amendmentTransition"] = {
            "path": "법률 제21722호 부칙 제2~4조",
            "contentHash": "sha256:" + sha256(amendment.encode("utf-8")).hexdigest(),
            "url": f"{url}#ar{_AMENDED_TRANSITION_ANCHOR}",
        }
    return result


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
            edition = school_site_estimate_edition(as_of.isoformat())
            if (
                include_charge_estimate and edition is not None
                and reference["officialVersionId"] == edition.version_id
                and notice == edition.notice_number and reference["effectiveFrom"] == edition.effective_from
            ):
                estimate_rule = _public_estimate_rule(client, edition)
    except (httpx.HTTPError, ValueError):
        return None

    if estimate_rule:
        reference["estimateRule"] = estimate_rule
    return reference
