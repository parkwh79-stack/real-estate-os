"""Read a current public 토지이음 parcel's designations for a read-only preview.

Parcel HTML identity and zone parsing adapted from Deciforma 0.19.0
(deciforma/eum_parcel.py, revision de7539a), MIT License.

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

from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import logging
import re
from time import monotonic
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

_DETAIL = "https://www.eum.go.kr/web/ar/lu/luLandDet.jsp"
_MAX_BYTES = 512 * 1024
_KST = timezone(timedelta(hours=9))
_ENCODINGS = {"cp949": "cp949", "euc-kr": "cp949", "utf-8": "utf-8-sig"}
_ZONE_CELLS = {"present_mark1": "national_planning_act", "present_mark2": "other_laws"}
_REQUIRED = {"present_addr", "present_area", *_ZONE_CELLS}
_VOID = set("area base br col embed hr img input link meta param source track wbr".split())
_CODE = re.compile(r"live_layer_([A-Z0-9]{4,12})_[0-9]+")
_AREA = re.compile(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?\s*㎡")
_PNU = re.compile(r"[0-9]{10}[12][0-9]{8}")
_ADDRESS = re.compile(
    r"(?P<sido>[가-힣]{2,12}) (?P<locality>(?:[가-힣0-9]+ )+[가-힣0-9]+) "
    r"(?P<mountain>산 *)?(?P<main>[0-9]{1,4})(?:-(?P<sub>[0-9]{1,4}))?"
)
_ZONING = re.compile(
    r"(?:(?:제[123]종)?일반주거|제[12]종전용주거|준주거|중심상업|일반상업|근린상업|유통상업|"
    r"전용공업|일반공업|준공업|보전녹지|생산녹지|자연녹지|보전관리|생산관리|계획관리|"
    r"농림|자연환경보전)지역"
)
_MEMBERSHIP = {"접합": "adjacent", "저촉": "overlapping"}
_LOGGER = logging.getLogger(__name__)


class _InvalidDetail(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _address_identity(address: str) -> tuple[str, str, bool, int, int] | None:
    if not isinstance(address, str) or len(address) > 200:
        return None
    text = " ".join(address.split()).removesuffix("번지").strip()
    text = re.sub(r"\s*-\s*", "-", text)
    match = _ADDRESS.fullmatch(text)
    if not match:
        return None
    sido = re.sub(r"(특별자치시|특별자치도|특별시|광역시)$", "", match["sido"])
    if sido == "서울시":
        sido = "서울"
    sido = {"경기": "경기도", "강원": "강원도", "제주": "제주도", "충북": "충청북도",
            "충남": "충청남도", "전북": "전라북도", "전남": "전라남도", "경북": "경상북도",
            "경남": "경상남도"}.get(sido, sido)
    return sido, match["locality"], bool(match["mountain"]), int(match["main"]), int(match["sub"] or 0)


def _text(chunks: list[str]) -> str:
    return " ".join("".join(chunks).split())


class _DetailPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.identifiers: list[str] = []
        self.land_classes: list[str] = []
        self.cells: dict[str, list[str]] = {}
        self.zones: list[dict] = []
        self.closed: set[str] = set()
        self.cell: str | None = None
        self.stack: list[str] = []
        self.anchor: list[str] | None = None
        self.last_zone: dict | None = None

    def _code(self, code: str) -> None:
        if self.last_zone is None or not re.fullmatch(r"[A-Z0-9]{4,12}", code):
            return
        if self.last_zone.get("designationCode") not in (None, code):
            raise _InvalidDetail()
        self.last_zone["designationCode"] = code

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        identifier = attributes.get("id")
        if tag == "input" and attributes.get("type") == "hidden":
            value = (attributes.get("value") or "").strip()
            if identifier == "pnu" and attributes.get("name") == "pnu":
                self.identifiers.append(value)
            elif identifier == "present_class_val":
                self.land_classes.append(value)
            elif not self.stack and self.cell in _ZONE_CELLS and attributes.get("name") == "mark_ucode":
                self._code(value)
        if self.cell is None:
            if identifier in _REQUIRED and tag == ("div" if identifier == "present_addr" else "td"):
                if identifier in self.cells:
                    raise _InvalidDetail()
                self.cells[identifier] = []
                self.cell = identifier
                # The empty address marker precedes the visible address in the same table cell.
                self.stack = ["div"] if identifier == "present_addr" else []
                self.last_zone = None
            return
        if self.cell in _ZONE_CELLS and not self.stack:
            if tag == "a":
                self.anchor = []
            elif tag == "div" and "layer_pop" in (attributes.get("class") or "").split():
                if match := _CODE.search(attributes.get("class") or ""):
                    self._code(match[1])
            elif tag != "br" and not (tag == "input" and attributes.get("name") == "mark_ucode"):
                raise _InvalidDetail()
        if tag not in _VOID:
            self.stack.append(tag)

    def handle_endtag(self, tag):
        if self.cell is None:
            return
        if not self.stack and tag == "td":
            self.closed.add(self.cell)
            self.cell = None
            return
        if tag == "a" and self.anchor is not None and self.stack == ["a"]:
            label = _text(self.anchor)
            if not label or len(label) > 350 or len(self.zones) >= 100:
                raise _InvalidDetail()
            qualifier = re.search(r"\(\s*(접합|저촉)\s*\)\s*(?:<[^<>]+>\s*)?$", label)
            relation = qualifier[1] if qualifier else None
            self.last_zone = {"designationName": label, "category": _ZONE_CELLS[self.cell],
                              "membership": _MEMBERSHIP.get(relation, "designated"), "conflictName": relation}
            self.zones.append(self.last_zone)
            self.anchor = None
        if self.stack and self.stack[-1] == tag:
            self.stack.pop()
        elif tag in self.stack:
            raise _InvalidDetail()

    def handle_data(self, data):
        if self.anchor is not None:
            self.anchor.append(data)
        elif self.cell and not self.stack:
            self.cells[self.cell].append(data)


def _parcel_detail(raw: bytes, charset: str | None, pnu: str, expected_address: tuple | None) -> tuple[str, list[dict]]:
    encoding = _ENCODINGS.get((charset or "").lower())
    if not encoding or not 0 < len(raw) <= _MAX_BYTES:
        raise _InvalidDetail()
    page = _DetailPage()
    page.feed(raw.decode(encoding))
    page.close()
    area = _text(page.cells.get("present_area", []))
    address = _text(page.cells.get("present_addr", []))
    identity = _address_identity(address)
    if (page.identifiers != [pnu] or page.closed != _REQUIRED or len(page.land_classes) != 1
            or not page.land_classes[0] or not _AREA.fullmatch(area) or not any(digit in "123456789" for digit in area)
            or not identity or identity[2:] != _pnu_lot(pnu)
            or (expected_address is not None and identity != expected_address)):
        raise _InvalidDetail()
    for cell in _ZONE_CELLS:
        remainder = re.sub(r"[\s,·;]", "", _text(page.cells[cell]))
        if remainder not in {"", "-", "해당없음", "해당사항없음"}:
            raise _InvalidDetail()
    return address, page.zones


def _pnu_lot(pnu: str) -> tuple[bool, int, int]:
    return pnu[10] == "2", int(pnu[11:15]), int(pnu[15:19])


def _fetch_parcel_detail(pnu: str, expected_address: tuple | None, *, timeout: float) -> tuple[str, str, list[dict]] | None:
    query = urlencode({"chk": "0", "isNoScr": "script", "mode": "search", "pnu": pnu, "scale": "", "selGbn": "umd"})
    url = f"{_DETAIL}?{query}"
    request = Request(url, headers={"Accept": "text/html", "User-Agent": "REALYTICS/land-use-preview"})
    deadline = monotonic() + timeout
    raw = bytearray()
    try:
        with build_opener(_NoRedirect()).open(request, timeout=timeout) as response:
            if response.status != 200 or response.headers.get_content_type() != "text/html":
                _LOGGER.warning("EUM land-use preview unavailable code=CONTENT_TYPE")
                return None
            while len(raw) <= _MAX_BYTES:
                if monotonic() >= deadline:
                    _LOGGER.warning("EUM land-use preview unavailable code=TIME_BUDGET")
                    return None
                chunk = response.read1(min(65536, _MAX_BYTES + 1 - len(raw)))
                if not chunk:
                    break
                raw.extend(chunk)
            address, zones = _parcel_detail(bytes(raw), response.headers.get_content_charset(), pnu, expected_address)
    except (URLError, OSError, HTTPException) as error:
        # Never include request parameters, URLs or provider bodies in logs.
        timeout_error = isinstance(error, TimeoutError) or (
            isinstance(error, URLError) and isinstance(error.reason, TimeoutError)
        )
        _LOGGER.warning("EUM land-use preview unavailable code=%s", "TIMEOUT" if timeout_error else "TRANSPORT")
        return None
    except ValueError:
        _LOGGER.warning("EUM land-use preview unavailable code=UNVERIFIED_DETAIL")
        return None
    return url, address, zones


def fetch_parcel_identity_preview(pnu: str, *, timeout: float) -> dict[str, str] | None:
    """Read the official public parcel identity for an exact PNU without deriving coordinates or land scope."""
    if not isinstance(pnu, str) or not _PNU.fullmatch(pnu) or _pnu_lot(pnu)[1] == 0:
        return None
    detail = _fetch_parcel_detail(pnu, None, timeout=timeout)
    if not detail:
        return None
    url, address, _ = detail
    mountain, main, sub = _pnu_lot(pnu)
    lot = f"{'산' if mountain else ''}{main}" + (f"-{sub}" if sub else "")
    return {"pnu": pnu, "address": address, "lotNumber": lot, "sourceUrl": url}


def fetch_land_use_preview(pnu: str, address: str, *, timeout: float) -> dict | None:
    """Return matched current designation labels and source position without retaining raw HTML."""
    identity = _address_identity(address)
    if not identity or not isinstance(pnu, str) or not _PNU.fullmatch(pnu) or identity[2:] != _pnu_lot(pnu):
        return None
    detail = _fetch_parcel_detail(pnu, identity, timeout=timeout)
    if not detail:
        return None
    url, _, zones = detail
    if not zones:
        return None
    designated = list(dict.fromkeys(
        row["designationName"] for row in zones
        if row["membership"] == "designated" and row["category"] == "national_planning_act"
    ))
    primary = [name for name in designated if _ZONING.fullmatch(name)]
    plans = [name for name in designated if name.startswith("지구단위계획구역(") and name.endswith(")")]
    if not plans and "지구단위계획구역" in designated:
        plans = ["지구단위계획구역"]
    zoning = primary[0] if len(primary) == 1 else None
    plan = plans[0] if len(plans) == 1 else None
    observed = datetime.now(_KST)
    return {
        "pnu": pnu, "zoning": zoning, "districtUnitPlan": plan,
        "landUseZones": designated,
        "landUsePlanItems": [{**row, "pnu": pnu} for row in zones],
        "legalFar": None, "legalBcr": None,
        "missingFields": ["legalFar", "legalBcr", *(["zoning"] if not zoning else []),
                          *(["districtUnitPlan"] if not plan else [])],
        "sourceName": "국토교통부 토지이음", "sourceType": "public_view", "sourceUrlOrEvidenceId": url,
        "sourceLocator": {"sourceType": "land_use_planning_record", "sourceUrl": url, "apiRowId": pnu,
                          "reference": "토지이용계획 열람 · 지역·지구 등 지정여부"},
        "coverage": "public_view_designations_only", "sourcePnuVerified": True, "analysisOnly": True,
        "observedOn": observed.date().isoformat(), "fetchedAt": observed.isoformat(),
    }
