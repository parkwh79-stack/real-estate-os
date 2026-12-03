from datetime import date
from types import SimpleNamespace as NS

import pytest

from legal_intelligence.models import DataClassification, SourceAuthority
from use_cases import school_site_law_basis as module
from test_school_site_public_reference import _AMENDED_TRANSITION_TEXT


class LawRuntime:
    def __init__(self):
        self.calls = []
        self.mismatched_detail = False
        self.conflicting_editions = False

    def search(self, *, query, as_of, data_classification, **kwargs):
        assert query == "학교용지 확보 등에 관한 특례법"
        assert data_classification is DataClassification.PUBLIC
        self.calls.append(as_of)
        ids = [self._version(as_of)]
        if self.conflicting_editions:
            ids.append("conflicting-version")
        return NS(authoritative_hits=[
            NS(title=query, is_authoritative_evidence=True, content={
                "normalizedContentSha256": "sha256:" + ("a" if version == "pre-amendment" else "b") * 64,
            }, attestation=NS(
                source_authority=SourceAuthority.LAW_GO_KR, is_applicability_verified=True,
                requested_as_of_date=as_of, official_resource_id="act", official_version_id=version,
            )) for version in ids
        ])

    @staticmethod
    def _version(as_of):
        return "pre-amendment" if as_of < date(2026, 12, 3) else "amendment"

    def get_resource(self, resource_id, *, as_of, provision_limit):
        assert resource_id == "act"
        earlier = self._version(as_of) == "pre-amendment"
        return {
            "title": "학교용지 확보 등에 관한 특례법",
            "sourceAuthority": "law_go_kr",
            "verificationStatus": "verified_snapshot",
            "officialIdentifiers": {"officialIdentifier": "act", "officialVersionIdentifier": (
                "unrelated-edition" if self.mismatched_detail else self._version(as_of)
            )},
            "normalizedContentSha256": "sha256:" + ("a" if earlier else "b") * 64,
            "asOfDate": as_of.isoformat(),
            "effectiveFrom": "2025-01-01" if earlier else "2026-12-03",
            "effectiveTo": "2026-12-02" if earlier else None,
            "sourceUrl": "https://www.law.go.kr/LSW/lsInfoP.do?lsiSeq=123&OC=internal",
            "provisions": [
                {"displayPath": "제5조의2", "provisionType": "article", "contentHash": "sha256:" + "c" * 64},
                {"displayPath": "부칙", "provisionType": "addendum", "contentHash": "sha256:" + "d" * 64},
                {"displayPath": "제6조", "provisionType": "article", "contentHash": "sha256:" + "e" * 64},
            ],
        }


def test_event_edition_changes_at_boundary_and_unconfirmed_skips_lookup(monkeypatch):
    runtime = LawRuntime()
    monkeypatch.setattr(module, "build_legal_intelligence_service", lambda **kwargs: runtime)
    missing = module.resolve_school_site_law_basis(module.SchoolSiteEvent())
    assert missing["editionStatus"] == "event_unconfirmed"
    assert not runtime.calls
    before, after = [
        module.resolve_school_site_law_basis(
            module.SchoolSiteEvent(status="assumed", kind="sale_approval_application", eventDate=day),
        ) for day in ("2026-12-02", "2026-12-03")
    ]
    assert runtime.calls == [date(2026, 12, 2), date(2026, 12, 3)]
    assert before["basisHash"] != after["basisHash"]
    assert before["edition"]["officialVersionId"] == "pre-amendment"
    assert after["edition"]["officialVersionId"] == "amendment"
    assert before["edition"]["effectiveTo"] == "2026-12-02"
    assert after["edition"]["url"].endswith("?lsiSeq=123")
    assert {row["path"] for row in after["edition"]["provisions"]} == {"제5조의2", "부칙"}
    assert before["applicability"] == after["applicability"] == "unknown"


@pytest.mark.parametrize(("failure", "expected"), [
    ("mismatched_detail", "edition_unconfirmed"), ("conflicting_editions", "edition_conflict"),
])
def test_mixed_editions_remain_unconfirmed(monkeypatch, failure, expected):
    runtime = LawRuntime()
    setattr(runtime, failure, True)
    monkeypatch.setattr(module, "build_legal_intelligence_service", lambda **kwargs: runtime)
    result = module.resolve_school_site_law_basis(
        module.SchoolSiteEvent(status="assumed", kind="approval", eventDate="2026-12-03"),
    )
    assert result["editionStatus"] == expected
    assert result["edition"] is None


def test_public_reference_is_saved_separately_when_the_corpus_has_no_match(monkeypatch):
    reference = {
        "officialVersionId": "286359",
        "effectiveFrom": "2026-12-03",
        "url": "https://www.law.go.kr/LSW/lsInfoP.do?efYd=20261203&lsiSeq=286359",
        "amendmentUrl": "https://www.law.go.kr/LSW/lsInfoP.do?efYd=20261203&lsiSeq=286359&viewCls=lsRvsDocInfoR",
    }
    empty_corpus = NS(search=lambda **kwargs: NS(authoritative_hits=[]))
    monkeypatch.setattr(module, "build_legal_intelligence_service", lambda **kwargs: empty_corpus)
    monkeypatch.setattr(module, "school_site_public_reference", lambda day, **kwargs: reference)
    event = module.SchoolSiteEvent(status="assumed", kind="sale_notice_approval", eventDate="2026-12-03")

    basis = module.resolve_school_site_law_basis(event)
    assert basis["publicReference"] == reference
    assert basis["editionStatus"] == "edition_unconfirmed"
    assert basis["edition"] is None and basis["applicability"] == "unknown"

    monkeypatch.setattr(module, "school_site_public_reference", lambda day, **kwargs: None)
    assert basis["basisHash"] != module.resolve_school_site_law_basis(event)["basisHash"]


