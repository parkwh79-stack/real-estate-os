from email.message import Message
from io import BytesIO
from urllib.parse import parse_qs, urlsplit

import pytest

from integrations import eum_land_use
from integrations import land_data_connectors
from integrations.land_data_connectors import LandDataConnectorRouter


PNU = "1111010100100120003"
ADDRESS = "서울특별시 종로구 청운동 12-3"


def _detail_html(pnu=PNU, address=ADDRESS, area="1,012.3 ㎡"):
    return (
        f'<input type="hidden" name="pnu" id="pnu" value="{pnu}">'
        f'<td><div id="present_addr" style="display:none;"></div>{address}</td>'
        '<input type="hidden" id="present_class_val" value="대">'
        f'<td id="present_area">{area}</td>'
        '<td id="present_mark1"><a>준주거지역</a><input type="hidden" name="mark_ucode" value="UQA130">'
        ', <a>지구단위계획구역</a>, <a>지구단위계획구역(특별계획구역7)</a>'
        ', <a>공공청사(저촉)</a>, <a>도로(접합)</a></td>'
        '<td id="present_mark2"><a>상대보호구역&lt;교육환경 보호에 관한 법률&gt;</a></td>'
    )


class _Response(BytesIO):
    status = 200

    def __init__(self, body, charset="euc-kr"):
        super().__init__(body)
        self.headers = Message()
        self.headers["Content-Type"] = f"text/html; charset={charset}"


def _install_response(monkeypatch, html):
    seen = []

    class _Opener:
        def open(self, request, *, timeout):
            seen.append((request, timeout))
            return _Response(html.encode("cp949"))

    monkeypatch.setattr(eum_land_use, "build_opener", lambda *_: _Opener())
    return seen


def test_eum_current_designations_keep_touch_and_overlap_separate(monkeypatch):
    requests = _install_response(monkeypatch, _detail_html())
    record = eum_land_use.fetch_land_use_preview(PNU, "서울 종로구 청운동 12 - 3", timeout=2)
    assert record["pnu"] == PNU
    assert record["zoning"] == "준주거지역"
    assert record["districtUnitPlan"] == "지구단위계획구역(특별계획구역7)"
    assert record["legalFar"] is None and record["legalBcr"] is None
    assert record["sourcePnuVerified"] is True and record["analysisOnly"] is True
    assert record["coverage"] == "public_view_designations_only"
    assert "공공청사(저촉)" not in record["landUseZones"]
    assert "도로(접합)" not in record["landUseZones"]
    assert {(item["designationName"], item["membership"]) for item in record["landUsePlanItems"]} >= {
        ("공공청사(저촉)", "overlapping"), ("도로(접합)", "adjacent"),
    }
    req, timeout = requests[0]
    url = urlsplit(req.full_url)
    assert timeout == 2
    assert (url.scheme, url.netloc, url.path) == ("https", "www.eum.go.kr", "/web/ar/lu/luLandDet.jsp")
    assert parse_qs(url.query)["pnu"] == [PNU]
    assert record["sourceLocator"]["sourceUrl"] == req.full_url


@pytest.mark.parametrize("html", [
    _detail_html(pnu="1111010100100120002"),
    _detail_html(address="서울특별시 중구 청운동 12-3"),
    _detail_html(area="0 ㎡"),
    _detail_html().replace("<a>준주거지역</a>", "<span>준주거지역</span>"),
    _detail_html() + f'<input type="hidden" name="pnu" id="pnu" value="{PNU}">',
    _detail_html() + (" " * (512 * 1024)),
    f'<input type="hidden" name="pnu" id="pnu" value="{PNU}">',
], ids=["pnu", "address", "area", "markup", "duplicate", "oversize", "echo"])
def test_eum_rejects_mismatch_and_non_detail_pages(monkeypatch, html):
    _install_response(monkeypatch, html)
    assert eum_land_use.fetch_land_use_preview(PNU, ADDRESS, timeout=2) is None


def test_eum_parcel_identity_requires_full_detail_and_matching_pnu_and_lot(monkeypatch):
    requests = _install_response(monkeypatch, _detail_html())
    match = eum_land_use.fetch_parcel_identity_preview(PNU, timeout=2)
    assert match == {
        "pnu": PNU, "address": ADDRESS, "lotNumber": "12-3", "sourceUrl": requests[0][0].full_url,
    }
    for html in (
        _detail_html(pnu="1111010100100120002"),
        _detail_html(address="서울특별시 종로구 청운동 12-2"),
        f'<input type="hidden" name="pnu" id="pnu" value="{PNU}">',
    ):
        _install_response(monkeypatch, html)
        assert eum_land_use.fetch_parcel_identity_preview(PNU, timeout=2) is None


def test_eum_rejects_invalid_pnu_without_request(monkeypatch):
    requests = _install_response(monkeypatch, _detail_html())
    assert eum_land_use.fetch_land_use_preview(PNU, "서울특별시 종로구 청운동 산12-3", timeout=2) is None
    assert not requests


def test_connector_eum_lookup_requires_opt_in_and_does_not_replace_configured_result(monkeypatch):
    router = LandDataConnectorRouter({"NO_CREDENTIALS": "1"})
    requested = []
    partial = {"pnu": PNU, "sourceUrlOrEvidenceId": "https://www.eum.go.kr/public-test"}

    def preview(pnu, address, *, timeout):
        requested.append((pnu, address, timeout))
        return partial

    monkeypatch.setattr(land_data_connectors, "fetch_land_use_preview", preview)
    parcel = {"pnu": PNU, "pnuResolution": {"resolvedAddress": ADDRESS}}
    args = {"evidence_types": {"land_use_planning"}, "include_region_trends": False, "timeout_seconds": 2}
    assert router.fetch_records_for_parcels([parcel], **args)["landUsePlanningRecords"] == []
    assert not requested
    assert router.fetch_records_for_parcels([parcel], allow_eum_land_use=True, **args)["landUsePlanningRecords"] == [partial]
    assert requested == [(PNU, ADDRESS, 5.0)]

    authorized = {"pnu": PNU, "legalFar": 200}
    monkeypatch.setattr(router, "_fetch_land_use_planning_record", lambda *_a, **_k: {
        "record": authorized, "diagnostics": [],
    })
    assert router.fetch_records_for_parcels([parcel], allow_eum_land_use=True, **args)["landUsePlanningRecords"] == [authorized]
    assert len(requested) == 1
