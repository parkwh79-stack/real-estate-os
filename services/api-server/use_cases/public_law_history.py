"""Bounded, credential-free access to official law.go.kr edition metadata."""

from datetime import date
from html import unescape
from html.parser import HTMLParser
import re

import httpx


LAW_BASE = "https://www.law.go.kr/LSW"
_MAX_BYTES = 512 * 1024
_HISTORY_ITEM = re.compile(
    r"lsViewLsHst2\('([0-9]+)',\s*'([0-9]{8})',\s*'([0-9]+)',"
    r"\s*'([0-9]{8})',\s*'[YN]',\s*'0'\);return false;"
)
_TAG = re.compile(r"<[^>]*>")
_VIEWER_ID_FIELDS = {"lsId", "frm_lsiSeq", "frm_efYd"}


class _OfficialPage(HTMLParser):
    def __init__(self, identity_fields=_VIEWER_ID_FIELDS):
        super().__init__()
        self.identity_fields = identity_fields
        self.invalid_identity = False
        self.versions = set()
        self.invalid_history = False
        self.identifiers = {}

    def handle_starttag(self, tag, attributes):
        attrs = dict(attributes)
        action = attrs.get("onclick") or ""
        if tag == "a" and action.startswith("lsViewLsHst2("):
            match = _HISTORY_ITEM.fullmatch(action.strip())
            if match is None:
                self.invalid_history = True
            else:
                self.versions.add(match.groups())
        if tag == "input" and attrs.get("id") in self.identity_fields:
            field = attrs["id"]
            if field in self.identifiers:
                self.invalid_identity = True
            self.identifiers[field] = attrs.get("value")


def _html(client: httpx.Client, url: str) -> str:
    with client.stream("GET", url) as response:
        response.raise_for_status()
        if not response.headers.get("Content-Type", "").lower().startswith("text/html"):
            raise ValueError("Expected official HTML")
        data = bytearray()
        for chunk in response.iter_bytes(chunk_size=8192):
            if len(data) + len(chunk) > _MAX_BYTES:
                raise ValueError("Official HTML exceeds size limit")
            data.extend(chunk)
    return data.decode("utf-8")


def _pick_edition(history: _OfficialPage, as_of: date, today: date, *, strict_history_chronology: bool):
    if history.invalid_history:
        return None
    versions = [
        (date.fromisoformat(start), date.fromisoformat(published), version, notice)
        for version, published, notice, start in history.versions
    ]
    if any(published > today or (strict_history_chronology and published > start)
        for start, published, _, _ in versions):
        return None
    prior = [row for row in versions if row[0] <= as_of]
    if not prior:
        return None
    start = max(row[0] for row in prior)
    matching = [row for row in prior if row[0] == start]
    next_start = min((row[0] for row in versions if row[0] > start), default=None)
    if len(matching) != 1 or (next_start is None and as_of > max(today, start)):
        return None
    _, published, version, notice = matching[0]
    if published > start:
        return None
    return version, notice, start


def published_law_edition(
    client: httpx.Client, *,
    law_id: str, title: str, issuer: str, as_of: date, today: date,
    strict_history_chronology: bool = True,
) -> tuple[dict, str] | None:
    """Resolve one exact identity-checked published edition for the given date."""

    history = _OfficialPage()
    history.feed(_html(client, f"{LAW_BASE}/lsHstListR.do?lsId={law_id}&chrClsCd=010202&ancYnChk=0"))
    selected = _pick_edition(history, as_of, today, strict_history_chronology=strict_history_chronology)
    if selected is None:
        return None
    version, notice, start = selected
    compact = start.strftime("%Y%m%d")
    url = f"{LAW_BASE}/lsInfoP.do?efYd={compact}&lsiSeq={version}"
    detail = _html(client, url)
    page = _OfficialPage()
    page.feed(detail)
    if page.invalid_identity or page.identifiers != {"lsId": law_id, "frm_lsiSeq": version, "frm_efYd": compact}:
        return None
    visible_date = f"{start.year}. {start.month}. {start.day}."
    headline = _TAG.sub("", unescape(detail))
    if f"{title} [시행 {visible_date}] [{issuer} 제{int(notice)}호," not in headline:
        return None
    return {
        "officialVersionId": version,
        "effectiveFrom": start.isoformat(),
        "url": url,
        "amendmentUrl": f"{url}&viewCls=lsRvsDocInfoR",
    }, notice
