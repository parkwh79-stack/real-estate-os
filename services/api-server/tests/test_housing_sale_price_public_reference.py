from datetime import date, datetime

import httpx
import pytest

from use_cases import housing_sale_price_public_reference as public
from use_cases import legal_intelligence


_STATUTES = {
    "001809": ("주택법", "법률", "289171", "21902", "20260908"),
    "004949": ("주택법 시행령", "대통령령", "291993", "36860", "20261124"),
    "010497": ("공동주택 분양가격의 산정 등에 관한 규칙", "국토교통부령", "288503", "01605", "20260729"),
}


@pytest.mark.parametrize("mismatch", [False, True])
def test_public_price_law_editions_without_configured_provider(monkeypatch, mismatch):
    notice = public.BASIC_BUILDING_COST_NOTICE_TITLE
    requests = []

    def send(request):
        assert request.url.host == "www.law.go.kr"
        assert not request.url.params.get("OC")
        requests.append(request.url)
        if request.url.path.endswith("/lsHstListR.do"):
            identity = request.url.params["lsId"]
            _, _, version, number, since = _STATUTES[identity]
            html = f"""<a onclick="lsViewLsHst2('{version}','{since}','{number}','{since}','N','0');return false;">{version}</a>"""
            if identity == "010497":
                html += """<a onclick="lsViewLsHst2('224143','20201211','00787','20201210','N','0');return false;">old edition</a>"""
        elif request.url.path.endswith("/lsInfoP.do"):
            version = request.url.params["lsiSeq"]
            identity, (title, issuer, _, number, since) = next(
                (identity, info) for identity, info in _STATUTES.items() if info[2] == version
            )
            started = date.fromisoformat(since)
            law_id = "000000" if mismatch and identity == "010497" else identity
            html = f"""<input id="lsId" value="{law_id}" />
                <input id="frm_lsiSeq" value="{version}" /><input id="frm_efYd" value="{since}" />
                <button>{title} [시행 {started.year}. {started.month}. {started.day}.] [{issuer} 제{int(number)}호, 일부개정]</button>"""
        elif request.url.path.endswith("/admRulHstListR.do"):
            html = f"""<a onclick="admRulViewHst('N','2100000285100');return false;">
                1. {notice}<br />[시행 2026. 9. 15.] [국토교통부고시 제2026-488호, 2026. 9. 15., 일부개정]</a>"""
        else:
            assert request.url.params["admRulSeq"] == "2100000285100"
            notice_id = "00000" if mismatch else "34235"
            html = f"""<input id="admRulId" value="{notice_id}" />
                <input id="admRulSeq" value="2100000285100" />
                <button>{notice} [시행 2026. 9. 15.] [국토교통부고시 제2026-488호, 2026. 9. 15., 일부개정]</button>"""
        return httpx.Response(200, text=html, headers={"Content-Type": "text/html; charset=UTF-8"})

    class FixedDateTime:
        @staticmethod
        def now(tz):
            return datetime(2026, 12, 3, tzinfo=tz)

    def disabled_runtime(**kwargs):
        raise ValueError("not configured")

    real_client = httpx.Client
    monkeypatch.setattr(public, "datetime", FixedDateTime)
    monkeypatch.setattr(public.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(send), **kwargs))
    monkeypatch.setattr(legal_intelligence, "build_legal_intelligence_service", disabled_runtime)
    result = legal_intelligence.lookup_housing_sale_price_law_research(date(2026, 12, 3))

    assert len(requests) == 8
    assert result["references"] == []
    by_id = {ref["officialId"]: ref for ref in result["publicReferences"]}
    assert set(by_id) == ({"001809", "004949"} if mismatch else {*_STATUTES, "34235"})
    for item in by_id.values():
        assert item["verificationStatus"] == "published_edition"
        assert result["lookupStatus"][item["title"]] == "published_edition"
        assert item["url"] == item["locator"]
        assert item["requestedAsOfDate"] == "2026-12-03"
    assert by_id["001809"]["url"] == "https://www.law.go.kr/LSW/lsInfoP.do?efYd=20260908&lsiSeq=289171"
    if mismatch:
        assert result["lookupStatus"][notice] == "unverified"
        assert result["candidateReferences"][0]["verificationStatus"] == "untrusted_candidate"
    else:
        assert by_id["34235"]["effectiveFrom"] == "2026-09-15"
        assert result["candidateReferences"] == []
