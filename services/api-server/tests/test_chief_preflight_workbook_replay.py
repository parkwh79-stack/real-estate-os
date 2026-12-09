"""A scoped original workbook can inform preflight without approving inputs."""
from copy import deepcopy

import pytest

from test_sangbong_cash_flow_revenue import _registered_project
from use_cases import chief_preflight_review as review
from use_cases.cash_flow import build_cash_flow_request_use_case, execute_cash_flow_request_use_case
from use_cases.chief_pod_records import stable_digest


def _source():
    source = _registered_project()
    source["project"] = {"id": "3", "type": "apartment"}
    source["source_documents"][0].update(archiveId="registered-source", originalFileName="상봉 일반분양.xlsx")
    return source


def _run(source, project_id="3", **options):
    return review.run_chief_preflight_review(project_id, source, workflow_track="development",
                                             allow_public_lookups=False, **options)


def test_registered_source_replays_and_reaches_pf_as_analysis_only():
    source = _source()
    before = deepcopy(source)
    request = build_cash_flow_request_use_case(source)
    result = execute_cash_flow_request_use_case(request)
    preflight = _run(source)
    assert source == before
    pods = {item["podKey"]: item for item in preflight["pods"]}
    scoped = preflight["resumeState"]["pods"]
    evidence = pods["feasibility_cashflow"]["sourceCashFlowReview"]
    assert pods["pf_credit"]["sourceCashFlowReview"] == evidence
    assert evidence["status"] == "replayed"
    assert evidence["analysisOnly"] is True and evidence["reportEligible"] is False
    assert evidence["periodKind"] == "calendar_monthly"
    assert evidence["calendarStart"] == evidence["peakPeriod"] == "2025-01"
    assert evidence["periodCount"] == 2
    assert evidence["sourceDocument"]["archiveId"] == "registered-source"
    assert evidence["businessDeclaredTotals"] == {"total_revenue": 100, "total_cost": 80}
    assert evidence["operatingReceiptsKrw"] == 95
    assert evidence["operatingPaymentsKrw"] == 80
    assert evidence["peakUnfinancedOperatingRequirementKrw"] == 75
    funding = pods["pf_credit"]["sourceCashFlowFundingReview"]
    assert funding["peakUnfinancedOperatingRequirementKrw"] == 75
    assert funding["workbookPlannedPfLimitKrw"] == 60
    assert funding["peakLessWorkbookPlannedPfLimitKrw"] == 15
    assert funding["scheduledEquityContributionKrw"] == 20
    assert funding["sourceResultHash"] == evidence["resultHash"]
    assert evidence["requestHash"] == stable_digest(request)
    assert evidence["resultHash"] == stable_digest(result)
    assert "monthlyCashFlow" not in evidence
    assert scoped["feasibility_cashflow"]["patch"]["sourceCashFlowReview"] == evidence
    assert all(key not in scoped["feasibility_cashflow"]["patch"]
               for key in ("cashFlowRunResult", "feasibility_input", "pf_structure"))
    assert "pfStructure" not in scoped["pf_credit"]["result"]
    risk = scoped["pf_credit"]["result"]["riskRegister"]
    assert {"WORKBOOK_CASH_FLOW_BASIS_REVIEW", "WORKBOOK_PLANNED_PF_BELOW_UNFINANCED_PEAK"} <= {
        item["code"] for item in risk["risks"]
    }
    assert scoped["pf_credit"]["result"]["creditReviewDecision"]["decision"] == "rework_required"
    assert {"revenue_assumption_missing", "pf_structure_missing"} <= {
        item["itemId"] for item in preflight["materialRequests"]
    }
    handoff = next(row for row in preflight["handoffs"]
                   if row["fromAgent"] == "feasibility_cashflow" and row["toAgent"] == "pf_credit"
                   and row["handoffType"] == "preflight_agent_result")
    assert "sourceCashFlowReview" in handoff["payload"]["acceptedResultKeys"]
    assert handoff["payload"]["reportEligible"] is False


@pytest.mark.parametrize("problem", ["wrong_project", "unregistered", "different_archive", "explicit_working_input"])
def test_unverified_or_superseded_source_cannot_be_replayed(problem):
    source = _source()
    project_id = "3"
    if problem == "wrong_project":
        project_id = "unrelated"
    elif problem == "unregistered":
        source["_meta"]["latestFeasibilityWorkbookCandidateId"] = "unterminated"
    elif problem == "different_archive":
        source["source_documents"][0]["originalFileHash"] = "b" * 64
    else:
        source["feasibility_input"] = {"total_revenue": 0}
    preflight = _run(source, project_id=project_id)
    scoped = preflight["resumeState"]["pods"]
    for pod_key in ("feasibility_cashflow", "pf_credit"):
        assert "sourceCashFlowReview" not in scoped[pod_key]["result"]
    assert "cashFlowRunResult" not in scoped["feasibility_cashflow"]["patch"]