class ChargeLawRuntime(LawRuntime):
    version = "267343"
    article_text = "1. 공동주택 : 세대별 공동주택 분양가격×1천분의 4"
    transition_text = "이 법 시행 이후 최초로 분양공고 승인된 개발사업분부터 적용한다."

    def _version(self, as_of):
        return self.version

    def search(self, **kwargs):
        result = super().search(**kwargs)
        for hit in result.authoritative_hits:
            hit.attestation.official_resource_id = "000894"
        return result

    def get_resource(self, resource_id, *, as_of, provision_limit):
        assert resource_id == "000894"
        result = super().get_resource("act", as_of=as_of, provision_limit=provision_limit)
        result["officialIdentifiers"]["officialIdentifier"] = resource_id
        result.update(effectiveFrom="2025-06-21", effectiveTo="2026-12-02")
        result["provisions"][0]["officialText"] = self.article_text
        result["provisions"][1].update(displayPath="부칙 <법률 제20568호>", officialText=self.transition_text)
        return result


@pytest.mark.parametrize(("date_text", "event_kind", "change", "status"), [
    ("2025-06-21", "sale_notice_approval", None, "estimated"),
    ("2026-12-02", "sale_notice_approval", None, "estimated"),
    ("2025-07-01", "approval", None, "event_unsupported"),
    ("2025-06-20", "sale_notice_approval", None, "edition_unsupported"),
    ("2026-12-03", "sale_notice_approval", None, "edition_unsupported"),
    ("2025-07-01", "sale_notice_approval", ("version", "286359"), "edition_unsupported"),
    ("2025-07-01", "sale_notice_approval", ("article_text", "세대별 공동주택 분양가격×1천분의 8"), "provision_unverified"),
    ("2025-07-01", "sale_notice_approval", ("transition_text", "이 법은 공포한 날부터 시행한다."), "provision_unverified"),
])
def test_charge_estimate_requires_verified_formula_version_and_transition(monkeypatch, date_text, event_kind, change, status):
    runtime = ChargeLawRuntime()
    if change:
        setattr(runtime, *change)
    monkeypatch.setattr(module, "build_legal_intelligence_service", lambda **kwargs: runtime)
    event = module.SchoolSiteEvent(status="assumed", kind=event_kind, eventDate=date_text)
    basis = module.resolve_school_site_law_basis(event)
    selection = module.SchoolSiteChargeEstimate(
        event=event, expectedBasisHash=basis["basisHash"], chargeableSalePriceKrw=5_000_000_125,
        archiveId="a" * 64, location="분양가격!B7", confirmChargeableBasis=True,
    )
    source = {"archiveId": selection.archiveId, "location": selection.location, "fileName": "분양가 근거.xlsx"}
    estimate = module.build_school_site_charge_estimate(selection, basis, source)
    assert estimate["status"] == status
    assert estimate["analysisOnly"]
    assert estimate["sourceLocator"] == source
    assert estimate["basis"]["applicability"] == "unknown"
    if status == "estimated":
        assert estimate["estimatedAmountKrw"] == 20_000_001
        assert estimate["ratePerThousand"] == 4
        rule = estimate["basis"]["edition"]["chargeEstimateRule"]
        assert rule["article"]["path"] == "제5조의2"
        assert rule["transition"]["path"] == "부칙 <법률 제20568호>"
    else:
        assert estimate["estimatedAmountKrw"] is None
        assert estimate["ratePerThousand"] is None


@pytest.mark.parametrize(("checked", "has_addendum", "status"), [
    (False, True, "transition_review_required"),
    (True, True, "estimated"),
    (True, False, "provision_unverified"),
])
def test_current_corpus_estimate_requires_independent_amendment_review(monkeypatch, checked, has_addendum, status):
    class AmendedLawRuntime(ChargeLawRuntime):
        version = "286359"

        def get_resource(self, resource_id, *, as_of, provision_limit):
            result = super().get_resource(resource_id, as_of=as_of, provision_limit=provision_limit)
            result.update(effectiveFrom="2026-12-03", effectiveTo="2027-09-08")
            if has_addendum:
                result["provisions"].append({
                    "displayPath": "부칙 <법률 제21722호>",
                    "provisionType": "addendum",
                    "contentHash": "sha256:" + "f" * 64,
                    "officialText": _AMENDED_TRANSITION_TEXT,
                })
            return result

    monkeypatch.setattr(module, "build_legal_intelligence_service", lambda **kwargs: AmendedLawRuntime())
    event = module.SchoolSiteEvent(status="assumed", kind="sale_notice_approval", eventDate="2026-12-03")
    basis = module.resolve_school_site_law_basis(event)
    selection = module.SchoolSiteChargeEstimate(
        event=event, expectedBasisHash=basis["basisHash"], chargeableSalePriceKrw=5_000_000_125,
        archiveId="a" * 64, location="3쪽", confirmChargeableBasis=True,
        confirmApplicableTransitionalRules=checked,
    )
    estimate = module.build_school_site_charge_estimate(selection, basis, {})
    assert estimate["status"] == status
    assert estimate["analysisOnly"] and basis["applicability"] == "unknown"
    assert estimate["estimatedAmountKrw"] == (20_000_001 if status == "estimated" else None)
    assert estimate.get("transitionReviewConfirmed") is (True if status == "estimated" else None)
    if has_addendum:
        assert basis["edition"]["chargeEstimateRule"]["amendmentTransition"]["path"] == "부칙 <법률 제21722호>"
    else:
        assert "chargeEstimateRule" not in basis["edition"]
