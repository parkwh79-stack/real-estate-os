"""Evidence for the school-site charge on an explicitly chosen business date."""
from datetime import date, datetime, timedelta, timezone
import re
from typing import Annotated, Literal
from unicodedata import normalize

from psycopg import Error as PostgresError
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from core.school_site_charge import (
    SCHOOL_SITE_ESTIMATE_OFFICIAL_ID,
    SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND,
    estimate_school_site_charge_krw,
    school_site_estimate_edition,
)
from legal_intelligence.models import DataClassification, LegalResourceKind, SourceAuthority
from use_cases.cash_flow_dependencies import financial_input_hash
from use_cases.legal_intelligence import build_legal_intelligence_service
from use_cases.school_site_public_reference import is_21722_transition, school_site_public_reference
from use_cases.statutory_cost_review import official_statutory_url, statutory_cost_query_plan

EvidenceHash = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
Locator = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
SchoolEventKind = Literal[
    "approval_application", "approval", "amended_approval", "construction_start",
    "sale_approval_application", "sale_notice_approval", "sale_notice", "sale", "completion",
]
_PROVISIONS = re.compile(r"^제5조(?:의2)?(?:$|[①-⑳(제])")

_HOUSING_FORMULA = re.compile(r"공동주택:세대별공동주택분양가격×1천분의4(?![0-9])")
_TRANSITION_EVENT = "이법시행이후최초로분양공고승인된개발사업분"


class SchoolSiteEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    status: Literal["unknown", "actual", "assumed"] = "unknown"
    kind: SchoolEventKind | None = None
    eventDate: str | None = None
    archiveId: EvidenceHash | None = None
    location: Locator | None = None

    @model_validator(mode="after")
    def validate_date_and_source(self):
        if self.status == "unknown":
            if any(value is not None for value in (self.kind, self.eventDate, self.archiveId, self.location)):
                raise ValueError("사건일 미확인 상태에서는 날짜와 근거를 비워 주세요.")
            return self
        if not self.kind or not self.eventDate:
            raise ValueError("검토 기준 사건과 날짜를 입력하세요.")
        try:
            day = date.fromisoformat(self.eventDate)
            if day.isoformat() != self.eventDate:
                raise ValueError
        except ValueError as exc:
            raise ValueError("사건일을 연-월-일로 입력하세요.") from exc
        if self.status == "actual":
            today = datetime.now(timezone(timedelta(hours=9))).date()
            if day > today or not self.archiveId or not self.location:
                raise ValueError("실제 사건일은 오늘까지의 날짜와 보관한 증빙 위치가 필요합니다.")
        elif self.archiveId is not None or self.location is not None:
            raise ValueError("가정 사건일은 실제 사건 증빙과 구별해 입력하세요.")
        return self


class SchoolSiteLawSelection(SchoolSiteEvent):
    expectedBasisHash: EvidenceHash | None = None


class SchoolSiteChargeEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    event: SchoolSiteEvent
    expectedBasisHash: EvidenceHash
    chargeableSalePriceKrw: Annotated[int, Field(gt=0, le=1_000_000_000_000_000)]
    archiveId: EvidenceHash
    location: Locator
    confirmChargeableBasis: bool
    confirmApplicableTransitionalRules: bool = False

    @model_validator(mode="after")
    def validate_chargeable_basis(self):
        if not self.confirmChargeableBasis:
            raise ValueError("부과 대상으로 검토한 공동주택 세대별 분양가격의 합계인지 확인하세요.")
        return self


