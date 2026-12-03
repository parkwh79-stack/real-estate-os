from datetime import date, datetime

import httpx
import pytest

from use_cases import school_site_public_reference as module


def history_row(version, published, notice, starts):
    return (
        f"""<a onclick="lsViewLsHst2('{version}', '{published}', '{notice}', """
        f"""'{starts}', 'N', '0');return false;">시행연혁</a>"""
    )


_HISTORY = (
    history_row("289395", "20260908", "21901", "20270909")
    + history_row("267343", "20241220", "20568", "20250621")
    + history_row("286359", "20260602", "21722", "20261203")
)


_CHARGE_TEXT = '''
    <input id="lsId" value="000894" />
    <input id="lsNm" value="학교용지 확보 등에 관한 특례법" />
    <input id="lsiSeq" value="267343" />
    <input id="ancNo" value="20568" />
    <input id="ancYd" value="20241220" />
    <input id="efYd" value="20250621" />
    <a name="J5:2" id="J5:2"></a>
    <p>제5조의2(부담금의 산정기준)</p>
    <p class="pty1_de2h">1. 공동주택 : 세대별 공동주택 분양가격×1천분의 4</p>
    <a name="J5:3" id="J5:3"></a>
    <label for="chk11264293">부 칙</label><span>&lt;법률 제20568호, 2024. 12. 20.&gt;</span>
    <div id="ar11264293">
      <p class="pty3_dep1"><span>제2조(부담금 부과ㆍ징수 및 산정기준에 관한 적용례)</span>
        제2조제2호, 제5조 및 제5조의2의 개정규정에 따른 부담금 부과ㆍ징수는 이 법 시행 이후 최초로
        분양공고 승인된 개발사업분(사업계획변경에 의하여 이 법 적용대상이 된 경우를 포함한다)부터 적용한다.
      </p>
    </div>
'''


_CHANGE_APPLICATION = "(사업계획변경에 따라 같은 개정규정의 적용대상이 된 경우를 포함한다)부터 적용한다."
_AMENDED_TRANSITION_TEXT = f"""
    제2조(특수학교용 학교용지 확보 등에 관한 적용례) 제1조, 제2조, 제4조의 개정규정
    (특수학교용 학교용지의 확보 등에 관한 부분에 한정한다) 및 제8조의 개정규정은
    이 법 시행 이후 허가ㆍ인가 또는 승인을 받은 개발사업{_CHANGE_APPLICATION}
    제3조(리모델링사업에 관한 적용례) 제3조의 개정규정은 이 법 시행 이후 허가ㆍ인가 또는
    승인을 받은 리모델링사업{_CHANGE_APPLICATION}
    제4조(현금 기부채납에 관한 적용례) 제4조의 개정규정(현금 기부채납에 관한 부분에 한정한다)
    및 제5조의 개정규정은 이 법 시행 이후 허가ㆍ인가 또는 승인을 받은 개발사업{_CHANGE_APPLICATION}
"""

_AMENDED_CHARGE_TEXT = (
    _CHARGE_TEXT.replace('value="267343"', 'value="286359"')
    .replace('value="20568"', 'value="21722"')
    .replace('value="20241220"', 'value="20260602"')
    .replace('value="20250621"', 'value="20261203"')
    .replace("11264293", "12668597")
    + f"""<label for="chk12668599">부 칙</label><span>&lt;법률 제21722호, 2026. 6. 2.&gt;</span>
    <div id="ar12668599"><p>{_AMENDED_TRANSITION_TEXT}</p></div>"""
)


@pytest.fixture
def official_viewer(monkeypatch):
    requests = []
    settings = {
        "history": _HISTORY, "wrong_law": False, "redirect": False,
        "charge_text": _CHARGE_TEXT, "amended_charge_text": _AMENDED_CHARGE_TEXT,
    }

    def send(request):
        requests.append(request.url)
        assert request.url.host == "www.law.go.kr"
        if request.url.path.endswith("lsHstListR.do"):
            assert request.url.params["lsId"] == "000894"
            if settings["redirect"]:
                return httpx.Response(302, headers={"Location": "https://example.com/"})
            html = settings["history"]
        elif request.url.path.endswith("lsInfoR.do"):
            params = dict(request.url.params)
            if params == {"lsiSeq": "267343", "efYd": "20250621"}:
                html = settings["charge_text"]
            else:
                assert params == {"lsiSeq": "286359", "efYd": "20261203"}
                html = settings["amended_charge_text"]
        else:
            version = request.url.params["lsiSeq"]
            start = request.url.params["efYd"]
            day = date.fromisoformat(start)
            notice = {"267343": "20568", "286359": "21722", "289395": "21901"}[version]
            law = "000999" if settings["wrong_law"] else "000894"
            html = f"""<input id="lsId" value="{law}" />
                <input id="frm_lsiSeq" value="{version}" />
                <input id="frm_efYd" value="{start}" />
                <button>학교용지 확보 등에 관한 특례법 [시행 {day.year}. {day.month}. {day.day}.] [법률 제{notice}호, 일부개정]</button>"""
        return httpx.Response(200, text=html, headers={"Content-Type": "text/html; charset=UTF-8"})

    class FixedDateTime:
        @staticmethod
        def now(tz):
            return datetime(2026, 11, 23, tzinfo=tz)

    real_client = httpx.Client
    monkeypatch.setattr(module, "datetime", FixedDateTime)
    monkeypatch.setattr(module.httpx, "Client", lambda **kwargs: real_client(transport=httpx.MockTransport(send), **kwargs))
    return settings, requests


