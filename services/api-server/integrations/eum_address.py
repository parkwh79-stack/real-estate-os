"""Read-only exact jibun lookup through the public Korean EUM address search.

Adapted from Deciforma's address_search.py at
de7539aea8cd08397e6a378dc7f694ac13f4d1e7, narrowed to exact current
jibun matches for the REALYTICS representative parcel preview.

MIT License

Copyright (c) 2026 박완희

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
"""

from __future__ import annotations

from http.client import HTTPException
import json
import re
from unicodedata import normalize
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree

_ORIGIN = "https://www.eum.go.kr"
_SEARCH_PAGE = f"{_ORIGIN}/web/am/amMain.jsp"
_SEARCH_ENDPOINT = f"{_ORIGIN}/web/am/mp/mpSearchAddrAjaxXml.jsp"
_DETAIL_PAGE = f"{_ORIGIN}/web/ar/lu/luLandDet.jsp"
_MAX_BYTES = 512 * 1024
_MAX_ROWS = 300
_JIBUN = re.compile(
    r"(?P<locality>(?:[가-힣0-9]+ ){1,5}[가-힣0-9]*[동리가읍면로]) "
    r"(?P<mountain>산 *)?(?P<main>[0-9]{1,4})(?: *- *(?P<sub>[0-9]{1,4}))?(?:번지)?",
)
_REGION_ALIASES = {
    "서울특별시": "서울", "서울시": "서울",
    "부산광역시": "부산", "대구광역시": "대구", "인천광역시": "인천",
    "광주광역시": "광주", "대전광역시": "대전", "울산광역시": "울산",
    "세종특별자치시": "세종",
    "경기도": "경기", "강원도": "강원", "강원특별자치도": "강원",
    "충청북도": "충북", "충청남도": "충남", "경상북도": "경북", "경상남도": "경남",
    "전라북도": "전북", "전북특별자치도": "전북", "전라남도": "전남",
    "제주도": "제주", "제주특별자치도": "제주",
}
_REGIONS = frozenset(_REGION_ALIASES.values())
_RESPONSE_KEYS = frozenset(("jibunBonBuList", "roadBonBuList", "bldList", "jibunList", "roadList", "bun", "san"))
_CHARSETS = {None: "utf-8-sig", "utf-8": "utf-8-sig", "euc-kr": "cp949", "cp949": "cp949"}


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _locality_key(locality: str) -> tuple[str, ...] | None:
    tokens = " ".join(normalize("NFKC", locality).split()).split()
    if len(tokens) < 2:
        return None
    region = _REGION_ALIASES.get(tokens[0], tokens[0])
    if region not in _REGIONS or (region != "세종" and len(tokens) < 3):
        return None
    if not tokens[-1].endswith(("동", "리", "가", "읍", "면", "로")):
        return None
    return (region, *tokens[1:])


def _lot_label(land_kind: str, main: int, sub: int) -> str:
    prefix = "산" if land_kind == "2" else ""
    suffix = f"-{sub}" if sub else ""
    return f"{prefix}{main}{suffix}"


def _parse_candidate(
    row: ElementTree.Element, requested_locality: tuple[str, ...], requested_lot: tuple[str, int, int],
) -> dict[str, str] | None:
    if row.tag != "node" or any(len(field) for field in row) or len({field.tag for field in row}) != len(row):
        raise ValueError("Unexpected EUM address row")
    fields = {field.tag: (field.text or "").strip() for field in row}
    locality = " ".join(fields.get("fullStr", "").split())
    if _locality_key(locality) != requested_locality:
        return None
    pnu, main, sub = (fields.get(key, "") for key in ("pnu", "bonbun", "bubun"))
    if not re.fullmatch(r"[0-9]{10}[12][0-9]{8}", pnu) or not all(
        re.fullmatch(r"[0-9]{1,4}", value) for value in (main, sub)
    ):
        raise ValueError("Malformed EUM parcel identity")
    lot = pnu[10], int(main), int(sub)
    if (
        (int(pnu[11:15]), int(pnu[15:])) != lot[1:]
        or fields.get("lcode", pnu[:10]) != pnu[:10]
        or fields.get("san", pnu[10]) != pnu[10]
    ):
        raise ValueError("Inconsistent EUM parcel identity")
    if lot != requested_lot:
        return None
    lot_label = _lot_label(*lot)
    query = urlencode({"isNoScr": "script", "mode": "search", "pnu": pnu})
    return {
        "pnu": pnu,
        "address": f"{locality} {lot_label}",
        "lotNumber": lot_label,
        "sourceUrl": f"{_DETAIL_PAGE}?{query}",
    }


def _parse_response(
    raw: bytes, charset: str, locality: tuple[str, ...], lot: tuple[str, int, int],
) -> tuple[dict[str, str] | None, str]:
    if not raw or len(raw) > _MAX_BYTES:
        return None, "unavailable"
    data = json.loads(raw.decode(charset))
    if not isinstance(data, dict) or data.keys() - _RESPONSE_KEYS:
        return None, "unavailable"
    if "jibunBonBuList" not in data:
        return None, "not_found"
    xml = data["jibunBonBuList"]
    if not isinstance(xml, str) or "<!" in xml:
        return None, "unavailable"
    root = ElementTree.fromstring(xml)
    if root.tag != "root" or len(root) > _MAX_ROWS:
        return None, "unavailable"
    candidates = {}
    for row in root:
        candidate = _parse_candidate(row, locality, lot)
        if candidate is not None:
            candidates[candidate["pnu"]] = candidate
    if len(candidates) > 1:
        return None, "ambiguous"
    if not candidates:
        return None, "not_found"
    return next(iter(candidates.values())), "resolved"


def lookup_jibun_pnu(address: str, *, timeout: float = 2.0) -> tuple[dict[str, str] | None, str]:
    """Look up one current parcel identity without keeping the query or source body."""
    if not isinstance(address, str) or not 1 <= len(address) <= 120:
        return None, "invalid_address"
    match = _JIBUN.fullmatch(" ".join(normalize("NFKC", address).split()))
    if match is None or (locality := _locality_key(match["locality"])) is None or int(match["main"]) == 0:
        return None, "invalid_address"
    lot = "2" if match["mountain"] else "1", int(match["main"]), int(match["sub"] or "0")
    keyword = f"{match['locality']} {_lot_label(*lot)}"
    request = Request(
        _SEARCH_ENDPOINT,
        data=urlencode({"sId": "selectAdAddrEnter", "keyword": keyword}).encode("ascii"),
        headers={
            "Accept": "application/json, text/javascript, */*; q=0.01",
            "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8",
            "Referer": _SEARCH_PAGE,
            "Origin": _ORIGIN,
            "X-Requested-With": "XMLHttpRequest",
            "User-Agent": "REALYTICS",
        },
    )
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            charset = _CHARSETS.get(response.headers.get_content_charset())
            if (
                response.status != 200 or not charset
                or response.headers.get_content_type() not in {"application/json", "text/xml"}
            ):
                return None, "unavailable"
            raw = response.read(_MAX_BYTES + 1)
        return _parse_response(raw, charset, locality, lot)
    except (ValueError, ElementTree.ParseError, RecursionError, URLError, OSError, HTTPException):
        return None, "unavailable"