def build_school_site_charge_estimate(
    estimate: SchoolSiteChargeEstimate, basis: dict, sale_price_locator: dict,
) -> dict:
    edition = basis.get("edition") or {}
    reference = basis.get("publicReference") or {}
    period = school_site_estimate_edition(estimate.event.eventDate)
    corpus_supported = (
        period is not None and basis.get("editionStatus") == "edition_verified"
        and edition.get("officialId") == SCHOOL_SITE_ESTIMATE_OFFICIAL_ID
        and edition.get("officialVersionId") == period.version_id
        and edition.get("effectiveFrom") == period.effective_from
    )
    public_supported = (
        period is not None and basis.get("editionStatus") == "edition_unconfirmed"
        and reference.get("officialVersionId") == period.version_id
        and reference.get("effectiveFrom") == period.effective_from
    )
    rule = edition.get("chargeEstimateRule") if corpus_supported else basis.get("publicEstimateRule")
    review_amendment = period is not None and period.notice_number == "21722"
    rate = None
    amount = None
    if estimate.event.kind != "sale_notice_approval":
        status = "event_unsupported"
        message = "최초 분양공고 승인일을 기준 사건으로 선택하세요."
    elif not (corpus_supported or public_supported):
        status = "edition_unsupported"
        message = "이 사건일의 검증된 법령 판본으로는 공동주택 부담금을 자동 산정할 수 없습니다."
    elif not rule or (review_amendment and not rule.get("amendmentTransition")):
        status = "provision_unverified"
        message = "제5조의2의 공동주택 요율과 해당 판본의 부칙 적용례를 함께 확인해야 합니다."
    elif review_amendment and not estimate.confirmApplicableTransitionalRules:
        status = "transition_review_required"
        message = "사업 허가·인가·승인(변경 포함) 시점으로 개정 부칙 제2~4조 및 제5조의 부과 대상·제외·면제를 별도로 확인하세요."
    else:
        status = "estimated"
        rate = rule["ratePerThousand"]
        amount = estimate_school_site_charge_krw(estimate.chargeableSalePriceKrw, rate)
        message = "부과 대상 분양가격 합계로 계산한 검토용 추정액입니다. 원 미만은 반올림했습니다."
    return {
        "status": status,
        "estimatedAmountKrw": amount,
        "chargeableSalePriceKrw": estimate.chargeableSalePriceKrw,
        "ratePerThousand": rate,
        "basis": basis,
        "sourceLocator": sale_price_locator,
        "analysisOnly": True,
        **({"transitionReviewConfirmed": True} if status == "estimated" and review_amendment else {}),
        "message": message,
    }


def resolve_school_site_law_basis(event: SchoolSiteEvent, source_locator: dict | None = None) -> dict:
    """Freeze the official source for a review date, separately from applicability."""
    if event.status == "actual" and not source_locator:
        raise ValueError("사업 사건 증빙을 현재 프로젝트에서 확인하세요.")
    basis = {
        "schemaVersion": "realytics-school-site-law-basis-v1",
        "event": {
            "status": event.status,
            "kind": event.kind,
            "date": event.eventDate,
            "sourceLocator": source_locator,
        },
        "editionStatus": "event_unconfirmed",
        "applicability": "unknown",
        "edition": None,
    }
    if event.eventDate:
        as_of = date.fromisoformat(event.eventDate)
        status, edition = _school_law_edition(as_of)
        basis.update(editionStatus=status, edition=edition)
        if status == "edition_not_in_corpus":
            basis["editionStatus"] = "edition_unconfirmed"
            reference = (
                school_site_public_reference(as_of, include_charge_estimate=True)
                if event.kind == "sale_notice_approval"
                and school_site_estimate_edition(event.eventDate) is not None
                else school_site_public_reference(as_of)
            )
            if reference is not None:
                basis["publicReference"] = {key: value for key, value in reference.items() if key != "estimateRule"}
                if "estimateRule" in reference:
                    basis["publicEstimateRule"] = reference["estimateRule"]
    return {**basis, "basisHash": financial_input_hash(basis)}