@pytest.mark.parametrize(("as_of", "version", "start"), [
    ("2026-12-02", "267343", "2025-06-21"),
    ("2026-12-03", "286359", "2026-12-03"),
    ("2027-09-09", "289395", "2027-09-09"),
])
def test_reference_matches_published_effective_boundaries(official_viewer, as_of, version, start):
    _, requests = official_viewer
    reference = module.school_site_public_reference(date.fromisoformat(as_of))
    assert reference["officialVersionId"] == version
    assert reference["effectiveFrom"] == start
    assert reference["url"] == str(requests[1])
    assert reference["amendmentUrl"] == reference["url"] + "&viewCls=lsRvsDocInfoR"
    assert all(as_of.replace("-", "") not in str(url) or url == requests[1] for url in requests)


@pytest.mark.parametrize("as_of", ["2025-06-20", "2027-09-10"])
def test_outside_known_dates_never_extrapolates(official_viewer, as_of):
    _, requests = official_viewer
    assert module.school_site_public_reference(date.fromisoformat(as_of)) is None
    assert len(requests) == 1


@pytest.mark.parametrize("problem", ["wrong_law", "redirect", "same_effective_day", "oversized", "changed_markup"])
def test_public_reference_fails_closed(official_viewer, problem):
    settings, requests = official_viewer
    if problem in {"wrong_law", "redirect"}:
        settings[problem] = True
    elif problem == "same_effective_day":
        settings["history"] += history_row("286358", "20260602", "21721", "20261203")
    elif problem == "oversized":
        settings["history"] += "a" * module._MAX_BYTES
    else:
        settings["history"] = settings["history"].replace("return false;", "newFunction();")
    assert module.school_site_public_reference(date(2026, 12, 3)) is None
    assert len(requests) == (2 if problem == "wrong_law" else 1)


def test_public_charge_rule_issues_deterministic_reference_hashes(official_viewer):
    _, requests = official_viewer
    as_of = date(2025, 7, 31)
    reference = module.school_site_public_reference(as_of, include_charge_estimate=True)
    estimate = reference["estimateRule"]
    assert len(requests) == 3
    assert estimate["analysisOnly"] and estimate["source"] == "public_official_text"
    assert estimate["ratePerThousand"] == 4
    assert estimate["article"]["url"] == str(requests[2]) + "#J5:2"
    assert estimate["transition"]["url"] == str(requests[2]) + "#ar11264293"
    for row in (estimate["article"], estimate["transition"]):
        assert row["contentHash"].startswith("sha256:") and len(row["contentHash"]) == 71
    assert module.school_site_public_reference(as_of, include_charge_estimate=True) == reference


@pytest.mark.parametrize(("prior", "replacement"), [
    ("1천분의 4", "1천분의 8"),
    ("1천분의 4", "1천분의 4.5"),
    ("분양공고 승인된", "사업계획 승인된"),
    ('id="ar11264293"', 'id="wrong-addendum"'),
    ('id="lsiSeq" value="267343"', 'id="lsiSeq" value="286359"'),
    ('id="ancNo" value="20568"', 'id="ancNo" value="21901"'),
])
def test_public_detail_drift_retains_reference_without_calculation_rule(official_viewer, prior, replacement):
    settings, requests = official_viewer
    assert prior in settings["charge_text"]
    settings["charge_text"] = settings["charge_text"].replace(prior, replacement)
    reference = module.school_site_public_reference(date(2025, 7, 31), include_charge_estimate=True)
    assert reference["officialVersionId"] == "267343"
    assert "estimateRule" not in reference
    assert len(requests) == 3


@pytest.mark.parametrize("day", [date(2026, 12, 3), date(2027, 9, 8)])
def test_amended_charge_rule_requires_both_application_provisions(official_viewer, day):
    _, requests = official_viewer
    rule = module.school_site_public_reference(day, include_charge_estimate=True)["estimateRule"]
    assert len(requests) == 3
    assert rule["officialVersionId"] == "286359"
    assert rule["ratePerThousand"] == 4
    assert rule["transition"]["url"] == str(requests[2]) + "#ar12668597"
    assert rule["amendmentTransition"]["url"] == str(requests[2]) + "#ar12668599"
    assert rule["transition"]["contentHash"] != rule["amendmentTransition"]["contentHash"]


@pytest.mark.parametrize(("prior", "replacement"), [
    ("1천분의 4", "1천분의 8"),
    ("분양공고 승인된", "사업계획 승인된"),
    ("승인을 받은 리모델링사업", "신청을 한 리모델링사업"),
    ("및 제5조의 개정규정은", "및 제6조의 개정규정은"),
    ('id="ar12668599"', 'id="wrong-addendum"'),
])
def test_amended_text_drift_retains_only_a_reference(official_viewer, prior, replacement):
    settings, requests = official_viewer
    assert prior in settings["amended_charge_text"]
    settings["amended_charge_text"] = settings["amended_charge_text"].replace(prior, replacement)
    reference = module.school_site_public_reference(date(2026, 12, 3), include_charge_estimate=True)
    assert reference["officialVersionId"] == "286359"
    assert "estimateRule" not in reference
    assert len(requests) == 3


def test_different_versions_do_not_fetch_charge_detail(official_viewer):
    _, requests = official_viewer
    reference = module.school_site_public_reference(date(2027, 9, 9), include_charge_estimate=True)
    assert reference["officialVersionId"] == "289395"
    assert "estimateRule" not in reference
    assert len(requests) == 2
