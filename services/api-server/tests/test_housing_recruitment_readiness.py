from copy import deepcopy

import pytest

from test_parser_v2_records import HASH_A, PROJECT, TENANT, _ready_candidate_store, _seal_run
from use_cases.housing_recruitment_readiness import RECRUITMENT_FIELDS, evaluate_recruitment_readiness
from use_cases.stored_permit_evidence import resolve_stored_permit_documents


HOUSING = {"project": {"type": "apartment"}}
SAME_DAY = "2026-10-01"


def _reviewed_evidence(key, value):
    return {
        "recruitmentEvidence": {"fieldKey": RECRUITMENT_FIELDS[key][0], "value": value},
        "verificationStatus": "human_reviewed",
        "evidenceStage": "approved",
        "snapshotId": "snapshot",
        "candidateId": key,
        "reviewDecisionId": "review",
        "sourceLocator": {"sourceDocumentId": "archive", "contentHash": HASH_A, "pageNumber": 1},
    }


def _ordinary_review_documents():
    return [
        _reviewed_evidence(key, "ordinary_concurrent" if key == "route" else SAME_DAY)
        for key in RECRUITMENT_FIELDS
    ]


def test_same_day_is_consistent_without_approving_recruitment():
    result = evaluate_recruitment_readiness(HOUSING, _ordinary_review_documents())
    assert result["status"] == "evidence_consistent"
    assert result["chronologyIssues"] == []
    assert result["evidence"]["startConfirmed"]["value"] == SAME_DAY
    assert result["evidence"]["startReportAccepted"]["value"] == SAME_DAY
    assert result["decisionEligible"] is False


def test_notice_before_confirmed_start_and_guarantee_is_flagged():
    docs = _ordinary_review_documents()
    docs[-1]["recruitmentEvidence"]["value"] = "2026-09-30"
    result = evaluate_recruitment_readiness(HOUSING, docs)
    assert result["status"] == "chronology_conflict"
    assert {"before": "startConfirmed", "after": "recruitmentNotice"} in result["chronologyIssues"]
    assert {"before": "guaranteeEffective", "after": "recruitmentNotice"} in result["chronologyIssues"]


def test_schedule_and_candidate_metadata_stay_separate_from_scenario():
    project = {**HOUSING, "schedule": {"construction_start": SAME_DAY, "sale_start": SAME_DAY}}
    docs = _ordinary_review_documents()
    unreviewed = deepcopy(docs[2])
    unreviewed["verificationStatus"] = "candidate"
    result = evaluate_recruitment_readiness(
        project, [docs[0], unreviewed], assumed_recruitment_date="2026-12-01",
    )
    assert result["status"] == "evidence_unconfirmed"
    assert result["scenario"] == {
        "assumedRecruitmentDate": "2026-12-01", "analysisOnly": True,
        "decisionEligible": False, "beforeDocumentedStart": None,
    }
    assert result["evidence"]["startConfirmed"]["value"] is None
    assert {"key": "startConfirmed", "label": "승인권자의 착공 확인"} in result["missingEvidence"]


@pytest.mark.parametrize(("project", "route"), [
    (HOUSING, "construction_progress"), (HOUSING, "special"),
    ({"project": {"type": "officetel"}}, "ordinary_concurrent"),
    ({"project": {"type": "mixed_use"}}, "ordinary_concurrent"),
])
def test_out_of_scope_route_requires_review(project, route):
    docs = _ordinary_review_documents()
    docs[0]["recruitmentEvidence"]["value"] = route
    result = evaluate_recruitment_readiness(project, docs)
    assert result["status"] == "review_required"
    assert result["route"] == route
    assert result["decisionEligible"] is False


def test_conflicting_evidence_is_not_arbitrarily_chosen():
    docs = [*_ordinary_review_documents(), _reviewed_evidence("startConfirmed", "2026-11-01")]
    result = evaluate_recruitment_readiness(HOUSING, docs)
    assert result["status"] == "review_required"
    assert result["evidence"]["startConfirmed"]["status"] == "conflict"
    assert result["evidence"]["startConfirmed"]["value"] is None


def test_authority_unavailable_discards_evidence_but_preserves_assumption():
    result = evaluate_recruitment_readiness(
        HOUSING, _ordinary_review_documents(), assumed_recruitment_date=SAME_DAY,
        permit_evidence_status="authority_unavailable",
    )
    assert result["status"] == "evidence_unconfirmed"
    assert result["route"] == "unknown"
    assert result["evidence"]["startConfirmed"]["sources"] == []
    assert result["scenario"]["assumedRecruitmentDate"] == SAME_DAY


def test_original_acceptance_reaches_legal_review_from_active_snapshot():
    store, _ = _ready_candidate_store()
    field = RECRUITMENT_FIELDS["startReportAccepted"][0]
    candidate = store.create_candidate(
        tenant_id=TENANT, project_id=PROJECT, run_id="run-1", document_version_id="docv-1",
        candidate_id="start-report-date", actor_id="parser-worker", canonical_field=field,
        value=SAME_DAY, raw_value="2026.10.01", confidence=0.99,
        evidence=[{"documentVersionId": "docv-1", "pageNumber": 1, "paragraphIndex": 1,
                   "rawTextSha256": "c" * 64, "parserMethod": "native_pdf_text"}],
        target_modules=["land_legal"],
    )
    _seal_run(store)
    review = store.append_review_decision(
        tenant_id=TENANT, project_id=PROJECT, candidate_id=candidate["candidateId"],
        actor_id="reviewer", action="approve", reason="착공신고필증 확인",
    )
    selection = store.create_canonical_selection(
        tenant_id=TENANT, project_id=PROJECT, selection_id="start-report-selection", actor_id="reviewer",
        candidate_id=candidate["candidateId"], review_decision_id=review["reviewDecisionId"],
    )
    store.create_approved_input_snapshot(
        tenant_id=TENANT, project_id=PROJECT, snapshot_id="start-report-snapshot",
        actor_id="approver", selection_ids=[selection["selectionId"]], purpose="permit_review",
    )
    project = {
        **HOUSING, "source_documents": [{
            "archiveId": "archive-docv-1", "originalFileHash": HASH_A, "documentType": "business_plan",
            "originalFileName": "renamed-original.pdf",
        }],
    }
    documents = resolve_stored_permit_documents(PROJECT, project, store, TENANT)
    result = evaluate_recruitment_readiness(project, documents)
    accepted = result["evidence"]["startReportAccepted"]
    assert accepted["status"] == "confirmed"
    assert accepted["value"] == SAME_DAY
    assert accepted["sources"][0]["locator"]["pageNumber"] == 1
    assert result["evidence"]["startConfirmed"]["status"] == "unconfirmed"
    assert result["status"] == "evidence_unconfirmed"