def _school_law_edition(as_of: date) -> tuple[str, dict | None]:
    title = statutory_cost_query_plan()[0]["query"]
    try:
        service = build_legal_intelligence_service(retain_provider_operations=False)
        lookup = service.search(
            query=title, resource_kinds=(LegalResourceKind.STATUTE, LegalResourceKind.PROVISION),
            as_of=as_of, limit=20, data_classification=DataClassification.PUBLIC,
        )
        hits = [
            hit for hit in lookup.authoritative_hits
            if "".join(hit.title.split()) == "".join(title.split())
            and hit.is_authoritative_evidence
            and hit.attestation.source_authority == SourceAuthority.LAW_GO_KR
            and hit.attestation.is_applicability_verified
            and hit.attestation.requested_as_of_date == as_of
        ]
        editions = {(hit.attestation.official_resource_id, hit.attestation.official_version_id) for hit in hits}
        if len(editions) > 1:
            return "edition_conflict", None
        if not hits:
            return "edition_not_in_corpus", None
        official_id, version_id = next(iter(editions))
        resource = service.get_resource(official_id, as_of=as_of, provision_limit=2000)
    except (PostgresError, RuntimeError, OSError):
        return "edition_unavailable", None
    if not resource:
        return "edition_unconfirmed", None

    source_url = official_statutory_url(resource.get("sourceUrl"))
    identifiers = resource.get("officialIdentifiers") or {}
    digest = resource.get("normalizedContentSha256")
    attested_digests = {hit.content.get("normalizedContentSha256") for hit in hits}
    start = resource.get("effectiveFrom")
    end = resource.get("effectiveTo")
    day = as_of.isoformat()
    if (
        resource.get("sourceAuthority") != SourceAuthority.LAW_GO_KR.value
        or resource.get("verificationStatus") != "verified_snapshot"
        or identifiers.get("officialIdentifier") != official_id
        or identifiers.get("officialVersionIdentifier") != version_id
        or "".join(str(resource.get("title") or "").split()) != "".join(title.split())
        or resource.get("asOfDate") != day
        or not isinstance(start, str) or start > day or (end is not None and (not isinstance(end, str) or end < day))
        or not isinstance(digest, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest)
        or attested_digests != {digest}
        or not source_url
    ):
        return "edition_unconfirmed", None

    provisions = []
    housing_provisions = []
    transition_provisions = []
    amendment_provisions = []
    period = school_site_estimate_edition(day)
    for provision in resource.get("provisions") or ():
        path = provision.get("displayPath") or provision.get("provisionIdentifier") or ""
        digest_provision = provision.get("contentHash")
        if not isinstance(digest_provision, str) or not re.fullmatch(r"sha256:[0-9a-f]{64}", digest_provision):
            continue
        kind = provision.get("provisionType")
        if kind != "addendum" and not (kind == "article" and _PROVISIONS.match("".join(path.split()))):
            continue
        evidence = {
            "path": path,
            "contentHash": digest_provision,
            "url": official_statutory_url(provision.get("locator")) or source_url,
        }
        provisions.append(evidence)
        if (
            period is not None and official_id == SCHOOL_SITE_ESTIMATE_OFFICIAL_ID
            and version_id == period.version_id and start == period.effective_from
        ):
            official_text = str(provision.get("officialText") or "")
            text = "".join(normalize("NFKC", official_text).split())
            if (
                kind == "article"
                and re.match(r"^제5조의2(?:$|[①-⑳(제])", "".join(path.split()))
                and _HOUSING_FORMULA.search(text)
            ):
                housing_provisions.append(evidence)
            elif kind == "addendum":
                label = "".join(normalize("NFKC", path + str(provision.get("heading") or "")).split())
                if "법률제20568호" in label + text and _TRANSITION_EVENT in text:
                    transition_provisions.append(evidence)
                if period.notice_number == "21722" and "법률제21722호" in label + text and is_21722_transition(official_text):
                    amendment_provisions.append(evidence)
    edition = {
        "title": title, "officialId": official_id, "officialVersionId": version_id,
        "effectiveFrom": start, "effectiveTo": end, "contentHash": digest,
        "url": source_url, "provisions": sorted(provisions, key=lambda row: (row["path"], row["contentHash"]))[:30],
    }
    review_amendment = period is not None and period.notice_number == "21722"
    if len(housing_provisions) == len(transition_provisions) == 1 and (not review_amendment or len(amendment_provisions) == 1):
        edition["chargeEstimateRule"] = {
            "ratePerThousand": SCHOOL_SITE_ESTIMATE_RATE_PER_THOUSAND,
            "requiredEvent": "sale_notice_approval",
            "article": housing_provisions[0],
            "transition": transition_provisions[0],
            **({"amendmentTransition": amendment_provisions[0]} if review_amendment else {}),
        }
    return "edition_verified", edition
