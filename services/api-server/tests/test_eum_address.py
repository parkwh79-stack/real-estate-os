from email.message import Message
import json
from urllib.parse import parse_qs
from xml.etree import ElementTree

import pytest

from integrations import eum_address


SANGBONG = {
    "fullStr": "서울특별시 중랑구 상봉동",
    "pnu": "1126010200101070006",
    "lcode": "1126010200",
    "bonbun": "107",
    "bubun": "6",
    "san": "1",
}
ADDRESS = "서울 중랑구 상봉동 107-6"


def _json_rows(*rows):
    root = ElementTree.Element("root")
    for fields in rows:
        node = ElementTree.SubElement(root, "node")
        for key, value in fields.items():
            ElementTree.SubElement(node, key).text = value
    return json.dumps({"jibunBonBuList": ElementTree.tostring(root, encoding="unicode")}, ensure_ascii=False)


class _Response:
    def __init__(self, body, *, status=200, content_type="application/json; charset=utf-8"):
        self.body = body
        self.status = status
        self.headers = Message()
        self.headers["Content-Type"] = content_type
        self.read_limit = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def read(self, limit):
        self.read_limit = limit
        return self.body[:limit]


def _stub_response(monkeypatch, body, **options):
    reply = _Response(body, **options)
    requests = []

    class Opener:
        def open(self, request, *, timeout):
            requests.append((request, timeout))
            return reply

    def opener(redirect_handler):
        assert isinstance(redirect_handler, eum_address._NoRedirect)
        return Opener()

    monkeypatch.setattr(eum_address, "build_opener", opener)
    return reply, requests


def test_exact_current_parcel_uses_only_fixed_eum_address_search(monkeypatch):
    reply, requests = _stub_response(monkeypatch, _json_rows(SANGBONG, SANGBONG).encode())

    row, status = eum_address.lookup_jibun_pnu(ADDRESS, timeout=1.25)

    assert status == "resolved"
    assert row == {
        "pnu": "1126010200101070006",
        "address": "서울특별시 중랑구 상봉동 107-6",
        "lotNumber": "107-6",
        "sourceUrl": "https://www.eum.go.kr/web/ar/lu/luLandDet.jsp?isNoScr=script&mode=search&pnu=1126010200101070006",
    }
    assert reply.read_limit == 512 * 1024 + 1
    [(request, timeout)] = requests
    assert request.full_url == "https://www.eum.go.kr/web/am/mp/mpSearchAddrAjaxXml.jsp"
    assert request.get_method() == "POST"
    assert parse_qs(request.data.decode("ascii")) == {"sId": ["selectAdAddrEnter"], "keyword": [ADDRESS]}
    assert timeout == 1.25
    assert eum_address._NoRedirect().redirect_request(None, None, 302, None, {}, "https://example.org/") is None


@pytest.mark.parametrize(
    ("change", "status"),
    [
        ({"fullStr": "서울특별시 양천구 상봉동"}, "not_found"),
        ({"fullStr": "중랑구 상봉동"}, "not_found"),
        ({"pnu": "1126010200101070000", "bubun": "0"}, "not_found"),
        ({"pnu": "1126010200201070006", "san": "2"}, "not_found"),
        ({"pnu": "1126010200101070007"}, "unavailable"),
        ({"lcode": "1126010300"}, "unavailable"),
        ({"san": "2"}, "unavailable"),
    ],
)
def test_missing_locality_and_mismatched_parcel_fields_never_confirm(monkeypatch, change, status):
    _stub_response(monkeypatch, _json_rows({**SANGBONG, **change}).encode())

    assert eum_address.lookup_jibun_pnu(ADDRESS) == (None, status)


def test_ambiguous_exact_candidates_are_not_chosen(monkeypatch):
    second = {**SANGBONG, "pnu": "1126010300101070006", "lcode": "1126010300"}
    _stub_response(monkeypatch, _json_rows(SANGBONG, second).encode())

    assert eum_address.lookup_jibun_pnu(ADDRESS) == (None, "ambiguous")


def test_mountain_lot_matches_only_mountain_pnu_in_cp949_response(monkeypatch):
    mountain = {**SANGBONG, "pnu": "1126010200201070006", "san": "2"}
    _stub_response(
        monkeypatch, _json_rows(SANGBONG, mountain).encode("cp949"),
        content_type="text/xml; charset=euc-kr",
    )

    row, status = eum_address.lookup_jibun_pnu("서울 중랑구 상봉동 산 107 - 6")
    assert status == "resolved"
    assert row["pnu"] == "1126010200201070006"
    assert row["lotNumber"] == "산107-6"


@pytest.mark.parametrize(
    ("body", "options", "status"),
    [
        ("{}", {}, "not_found"),
        ('{"roadBonBuList":"<root />"}', {}, "not_found"),
        ('{"jibunBonBuList":"<!DOCTYPE root><root />"}', {}, "unavailable"),
        ('{"jibunBonBuList":"<html />"}', {}, "unavailable"),
        ("{}", {"status": 503}, "unavailable"),
        ("{}", {"content_type": "text/html"}, "unavailable"),
        ("{}", {"content_type": "application/json; charset=utf-16"}, "unavailable"),
    ],
)
def test_empty_result_is_distinct_from_provider_failure(monkeypatch, body, options, status):
    _stub_response(monkeypatch, body.encode(), **options)

    assert eum_address.lookup_jibun_pnu(ADDRESS) == (None, status)


def test_oversized_result_is_unavailable(monkeypatch):
    _stub_response(monkeypatch, b"x" * (512 * 1024 + 1))

    assert eum_address.lookup_jibun_pnu(ADDRESS) == (None, "unavailable")

@pytest.mark.parametrize("address", ["상봉동 107-6", "서울 상봉동", "서울 중랑구 상봉동 0", f"{ADDRESS} (101호)"])
def test_partial_or_noisy_address_is_not_sent(monkeypatch, address):
    _, requests = _stub_response(monkeypatch, b"{}")

    assert eum_address.lookup_jibun_pnu(address) == (None, "invalid_address")
    assert not requests


def test_timeout_is_unavailable_even_if_error_includes_request_data(monkeypatch):
    def fail(*args):
        raise TimeoutError("upstream failed")

    monkeypatch.setattr(eum_address, "build_opener", fail)
    assert eum_address.lookup_jibun_pnu(ADDRESS) == (None, "unavailable")
